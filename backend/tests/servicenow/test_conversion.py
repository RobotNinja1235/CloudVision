"""Raw ServiceNow value conversion.

The expected raw forms were established empirically against the instance; see
the module docstring of ``app.services.servicenow.conversion``.
"""

from __future__ import annotations

from datetime import UTC, date, datetime, timedelta
from decimal import Decimal

import pytest

from app.services.servicenow.conversion import (
    ServiceNowRecordConversionError,
    convert_record,
    convert_value,
    extract_reference_raw_value,
    parse_servicenow_boolean,
    parse_servicenow_date,
    parse_servicenow_datetime,
    parse_servicenow_decimal,
    parse_servicenow_duration,
    parse_servicenow_integer,
    parse_servicenow_text,
)


class TestDatetime:
    def test_naive_source_string_is_read_as_utc(self) -> None:
        """The raw value is UTC; the local machine timezone is irrelevant."""
        parsed = parse_servicenow_datetime("2015-07-06 18:59:27")

        assert parsed == datetime(2015, 7, 6, 18, 59, 27, tzinfo=UTC)
        assert parsed.tzinfo is UTC

    def test_the_documented_example_has_a_zero_utc_offset(self) -> None:
        parsed = parse_servicenow_datetime("2026-06-13 02:38:20")

        assert parsed == datetime(2026, 6, 13, 2, 38, 20, tzinfo=UTC)
        assert parsed.utcoffset() == timedelta(0)
        # No local-time shift: the wall clock is preserved exactly.
        assert (parsed.hour, parsed.minute, parsed.second) == (2, 38, 20)

    def test_empty_string_is_none(self) -> None:
        assert parse_servicenow_datetime("") is None

    def test_none_is_none(self) -> None:
        assert parse_servicenow_datetime(None) is None

    def test_a_leap_day_parses(self) -> None:
        assert parse_servicenow_datetime("2024-02-29 12:00:00") == datetime(
            2024, 2, 29, 12, 0, tzinfo=UTC
        )

    @pytest.mark.parametrize(
        "value",
        ["06/07/2015 18:59:27", "2015-07-06T18:59:27Z", "2015-13-06 18:59:27", "yesterday"],
    )
    def test_an_impossible_format_raises(self, value: str) -> None:
        with pytest.raises(ValueError):
            parse_servicenow_datetime(value)

    def test_a_display_formatted_string_is_rejected(self) -> None:
        """A UI-formatted value must never silently become a timestamp."""
        with pytest.raises(ValueError):
            parse_servicenow_datetime("06-07-2015 18:59:27 PDT")

    def test_date_only_values_become_a_real_date(self) -> None:
        """A calendar date has no instant, so it carries no timezone."""
        parsed = parse_servicenow_date("2026-06-13")

        assert parsed == date(2026, 6, 13)
        assert not isinstance(parsed, datetime)

    def test_an_invalid_date_raises(self) -> None:
        with pytest.raises(ValueError):
            parse_servicenow_date("13/06/2026")


class TestBoolean:
    @pytest.mark.parametrize(
        ("value", "expected"),
        [("true", True), ("false", False), ("1", True), ("0", False), (True, True)],
    )
    def test_explicit_mapping(self, value: object, expected: bool) -> None:
        assert parse_servicenow_boolean(value) is expected

    def test_the_string_false_is_not_truthy(self) -> None:
        """bool("false") is True in Python; that trap must not reach the DB."""
        assert parse_servicenow_boolean("false") is False

    def test_empty_is_none(self) -> None:
        assert parse_servicenow_boolean("") is None

    @pytest.mark.parametrize("value", ["yes", "no", "maybe", "2"])
    def test_unrecognised_raises(self, value: str) -> None:
        with pytest.raises(ValueError):
            parse_servicenow_boolean(value)


class TestScalars:
    def test_integer_from_source_string(self) -> None:
        assert parse_servicenow_integer("3") == 3
        assert parse_servicenow_integer("-1") == -1

    def test_empty_integer_is_none(self) -> None:
        assert parse_servicenow_integer("") is None

    def test_non_numeric_integer_raises(self) -> None:
        with pytest.raises(ValueError):
            parse_servicenow_integer("three")

    def test_boolean_is_not_accepted_as_an_integer(self) -> None:
        with pytest.raises(ValueError):
            parse_servicenow_integer(True)

    def test_decimal(self) -> None:
        assert parse_servicenow_decimal("1.5") == Decimal("1.5")
        assert parse_servicenow_decimal("") is None

    def test_text_passthrough_and_empty(self) -> None:
        assert parse_servicenow_text("Clear BGP sessions") == "Clear BGP sessions"
        assert parse_servicenow_text("") is None


class TestReference:
    def test_a_set_reference_yields_the_sys_id_not_the_link(self) -> None:
        value = {
            "link": "https://x.invalid/api/now/table/sys_user_group/abc",
            "value": "287ebd7da9fe198100f92cc8d1d2154e",
        }

        assert extract_reference_raw_value(value) == "287ebd7da9fe198100f92cc8d1d2154e"

    def test_an_unset_reference_is_an_empty_string_not_a_dict(self) -> None:
        """Verified on the instance: unset references arrive as ""."""
        assert extract_reference_raw_value("") is None

    def test_a_bare_sys_id_is_accepted(self) -> None:
        assert extract_reference_raw_value("a" * 32) == "a" * 32

    def test_a_dict_with_an_empty_value_is_none(self) -> None:
        assert extract_reference_raw_value({"link": "x", "value": ""}) is None


class TestDuration:
    """A glide_duration is an offset from 1970-01-01, not a timestamp."""

    def test_the_zero_epoch_is_zero_duration(self) -> None:
        assert parse_servicenow_duration("1970-01-01 00:00:00") == timedelta(0)

    def test_four_days_three_hours_two_minutes_one_second(self) -> None:
        parsed = parse_servicenow_duration("1970-01-05 03:02:01")

        assert parsed == timedelta(days=4, hours=3, minutes=2, seconds=1)
        assert parsed.total_seconds() == 356521

    def test_seven_days_six_hours_fiftyfive_minutes_fortyfour_seconds(self) -> None:
        parsed = parse_servicenow_duration("1970-01-08 06:55:44")

        assert parsed == timedelta(days=7, hours=6, minutes=55, seconds=44)
        assert parsed.total_seconds() == 629744

    def test_precision_is_kept_to_the_second(self) -> None:
        """Never float hours or days: that is a presentation concern."""
        assert parse_servicenow_duration("1970-01-01 00:00:01") == timedelta(seconds=1)

    def test_none_is_none(self) -> None:
        assert parse_servicenow_duration(None) is None

    def test_empty_is_none(self) -> None:
        assert parse_servicenow_duration("") is None

    @pytest.mark.parametrize("value", ["4 days", "03:02:01", "not-a-duration", "1970-01-05"])
    def test_an_invalid_format_raises(self, value: str) -> None:
        with pytest.raises(ValueError):
            parse_servicenow_duration(value)

    def test_a_value_before_the_epoch_raises(self) -> None:
        """A negative elapsed time is not a duration."""
        with pytest.raises(ValueError):
            parse_servicenow_duration("1969-12-31 23:00:00")

    def test_an_invalid_value_raises_a_typed_conversion_error(self) -> None:
        with pytest.raises(ServiceNowRecordConversionError) as excinfo:
            convert_value("change_request", "u_duration", "glide_duration", "nonsense")

        assert "change_request.u_duration" in str(excinfo.value)

    def test_it_is_never_mistaken_for_a_timestamp(self) -> None:
        """The 1970 prefix is a wire encoding, not a business date."""
        parsed = parse_servicenow_duration("1970-01-08 06:55:44")

        assert isinstance(parsed, timedelta)
        assert not isinstance(parsed, datetime)


class TestConvertValue:
    def test_an_unmapped_type_raises_a_typed_error(self) -> None:
        with pytest.raises(ServiceNowRecordConversionError) as excinfo:
            convert_value("change_request", "weird", "quantum_field", "x")

        assert "change_request.weird" in str(excinfo.value)

    def test_a_failure_names_the_table_and_field(self) -> None:
        with pytest.raises(ServiceNowRecordConversionError) as excinfo:
            convert_value("incident", "state", "integer", "not-a-number")

        message = str(excinfo.value)
        assert "incident.state" in message

    def test_a_failure_does_not_leak_the_whole_record(self) -> None:
        """Descriptions can carry customer text; errors must stay narrow."""
        with pytest.raises(ServiceNowRecordConversionError) as excinfo:
            convert_value("incident", "state", "integer", "bad")

        assert "short_description" not in str(excinfo.value)


class TestConvertRecord:
    COLUMN_TYPES = {
        "sys_id": "GUID",
        "sys_updated_on": "glide_date_time",
        "number": "string",
        "state": "integer",
        "active": "boolean",
        "assignment_group": "reference",
        "u_duration": "glide_duration",
    }

    def test_a_realistic_raw_record_converts(self) -> None:
        raw = {
            "sys_id": "1766f1de47410200e90d87e8dee490f6",
            "sys_updated_on": "2015-07-06 18:59:27",
            "number": "CHG0000024",
            "state": "3",
            "active": "false",
            "assignment_group": {"link": "https://x.invalid/g/1", "value": "b" * 32},
            "u_duration": "",
        }

        row = convert_record("change_request", raw, self.COLUMN_TYPES)

        # `attributes` is the registry's open-ended column: the Change mirror declares the activity
        # record's added form fields there, and a record that carried none of them says `{}`.
        assert row == {
            "sys_id": "1766f1de47410200e90d87e8dee490f6",
            "sys_updated_on": datetime(2015, 7, 6, 18, 59, 27, tzinfo=UTC),
            "number": "CHG0000024",
            "state": 3,
            "active": False,
            "assignment_group": "b" * 32,
            "u_duration": None,
            "attributes": {},
        }

    def test_a_record_carrying_a_duration_decodes_it(self) -> None:
        row = convert_record(
            "change_request",
            {
                "sys_id": "a" * 32,
                "sys_updated_on": "2026-01-01 00:00:00",
                "u_duration": "1970-01-08 06:55:44",
            },
            self.COLUMN_TYPES,
        )

        assert row["u_duration"] == timedelta(days=7, hours=6, minutes=55, seconds=44)

    def test_fields_absent_from_the_response_are_omitted(self) -> None:
        row = convert_record(
            "change_request",
            {"sys_id": "a" * 32, "sys_updated_on": "2026-01-01 00:00:00"},
            self.COLUMN_TYPES,
        )

        # The typed columns the response did not carry are omitted; `attributes` (the registry's
        # open-ended column) is `{}` - it merges nothing.
        assert set(row) == {"sys_id", "sys_updated_on", "attributes"}
        assert row["attributes"] == {}

    def test_unknown_extra_fields_are_ignored(self) -> None:
        """The mirror schema is authoritative; it is never widened at import."""
        row = convert_record(
            "change_request",
            {"sys_id": "a" * 32, "sys_updated_on": "2026-01-01 00:00:00", "u_custom": "x"},
            self.COLUMN_TYPES,
        )

        assert "u_custom" not in row
