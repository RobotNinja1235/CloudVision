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
    CHANGE_TABLE,
    CHANGE_U_STATE_CANCELED,
    CHANGE_U_STATE_CLOSED,
    CHANGE_U_STATE_IMPLEMENT,
    INCIDENT_TABLE,
    PROBLEM_TABLE,
    REQUEST_ITEM_TABLE,
    ChangeRequest,
)
from app.services.servicenow import registry
from app.services.servicenow.datasets import REQUESTED_AS, companion_columns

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
        "u_state": CHANGE_U_STATE_IMPLEMENT,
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
            # Two kinds of column are not a source field of their own name, and are said so rather
            # than verified: the display text of a reference whose identity another column holds
            # (`u_project_name`), and a catalogue variable the same read asks for by its dotted
            # name (`urgent_production_issue_raw`). Both come out of the one response of a read
            # that already exists - see `servicenow/datasets.py` and FIELD_MAPPING.md.
            modelled -= set(companion_columns(model_table))
            modelled -= set(REQUESTED_AS.get(model_table, {}))
            # Two more kinds, both declared by the registry rather than found by discovery: the
            # open-ended `attributes` column, and the typed columns of the company's own fields
            # (a field the discovery run never looked at, typed by `config/servicenow_schema.toml`).
            modelled -= {"attributes"}
            modelled -= set(registry.column_types_of(model_table))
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
        """Every reference column, on every mirror that still has one.

        Change lost `assigned_to` and `company` to ChangeForge, so the check
        follows the columns rather than a fixed list - otherwise it would be
        asserting against a schema that no longer exists, and would have to be
        weakened rather than corrected the next time a column moved.
        """
        references = {
            INCIDENT_TABLE: ("assignment_group", "assigned_to", "business_service", "company"),
            PROBLEM_TABLE: ("assignment_group", "assigned_to", "business_service"),
            REQUEST_ITEM_TABLE: ("assignment_group", "assigned_to", "company"),
        }

        for table, names in references.items():
            columns = Base.metadata.tables[table].columns
            for reference in names:
                assert columns[reference].type.length == 32, (
                    f"{table}.{reference} must hold a 32-character sys_id, not a display name"
                )

    def test_the_change_reference_columns_hold_display_names_instead(self) -> None:
        """Change is the deliberate exception, and this test used to deny it.

        It asserted every mirror's references were 32 characters, including
        Change's - which had already been changed to store display values. The
        assertion and the behaviour disagreed, and the assertion was the stale
        half: a team called "Database San Diego" is 18 characters and a longer
        one would have failed to synchronise against a column sized for a
        sys_id.

        Unbounded text, so no future name is a schema decision.
        """
        columns = Base.metadata.tables[CHANGE_TABLE].columns

        for reference in ("assignment_group", "business_service"):
            assert columns[reference].type.length is None, (
                f"change_request.{reference} holds a display name and must not be capped"
            )

    def test_capping_change_at_the_identity_width_would_reject_a_real_name(
        self,
    ) -> None:
        """Why the width mattered, stated as the value that would have failed."""
        assert len("Enterprise Application Integration Services") > 32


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

    def test_every_derived_column_is_prefixed_so_it_cannot_be_mistaken_for_source(
        self,
    ) -> None:
        """ChangeForge renamed the derived columns to a ``db_`` prefix."""
        assert all(name.startswith("db_") for name in CHANGE_DERIVED_COLUMNS)

    def test_no_source_column_uses_the_derived_prefix(self, discovery: dict[str, Any]) -> None:
        verified = {
            field["internal_name"]
            for field in discovery["tables"]["changes"]["fields"].values()
            if field["internal_name"]
        }

        assert not any(name.startswith("db_") for name in verified)

    def test_no_old_derived_name_survives_on_the_mirror(self) -> None:
        """The rename replaced the old names; it did not add alongside them."""
        columns = set(Base.metadata.tables[CHANGE_TABLE].columns.keys())
        superseded = {
            "date_start_actual_db",
            "date_end_actual_db",
            "duration_actual_db",
            "unused_percent_actual_db",
            "exceeded_percent_actual_db",
            "duration_delay_db",
            "change_type_db",
        }
        assert not columns & superseded

    def test_the_binding_spelling_is_used(self) -> None:
        """`db_actual_unused_percents`, not the `precents` typo."""
        columns = Base.metadata.tables[CHANGE_TABLE].columns
        assert "db_actual_unused_percents" in columns
        assert "db_actual_unused_precents" not in columns

    def test_derived_columns_use_native_temporal_and_numeric_types(
        self, schema_engine: Engine
    ) -> None:
        """Durations must never be formatted strings, percentages never text."""
        columns = {c["name"]: c["type"] for c in inspect(schema_engine).get_columns(CHANGE_TABLE)}

        assert "INTERVAL" in str(columns["db_duration"]).upper()
        assert "INTERVAL" in str(columns["db_actual_duration"]).upper()
        assert "INTERVAL" in str(columns["db_delay_duration"]).upper()
        assert "NUMERIC" in str(columns["db_actual_unused_percents"]).upper()
        assert "NUMERIC" in str(columns["db_actual_percents_exceeded"]).upper()
        assert "TIMESTAMP" in str(columns["db_actual_start_date"]).upper()
        assert "TIMESTAMP" in str(columns["db_actual_end_date"]).upper()

    def test_the_percentage_columns_keep_their_wide_magnitude(self, schema_engine: Engine) -> None:
        """Two decimals is an output rule, never a reason to narrow storage.

        A fifteen-minute window that ran two days is 19 100 %. Narrowing to
        obtain display precision would make PostgreSQL reject a real
        measurement mid-sync - which is exactly what migration 0007 fixed.
        """
        columns = {c["name"]: c["type"] for c in inspect(schema_engine).get_columns(CHANGE_TABLE)}

        for name in ("db_actual_unused_percents", "db_actual_percents_exceeded"):
            assert columns[name].precision == 12, f"{name} must stay NUMERIC(12, 3)"
            assert columns[name].scale == 3

    #: The ChangeForge source contract, exhaustively.
    CHANGE_SOURCE_CONTRACT = frozenset(
        {
            "sys_id",
            "number",
            "sys_created_on",
            "sys_updated_on",
            "u_state",
            "short_description",
            "description",
            "u_type",
            "start_date",
            "end_date",
            "assignment_group",
            "business_service",
            "u_duration",
        }
    )

    def test_the_change_source_contract_is_exactly_thirteen_fields(self) -> None:
        """Stated as a set, because the contract is a list of what remains.

        An earlier version of this file asserted that `work_start` and
        `work_end` were still present, reading the amendment's six-item removal
        list as the authority on what goes. It is not: the source contract is
        given positively and is exhaustive, so a column that is not on it does
        not belong regardless of whether anything explicitly asked for its
        removal. Written as a set comparison so the next extra column fails
        here rather than being normalised into the expectation.
        """
        # `attributes` is the registry's open-ended column - the added form fields live in it - and
        # not a typed source fact: the contract is about the typed columns.
        columns = {
            column.name
            for column in Base.metadata.tables[CHANGE_TABLE].columns
            if not column.name.startswith("db_") and column.name != "attributes"
        }

        assert columns == self.CHANGE_SOURCE_CONTRACT

    def test_servicenow_actual_times_are_no_longer_mirrored_for_change(self) -> None:
        """`work_start`/`work_end` were ServiceNow's own actual timestamps.

        They were never CloudVision's actual-timing authority - that is the
        derived pair below, which the ChangeForge state machine produces from
        the persisted-versus-incoming comparison. Keeping them would have left
        two source facts sitting beside the two derived values they are most
        easily confused with.
        """
        columns = Base.metadata.tables[CHANGE_TABLE].columns

        assert "work_start" not in columns
        assert "work_end" not in columns
        assert "db_actual_start_date" in columns and "db_actual_end_date" in columns

    def test_the_change_field_request_matches_the_model(self) -> None:
        """Ingestion must not ask for more than the contract keeps.

        The columns are derived from the mirror, so a field the model has
        dropped cannot be requested - this asserts the discovery spec agrees,
        which is what stops a future re-run resolving a column nothing stores.
        """
        from app.services.servicenow.datasets import CHANGE_FIELDS

        requested = {spec.logical_name for spec in CHANGE_FIELDS}
        assert "work_start" not in requested
        assert "work_end" not in requested

    def test_u_duration_is_the_verified_planned_duration_source(
        self, discovery: dict[str, Any]
    ) -> None:
        """Re-running Phase 02 discovery resolved what had been unresolved.

        This is the single verified fact the whole amendment rests on, so it is
        asserted against the artifact rather than trusted: `planned_duration`
        maps to `u_duration`, a glide_duration defined on change_request.
        """
        fields = discovery["tables"]["changes"]["fields"]

        assert fields["planned_duration"]["internal_name"] == "u_duration"
        assert fields["planned_duration"]["status"] == "verified"
        assert fields["planned_duration"]["internal_type"] == "glide_duration"
        assert "u_duration" in Base.metadata.tables[CHANGE_TABLE].columns

    def test_calendar_duration_is_a_different_field_and_is_no_longer_mirrored(
        self, discovery: dict[str, Any]
    ) -> None:
        """The two were never one field, so the rename never happened.

        `calendar_duration` is inherited from the parent `task` table and
        discovery keeps it separately as `source_duration`. It still exists on
        the instance - which is why it is still in the evidence - but
        CloudVision stops mirroring it, and it is never an input to
        `db_duration`.
        """
        fields = discovery["tables"]["changes"]["fields"]

        # `source_duration` is gone from the *spec*, so a fresh discovery run
        # no longer probes for it and the artifact no longer records it. The
        # point the test defends is unchanged and is asserted directly: the
        # planned-duration authority is `u_duration`, and `calendar_duration`
        # is neither mirrored nor reachable.
        assert fields["planned_duration"]["internal_name"] == "u_duration"
        assert "source_duration" not in fields
        assert "calendar_duration" not in Base.metadata.tables[CHANGE_TABLE].columns
        assert not any(
            entry.get("internal_name") == "calendar_duration" for entry in fields.values()
        )

    def test_the_planned_window_columns_remain(self) -> None:
        """`end_date` stays: it is still the delay authority."""
        columns = Base.metadata.tables[CHANGE_TABLE].columns
        assert "start_date" in columns
        assert "end_date" in columns


class TestChangeForgeModelSplit:
    """`active` and `assigned_to` left Change without leaving the others.

    The shared mirror base carried both, so removing them naively would have
    stripped all four tables. These are the assertions that make the
    composition split structural rather than a claim in a docstring.
    """

    #: Removed from `change_request` only.
    CHANGE_ONLY_REMOVALS = (
        "active",
        "close_notes",
        "assigned_to",
        "implementation_plan",
        "company",
        "calendar_duration",
    )

    def test_change_has_none_of_the_six_removed_columns(self) -> None:
        columns = set(Base.metadata.tables[CHANGE_TABLE].columns.keys())
        assert not columns & set(self.CHANGE_ONLY_REMOVALS)

    def test_the_other_three_mirrors_keep_active_and_assigned_to(self) -> None:
        for table in (INCIDENT_TABLE, PROBLEM_TABLE, REQUEST_ITEM_TABLE):
            columns = set(Base.metadata.tables[table].columns.keys())
            assert "active" in columns, f"{table} lost active"
            assert "assigned_to" in columns, f"{table} lost assigned_to"

    def test_incident_and_request_keep_company(self) -> None:
        """Customer support is per dataset, and two of them still have it."""
        for table in (INCIDENT_TABLE, REQUEST_ITEM_TABLE):
            assert "company" in Base.metadata.tables[table].columns

    def test_problem_never_had_company(self) -> None:
        """A correction, not a removal: Problem never mirrored the column."""
        assert "company" not in Base.metadata.tables[PROBLEM_TABLE].columns

    def test_the_database_agrees_with_the_models(self, schema_engine: Engine) -> None:
        inspector = inspect(schema_engine)
        change_columns = {c["name"] for c in inspector.get_columns(CHANGE_TABLE)}
        assert not change_columns & set(self.CHANGE_ONLY_REMOVALS)

        for table in (INCIDENT_TABLE, PROBLEM_TABLE, REQUEST_ITEM_TABLE):
            columns = {c["name"] for c in inspector.get_columns(table)}
            assert {"active", "assigned_to"} <= columns, f"{table} lost a shared column"

    def test_assignment_group_stayed_in_the_core(self) -> None:
        """Change keeps it; it is the identity every dashboard groups on."""
        for table in (CHANGE_TABLE, INCIDENT_TABLE, PROBLEM_TABLE, REQUEST_ITEM_TABLE):
            assert "assignment_group" in Base.metadata.tables[table].columns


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
        db.add(ChangeRequest(**change_row("c" * 32, db_actual_unused_percents=-1)))

        with pytest.raises(IntegrityError):
            db.flush()

    def test_a_percentage_above_one_hundred_is_allowed(self, db: Session) -> None:
        """Taking more than twice the planned time is a real outcome."""
        db.add(ChangeRequest(**change_row("d" * 32, db_actual_percents_exceeded=250)))

        db.flush()

    def test_negative_delay_is_rejected(self, db: Session) -> None:
        """A change cannot finish before it was due by a negative amount."""
        with pytest.raises(IntegrityError):
            db.execute(
                text(
                    f"INSERT INTO {CHANGE_TABLE} (sys_id, sys_updated_on, db_delay_duration) "
                    "VALUES (:sys_id, now(), INTERVAL '-1 hour')"
                ),
                {"sys_id": "e" * 32},
            )

    def test_a_non_positive_planned_duration_is_rejected(self, db: Session) -> None:
        """`db_duration` is a divisor. Zero would fabricate a percentage."""
        with pytest.raises(IntegrityError):
            db.execute(
                text(
                    f"INSERT INTO {CHANGE_TABLE} (sys_id, sys_updated_on, db_duration) "
                    "VALUES (:sys_id, now(), INTERVAL '0')"
                ),
                {"sys_id": "e2" + "0" * 30},
            )

    def test_change_type_must_be_a_known_lookup_value(self, db: Session) -> None:
        db.add(ChangeRequest(**change_row("f" * 32, db_change_type="not_a_real_type")))

        with pytest.raises(IntegrityError):
            db.flush()

    def test_a_retired_english_change_type_is_rejected(self, db: Session) -> None:
        """The lookup keeps the legacy rows for the sake of history.

        They stay so old classifications keep a valid foreign key - which
        means the foreign key alone no longer constrains the column. The
        seven-value CHECK is what closes that gap, and this is the assertion
        that proves it does.
        """
        db.add(ChangeRequest(**change_row("f2" + "0" * 30, db_change_type="migration")))

        with pytest.raises(IntegrityError):
            db.flush()

    def test_a_seeded_change_type_is_accepted(self, db: Session) -> None:
        db.add(ChangeRequest(**change_row("1" * 32, db_change_type="מיגרציה")))

        db.flush()

    def test_the_active_change_types_are_the_seven_hebrew_values(self, db: Session) -> None:
        rows = db.execute(
            text(
                "SELECT key, display_name_he FROM change_type_values "
                "WHERE active ORDER BY sort_order"
            )
        ).all()

        # Under ChangeForge the key *is* the Hebrew value, so the lookup
        # constrains rather than translates - and the two columns agree.
        assert all(key == label for key, label in rows)
        assert [r[0] for r in rows] == [
            "תחזוקה",
            "שדרוג",
            "גיבוי ושחזור",
            "מיגרציה",
            "גריטה",
            "חידוש תעודות",
            "טיפול בתקלה",
        ]

    def test_the_legacy_english_types_are_retired_not_deleted(self, db: Session) -> None:
        """Deleting a lookup row to tidy up would break a working foreign key."""
        rows = db.execute(
            text("SELECT key FROM change_type_values WHERE NOT active ORDER BY sort_order")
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


class TestDiscoveredStateValues:
    def test_the_state_codes_used_by_later_phases_come_from_the_instance(
        self, discovery: dict[str, Any]
    ) -> None:
        # The artifact stores raw values as strings, because that is what the
        # Table API returns. The runtime constants are integers, because
        # `change_request.u_state` is an Integer column - so the comparison is
        # made explicitly rather than by hoping the two types meet.
        #
        # The labels are the instance's own Hebrew. They were English while
        # CloudVision read ServiceNow's built-in `state`; `u_state` is a custom
        # field the company labelled itself, and its text is what discovery
        # enumerated.
        choices = {
            int(c["raw_value"]): c["display_value"]
            for c in discovery["tables"]["changes"]["state_choices"]
        }

        assert choices[CHANGE_U_STATE_IMPLEMENT] == "\u05d1\u05d1\u05d9\u05e6\u05d5\u05e2"
        assert choices[CHANGE_U_STATE_CLOSED] == "\u05d4\u05e1\u05ea\u05d9\u05d9\u05dd"
        assert choices[CHANGE_U_STATE_CANCELED] == "\u05d1\u05d5\u05d8\u05dc"

    def test_state_is_stored_as_the_raw_source_code(self, db: Session) -> None:
        """Never the display label: labels are mutable, codes are stable."""
        db.add(ChangeRequest(**change_row("2" * 32, u_state=CHANGE_U_STATE_CLOSED)))
        db.flush()

        stored = db.execute(
            text(f"SELECT u_state FROM {CHANGE_TABLE} WHERE sys_id = :sys_id"),
            {"sys_id": "2" * 32},
        ).scalar_one()
        assert stored == 3
