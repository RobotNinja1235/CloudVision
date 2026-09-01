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
        "state_field": "state",
        "fields": {
            "sys_id": field("sys_id", "sys_id", required=True),
            "sys_updated_on": field("sys_updated_on", "sys_updated_on", required=True),
            # ChangeForge selects the Change baseline by creation time, so a
            # resolved mapping that cannot name that column is not usable.
            "sys_created_on": field("sys_created_on", "sys_created_on"),
            "state": field("state", "state", required=True),
            "planned_start": field("planned_start", "start_date", required=True),
            "planned_end": field("planned_end", "end_date", required=True),
        },
        "state_choices": [
            StateChoice(raw_value="3", display_value="Closed", source="choice_metadata")
        ],
    }
    defaults.update(overrides)
    return DiscoveredTable(**defaults)


def discovery(table: DiscoveredTable) -> ServiceNowDiscoveryResult:
    return ServiceNowDiscoveryResult(
        generated_at=datetime.now(tz=UTC),
        instance_host="cloudvision-demo.invalid",
        connection_ok=True,
        tables={LogicalDataset.CHANGES: table},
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
    def test_an_override_supplies_a_missing_required_field(self) -> None:
        table = change_table()
        table.fields["planned_end"] = field("planned_end", None, required=True, status="unresolved")
        overrides = {"changes": {"fields": {"planned_end": "u_window_end"}}}

        schema = resolve_schema(discovery(table), overrides)

        assert schema.table(LogicalDataset.CHANGES).column("planned_end") == "u_window_end"

    def test_an_override_wins_over_discovery(self) -> None:
        overrides = {"changes": {"table": "u_change_request", "fields": {"state": "u_state"}}}

        schema = resolve_schema(discovery(change_table()), overrides)

        resolved = schema.table(LogicalDataset.CHANGES)
        assert resolved.internal_name == "u_change_request"
        assert resolved.column("state") == "u_state"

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
        # Fully commented out, so it parses to an empty mapping.
        assert load_overrides(DEFAULT_OVERRIDES_PATH) == {}
