"""`u_duration` decoding: the 1970 offset, and what must not happen to it."""

from __future__ import annotations

from datetime import timedelta

import pytest

from app.services.changeforge.duration import (
    DurationDecodeError,
    decode_u_duration,
    planned_duration_from_source,
)


class TestDecode:
    """The glide_duration encoding is an offset, not a date."""

    def test_the_contract_example_decodes_to_one_day_ten_hours_twenty_minutes(self) -> None:
        assert decode_u_duration("1970-01-02 10:20:00") == timedelta(days=1, hours=10, minutes=20)

    def test_the_verified_instance_sample_decodes_to_twenty_two_days(self) -> None:
        """The sample Phase 02 discovery actually read from the instance."""
        assert decode_u_duration("1970-01-23 10:30:00") == timedelta(days=22, hours=10, minutes=30)

    def test_one_second(self) -> None:
        assert decode_u_duration("1970-01-01 00:00:01") == timedelta(seconds=1)

    def test_a_multi_day_duration_keeps_its_days(self) -> None:
        assert decode_u_duration("1970-03-15 06:45:30") == timedelta(
            days=73, hours=6, minutes=45, seconds=30
        )

    def test_an_already_decoded_interval_passes_through(self) -> None:
        """The mirror column is an INTERVAL; the same function must accept it."""
        assert decode_u_duration(timedelta(hours=4)) == timedelta(hours=4)

    def test_none_is_none(self) -> None:
        assert decode_u_duration(None) is None

    def test_a_malformed_value_raises_rather_than_returning_none(self) -> None:
        """A silent None would look like "this change has no planned duration"."""
        with pytest.raises(DurationDecodeError):
            decode_u_duration("not a duration")

    def test_the_base_is_not_timezone_shifted(self) -> None:
        """The epoch is a fixed marker, not a local instant.

        Shifting it into a timezone before subtracting would corrupt every
        duration by the offset - a three-hour error on every single change,
        which is small enough to look plausible and large enough to matter.
        """
        # Midnight on the base date is a zero-length duration in any timezone.
        assert decode_u_duration("1970-01-01 00:00:00") == timedelta(0)


class TestPlannedDuration:
    """`db_duration` applies the validity rule the decode does not."""

    def test_a_positive_duration_becomes_the_planned_duration(self) -> None:
        assert planned_duration_from_source("1970-01-01 04:00:00") == timedelta(hours=4)

    def test_zero_is_none_not_zero(self) -> None:
        """ServiceNow should reject it; CloudVision must not rely on that."""
        assert planned_duration_from_source("1970-01-01 00:00:00") is None

    def test_none_is_none(self) -> None:
        assert planned_duration_from_source(None) is None

    def test_a_malformed_value_yields_none_rather_than_failing_the_page(self) -> None:
        """One unparseable duration must not stall a whole table's watermark."""
        assert planned_duration_from_source("garbage") is None

    def test_a_negative_interval_is_none(self) -> None:
        assert planned_duration_from_source(timedelta(hours=-1)) is None
