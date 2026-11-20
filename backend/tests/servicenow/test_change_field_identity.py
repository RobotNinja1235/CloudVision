"""Which side of a ServiceNow field CloudVision keeps, and why it matters.

Two fields on Change are stored as their *display* text and eleven are stored
raw, and both mistakes are silent. Keeping the raw side of ``assignment_group``
fills a dashboard axis with 32-character identities. Keeping the display side
of ``u_state`` replaces an integer the lifecycle compares against with a Hebrew
word that compares equal to nothing - no error, no exception, just a Change
that never enters Implement.

So the split is asserted directly, on the real normalisation path.
"""

from __future__ import annotations

from datetime import timedelta

import pytest

from app.services.servicenow.conversion import (
    convert_record,
    flatten_display_all,
    is_display_all_payload,
    parse_servicenow_duration,
)
from app.services.servicenow.datasets import (
    CHANGE_DISPLAY_VALUE_FIELDS,
    CHANGE_FIELDS,
    CHANGE_SOURCE_CONTRACT,
    FieldSpec,
)
from app.services.servicenow.importer import display_value_fields, display_value_mode

GROUP_SYS_ID = "b" * 32
SERVICE_SYS_ID = "c" * 32

#: One page row exactly as ``sysparm_display_value=all`` returns it.
DISPLAY_ALL_ROW: dict[str, object] = {
    "sys_id": {"display_value": "a" * 32, "value": "a" * 32},
    "number": {"display_value": "CHG0031234", "value": "CHG0031234"},
    "u_state": {"display_value": "בביצוע", "value": "-1"},
    "u_type": {"display_value": "פעילות מתפרצת", "value": "1"},
    "assignment_group": {"display_value": "Database San Diego", "value": GROUP_SYS_ID},
    "business_service": {"display_value": "SAP Financial Accounting", "value": SERVICE_SYS_ID},
    "u_duration": {"display_value": "1 Day 10 Hours", "value": "1970-01-02 10:20:00"},
    "short_description": {"display_value": "Patch the cluster", "value": "Patch the cluster"},
}

CHANGE_TYPES: dict[str, str] = {
    "sys_id": "GUID",
    "number": "string",
    "u_state": "integer",
    "u_type": "integer",
    "assignment_group": "reference",
    "business_service": "reference",
    "u_duration": "glide_duration",
    "short_description": "string",
}


class TestTheTwoSidesAreToldApart:
    def test_a_display_all_field_is_recognised(self) -> None:
        assert is_display_all_payload({"display_value": "x", "value": "1"})

    def test_a_raw_reference_is_not_mistaken_for_one(self) -> None:
        """A reference in raw mode is also a dict, and carries ``link``.

        Distinguishing them by "is it a mapping" would treat a raw reference as
        a display-all payload and read a key that is not there.
        """
        assert not is_display_all_payload({"link": "https://x.invalid", "value": GROUP_SYS_ID})

    def test_a_scalar_is_not_one(self) -> None:
        assert not is_display_all_payload("-1")


class TestWhatIsStoredForChange:
    def test_the_declared_display_fields_are_exactly_the_two_references(self) -> None:
        assert {"assignment_group", "business_service"} == CHANGE_DISPLAY_VALUE_FIELDS

    def test_the_team_is_stored_as_its_name(self) -> None:
        row = flatten_display_all(DISPLAY_ALL_ROW, CHANGE_DISPLAY_VALUE_FIELDS)

        assert row["assignment_group"] == "Database San Diego"
        assert row["assignment_group"] != GROUP_SYS_ID

    def test_the_service_is_stored_as_its_name(self) -> None:
        row = flatten_display_all(DISPLAY_ALL_ROW, CHANGE_DISPLAY_VALUE_FIELDS)

        assert row["business_service"] == "SAP Financial Accounting"
        assert row["business_service"] != SERVICE_SYS_ID

    def test_the_lifecycle_is_stored_as_its_number(self) -> None:
        """The failure this prevents: ``"בביצוע"`` where ``-1`` belongs.

        Both are non-empty strings, so nothing downstream would raise - every
        lifecycle comparison would simply stop matching.
        """
        row = flatten_display_all(DISPLAY_ALL_ROW, CHANGE_DISPLAY_VALUE_FIELDS)

        assert row["u_state"] == "-1"
        assert row["u_state"] != "בביצוע"

    def test_the_activity_type_is_stored_as_its_number(self) -> None:
        row = flatten_display_all(DISPLAY_ALL_ROW, CHANGE_DISPLAY_VALUE_FIELDS)

        assert row["u_type"] == "1"

    def test_the_duration_keeps_its_raw_anchor_form(self) -> None:
        """``"1 Day 10 Hours"`` is prose; the anchored datetime is parseable."""
        row = flatten_display_all(DISPLAY_ALL_ROW, CHANGE_DISPLAY_VALUE_FIELDS)

        assert row["u_duration"] == "1970-01-02 10:20:00"

    def test_a_record_converts_end_to_end(self) -> None:
        # No display-field argument: the table decides. That is the fix for
        # the incremental path, which had silently omitted it.
        converted = convert_record("change_request", DISPLAY_ALL_ROW, CHANGE_TYPES)

        assert converted["u_state"] == -1
        assert converted["u_type"] == 1
        assert converted["assignment_group"] == "Database San Diego"
        assert converted["business_service"] == "SAP Financial Accounting"
        assert converted["u_duration"] == timedelta(days=1, hours=10, minutes=20)

    def test_an_unset_reference_becomes_null_rather_than_an_identity(self) -> None:
        row = flatten_display_all(
            {"assignment_group": {"display_value": "", "value": ""}},
            CHANGE_DISPLAY_VALUE_FIELDS,
        )

        assert row["assignment_group"] is None

    def test_a_raw_mode_record_passes_through_untouched(self) -> None:
        """The other three mirrors still fetch raw, and must be unaffected."""
        raw = {"sys_id": "a" * 32, "state": "3", "assignment_group": {"value": GROUP_SYS_ID}}

        assert flatten_display_all(raw, frozenset()) == raw


class TestOnlyChangeAsksForDisplayValues:
    def test_change_is_fetched_in_display_all_mode(self) -> None:
        assert display_value_mode("change_request") == "all"

    def test_problem_asks_for_both_sides_but_keeps_the_raw_one(self) -> None:
        """It was fetched raw until the registry gave a problem's dialog its reference, choice and
        list fields (the service, the reasons, the impacts): those keep the instance's own label
        beside the value, which only the two-sided form carries. Like the other registry-governed
        tables it still *keeps* the raw side of every typed column."""
        assert display_value_mode("problem") == "all"
        assert display_value_fields("problem") == frozenset()

    @pytest.mark.parametrize("table", ["incident", "sc_req_item"])
    def test_incident_and_request_item_ask_for_both_sides_but_keep_the_raw_one(
        self, table: str
    ) -> None:
        """Their Project reference arrives with its display text in the same response, so the
        read asks for both sides - and still *keeps* the raw side of every field: the display text
        goes to a companion column of its own, never in place of an identity. A request's cluster
        (the catalogue variable ``variables.cluster``) is the one field kept as its display text."""
        assert display_value_mode(table) == "all"
        assert display_value_fields(table) == (
            frozenset({"variables.cluster"}) if table == "sc_req_item" else frozenset()
        )


class TestTheDurationAnchor:
    """The examples the realignment names, against the production parser."""

    @pytest.mark.parametrize(
        ("raw", "expected"),
        [
            ("1970-01-01 00:00:00", timedelta(0)),
            ("1970-01-01 05:00:00", timedelta(hours=5)),
            ("1970-01-02 10:20:00", timedelta(days=1, hours=10, minutes=20)),
            ("1970-01-15 02:30:45", timedelta(days=14, hours=2, minutes=30, seconds=45)),
        ],
    )
    def test_the_offset_is_the_elapsed_duration(self, raw: str, expected: timedelta) -> None:
        assert parse_servicenow_duration(raw) == expected

    def test_no_timezone_shift_is_applied(self) -> None:
        """A five-hour duration is five hours in every deployment.

        The anchor is not a business timestamp, so converting it between zones
        would change a measured duration by the offset of a zone nobody chose.
        """
        assert parse_servicenow_duration("1970-01-01 05:00:00") == timedelta(hours=5)

    def test_an_unset_duration_is_null(self) -> None:
        assert parse_servicenow_duration("") is None

    def test_a_malformed_duration_raises(self) -> None:
        with pytest.raises(ValueError, match="not a ServiceNow duration"):
            parse_servicenow_duration("about a day")


class TestTheContractCannotBeWidened:
    """The import-time invariant, exercised rather than assumed."""

    def _mutate(self, fields: tuple[FieldSpec, ...]) -> None:
        from app.services.servicenow import datasets

        original = datasets.CHANGE_FIELDS
        try:
            datasets.CHANGE_FIELDS = fields  # type: ignore[misc]
            datasets._assert_change_candidates_match_the_contract()
        finally:
            datasets.CHANGE_FIELDS = original  # type: ignore[misc]

    def test_the_current_declaration_passes(self) -> None:
        self._mutate(CHANGE_FIELDS)

    def test_adding_state_as_a_u_state_alias_fails_loudly(self) -> None:
        """The realignment's whole point, as a failing mutation.

        `state` is a real integer column on `change_request`, so an instance
        missing nothing would still resolve it and every lifecycle decision
        would come from ServiceNow's ladder instead of the company's.
        """
        widened = tuple(
            FieldSpec("u_state", ("u_state", "state"), required=True)
            if spec.logical_name == "u_state"
            else spec
            for spec in CHANGE_FIELDS
        )

        with pytest.raises(RuntimeError, match="outside the contract"):
            self._mutate(widened)

    def test_adding_type_as_a_u_type_alias_fails_loudly(self) -> None:
        widened = tuple(
            FieldSpec("u_type", ("u_type", "type"), required=True)
            if spec.logical_name == "u_type"
            else spec
            for spec in CHANGE_FIELDS
        )

        with pytest.raises(RuntimeError, match="outside the contract"):
            self._mutate(widened)

    @pytest.mark.parametrize("removed", ["u_state", "u_type"])
    def test_removing_a_contracted_field_fails_loudly(self, removed: str) -> None:
        """A contracted column with no candidate can never resolve.

        Equality catches it; containment would not, which is why the invariant
        is written as an equality.
        """
        narrowed = tuple(spec for spec in CHANGE_FIELDS if spec.logical_name != removed)

        with pytest.raises(RuntimeError, match="contracted but unreachable"):
            self._mutate(narrowed)

    @pytest.mark.parametrize("banned", ["state", "type"])
    def test_the_builtin_columns_are_not_candidates(self, banned: str) -> None:
        union = {candidate for spec in CHANGE_FIELDS for candidate in spec.candidates}

        assert banned not in union

    def test_u_state_and_u_type_are_both_required(self) -> None:
        required = {spec.logical_name for spec in CHANGE_FIELDS if spec.required}

        assert {"u_state", "u_type"} <= required

    def test_each_resolves_to_exactly_one_authority(self) -> None:
        by_name = {spec.logical_name: spec for spec in CHANGE_FIELDS}

        assert by_name["u_state"].candidates == ("u_state",)
        assert by_name["u_type"].candidates == ("u_type",)

    def test_the_contract_names_the_custom_fields(self) -> None:
        assert {"u_state", "u_type"} <= CHANGE_SOURCE_CONTRACT
        assert not {"state", "type"} & CHANGE_SOURCE_CONTRACT
