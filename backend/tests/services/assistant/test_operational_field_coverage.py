"""A new authored mirror field needs an explicit search and disclosure decision.

The source does not mirror every ServiceNow field. For the fields it *does* mirror,
silently omitting new prose from both SQL mention search and the search document
would leave a 2,000-row dataset looking complete while hiding its useful content.
This contract does not auto-index a new field: its privacy and authority still need
review before adding it to either list.
"""

from datetime import UTC, datetime

import pytest
from sqlalchemy import Text

from app.models.servicenow import ChangeRequest, Incident, Problem, RequestItem
from app.services.assistant.structured_queries import _SEARCH_TEXT_FIELDS
from app.services.search.builders import (
    build_change_document,
    build_incident_document,
    build_problem_document,
    build_request_item_document,
)


@pytest.mark.parametrize(
    ("model", "builder", "content_fields", "metadata_only"),
    [
        (
            ChangeRequest,
            build_change_document,
            {"business_service", "short_description", "description"},
            {"assignment_group"},
        ),
        (
            Incident,
            build_incident_document,
            {"short_description", "description", "comments", "work_notes"},
            # The project's display name is a label beside an identity, not authored prose: it is
            # kept for the dashboards and is neither searched nor written into the document.
            {"u_project_name"},
        ),
        (
            Problem,
            build_problem_document,
            {"short_description", "description", "cause_notes"},
            set(),
        ),
        (
            RequestItem,
            build_request_item_document,
            {"short_description", "description"},
            # A project's display name (a label) and the raw text of the urgent-production-issue
            # variable (a flag as it arrived) are data for the dashboards, not prose to search.
            {"u_project_name", "urgent_production_issue_raw"},
        ),
    ],
)
def test_every_mirrored_prose_field_has_an_explicit_search_role(
    model: type, builder: object, content_fields: set[str], metadata_only: set[str]
) -> None:
    mirrored_text = {
        column.name for column in model.__table__.columns if isinstance(column.type, Text)
    }
    assert mirrored_text == content_fields | metadata_only
    assert content_fields <= set(_SEARCH_TEXT_FIELDS[model.__tablename__])
    assert metadata_only.isdisjoint(_SEARCH_TEXT_FIELDS[model.__tablename__])
    assert "number" in _SEARCH_TEXT_FIELDS[model.__tablename__]

    markers = {field: f"SEARCHABLE_{field.upper()}" for field in mirrored_text}
    row = model(
        sys_id="a" * 32,
        sys_updated_on=datetime(2026, 1, 1, tzinfo=UTC),
        number="RECORD0001",
        **markers,
    )
    document = builder(row)  # type: ignore[operator]
    for field in content_fields:
        assert markers[field] in document.text, field
    for field in metadata_only:
        assert markers[field] not in document.text, field
