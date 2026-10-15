"""Resolver: discovery plus approved overrides must yield a safe mapping."""

from __future__ import annotations

import json
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pytest

from app.services.servicenow.exceptions import ServiceNowConfigurationError
from app.services.servicenow.models import (
    DISCOVERY_SCHEMA_VERSION,
    DiscoveredField,
    DiscoveredTable,
    LogicalDataset,
    ServiceNowDiscoveryResult,
    StateChoice,
)
from app.services.servicenow.source_schema import (
    load_discovery_result,
    load_overrides,
    resolve_schema,
)


def field(
    logical: str, internal: str | None, *, required: bool = False, status: str = "verified"
) -> DiscoveredField:
    return DiscoveredField(
        logical_name=logical,
        internal_name=internal,
        required=required,
        status=status,  # type: ignore[arg-type]
    )


def change_table(**overrides: Any) -> DiscoveredTable:
    defaults: dict[str, Any] = {
        "logical_dataset": LogicalDataset.CHANGES,
        "internal_name": "change_request",
        "status": "verified",
        "state_field": "u_state",
        "fields": {
            "sys_id": field("sys_id", "sys_id", required=True),
            "sys_updated_on": field("sys_updated_on", "sys_updated_on", required=True),
            # ChangeForge selects the Change baseline by creation time, so a
            # resolved mapping that cannot name that column is not usable.
            "sys_created_on": field("sys_created_on", "sys_created_on"),
            "u_state": field("u_state", "u_state", required=True),
            "u_type": field("u_type", "u_type", required=True),
            "planned_start": field("planned_start", "start_date", required=True),
            "planned_end": field("planned_end", "end_date", required=True),
            # Required since ChangeForge: `db_duration` is derived from it, so
            # an instance without it must fail rather than report no planned
            # durations at all. Absent here until the resolver learned to look
            # for required fields the artifact never mentions.
            "planned_duration": field("planned_duration", "u_duration", required=True),
        },
        "state_choices": [
            StateChoice(raw_value="3", display_value="Closed", source="choice_metadata")
        ],
    }
    defaults.update(overrides)
    return DiscoveredTable(**defaults)


def incident_table(**overrides: Any) -> DiscoveredTable:
    """Incident, which still declares several candidates per field.

    Needed because Change no longer has any: every Change field resolves to
    exactly one permitted column, so "the override won over discovery" cannot
    be demonstrated there without naming a column the contract forbids.
    """
    defaults: dict[str, Any] = {
        "logical_dataset": LogicalDataset.INCIDENTS,
        "internal_name": "incident",
        "status": "verified",
        "state_field": "state",
        "fields": {
            "sys_id": field("sys_id", "sys_id", required=True),
            "sys_updated_on": field("sys_updated_on", "sys_updated_on", required=True),
            "state": field("state", "state", required=True),
            "priority": field("priority", "priority", required=True),
            "opened_at": field("opened_at", "opened_at", required=True),
            "assignment_group": field("assignment_group", "assignment_group"),
        },
        "state_choices": [],
    }
    defaults.update(overrides)
    return DiscoveredTable(**defaults)


def discovery(table: DiscoveredTable) -> ServiceNowDiscoveryResult:
    return ServiceNowDiscoveryResult(
        generated_at=datetime.now(tz=UTC),
        instance_host="cloudvision-demo.invalid",
        connection_ok=True,
        tables={table.logical_dataset: table},
    )


class TestResolution:
    def test_a_verified_dataset_resolves(self) -> None:
        schema = resolve_schema(discovery(change_table()))

        resolved = schema.table(LogicalDataset.CHANGES)
        assert resolved.internal_name == "change_request"
        assert resolved.column("planned_start") == "start_date"
        assert resolved.state_values == {"3": "Closed"}

    def test_unresolved_required_field_blocks_resolution(self) -> None:
        table = change_table()
        table.fields["planned_end"] = field("planned_end", None, required=True, status="unresolved")

        with pytest.raises(ServiceNowConfigurationError) as excinfo:
            resolve_schema(discovery(table))

        assert "planned_end" in str(excinfo.value)

    def test_unresolved_table_blocks_resolution(self) -> None:
        with pytest.raises(ServiceNowConfigurationError) as excinfo:
            resolve_schema(discovery(change_table(internal_name=None, status="unresolved")))

        assert "no internal table resolved" in str(excinfo.value)

    def test_an_unmapped_logical_field_raises_on_access(self) -> None:
        schema = resolve_schema(discovery(change_table()))

        with pytest.raises(ServiceNowConfigurationError):
            schema.table(LogicalDataset.CHANGES).column("does_not_exist")

    def test_a_dataset_without_a_mapping_raises_on_access(self) -> None:
        schema = resolve_schema(discovery(change_table()))

        with pytest.raises(ServiceNowConfigurationError):
            schema.table(LogicalDataset.INCIDENTS)


class TestOverrides:
    """An override settles an ambiguity. It does not create a new option.

    These tests read differently than they once did. The override file used to
    be able to name any column at all, on the reasoning that a human had looked
    at the instance and decided. That is true of the table name, where the
    candidate list is a guess about spelling; it is not true of a field, where
    the candidate list *is* the contract - and an override naming something
    outside it produced a mirror column nobody had accepted.
    """

    def test_an_override_supplies_a_missing_required_field(self) -> None:
        """The case overrides exist for: discovery could not settle it."""
        table = change_table()
        table.fields["planned_end"] = field("planned_end", None, required=True, status="unresolved")
        overrides = {"changes": {"fields": {"planned_end": "end_date"}}}

        schema = resolve_schema(discovery(table), overrides)

        assert schema.table(LogicalDataset.CHANGES).column("planned_end") == "end_date"

    def test_an_override_cannot_supply_an_undeclared_column(self) -> None:
        """The same shape as above, naming a column the contract omits.

        This is the case the previous version of this file asserted was valid.
        """
        table = change_table()
        table.fields["planned_end"] = field("planned_end", None, required=True, status="unresolved")
        overrides = {"changes": {"fields": {"planned_end": "u_window_end"}}}

        with pytest.raises(ServiceNowConfigurationError) as excinfo:
            resolve_schema(discovery(table), overrides)

        assert "u_window_end" in str(excinfo.value)

    def test_an_override_replaces_the_discovered_table(self) -> None:
        """The table name stays overridable: the candidates there are spelling
        guesses about one instance, not an accepted set of columns."""
        overrides = {"changes": {"table": "u_change_request"}}

        schema = resolve_schema(discovery(change_table()), overrides)

        assert schema.table(LogicalDataset.CHANGES).internal_name == "u_change_request"

    def test_an_override_wins_over_discovery_within_the_candidates(self) -> None:
        """Discovery resolved `assignment_group`; the operator picked another
        declared candidate, and that decision stands."""
        overrides = {"incidents": {"fields": {"assignment_group": "u_team"}}}

        schema = resolve_schema(discovery(incident_table()), overrides)

        assert schema.table(LogicalDataset.INCIDENTS).column("assignment_group") == "u_team"

    def test_an_override_outside_the_candidates_loses_to_nothing(self) -> None:
        """Not obeyed, and not quietly dropped either.

        Dropping it silently would leave the operator with the discovered
        mapping and no sign their file said otherwise.
        """
        overrides = {"incidents": {"fields": {"assignment_group": "u_squad"}}}

        with pytest.raises(ServiceNowConfigurationError) as excinfo:
            resolve_schema(discovery(incident_table()), overrides)

        assert "u_squad" in str(excinfo.value)

    def test_override_state_values_are_merged(self) -> None:
        overrides = {"changes": {"state_values": {"-1": "Implement"}}}

        schema = resolve_schema(discovery(change_table()), overrides)

        assert schema.table(LogicalDataset.CHANGES).state_values == {
            "3": "Closed",
            "-1": "Implement",
        }


class TestArtifactLoading:
    def test_a_missing_artifact_gives_an_actionable_error(self, tmp_path: Path) -> None:
        with pytest.raises(ServiceNowConfigurationError) as excinfo:
            load_discovery_result(tmp_path / "discovery.json")

        assert "servicenow_discover" in str(excinfo.value)

    def test_a_foreign_schema_version_is_refused(self, tmp_path: Path) -> None:
        target = tmp_path / "discovery.json"
        target.write_text(json.dumps({"discovery_schema_version": 99}), encoding="utf-8")

        with pytest.raises(ServiceNowConfigurationError) as excinfo:
            load_discovery_result(target)

        assert "schema version" in str(excinfo.value)

    def test_a_valid_artifact_round_trips(self, tmp_path: Path) -> None:
        result = discovery(change_table())
        target = tmp_path / "discovery.json"
        target.write_text(json.dumps(result.model_dump(mode="json"), default=str), encoding="utf-8")

        loaded = load_discovery_result(target)

        assert loaded.discovery_schema_version == DISCOVERY_SCHEMA_VERSION
        assert loaded.tables[LogicalDataset.CHANGES].internal_name == "change_request"

    def test_absent_override_file_is_not_an_error(self, tmp_path: Path) -> None:
        assert load_overrides(tmp_path / "nope.toml") == {}

    def test_overrides_parse_from_toml(self, tmp_path: Path) -> None:
        target = tmp_path / "overrides.toml"
        target.write_text(
            '[changes]\ntable = "change_request"\n\n[changes.fields]\nplanned_end = "end_date"\n',
            encoding="utf-8",
        )

        overrides = load_overrides(target)

        assert overrides["changes"]["table"] == "change_request"
        assert overrides["changes"]["fields"]["planned_end"] == "end_date"

    def test_a_credential_like_key_in_the_override_file_is_refused(self, tmp_path: Path) -> None:
        """The mapping file holds schema only; a credential there is a mistake."""
        target = tmp_path / "overrides.toml"
        target.write_text(
            '[changes]\ntable = "change_request"\npassword = "oops"\n', encoding="utf-8"
        )

        with pytest.raises(ServiceNowConfigurationError) as excinfo:
            load_overrides(target)

        assert "credential-like" in str(excinfo.value)

    def test_the_shipped_override_template_is_credential_free(self) -> None:
        from app.services.servicenow.source_schema import DEFAULT_OVERRIDES_PATH

        assert DEFAULT_OVERRIDES_PATH.exists()
        # Only the owner's approved *types* for the fields added on 2026-10-14 (no discovery run
        # was made for them): no table, no credential, no field remapping.
        overrides = load_overrides(DEFAULT_OVERRIDES_PATH)
        assert set(overrides) == {"incidents", "problems", "request_items"}
        for section in overrides.values():
            assert set(section) == {"field_types"}
        assert overrides["request_items"]["field_types"]["u_cpu"] == "decimal"
        assert overrides["incidents"]["field_types"]["u_first_response_at"] == "glide_date_time"
