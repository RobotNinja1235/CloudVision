"""The calculation engine: boundaries, NULLs, and the two-decimal contract."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from decimal import Decimal

from app.services.changeforge.calculations import (
    PERCENT_MAX,
    actual_duration,
    canonical_percent,
    delay_duration,
    exceeded_percent,
    planned_duration,
    unused_percent,
)


def at(hour: int, minute: int = 0) -> datetime:
    return datetime(2026, 6, 1, hour, minute, tzinfo=UTC)


class TestActualDuration:
    def test_end_minus_start(self) -> None:
        assert actual_duration(at(8), at(18)) == timedelta(hours=10)

    def test_equal_start_and_end_is_zero_not_none(self) -> None:
        """Zero is a measurement; None is the absence of one."""
        assert actual_duration(at(8), at(8)) == timedelta(0)

    def test_missing_start_is_none(self) -> None:
        assert actual_duration(None, at(18)) is None

    def test_missing_end_is_none(self) -> None:
        assert actual_duration(at(8), None) is None

    def test_end_before_start_is_none_not_a_negative(self) -> None:
        """A negative actual duration is never persisted.

        Clamping to zero would hide the disagreement between the derived start
        and end - usually a start_date override landing after an observed
        close - by reporting a zero-length activity that plainly did not happen.
        """
        assert actual_duration(at(18), at(8)) is None


class TestPlannedDuration:
    def test_a_positive_interval_is_usable(self) -> None:
        assert planned_duration(timedelta(hours=10)) == timedelta(hours=10)

    def test_zero_is_none(self) -> None:
        assert planned_duration(timedelta(0)) is None

    def test_negative_is_none(self) -> None:
        assert planned_duration(timedelta(hours=-1)) is None

    def test_none_is_none(self) -> None:
        assert planned_duration(None) is None


class TestPercentages:
    """Exactly one of the two can be non-zero, and neither is capped."""

    def test_under_plan_gives_unused_and_zero_exceeded(self) -> None:
        plan, actual = timedelta(hours=10), timedelta(hours=8)
        assert unused_percent(db_duration=plan, actual=actual) == Decimal("20.000")
        assert exceeded_percent(db_duration=plan, actual=actual) == Decimal("0.000")

    def test_over_plan_gives_exceeded_and_zero_unused(self) -> None:
        plan, actual = timedelta(hours=10), timedelta(hours=12)
        assert unused_percent(db_duration=plan, actual=actual) == Decimal("0.000")
        assert exceeded_percent(db_duration=plan, actual=actual) == Decimal("20.000")

    def test_exactly_on_plan_is_zero_on_both_sides(self) -> None:
        plan = timedelta(hours=10)
        assert unused_percent(db_duration=plan, actual=plan) == Decimal("0.000")
        assert exceeded_percent(db_duration=plan, actual=plan) == Decimal("0.000")

    def test_a_large_overrun_is_reported_at_its_real_magnitude(self) -> None:
        """A fifteen-minute window that ran two days is 19 100 %, not 100 %.

        Capping would make every serious overrun look identical, which is the
        opposite of what an execution-quality metric is for.
        """
        result = exceeded_percent(db_duration=timedelta(minutes=15), actual=timedelta(days=2))
        assert result == Decimal("19100.000")

    def test_a_percentage_beyond_the_column_is_dropped_not_truncated(self) -> None:
        """Never clamped to fit. The value is dropped and the row keeps NULL."""
        result = exceeded_percent(
            db_duration=timedelta(microseconds=1), actual=timedelta(days=3650)
        )
        assert result is None

    def test_the_ceiling_itself_is_storable(self) -> None:
        assert Decimal("999999999.999") == PERCENT_MAX

    def test_a_zero_plan_never_divides_by_zero(self) -> None:
        assert unused_percent(db_duration=timedelta(0), actual=timedelta(hours=1)) is None
        assert exceeded_percent(db_duration=timedelta(0), actual=timedelta(hours=1)) is None

    def test_a_missing_actual_is_none_not_zero(self) -> None:
        assert unused_percent(db_duration=timedelta(hours=10), actual=None) is None
        assert exceeded_percent(db_duration=timedelta(hours=10), actual=None) is None

    def test_arithmetic_is_exact_rather_than_floating_point(self) -> None:
        """A third of a window has an exact decimal answer at this scale."""
        result = unused_percent(db_duration=timedelta(seconds=3), actual=timedelta(seconds=1))
        assert result == Decimal("66.667")


class TestDelay:
    def test_late_completion_is_the_difference(self) -> None:
        assert delay_duration(end_date=at(18), actual_end=at(20)) == timedelta(hours=2)

    def test_on_time_completion_is_zero(self) -> None:
        assert delay_duration(end_date=at(18), actual_end=at(18)) == timedelta(0)

    def test_early_completion_is_zero_not_negative(self) -> None:
        """ "How late" has a floor. Finishing early is not negative lateness."""
        assert delay_duration(end_date=at(18), actual_end=at(16)) == timedelta(0)

    def test_missing_planned_end_is_none(self) -> None:
        assert delay_duration(end_date=None, actual_end=at(18)) is None

    def test_missing_actual_end_is_none(self) -> None:
        assert delay_duration(end_date=at(18), actual_end=None) is None

    def test_delay_and_exceeded_percent_can_legitimately_disagree(self) -> None:
        """An activity can overrun its duration and still finish on time.

        Starting two hours early and running eleven hours against a ten-hour
        plan exceeds the plan by 10% and is not late at all. Two different
        questions, two different answers, and neither is wrong.
        """
        plan = timedelta(hours=10)
        actual = timedelta(hours=11)
        assert exceeded_percent(db_duration=plan, actual=actual) == Decimal("10.000")
        assert delay_duration(end_date=at(18), actual_end=at(17)) == timedelta(0)


class TestCanonicalOutput:
    """Two decimals is an output rule applied once, not a storage width."""

    def test_rounds_to_exactly_two_decimals(self) -> None:
        assert canonical_percent(Decimal("17.254")) == Decimal("17.25")
        assert canonical_percent(Decimal("17.255")) == Decimal("17.26")

    def test_zero_keeps_both_places(self) -> None:
        assert canonical_percent(Decimal("0.000")) == Decimal("0.00")

    def test_magnitude_survives_rounding(self) -> None:
        assert canonical_percent(Decimal("19100.004")) == Decimal("19100.00")

    def test_none_stays_none(self) -> None:
        assert canonical_percent(None) is None
