"""Per-source document builders: which fields, and which must never appear.

Two families of test here. One pins the field list per table, because that list
is what decides whether a search can find anything, and changing it silently
would change every hash without anybody noticing. The other checks the
negatives - no opaque identifiers, no secrets - which are the failures nobody
would see in a passing search.
"""

from __future__ import annotations

from datetime import UTC, datetime
from types import SimpleNamespace

import pytest

from app.models.servicenow import CHANGE_TABLE, INCIDENT_TABLE, PROBLEM_TABLE, REQUEST_ITEM_TABLE
from app.services.search.builders import (
    SERVICENOW_BUILDERS,
    SERVICENOW_DOCUMENT_VERSIONS,
    build_change_document,
    build_conversation_document,
    build_incident_document,
    build_problem_document,
    build_request_item_document,
)

SYS_ID = "9f2b7c1d4e5a6b8c9d0e1f2a3b4c5d6e"
UPDATED = datetime(2026, 8, 1, 12, 0, tzinfo=UTC)


def change_row(**overrides: object) -> SimpleNamespace:
    row = {
        "sys_id": SYS_ID,
        "sys_updated_on": UPDATED,
        "number": "CHG0031234",
        "short_description": "Migrate the payments database",
        "description": "Move the primary to the new cluster.",
        "implementation_plan": "Drain traffic, promote replica, verify.",
        "close_notes": "Completed with no incidents.",
        "db_change_type": "migration",
        "state": 3,
        "start_date": datetime(2026, 8, 1, 22, 0, tzinfo=UTC),
        "end_date": datetime(2026, 8, 2, 2, 0, tzinfo=UTC),
        "assignment_group": "db-team",
        "assigned_to": "someone",
    }
    row.update(overrides)
    return SimpleNamespace(**row)


def incident_row(**overrides: object) -> SimpleNamespace:
    row = {
        "sys_id": SYS_ID,
        "sys_updated_on": UPDATED,
        "number": "INC0012345",
        "short_description": "Checkout returns 500",
        "description": "Started after the deploy.",
        "comments": "Customer confirms it is intermittent.",
        "work_notes": "Rolled back the release.",
        "state": 6,
        "priority": 2,
        "urgency": 1,
        "opened_at": UPDATED,
    }
    row.update(overrides)
    return SimpleNamespace(**row)


def problem_row(**overrides: object) -> SimpleNamespace:
    row = {
        "sys_id": SYS_ID,
        "sys_updated_on": UPDATED,
        "number": "PRB0001111",
        "short_description": "Connection pool exhaustion",
        "description": "Recurs under load.",
        "cause_notes": "Pool sized for the old traffic profile.",
        "state": 2,
        "opened_at": UPDATED,
    }
    row.update(overrides)
    return SimpleNamespace(**row)


def request_item_row(**overrides: object) -> SimpleNamespace:
    row = {
        "sys_id": SYS_ID,
        "sys_updated_on": UPDATED,
        "number": "RITM0004444",
        "short_description": "Access to the reporting database",
        "description": "Read-only, for the quarterly report.",
        "state": 1,
        "priority": 3,
        "urgency": 3,
        "opened_at": UPDATED,
    }
    row.update(overrides)
    return SimpleNamespace(**row)


ALL_ROWS = [
    (build_change_document, change_row),
    (build_incident_document, incident_row),
    (build_problem_document, problem_row),
    (build_request_item_document, request_item_row),
]


class TestFieldSelection:
    def test_change_documents_carry_the_operational_narrative(self) -> None:
        text = build_change_document(change_row()).text
        assert "CHG0031234" in text
        assert "Migrate the payments database" in text
        assert "Move the primary to the new cluster." in text
        assert "migration" in text

    def test_the_removed_change_fields_are_not_in_the_document(self) -> None:
        """ChangeForge stopped mirroring them, so they cannot be indexed.

        This changes every Change document's deterministic hash, which is the
        accepted cost of the removal: the corpus is rebuilt into a non-active
        generation and activated atomically, rather than the fields being kept
        to avoid the embedding work.
        """
        text = build_change_document(change_row()).text
        assert "Implementation plan" not in text
        assert "Close notes" not in text
        assert "Drain traffic" not in text
        assert "Completed with no incidents." not in text

    def test_the_change_state_is_metadata_rather_than_text(self) -> None:
        """A change walks through eight states and re-embeds for none of them.

        Every transition moves `sys_updated_on`, so a state label in the text
        would turn the canonical non-semantic update into a paid one. The
        filterable value is still there.
        """
        closed = build_change_document(change_row(state=3))
        cancelled = build_change_document(change_row(state=4))
        assert closed.document_hash == cancelled.document_hash
        assert closed.metadata["state"] == 3
        assert cancelled.metadata["state"] == 4

    def test_incident_documents_include_the_latest_journal_entries(self) -> None:
        text = build_incident_document(incident_row()).text
        assert "Checkout returns 500" in text
        assert "Customer confirms it is intermittent." in text
        assert "Rolled back the release." in text

    def test_problem_documents_include_the_cause(self) -> None:
        text = build_problem_document(problem_row()).text
        assert "Pool sized for the old traffic profile." in text

    def test_request_item_documents_include_title_and_description(self) -> None:
        text = build_request_item_document(request_item_row()).text
        assert "Access to the reporting database" in text
        assert "Read-only, for the quarterly report." in text

    @pytest.mark.parametrize(("builder", "row"), ALL_ROWS)
    def test_every_builder_is_versioned(self, builder, row) -> None:  # type: ignore[no-untyped-def]
        assert builder(row()).document_version

    def test_the_version_map_covers_every_builder(self) -> None:
        assert set(SERVICENOW_DOCUMENT_VERSIONS) == set(SERVICENOW_BUILDERS)
        assert set(SERVICENOW_BUILDERS) == {
            CHANGE_TABLE,
            INCIDENT_TABLE,
            PROBLEM_TABLE,
            REQUEST_ITEM_TABLE,
        }

    @pytest.mark.parametrize(("builder", "row"), ALL_ROWS)
    def test_the_recorded_version_matches_the_table_map(self, builder, row) -> None:  # type: ignore[no-untyped-def]
        document = builder(row())
        assert SERVICENOW_DOCUMENT_VERSIONS[document.source_table] == document.document_version


class TestWhatMustNotBeSearchable:
    @pytest.mark.parametrize(("builder", "row"), ALL_ROWS)
    def test_opaque_identifiers_never_enter_the_text(self, builder, row) -> None:  # type: ignore[no-untyped-def]
        """A sys_id means nothing to a reader and dilutes the vector."""
        document = builder(row())
        assert SYS_ID not in document.text
        assert document.source_identity == SYS_ID

    @pytest.mark.parametrize(("builder", "row"), ALL_ROWS)
    def test_team_identity_is_metadata_not_text(self, builder, row) -> None:  # type: ignore[no-untyped-def]
        """Filters want an exact match; a vector would match it fuzzily."""
        document = builder(row(assignment_group="db-team", assigned_to="a.person"))
        assert "db-team" not in document.text
        assert "a.person" not in document.text

    @pytest.mark.parametrize(("builder", "row"), ALL_ROWS)
    def test_a_row_of_nothing_still_builds(self, builder, row) -> None:  # type: ignore[no-untyped-def]
        """Builders are total.

        Every mirrored text column is nullable, so a row with nothing but an
        identity is a shape the schema permits. A builder that raised on it
        would take out the whole page it was in.
        """
        empty = {key: None for key in vars(row()) if key not in {"sys_id", "sys_updated_on"}}
        document = builder(row(**empty))
        assert document.source_identity == SYS_ID
        assert document.chunks()

    @pytest.mark.parametrize(("builder", "row"), ALL_ROWS)
    def test_metadata_does_not_move_the_hash(self, builder, row) -> None:  # type: ignore[no-untyped-def]
        """A state change alters what a filter matches, not what text means."""
        first = builder(row(state=1))
        second = builder(row(state=7))
        assert first.metadata != second.metadata
        assert first.document_hash == second.document_hash


class TestConversationDocuments:
    def build(self, **overrides: object):  # type: ignore[no-untyped-def]
        kwargs = {
            "conversation_key": "import=4|whatsapp-conversation-v1|gap=1800|start=0",
            "group_id": 11,
            "source_import_id": 4,
            "grouping_version": "whatsapp-conversation-v1",
            "parser_version": "parser-v1",
            "fingerprint_version": "fp-v1",
            "messages": [
                ("authored", "The payments migration is starting now"),
                ("system", "Dana added Yossi"),
                ("authored", "CHG0031234 is in implement"),
            ],
            "started_at": UPDATED,
            "ended_at": UPDATED,
            "source_version": UPDATED,
        }
        kwargs.update(overrides)
        return build_conversation_document(**kwargs)  # type: ignore[arg-type]

    def test_the_searchable_unit_is_the_conversation(self) -> None:
        document = self.build()
        assert "payments migration is starting" in document.text
        assert "CHG0031234" in document.text

    def test_system_events_are_not_searchable(self) -> None:
        """Group housekeeping must not match an operational query."""
        assert "Dana added Yossi" not in self.build().text

    def test_identity_is_the_deterministic_conversation_key(self) -> None:
        """So a Phase 09 rerun does not re-embed the whole projection.

        Group row ids change on every correlation rebuild. If they were the
        identity, an unchanged conversation would look brand new every time
        and pay for an embedding call.
        """
        first = self.build(group_id=11)
        second = self.build(group_id=987)
        assert first.source_identity == second.source_identity
        assert first.document_hash == second.document_hash

    def test_the_projection_identity_travels_as_provenance(self) -> None:
        metadata = self.build().metadata
        assert metadata["source_import_id"] == 4
        assert metadata["parser_version"] == "parser-v1"
        assert metadata["fingerprint_version"] == "fp-v1"
        assert metadata["conversation_group_id"] == 11

    def test_correlation_results_are_not_copied_into_the_document(self) -> None:
        """Phase 09 owns them, and a copy taken here would rot.

        Correlation re-runs on its own schedule. A ServiceNow link snapshotted
        at index time would keep being returned after Phase 09 had withdrawn
        it, and a citation built on that would be wrong.
        """
        document = self.build()
        assert not any("link" in key for key in document.metadata)

    def test_an_empty_conversation_still_builds(self) -> None:
        document = self.build(messages=[])
        assert document.text == ""
        assert document.chunks() == ("",)
