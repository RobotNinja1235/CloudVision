"""What may become a *live* Change source mapping, and what may not.

Three routes can widen a source contract, and only one of them is the code the
contract is written in:

``candidates``     what a future discovery run may resolve - covered next door,
                   in ``test_change_source_contract``.
``the artifact``   what the last run already recorded, which keeps historical
                   evidence on purpose and must not be replayed as a mapping.
``an override``    a human resolving an ambiguity, which is a decision *between*
                   the declared candidates and not a way past them.

Everything here goes through ``resolve_schema`` rather than a validation
helper. A guard that is only exercised directly proves the guard works; it does
not prove anything reaches it.
"""

from __future__ import annotations

from datetime import UTC, datetime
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
from app.services.servicenow.source_schema import resolve_schema

CONTRACT = frozenset(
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

#: The canonical artifact entry for every contracted field. Each logical name
#: maps to the one physical column the amendment permits it.
CANONICAL: dict[str, tuple[str, bool]] = {
    "sys_id": ("sys_id", True),
    "sys_updated_on": ("sys_updated_on", True),
    "sys_created_on": ("sys_created_on", False),
    "number": ("number", False),
    "u_state": ("u_state", True),
    "short_description": ("short_description", False),
    "description": ("description", False),
    "assignment_group": ("assignment_group", False),
    "planned_start": ("start_date", True),
    "planned_end": ("end_date", True),
    "planned_duration": ("u_duration", True),
    "service": ("business_service", False),
    "u_type": ("u_type", True),
}


def field(internal: str | None, *, required: bool) -> DiscoveredField:
    """One artifact entry. The logical name is filled in by ``artifact``."""
    return DiscoveredField(
        logical_name="",
        internal_name=internal,
        internal_type="string",
        required=required,
        status="verified" if internal else "unresolved",
    )


def artifact(**mutations: Any) -> ServiceNowDiscoveryResult:
    """A complete, valid Change artifact, with the named entries changed.

    ``mutations`` maps a logical name to a replacement ``DiscoveredField``, or
    to ``None`` to remove the entry entirely.
    """
    fields = {
        name: field(internal, required=required) for name, (internal, required) in CANONICAL.items()
    }
    for name, value in mutations.items():
        if value is None:
            fields.pop(name, None)
        else:
            fields[name] = value
    for name, entry in fields.items():
        entry.logical_name = name

    return ServiceNowDiscoveryResult(
        discovery_schema_version=DISCOVERY_SCHEMA_VERSION,
        generated_at=datetime.now(tz=UTC),
        instance_host="cloudvision-demo.invalid",
        connection_ok=True,
        tables={
            LogicalDataset.CHANGES: DiscoveredTable(
                logical_dataset=LogicalDataset.CHANGES,
                internal_name="change_request",
                status="verified",
                state_field="u_state",
                fields=fields,
                state_choices=[
                    StateChoice(raw_value="3", display_value="Closed", source="choice_metadata")
                ],
            )
        },
    )


def resolved_columns(result: ServiceNowDiscoveryResult, overrides: Any = None) -> set[str]:
    schema = resolve_schema(result, overrides, required_datasets={LogicalDataset.CHANGES})
    return set(schema.table(LogicalDataset.CHANGES).fields.values())


class TestAValidArtifactResolves:
    def test_the_canonical_artifact_succeeds(self) -> None:
        assert resolved_columns(artifact()) == CONTRACT

    def test_the_mapping_is_exactly_thirteen_columns(self) -> None:
        assert len(resolved_columns(artifact())) == 13


class TestAStaleArtifactCannotWidenTheMapping:
    """The artifact is evidence. Evidence is not permission."""

    def test_planned_start_pointing_at_work_start_is_rejected(self) -> None:
        with pytest.raises(ServiceNowConfigurationError, match="outside the accepted contract"):
            resolved_columns(artifact(planned_start=field("work_start", required=True)))

    def test_planned_end_pointing_at_work_end_is_rejected(self) -> None:
        with pytest.raises(ServiceNowConfigurationError, match="outside the accepted contract"):
            resolved_columns(artifact(planned_end=field("work_end", required=True)))

    def test_a_retained_field_pointing_anywhere_undeclared_is_rejected(self) -> None:
        with pytest.raises(ServiceNowConfigurationError, match="u_window_end"):
            resolved_columns(artifact(planned_end=field("u_window_end", required=True)))

    def test_an_optional_field_pointing_somewhere_undeclared_is_also_rejected(self) -> None:
        """Not required is not the same as not important.

        A `service` resolved onto `cmdb_ci` would put a different concept in a
        contracted column, and would do it without failing anything - the field
        is optional, so nothing would notice it was missing either.
        """
        with pytest.raises(ServiceNowConfigurationError, match="cmdb_ci"):
            resolved_columns(artifact(service=field("cmdb_ci", required=False)))

    def test_the_rejection_names_what_was_allowed(self) -> None:
        with pytest.raises(ServiceNowConfigurationError) as caught:
            resolved_columns(artifact(planned_start=field("work_start", required=True)))
        message = str(caught.value)
        assert "planned_start" in message
        assert "work_start" in message
        assert "start_date" in message, "the message must say what was permitted"


class TestARetiredFieldDoesNotComeBack:
    def test_a_logical_field_the_spec_no_longer_declares_is_not_live(self) -> None:
        """`company` was removed from the Change spec by the amendment.

        Its presence in the artifact is history - a column that really did
        exist on the instance - and history must not become a mapping.
        """
        stale = artifact()
        entry = field("company", required=False)
        entry.logical_name = "company"
        stale.tables[LogicalDataset.CHANGES].fields["company"] = entry

        assert resolved_columns(stale) == CONTRACT
        assert "company" not in resolved_columns(stale)

    def test_several_retired_fields_together_are_all_ignored(self) -> None:
        stale = artifact()
        for name, internal in (
            ("company", "company"),
            ("close_notes", "close_notes"),
            ("implementation_plan", "implementation_plan"),
            ("source_duration", "calendar_duration"),
            ("work_start", "work_start"),
            ("work_end", "work_end"),
        ):
            entry = field(internal, required=False)
            entry.logical_name = name
            stale.tables[LogicalDataset.CHANGES].fields[name] = entry

        assert resolved_columns(stale) == CONTRACT


class TestAMissingRequiredFieldFailsClosed:
    @pytest.mark.parametrize(
        "logical_name",
        [
            "sys_id",
            "sys_updated_on",
            "u_state",
            "u_type",
            "planned_start",
            "planned_end",
            "planned_duration",
        ],
    )
    def test_a_required_field_absent_from_the_artifact_fails(self, logical_name: str) -> None:
        """Absence has to be checked against the spec, not inferred from the
        artifact - a loop over what the artifact contains cannot see what it
        omits."""
        with pytest.raises(ServiceNowConfigurationError, match="unresolved"):
            resolved_columns(artifact(**{logical_name: None}))

    @pytest.mark.parametrize(
        "logical_name",
        ["sys_id", "u_state", "u_type", "planned_start", "planned_end", "planned_duration"],
    )
    def test_a_required_field_marked_unresolved_fails(self, logical_name: str) -> None:
        with pytest.raises(ServiceNowConfigurationError, match="unresolved"):
            resolved_columns(artifact(**{logical_name: field(None, required=True)}))

    def test_an_optional_field_absent_from_the_artifact_is_tolerated(self) -> None:
        """`number` is not required; the mapping is simply smaller."""
        columns = resolved_columns(artifact(number=None))

        assert columns == CONTRACT - {"number"}

    def test_the_builtin_state_cannot_stand_in_for_u_state(self) -> None:
        """The realignment's central case.

        `state` is a real column on `change_request` with a real integer in it,
        so nothing downstream would fail - every Change would simply be
        reported against ServiceNow's ladder instead of the company's.
        """
        with pytest.raises(ServiceNowConfigurationError, match="u_state"):
            resolved_columns(artifact(u_state=field("state", required=True)))

    def test_the_builtin_type_cannot_stand_in_for_u_type(self) -> None:
        with pytest.raises(ServiceNowConfigurationError, match="u_type"):
            resolved_columns(artifact(u_type=field("type", required=True)))


class TestAnOverrideCannotBroadenTheContract:
    """An override decides between candidates. It is not a way past them."""

    def test_a_canonical_override_is_accepted(self) -> None:
        """The case overrides exist for: the artifact could not decide.

        `planned_start` is unresolved in the artifact and the operator names
        the accepted authority, which is inside the contract and therefore
        allowed.
        """
        columns = resolved_columns(
            artifact(planned_start=field(None, required=True)),
            {"changes": {"fields": {"planned_start": "start_date"}}},
        )

        assert columns == CONTRACT

    def test_an_unknown_logical_key_is_rejected(self) -> None:
        with pytest.raises(ServiceNowConfigurationError, match="not a field of changes"):
            resolved_columns(artifact(), {"changes": {"fields": {"u_made_up": "start_date"}}})

    def test_a_retired_logical_key_cannot_be_revived(self) -> None:
        with pytest.raises(ServiceNowConfigurationError, match="not a field of changes"):
            resolved_columns(artifact(), {"changes": {"fields": {"company": "company"}}})

    def test_planned_start_to_work_start_is_rejected(self) -> None:
        with pytest.raises(ServiceNowConfigurationError, match="work_start"):
            resolved_columns(artifact(), {"changes": {"fields": {"planned_start": "work_start"}}})

    def test_planned_end_to_work_end_is_rejected(self) -> None:
        with pytest.raises(ServiceNowConfigurationError, match="work_end"):
            resolved_columns(artifact(), {"changes": {"fields": {"planned_end": "work_end"}}})

    def test_an_arbitrary_physical_value_is_rejected(self) -> None:
        with pytest.raises(ServiceNowConfigurationError, match="u_window_end"):
            resolved_columns(artifact(), {"changes": {"fields": {"planned_end": "u_window_end"}}})

    def test_a_retired_alias_cannot_be_made_live_again(self) -> None:
        """`u_service` was a legitimate candidate before the amendment."""
        with pytest.raises(ServiceNowConfigurationError, match="u_service"):
            resolved_columns(artifact(), {"changes": {"fields": {"service": "u_service"}}})

    def test_no_override_can_produce_a_fourteenth_column(self) -> None:
        """The property, rather than a list of the ways to violate it."""
        for logical, physical in (
            ("planned_start", "work_start"),
            ("planned_end", "work_end"),
            ("planned_duration", "work_duration"),
            ("service", "cmdb_ci"),
            ("u_type", "type"),
            ("u_state", "state"),
            ("assignment_group", "u_team"),
            ("sys_updated_on", "on_updated_sys"),
        ):
            with pytest.raises(ServiceNowConfigurationError):
                resolved_columns(artifact(), {"changes": {"fields": {logical: physical}}})

    def test_an_invalid_override_is_reported_not_ignored(self) -> None:
        """Silently dropping it would leave the operator with a mapping they
        did not ask for and no indication their file was wrong."""
        with pytest.raises(ServiceNowConfigurationError) as caught:
            resolved_columns(artifact(), {"changes": {"fields": {"planned_end": "u_window_end"}}})
        message = str(caught.value)
        assert "planned_end" in message
        assert "end_date" in message, "the message must say what was permitted"
