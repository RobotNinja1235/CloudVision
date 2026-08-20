"""The timing formulas, as pure values.

No database and no ServiceNow. Everything here is arithmetic and history
replay, so a failure points at a formula rather than at plumbing.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from decimal import Decimal

import pytest

from app.services.change_timing.calculator import (
    actual_duration,
    delay,
    derive_change_timing,
    order_transitions,
    percentage_difference,
    planned_duration,
    timedelta_decimal_seconds,
)
from app.services.change_timing.semantics import ChangeStateSemantics
from app.services.change_timing.types import (
    PROJECTION_COMPUTABLE,
    PROJECTION_INVALID,
    PROJECTION_NOT_COMPUTABLE,
    REASON_ACTUAL_END_BEFORE_START,
    REASON_AWAITING_CLOSE,
    REASON_NO_ACTUAL_START,
    REASON_NO_OBSERVED_HISTORY,
    REASON_PERCENT_OUT_OF_RANGE,
    REASON_PLANNED_END_NOT_AFTER_START,
    ChangeTimingInput,
    ObservedTransition,
)

#: The verified PDI codes. Passed in rather than imported from a constant, so
#: a test failure never depends on the discovery artifact being loadable.
SEMANTICS = ChangeStateSemantics(implement=-1, closed=3, canceled=4)

SCHEDULED = -2
REVIEW = 0


def at(hour: int, minute: int = 0, day: int = 5) -> datetime:
    return datetime(2026, 6, day, hour, minute, tzinfo=UTC)


def change(
    *,
    planned_start: datetime | None = None,
    planned_end: datetime | None = None,
    transitions: tuple[ObservedTransition, ...] = (),
) -> ChangeTimingInput:
    return ChangeTimingInput(
        change_sys_id="c" * 32,
        planned_start=planned_start,
        planned_end=planned_end,
        transitions=transitions,
    )


def transition(state: int, moment: datetime, row_id: int = 0) -> ObservedTransition:
    return ObservedTransition(new_state=state, source_sys_updated_on=moment, row_id=row_id)


class TestExactSeconds:
    def test_a_duration_converts_without_binary_float_error(self) -> None:
        """`total_seconds()` would route this through a binary float.

        0.1 + 0.2 arithmetic is exactly how a percentage ends up at
        ...0002 in the third decimal place on one code path and not another.
        """
        value = timedelta(days=1, seconds=3, microseconds=100_000)
        assert timedelta_decimal_seconds(value) == Decimal("86403.1")
        assert isinstance(timedelta_decimal_seconds(value), Decimal)

    def test_microsecond_precision_is_preserved(self) -> None:
        assert timedelta_decimal_seconds(timedelta(microseconds=1)) == Decimal("0.000001")

    def test_a_zero_duration_is_exactly_zero(self) -> None:
        assert timedelta_decimal_seconds(timedelta(0)) == Decimal(0)


class TestPlannedDuration:
    def test_it_comes_from_the_planned_dates(self) -> None:
        assert planned_duration(at(8), at(18)) == timedelta(hours=10)

    @pytest.mark.parametrize(
        ("start", "end"),
        [(None, at(18)), (at(8), None), (None, None)],
    )
    def test_a_missing_bound_makes_it_unknown(
        self, start: datetime | None, end: datetime | None
    ) -> None:
        assert planned_duration(start, end) is None

    def test_a_zero_length_plan_is_not_a_divisor(self) -> None:
        # None, not zero: it would be a divide-by-zero, and substituting one
        # second to keep the arithmetic alive would fabricate a percentage.
        assert planned_duration(at(8), at(8)) is None

    def test_an_inverted_plan_is_not_absolute_valued(self) -> None:
        assert planned_duration(at(18), at(8)) is None


class TestActualDuration:
    def test_it_is_the_span_between_the_actual_timestamps(self) -> None:
        assert actual_duration(at(8), at(16)) == timedelta(hours=8)

    def test_an_exactly_instant_activity_is_zero_not_null(self) -> None:
        # The source said start == end. Zero is a measurement; NULL would
        # claim the duration is unknown.
        assert actual_duration(at(8), at(8)) == timedelta(0)

    def test_an_end_before_start_is_not_clamped_to_zero(self) -> None:
        assert actual_duration(at(16), at(8)) is None


class TestPercentages:
    def test_an_early_finish_reports_unused_time(self) -> None:
        unused, exceeded = percentage_difference(
            planned=timedelta(hours=10), actual=timedelta(hours=8)
        )
        assert unused == Decimal("20.000")
        assert exceeded == Decimal("0.000")

    def test_an_exact_match_is_zero_on_both_sides(self) -> None:
        unused, exceeded = percentage_difference(
            planned=timedelta(hours=4), actual=timedelta(hours=4)
        )
        assert (unused, exceeded) == (Decimal("0.000"), Decimal("0.000"))

    def test_an_overrun_reports_exceeded_time(self) -> None:
        unused, exceeded = percentage_difference(
            planned=timedelta(hours=4), actual=timedelta(hours=6)
        )
        assert unused == Decimal("0.000")
        assert exceeded == Decimal("50.000")

    def test_an_overrun_beyond_double_is_not_capped_at_one_hundred(self) -> None:
        """Three times the plan is 200% exceeded, not 100%.

        Capping would make every serious overrun look identical, which is
        precisely the signal the metric exists to carry.
        """
        _, exceeded = percentage_difference(planned=timedelta(hours=1), actual=timedelta(hours=3))
        assert exceeded == Decimal("200.000")

    def test_a_very_large_overrun_is_still_reported(self) -> None:
        _, exceeded = percentage_difference(planned=timedelta(minutes=15), actual=timedelta(days=2))
        assert exceeded == Decimal("19100.000")

    def test_only_one_side_is_ever_non_zero(self) -> None:
        for planned, actual in (
            (timedelta(hours=10), timedelta(hours=8)),
            (timedelta(hours=4), timedelta(hours=6)),
            (timedelta(hours=4), timedelta(hours=4)),
        ):
            unused, exceeded = percentage_difference(planned=planned, actual=actual)
            assert unused == 0 or exceeded == 0

    def test_a_zero_planned_duration_is_not_computable(self) -> None:
        assert percentage_difference(planned=timedelta(0), actual=timedelta(hours=1)) is None


class TestRoundingPolicy:
    """One documented policy: quantum 0.001, ROUND_HALF_UP."""

    def test_the_third_decimal_place_is_kept(self) -> None:
        # 1 hour planned, 1h00m01s actual -> 100/3600 % = 0.0277...%
        _, exceeded = percentage_difference(
            planned=timedelta(hours=1), actual=timedelta(hours=1, seconds=1)
        )
        assert exceeded == Decimal("0.028")

    def test_a_half_at_the_quantum_rounds_up(self) -> None:
        # planned 200000s, actual 200001s -> 0.0005 % exactly.
        _, exceeded = percentage_difference(
            planned=timedelta(seconds=200_000), actual=timedelta(seconds=200_001)
        )
        assert exceeded == Decimal("0.001")

    def test_a_repeating_fraction_is_deterministic(self) -> None:
        # 1/3 of the plan unused -> 33.333...%
        unused, _ = percentage_difference(planned=timedelta(hours=3), actual=timedelta(hours=2))
        assert unused == Decimal("33.333")

    def test_the_same_input_always_gives_the_same_output(self) -> None:
        results = {
            percentage_difference(planned=timedelta(hours=7), actual=timedelta(hours=3))
            for _ in range(50)
        }
        assert len(results) == 1

    def test_every_result_carries_the_full_scale(self) -> None:
        unused, exceeded = percentage_difference(
            planned=timedelta(hours=10), actual=timedelta(hours=8)
        )
        assert str(unused) == "20.000"
        assert str(exceeded) == "0.000"


class TestDelay:
    def test_finishing_late_reports_the_overrun(self) -> None:
        assert delay(at(14), at(12)) == timedelta(hours=2)

    def test_finishing_exactly_on_time_is_zero(self) -> None:
        assert delay(at(12), at(12)) == timedelta(0)

    def test_finishing_early_is_zero_not_negative(self) -> None:
        # "How late did it finish" has a floor. A negative delay would make
        # any average of it meaningless.
        assert delay(at(10), at(12)) == timedelta(0)

    @pytest.mark.parametrize(
        ("actual_end", "planned_end"),
        [(None, at(12)), (at(12), None), (None, None)],
    )
    def test_a_missing_bound_makes_it_unknown(
        self, actual_end: datetime | None, planned_end: datetime | None
    ) -> None:
        assert delay(actual_end, planned_end) is None

    def test_delay_is_independent_of_the_duration_percentage(self) -> None:
        """Started early, ran long, still finished on time.

        planned 10:00-20:00, actual 08:00-19:00: 11 hours against a 10-hour
        plan is 10% exceeded, yet it finished an hour before the planned end.
        """
        result = derive_change_timing(
            change(
                planned_start=at(10),
                planned_end=at(20),
                transitions=(transition(-1, at(8)), transition(3, at(19))),
            ),
            SEMANTICS,
        )
        assert result.duration_actual == timedelta(hours=11)
        assert result.exceeded_percent == Decimal("10.000")
        assert result.duration_delay == timedelta(0)


class TestTransitionOrdering:
    def test_replay_follows_the_source_timestamp(self) -> None:
        ordered = order_transitions(
            [transition(3, at(16)), transition(-1, at(8)), transition(-1, at(12))]
        )
        assert [t.source_sys_updated_on for t in ordered] == [at(8), at(12), at(16)]

    def test_the_row_id_breaks_a_tie_deterministically(self) -> None:
        # Two transitions in the same source second must still replay in a
        # fixed order, or the projection would depend on fetch order.
        ordered = order_transitions(
            [transition(3, at(12), row_id=9), transition(-1, at(12), row_id=4)]
        )
        assert [t.row_id for t in ordered] == [4, 9]

    def test_observed_at_plays_no_part(self) -> None:
        """A backlog processed out of order must not reorder history.

        The input carries no `observed_at` at all, which is the structural
        guarantee: a field that is not passed in cannot be used by accident.
        """
        assert not hasattr(transition(-1, at(8)), "observed_at")


class TestHistoryReplay:
    def test_an_implement_transition_sets_the_actual_start(self) -> None:
        result = derive_change_timing(
            change(planned_start=at(8), planned_end=at(18), transitions=(transition(-1, at(9)),)),
            SEMANTICS,
        )
        assert result.date_start_actual == at(9)
        assert result.date_end_actual is None
        assert result.duration_actual is None
        assert result.unused_percent is None
        assert result.exceeded_percent is None
        assert result.duration_delay is None

    def test_a_closed_transition_sets_the_actual_end(self) -> None:
        result = derive_change_timing(
            change(
                planned_start=at(8),
                planned_end=at(18),
                transitions=(transition(-1, at(8)), transition(3, at(16))),
            ),
            SEMANTICS,
        )
        assert result.date_start_actual == at(8)
        assert result.date_end_actual == at(16)
        assert result.duration_actual == timedelta(hours=8)
        assert result.unused_percent == Decimal("20.000")
        assert result.exceeded_percent == Decimal("0.000")
        assert result.duration_delay == timedelta(0)

    def test_a_close_without_an_observed_implement_falls_back_to_the_plan(self) -> None:
        """The single documented fallback.

        Not work_start, not sys_created_on, not the close timestamp - each
        would be a different, unstated claim about when work began.
        """
        result = derive_change_timing(
            change(planned_start=at(8), planned_end=at(18), transitions=(transition(3, at(16)),)),
            SEMANTICS,
        )
        assert result.date_start_actual == at(8)
        assert result.date_end_actual == at(16)
        assert result.duration_actual == timedelta(hours=8)

    def test_a_close_with_no_plan_leaves_the_start_unknown(self) -> None:
        result = derive_change_timing(
            change(planned_start=None, planned_end=at(18), transitions=(transition(3, at(20)),)),
            SEMANTICS,
        )
        assert result.date_start_actual is None
        assert result.date_end_actual == at(20)
        assert result.duration_actual is None
        assert result.unused_percent is None
        assert result.exceeded_percent is None
        # Delay only needs the actual end and the planned end.
        assert result.duration_delay == timedelta(hours=2)

    def test_no_history_derives_nothing(self) -> None:
        """The correctness rule the historical import depends on.

        Most imported changes have no observed history. Inferring their
        timing from the current state would put a confident, wrong close
        timestamp on a year of records.
        """
        result = derive_change_timing(change(planned_start=at(8), planned_end=at(18)), SEMANTICS)
        assert all(value is None for value in result.as_columns().values())
        # Not computable, and the reason says why - the two are reported as
        # separate dimensions from whether anything was written.
        assert result.status == PROJECTION_NOT_COMPUTABLE
        assert result.status_reason == REASON_NO_OBSERVED_HISTORY

    def test_unrelated_states_carry_no_timing_rule(self) -> None:
        result = derive_change_timing(
            change(
                planned_start=at(8),
                planned_end=at(18),
                transitions=(transition(SCHEDULED, at(9)), transition(REVIEW, at(10))),
            ),
            SEMANTICS,
        )
        assert result.date_start_actual is None
        assert result.date_end_actual is None

    def test_cancelling_does_not_end_the_activity(self) -> None:
        # The project defines no automatic actual-end for Canceled, and
        # inventing one would put a fabricated end on every abandoned change.
        result = derive_change_timing(
            change(
                planned_start=at(8),
                planned_end=at(18),
                transitions=(transition(-1, at(9)), transition(4, at(10))),
            ),
            SEMANTICS,
        )
        assert result.date_start_actual == at(9)
        assert result.date_end_actual is None


class TestReopen:
    IMPLEMENTED = at(8)
    CLOSED = at(16)
    REOPENED = at(18)
    RECLOSED = at(20)

    def _replay(self, *transitions: ObservedTransition):
        return derive_change_timing(
            change(planned_start=at(8), planned_end=at(18), transitions=transitions),
            SEMANTICS,
        )

    def test_a_reopen_keeps_the_original_start(self) -> None:
        """The project says clear the end, not replace the start.

        Actual start means when work first began. Moving it to the reopen
        would erase the fact that the change ran earlier at all.
        """
        result = self._replay(
            transition(-1, self.IMPLEMENTED),
            transition(3, self.CLOSED),
            transition(-1, self.REOPENED),
        )
        assert result.date_start_actual == self.IMPLEMENTED

    def test_a_reopen_clears_the_previous_end(self) -> None:
        result = self._replay(
            transition(-1, self.IMPLEMENTED),
            transition(3, self.CLOSED),
            transition(-1, self.REOPENED),
        )
        assert result.date_end_actual is None

    def test_every_end_dependent_metric_becomes_unknown_again(self) -> None:
        # Retaining the previous closure's duration and percentages would
        # report a finished activity that is currently running.
        result = self._replay(
            transition(-1, self.IMPLEMENTED),
            transition(3, self.CLOSED),
            transition(-1, self.REOPENED),
        )
        assert result.duration_actual is None
        assert result.unused_percent is None
        assert result.exceeded_percent is None
        assert result.duration_delay is None

    def test_closing_again_measures_from_the_original_start(self) -> None:
        result = self._replay(
            transition(-1, self.IMPLEMENTED),
            transition(3, self.CLOSED),
            transition(-1, self.REOPENED),
            transition(3, self.RECLOSED),
        )
        assert result.date_start_actual == self.IMPLEMENTED
        assert result.date_end_actual == self.RECLOSED
        assert result.duration_actual == self.RECLOSED - self.IMPLEMENTED


class TestAnomalies:
    def test_an_end_before_the_start_is_reported_not_clamped(self) -> None:
        """Fallback start after an observed close.

        Planned start 20:00, closed at 16:00. Clamping to a zero-length
        activity would hide inconsistent source data.
        """
        result = derive_change_timing(
            change(planned_start=at(20), planned_end=at(22), transitions=(transition(3, at(16)),)),
            SEMANTICS,
        )
        assert result.date_start_actual == at(20)
        assert result.date_end_actual == at(16)
        assert result.duration_actual is None
        assert result.unused_percent is None
        assert REASON_ACTUAL_END_BEFORE_START in result.warnings

    def test_an_inverted_plan_is_flagged(self) -> None:
        result = derive_change_timing(
            change(
                planned_start=at(18),
                planned_end=at(8),
                transitions=(transition(-1, at(9)), transition(3, at(10))),
            ),
            SEMANTICS,
        )
        assert result.duration_actual == timedelta(hours=1)
        assert result.unused_percent is None
        assert REASON_PLANNED_END_NOT_AFTER_START in result.warnings

    def test_a_ratio_beyond_the_column_is_dropped_not_truncated(self) -> None:
        """Never silently truncated, never clamped to 100.

        A sub-second plan against a multi-day actual exceeds even
        NUMERIC(12,3). The value is dropped with a reason code so one
        pathological row cannot fail a whole sync page.
        """
        result = derive_change_timing(
            change(
                planned_start=at(8),
                planned_end=at(8) + timedelta(microseconds=1),
                transitions=(transition(-1, at(8)), transition(3, at(8) + timedelta(days=2))),
            ),
            SEMANTICS,
        )
        assert result.duration_actual == timedelta(days=2)
        assert result.exceeded_percent is None
        assert REASON_PERCENT_OUT_OF_RANGE in result.warnings

    def test_a_warning_carries_only_a_stable_reason_code(self) -> None:
        result = derive_change_timing(
            change(planned_start=at(20), planned_end=at(22), transitions=(transition(3, at(16)),)),
            SEMANTICS,
        )
        assert all(isinstance(reason, str) and " " not in reason for reason in result.warnings)


class TestDeterminism:
    def test_repeated_derivation_is_byte_identical(self) -> None:
        """Nothing depends on the clock or on call order."""
        subject = change(
            planned_start=at(8),
            planned_end=at(18),
            transitions=(transition(-1, at(9)), transition(3, at(17))),
        )
        results = [derive_change_timing(subject, SEMANTICS) for _ in range(25)]
        assert all(result == results[0] for result in results)

    def test_the_source_duration_field_is_not_an_input(self) -> None:
        """`calendar_duration` cannot influence a result: it is not passed in.

        Structural rather than behavioural - a field absent from the input
        type cannot be reached by any formula.
        """
        assert not hasattr(change(), "calendar_duration")
        assert not hasattr(change(), "work_start")
        assert not hasattr(change(), "work_end")
        assert not hasattr(change(), "state")


class TestProjectionStatus:
    """Whether the timing could be derived - a dimension of its own.

    Independent of whether anything was written. The historical import makes
    that distinction load-bearing: every one of its rows is `unchanged` and
    `not_computable` at the same time, and reporting only the first reads as
    "everything is up to date".
    """

    def test_a_complete_window_is_computable(self) -> None:
        result = derive_change_timing(
            change(
                planned_start=at(8),
                planned_end=at(18),
                transitions=(transition(-1, at(8)), transition(3, at(16))),
            ),
            SEMANTICS,
        )
        assert result.status == PROJECTION_COMPUTABLE
        assert result.status_reason is None
        assert result.computable is True

    def test_no_history_is_not_computable(self) -> None:
        result = derive_change_timing(change(planned_start=at(8), planned_end=at(18)), SEMANTICS)
        assert result.status == PROJECTION_NOT_COMPUTABLE
        assert result.status_reason == REASON_NO_OBSERVED_HISTORY

    def test_history_without_a_timing_state_is_also_not_computable(self) -> None:
        # Transitions exist, but none of them was Implement or Closed, so
        # nothing about the execution window was established.
        result = derive_change_timing(
            change(
                planned_start=at(8),
                planned_end=at(18),
                transitions=(transition(SCHEDULED, at(7)), transition(REVIEW, at(9))),
            ),
            SEMANTICS,
        )
        assert result.status == PROJECTION_NOT_COMPUTABLE
        assert result.status_reason == REASON_NO_OBSERVED_HISTORY

    def test_a_running_activity_is_awaiting_close(self) -> None:
        # Distinct from `no_observed_history`: this one resolves itself when
        # the change closes, so it needs no operator action.
        result = derive_change_timing(
            change(planned_start=at(8), planned_end=at(18), transitions=(transition(-1, at(8)),)),
            SEMANTICS,
        )
        assert result.date_start_actual == at(8)
        assert result.status == PROJECTION_NOT_COMPUTABLE
        assert result.status_reason == REASON_AWAITING_CLOSE

    def test_a_reopened_activity_is_awaiting_close_again(self) -> None:
        result = derive_change_timing(
            change(
                planned_start=at(8),
                planned_end=at(18),
                transitions=(
                    transition(-1, at(8)),
                    transition(3, at(16)),
                    transition(-1, at(19)),
                ),
            ),
            SEMANTICS,
        )
        assert result.status == PROJECTION_NOT_COMPUTABLE
        assert result.status_reason == REASON_AWAITING_CLOSE

    def test_a_close_with_no_derivable_start_names_the_missing_source_value(self) -> None:
        # Closed observed, no Implement transition, and no planned start to
        # fall back on: the source simply does not say when work began.
        result = derive_change_timing(
            change(planned_start=None, planned_end=at(18), transitions=(transition(3, at(20)),)),
            SEMANTICS,
        )
        assert result.date_end_actual == at(20)
        assert result.status == PROJECTION_NOT_COMPUTABLE
        assert result.status_reason == REASON_NO_ACTUAL_START

    def test_contradictory_timestamps_are_invalid_not_merely_incomplete(self) -> None:
        # This one is a data-quality problem worth an operator's attention,
        # unlike a change that simply has not closed yet.
        result = derive_change_timing(
            change(planned_start=at(20), planned_end=at(22), transitions=(transition(3, at(16)),)),
            SEMANTICS,
        )
        assert result.status == PROJECTION_INVALID
        assert result.status_reason == REASON_ACTUAL_END_BEFORE_START

    def test_an_inverted_plan_with_a_real_window_is_invalid(self) -> None:
        result = derive_change_timing(
            change(
                planned_start=at(18),
                planned_end=at(8),
                transitions=(transition(-1, at(9)), transition(3, at(10))),
            ),
            SEMANTICS,
        )
        assert result.status == PROJECTION_INVALID
        assert result.status_reason == REASON_PLANNED_END_NOT_AFTER_START

    def test_an_unrepresentable_ratio_is_invalid(self) -> None:
        result = derive_change_timing(
            change(
                planned_start=at(8),
                planned_end=at(8) + timedelta(microseconds=1),
                transitions=(transition(-1, at(8)), transition(3, at(8) + timedelta(days=2))),
            ),
            SEMANTICS,
        )
        assert result.status == PROJECTION_INVALID
        assert result.status_reason == REASON_PERCENT_OUT_OF_RANGE

    def test_a_plan_anomaly_without_history_stays_not_computable(self) -> None:
        """The window is examined before anomalies, deliberately.

        With no observed history nothing was derived, so there is no derived
        value to contradict itself. An inverted plan on such a row is a
        source data-quality note - still recorded in `warnings` - not a
        failed projection.
        """
        result = derive_change_timing(change(planned_start=at(18), planned_end=at(8)), SEMANTICS)
        assert result.status == PROJECTION_NOT_COMPUTABLE
        assert result.status_reason == REASON_NO_OBSERVED_HISTORY
        assert REASON_PLANNED_END_NOT_AFTER_START in result.warnings

    def test_every_status_is_one_of_the_three(self) -> None:
        subjects = [
            change(),
            change(planned_start=at(8), planned_end=at(18)),
            change(transitions=(transition(-1, at(8)),)),
            change(transitions=(transition(-1, at(8)), transition(3, at(16)))),
            change(planned_start=at(8), planned_end=at(18), transitions=(transition(3, at(4)),)),
        ]
        statuses = {derive_change_timing(s, SEMANTICS).status for s in subjects}
        assert statuses <= {
            PROJECTION_COMPUTABLE,
            PROJECTION_NOT_COMPUTABLE,
            PROJECTION_INVALID,
        }
