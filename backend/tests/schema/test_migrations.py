"""Migration integrity: constraints and indexes must actually exist.

Model definitions are not proof. These assertions read the live catalogue, so
a constraint that was defined in Python but never migrated is caught here.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest
from sqlalchemy import inspect, text
from sqlalchemy.engine import Engine

from app.models.servicenow import CHANGE_TABLE, INCIDENT_TABLE, PROBLEM_TABLE, REQUEST_ITEM_TABLE

pytestmark = pytest.mark.integration

EXPECTED_TABLES = {
    # ServiceNow mirrors - internal names, verified in Phase 02
    PROBLEM_TABLE,
    CHANGE_TABLE,
    INCIDENT_TABLE,
    REQUEST_ITEM_TABLE,
    # Derived / classification
    "change_state_history",
    "change_classifications",
    "change_type_values",
    # Provenance and sync
    "sync_runs",
    "sync_state",
    "source_imports",
    "source_records",
    # WhatsApp
    "whatsapp_messages",
    "whatsapp_message_occurrences",
    "conversation_groups",
    "conversation_group_messages",
    # Correlation
    "message_record_links",
    # Organisation
    "people",
    "org_units",
    "teams",
    "team_memberships",
    "org_relationships",
    # DCI
    "dci_sites",
    "dci_links",
    "dci_observations",
    # Search index
    "search_index_generations",
    "search_documents",
    "search_chunks",
}


def unique_constraint_columns(engine: Engine, table: str) -> list[set[str]]:
    inspector = inspect(engine)
    found = [set(uc["column_names"]) for uc in inspector.get_unique_constraints(table)]
    # PostgreSQL exposes some uniqueness as unique indexes rather than
    # constraints; both count.
    found += [
        set(ix["column_names"])
        for ix in inspector.get_indexes(table)
        if ix.get("unique") and ix["column_names"]
    ]
    return found


class TestMigratedSchema:
    def test_every_expected_table_exists(self, schema_engine: Engine) -> None:
        tables = set(inspect(schema_engine).get_table_names())

        missing = EXPECTED_TABLES - tables
        assert missing == set(), f"missing tables: {sorted(missing)}"

    def test_the_head_revision_is_applied(self, schema_engine: Engine) -> None:
        """The database is at head, whatever head currently is.

        Read from the migration scripts rather than pinned to a literal. A
        pinned revision has to be edited every time a phase adds a migration,
        which makes the edit routine - and a test that is edited by habit stops
        being evidence of anything.
        """
        from alembic.config import Config
        from alembic.script import ScriptDirectory

        head = ScriptDirectory.from_config(
            Config(str(Path(__file__).resolve().parents[2] / "alembic.ini"))
        ).get_current_head()

        with schema_engine.connect() as connection:
            revision = connection.execute(
                text("SELECT version_num FROM alembic_version")
            ).scalar_one()

        assert revision == head

    def test_sync_runs_can_reference_a_parent_run(self, schema_engine: Engine) -> None:
        """Without this a partial multi-table import collapses into one status."""
        columns = {c["name"] for c in inspect(schema_engine).get_columns("sync_runs")}

        assert "parent_run_id" in columns

    def test_pgvector_is_still_available(self, schema_engine: Engine) -> None:
        """Phase 01's extension must survive the Phase 03 migrations."""
        with schema_engine.connect() as connection:
            present = connection.execute(
                text("SELECT count(*) FROM pg_extension WHERE extname = 'vector'")
            ).scalar_one()

        assert present == 1


class TestCriticalUniqueConstraints:
    @pytest.mark.parametrize(
        ("table", "columns"),
        [
            ("sync_state", {"source_name", "source_table"}),
            ("source_records", {"source_name", "source_table", "source_record_id"}),
            ("whatsapp_messages", {"fingerprint"}),
            (
                "whatsapp_message_occurrences",
                {"source_import_id", "source_message_index"},
            ),
            ("message_record_links", {"whatsapp_message_id", "source_record_id"}),
            (
                "conversation_group_messages",
                {"conversation_group_id", "whatsapp_message_occurrence_id"},
            ),
            ("dci_sites", {"site_key"}),
            ("dci_links", {"link_key"}),
            ("dci_observations", {"dci_link_id", "observed_at"}),
            ("org_units", {"unit_key"}),
            ("teams", {"team_key"}),
            ("people", {"external_key"}),
        ],
    )
    def test_constraint_is_present_in_the_database(
        self, schema_engine: Engine, table: str, columns: set[str]
    ) -> None:
        assert columns in unique_constraint_columns(schema_engine, table), (
            f"{table} is missing UNIQUE{sorted(columns)}"
        )

    def test_display_name_is_deliberately_not_unique(self, schema_engine: Engine) -> None:
        """Two colleagues may genuinely share a name."""
        assert {"display_name"} not in unique_constraint_columns(schema_engine, "people")

    def test_dci_links_are_not_unique_by_site_pair(self, schema_engine: Engine) -> None:
        """Several circuits may connect the same two data centres."""
        assert {"site_a_id", "site_b_id"} not in unique_constraint_columns(
            schema_engine, "dci_links"
        )

    def test_source_record_number_is_not_globally_unique(self, schema_engine: Engine) -> None:
        assert {"source_record_number"} not in unique_constraint_columns(
            schema_engine, "source_records"
        )


class TestCriticalIndexes:
    @pytest.mark.parametrize(
        ("table", "column"),
        [
            (CHANGE_TABLE, "sys_updated_on"),
            (INCIDENT_TABLE, "sys_updated_on"),
            (PROBLEM_TABLE, "sys_updated_on"),
            (REQUEST_ITEM_TABLE, "sys_updated_on"),
        ],
    )
    def test_the_sync_watermark_column_is_indexed(
        self, schema_engine: Engine, table: str, column: str
    ) -> None:
        """Incremental sync filters on this column every 30 minutes."""
        indexed: set[str] = set()
        for index in inspect(schema_engine).get_indexes(table):
            indexed.update(index["column_names"] or [])

        assert column in indexed

    def test_the_change_planned_window_is_indexed(self, schema_engine: Engine) -> None:
        """The weekly calendar queries overlapping planned windows."""
        combos = [
            tuple(ix["column_names"] or [])
            for ix in inspect(schema_engine).get_indexes(CHANGE_TABLE)
        ]

        assert ("start_date", "end_date") in combos


class TestSeedData:
    def test_only_lookup_values_were_seeded(self, schema_engine: Engine) -> None:
        """No fake operational data may ship in a migration."""
        with schema_engine.connect() as connection:
            counts: dict[str, Any] = {
                table: connection.execute(
                    text(f"SELECT count(*) FROM {table}")  # noqa: S608 - fixed table list
                ).scalar_one()
                for table in (
                    CHANGE_TABLE,
                    INCIDENT_TABLE,
                    PROBLEM_TABLE,
                    REQUEST_ITEM_TABLE,
                    "whatsapp_messages",
                    "people",
                    "dci_sites",
                    "dci_links",
                    "sync_state",
                )
            }
            change_types = connection.execute(
                text("SELECT count(*) FROM change_type_values")
            ).scalar_one()

        # Seven active ChangeForge types, plus the seven retired English keys
        # the pre-amendment classifications still point at. Deleting those to
        # make the count tidy would break a foreign key that is doing its job.
        assert change_types == 14, "seven active types plus seven retired legacy keys"
        assert all(value == 0 for value in counts.values()), (
            f"operational tables must ship empty, got {counts}"
        )
