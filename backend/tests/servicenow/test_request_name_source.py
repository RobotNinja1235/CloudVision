"""Requests use cat_item.name without fetching the absent short_description source field."""

from __future__ import annotations

from types import SimpleNamespace

import pytest

from app.models.servicenow import ChangeRequest, Incident, Problem, RequestItem
from app.services.dashboards.details import _core_names
from app.services.search.builders import build_request_item_document
from app.services.servicenow import registry
from app.services.servicenow.conversion import convert_record
from app.services.servicenow.datasets import REQUEST_ITEM_FIELDS, requested_fields
from app.services.servicenow.request_names import request_name, request_name_expression


@pytest.mark.parametrize("profile", [registry.PROFILE_COMPANY, registry.PROFILE_PDI])
def test_request_reads_use_the_catalogue_name_once_and_never_short_description(
    profile: str,
) -> None:
    with registry.use_registry(registry.load_registry(profile=profile)):
        columns = [column.name for column in RequestItem.__table__.columns]
        fields = requested_fields("sc_req_item", columns)

        assert fields.count("cat_item.name") == 1
        assert "short_description" not in fields
        assert _core_names("request_item")["short_description"] == "cat_item.name"
        assert "short_description" not in {
            item.key for item in registry.get_registry().source("request_item").shown_fields()
        }


def test_discovery_no_longer_probes_request_short_description() -> None:
    assert not any("short_description" in field.candidates for field in REQUEST_ITEM_FIELDS)


@pytest.mark.parametrize(
    "payload",
    ["Compute increase", {"value": "Compute increase", "display_value": "Compute increase"}],
)
def test_catalogue_name_populates_the_compatible_title_and_ignores_a_stale_summary(payload) -> None:
    row = convert_record(
        "sc_req_item",
        {"cat_item.name": payload, "short_description": "Old summary"},
        {"short_description": "string"},
    )

    assert row["short_description"] == "Compute increase"
    assert row["attributes"]["catalog_item_name"] == "Compute increase"


def test_a_missing_catalogue_path_never_imports_the_old_summary() -> None:
    row = convert_record(
        "sc_req_item", {"short_description": "Old summary"}, {"short_description": "string"}
    )

    assert "short_description" not in row


def test_an_explicitly_empty_catalogue_name_clears_the_compatible_title() -> None:
    row = convert_record("sc_req_item", {"cat_item.name": ""}, {"short_description": "string"})

    assert row["short_description"] is None


@pytest.mark.parametrize("model", [ChangeRequest, Incident, Problem])
def test_other_record_types_still_fetch_and_convert_their_own_short_description(model) -> None:
    table = model.__tablename__
    fields = requested_fields(table, ["short_description"])

    assert "short_description" in fields
    row = convert_record(
        table, {"short_description": "Original title"}, {"short_description": "string"}
    )
    assert row["short_description"] == "Original title"


def test_existing_records_immediately_use_the_catalogue_snapshot() -> None:
    row = SimpleNamespace(
        attributes={"catalog_item_name": "Compute increase"}, short_description="Old summary"
    )

    assert request_name(row) == "Compute increase"
    row.attributes["catalog_item_name"] = None
    assert request_name(row) is None


def test_the_list_expression_uses_the_catalogue_snapshot_and_distinguishes_empty_from_absent() -> (
    None
):
    from sqlalchemy.dialects import postgresql

    sql = str(
        request_name_expression().compile(
            dialect=postgresql.dialect(), compile_kwargs={"literal_binds": True}
        )
    )

    assert "sc_req_item.attributes ? 'catalog_item_name'" in sql
    assert "sc_req_item.attributes ->> 'catalog_item_name'" in sql


def test_search_documents_use_the_same_catalogue_name() -> None:
    row = SimpleNamespace(
        attributes={"catalog_item_name": "Compute increase"},
        short_description="Old summary",
        number="RITM000001",
        sys_id="r" * 32,
        sys_updated_on=None,
        description=None,
        state=2,
        priority=None,
        urgency=None,
        opened_at=None,
    )

    document = build_request_item_document(row)

    assert "Compute increase" in document.text
    assert "Old summary" not in document.text
