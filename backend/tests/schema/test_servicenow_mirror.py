"""The mirror schema must match the verified discovery, not an assumption."""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any

import pytest
from sqlalchemy import inspect, text
from sqlalchemy.engine import Engine
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.db.base import Base
from app.models import CHANGE_DERIVED_COLUMNS
from app.models.servicenow import (
    CHANGE_STATE_CANCELED,
    CHANGE_STATE_CLOSED,
    CHANGE_STATE_IMPLEMENT,
    CHANGE_TABLE,
    INCIDENT_TABLE,
    PROBLEM_TABLE,
    REQUEST_ITEM_TABLE,
    ChangeRequest,
)

pytestmark = pytest.mark.integration

DATASET_TO_MODEL_TABLE = {
    "problems": PROBLEM_TABLE,
    "changes": CHANGE_TABLE,
    "incidents": INCIDENT_TABLE,
    "request_items": REQUEST_ITEM_TABLE,
}


def change_row(sys_id: str, **overrides: Any) -> dict[str, Any]:
    row: dict[str, Any] = {
        "sys_id": sys_id,
        "sys_updated_on": datetime(2026, 8, 1, 10, 0, tzinfo=UTC),
        "number": "CHG0000001",
        "state": int(CHANGE_STATE_IMPLEMENT),
    }
    row.update(overrides)
    return row


class TestTableNamesMatchDiscovery:
    """A model drifting from discovery must fail loudly, not silently."""

    def test_every_dataset_maps_to_the_discovered_internal_table(
        self, discovery: dict[str, Any]
    ) -> None:
        for dataset, model_table in DATASET_TO_MODEL_TABLE.items():
            discovered = discovery["tables"][dataset]["internal_name"]
            assert model_table == discovered, (
                f"{dataset}: model mirrors {model_table!r} but discovery verified {discovered!r}"
            )

    def test_mirror_tables_exist_in_the_database(self, schema_engine: Engine) -> None:
        tables = set(inspect(schema_engine).get_table_names())

        for model_table in DATASET_TO_MODEL_TABLE.values():
            assert model_table in tables

    def test_no_table_uses_a_planning_document_name(self, schema_engine: Engine) -> None:
        """`request_change` and `item_req_sc` were disproved by discovery."""
        tables = set(inspect(schema_engine).get_table_names())

        assert "request_change" not in tables
        assert "item_req_sc" not in tables


class TestColumnNamesMatchDiscovery:
    def test_every_verified_source_field_that_is_modelled_uses_its_internal_name(
        self, discovery: dict[str, Any]
    ) -> None:
        """Column names must be ServiceNow internal names, never labels."""
        problems: list[str] = []

        for dataset, model_table in DATASET_TO_MODEL_TABLE.items():
            table = Base.metadata.tables[model_table]
            modelled = set(table.columns.keys()) - set(CHANGE_DERIVED_COLUMNS)
            verified = {
                field["internal_name"]
                for field in discovery["tables"][dataset]["fields"].values()
                if field["internal_name"] and field["status"] == "verified"
            }
            # Every source column we model must be a verified internal name.
            unknown = modelled - verified
            if unknown:
                problems.append(f"{model_table}: not verified by discovery: {sorted(unknown)}")

        assert problems == [], "\n".join(problems)

    def test_required_identity_columns_exist_on_every_mirror(self) -> None:
        for model_table in DATASET_TO_MODEL_TABLE.values():
            columns = Base.metadata.tables[model_table].columns
            assert "sys_id" in columns
            assert "sys_updated_on" in columns
            assert columns["sys_updated_on"].nullable is False

    def test_the_update_timestamp_uses_the_verified_spelling(self) -> None:
        """`on_updated_sys` from the planning document must not exist."""
        for model_table in DATASET_TO_MODEL_TABLE.values():
            columns = Base.metadata.tables[model_table].columns
            assert "sys_updated_on" in columns
            assert "on_updated_sys" not in columns

    def test_change_planned_window_uses_the_discovered_columns(
        self, discovery: dict[str, Any]
    ) -> None:
        fields = discovery["tables"]["changes"]["fields"]
        columns = Base.metadata.tables[CHANGE_TABLE].columns

        assert fields["planned_start"]["internal_name"] == "start_date"
        assert fields["planned_end"]["internal_name"] == "end_date"
        assert "start_date" in columns
        assert "end_date" in columns

    def test_reference_columns_store_a_sys_id_not_a_label(self) -> None:
        columns = Base.metadata.tables[CHANGE_TABLE].columns

        for reference in ("assignment_group", "assigned_to", "business_service", "company"):
            assert columns[reference].type.length == 32, (
                f"{reference} must hold a 32-character sys_id, not a display name"
            )


class TestSourceVersusDerived:
    def test_all_derived_columns_exist_on_the_change_mirror(self) -> None:
        columns = Base.metadata.tables[CHANGE_TABLE].columns

        for name in CHANGE_DERIVED_COLUMNS:
            assert name in columns

    def test_derived_columns_exist_only_on_the_change_mirror(self) -> None:
        for model_table in DATASET_TO_MODEL_TABLE.values():
            if model_table == CHANGE_TABLE:
                continue
            columns = set(Base.metadata.tables[model_table].columns.keys())
            assert not columns & set(CHANGE_DERIVED_COLUMNS)

    def test_every_derived_column_is_suffixed_so_it_cannot_be_mistaken_for_source(
        self,
    ) -> None:
        assert all(name.endswith("_db") for name in CHANGE_DERIVED_COLUMNS)

    def test_no_source_column_uses_the_derived_suffix(self, discovery: dict[str, Any]) -> None:
        verified = {
            field["internal_name"]
            for field in discovery["tables"]["changes"]["fields"].values()
            if field["internal_name"]
        }

        assert not any(name.endswith("_db") for name in verified)

    def test_derived_columns_use_native_temporal_and_numeric_types(
        self, schema_engine: Engine
    ) -> None:
        """Durations must never be formatted strings, percentages never text."""
        columns = {c["name"]: c["type"] for c in inspect(schema_engine).get_columns(CHANGE_TABLE)}

        assert "INTERVAL" in str(columns["duration_actual_db"]).upper()
        assert "INTERVAL" in str(columns["duration_delay_db"]).upper()
        assert "NUMERIC" in str(columns["unused_percent_actual_db"]).upper()
        assert "NUMERIC" in str(columns["exceeded_percent_actual_db"]).upper()
        assert "TIMESTAMP" in str(columns["date_start_actual_db"]).upper()
        assert "TIMESTAMP" in str(columns["date_end_actual_db"]).upper()

    def test_servicenow_actual_times_are_kept_separate_from_derived_ones(self) -> None:
        """work_start/work_end are source facts; CloudVision derives its own."""
        columns = Base.metadata.tables[CHANGE_TABLE].columns

        assert "work_start" in columns and "work_end" in columns
        assert "date_start_actual_db" in columns and "date_end_actual_db" in columns

    def test_no_source_duration_column_is_treated_as_planned_duration(
        self, discovery: dict[str, Any]
    ) -> None:
        """Discovery found no planned-duration column; none may be invented.

        CloudVision derives planned duration from end_date - start_date, so no
        source duration field is its planned-duration authority.
        """
        fields = discovery["tables"]["changes"]["fields"]

        assert fields["planned_duration"]["internal_name"] is None
        assert fields["planned_duration"]["status"] == "unresolved"
        # calendar_duration is mirrored, but only under its own source name.
        assert fields["source_duration"]["internal_name"] == "calendar_duration"
        assert "calendar_duration" in Base.metadata.tables[CHANGE_TABLE].columns
        # The planned window it is derived from is present.
        assert "start_date" in Base.metadata.tables[CHANGE_TABLE].columns
        assert "end_date" in Base.metadata.tables[CHANGE_TABLE].columns


class TestSourceIdentity:
    def test_duplicate_sys_id_in_the_same_table_is_rejected(self, db: Session) -> None:
        db.add(ChangeRequest(**change_row("a" * 32)))
        db.flush()

        db.add(ChangeRequest(**change_row("a" * 32, number="CHG0000002")))
        with pytest.raises(IntegrityError):
            db.flush()

    def test_sys_id_is_the_primary_key(self, schema_engine: Engine) -> None:
        for model_table in DATASET_TO_MODEL_TABLE.values():
            pk = inspect(schema_engine).get_pk_constraint(model_table)
            assert pk["constrained_columns"] == ["sys_id"]

    def test_the_same_sys_id_may_exist_in_two_different_mirror_tables(self, db: Session) -> None:
        """sys_id is unique within a ServiceNow table, not across tables."""
        shared = "b" * 32
        db.execute(
            text(f"INSERT INTO {CHANGE_TABLE} (sys_id, sys_updated_on) VALUES (:sys_id, now())"),
            {"sys_id": shared},
        )
        db.execute(
            text(f"INSERT INTO {INCIDENT_TABLE} (sys_id, sys_updated_on) VALUES (:sys_id, now())"),
            {"sys_id": shared},
        )
        db.flush()

        for table in (CHANGE_TABLE, INCIDENT_TABLE):
            count = db.execute(
                text(f"SELECT count(*) FROM {table} WHERE sys_id = :sys_id"),
                {"sys_id": shared},
            ).scalar_one()
            assert count == 1


class TestChangeConstraints:
    def test_negative_percentages_are_rejected(self, db: Session) -> None:
        db.add(ChangeRequest(**change_row("c" * 32, unused_percent_actual_db=-1)))

        with pytest.raises(IntegrityError):
            db.flush()

    def test_a_percentage_above_one_hundred_is_allowed(self, db: Session) -> None:
        """Taking more than twice the planned time is a real outcome."""
        db.add(ChangeRequest(**change_row("d" * 32, exceeded_percent_actual_db=250)))

        db.flush()

    def test_negative_delay_is_rejected(self, db: Session) -> None:
        """A change cannot finish before it was due by a negative amount."""
        with pytest.raises(IntegrityError):
            db.execute(
                text(
                    f"INSERT INTO {CHANGE_TABLE} (sys_id, sys_updated_on, duration_delay_db) "
                    "VALUES (:sys_id, now(), INTERVAL '-1 hour')"
                ),
                {"sys_id": "e" * 32},
            )

    def test_change_type_must_be_a_known_lookup_value(self, db: Session) -> None:
        db.add(ChangeRequest(**change_row("f" * 32, change_type_db="not_a_real_type")))

        with pytest.raises(IntegrityError):
            db.flush()

    def test_a_seeded_change_type_is_accepted(self, db: Session) -> None:
        db.add(ChangeRequest(**change_row("1" * 32, change_type_db="migration")))

        db.flush()

    def test_the_seeded_change_types_match_the_project_definition(self, db: Session) -> None:
        rows = db.execute(
            text("SELECT key, display_name_he FROM change_type_values ORDER BY sort_order")
        ).all()

        assert [r[0] for r in rows] == [
            "maintenance",
            "upgrade",
            "backup_restore",
            "migration",
            "decommissioning",
            "certificate_renewal",
            "incident_remediation",
        ]
        # Hebrew labels are present for the RTL UI built in Phase 12.
        assert all(r[1] for r in rows)


class TestDiscoveredStateValues:
    def test_the_state_codes_used_by_later_phases_come_from_the_instance(
        self, discovery: dict[str, Any]
    ) -> None:
        choices = {
            c["raw_value"]: c["display_value"]
            for c in discovery["tables"]["changes"]["state_choices"]
        }

        assert choices[CHANGE_STATE_IMPLEMENT] == "Implement"
        assert choices[CHANGE_STATE_CLOSED] == "Closed"
        # The instance spells it without the second "l".
        assert choices[CHANGE_STATE_CANCELED] == "Canceled"

    def test_state_is_stored_as_the_raw_source_code(self, db: Session) -> None:
        """Never the display label: labels are mutable, codes are stable."""
        db.add(ChangeRequest(**change_row("2" * 32, state=int(CHANGE_STATE_CLOSED))))
        db.flush()

        stored = db.execute(
            text(f"SELECT state FROM {CHANGE_TABLE} WHERE sys_id = :sys_id"),
            {"sys_id": "2" * 32},
        ).scalar_one()
        assert stored == 3
