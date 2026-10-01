"""Outages come from observed transitions, and uncertainty is reported, not hidden."""

from __future__ import annotations

from datetime import datetime, timedelta

from app.services.dci.outages import (
    END_DOWN_AT_RANGE_END,
    END_EVIDENCE_LOST,
    END_RECOVERED,
    Event,
    Outage,
    Sample,
    derive_outages,
)
from tests.services.dci.builders import T0

GAP = 900


def at(minutes: int) -> datetime:
    return T0 + timedelta(minutes=minutes)


def event(minute: int, status: str, prev_minute: int | None, prev: str | None) -> Event:
    return Event(
        observed_at=at(minute),
        status=status,
        prev_observed_at=at(prev_minute) if prev_minute is not None else None,
        prev_status=prev,
    )


def derive(
    events: list[Event], *, start: int = 0, end: int = 60, carried: Sample | None = None
) -> list[Outage]:
    return derive_outages(
        events, gap_seconds=GAP, range_start=at(start), range_end=at(end), carried_in=carried
    )


class TestStarts:
    def test_up_down_up_is_one_confirmed_outage_with_bounded_duration(self) -> None:
        events = [
            event(0, "UP", None, None),
            event(10, "DOWN", 5, "UP"),
            event(30, "UP", 25, "DOWN"),
        ]
        [outage] = derive(events)

        assert outage.start_confirmed and outage.recovery_confirmed
        assert (outage.start_not_before, outage.started_at) == (at(5), at(10))
        assert (outage.recovery_not_before, outage.recovered_at) == (at(25), at(30))
        assert outage.end == END_RECOVERED
        # Down from somewhere in (5, 10] until somewhere in (25, 30].
        assert outage.duration_bounds_seconds == (15 * 60, 25 * 60)

    def test_down_after_a_gap_has_no_confirmed_start(self) -> None:
        [outage] = derive([event(40, "DOWN", 0, "UP")], end=45)

        assert outage.started_at == at(40)
        assert not outage.start_confirmed
        assert outage.start_not_before is None
        assert outage.duration_bounds_seconds is None

    def test_down_after_unknown_has_no_confirmed_start(self) -> None:
        [outage] = derive([event(10, "DOWN", 5, "UNKNOWN")], end=15)
        assert not outage.start_confirmed

    def test_a_line_that_never_went_down_has_no_outage(self) -> None:
        events = [event(0, "UP", None, None), event(30, "UNKNOWN", 25, "UP")]
        assert derive(events) == []


class TestOneOutageNotMany:
    def test_repeated_down_is_not_a_second_outage(self) -> None:
        events = [
            event(10, "DOWN", 5, "UP"),
            # A down after a gap: evidence was lost in between, but it is not a
            # new outage.
            event(50, "DOWN", 20, "DOWN"),
            event(55, "UP", 50, "DOWN"),
        ]
        outages = derive(events)

        assert len(outages) == 1
        assert outages[0].evidence_gaps == 1

    def test_a_gap_inside_an_outage_is_never_counted_as_downtime(self) -> None:
        """CV-19-004. Both ends are confirmed, but the middle was not watched:
        the line may have recovered and failed again unseen, so no duration -
        not even an "at least" - may be claimed."""
        events = [
            event(10, "DOWN", 5, "UP"),
            event(50, "DOWN", 20, "DOWN"),
            event(55, "UP", 50, "DOWN"),
        ]
        [outage] = derive(events)

        assert outage.start_confirmed and outage.recovery_confirmed
        assert outage.evidence_gaps == 1
        assert outage.duration_bounds_seconds is None

    def test_without_a_gap_the_same_outage_keeps_its_duration(self) -> None:
        events = [event(10, "DOWN", 5, "UP"), event(20, "UP", 15, "DOWN")]
        [outage] = derive(events)

        assert outage.duration_bounds_seconds == (5 * 60, 15 * 60)


class TestEnds:
    def test_down_then_unknown_ends_what_can_be_said(self) -> None:
        events = [event(10, "DOWN", 5, "UP"), event(20, "UNKNOWN", 15, "DOWN")]
        [outage] = derive(events)

        assert outage.end == END_EVIDENCE_LOST
        assert outage.recovered_at is None
        assert outage.last_down_observed_at == at(15)
        assert outage.duration_bounds_seconds is None

    def test_up_after_a_gap_is_not_a_confirmed_recovery(self) -> None:
        events = [event(10, "DOWN", 5, "UP"), event(60, "UP", 30, "DOWN")]
        [outage] = derive(events, end=90)

        assert not outage.recovery_confirmed
        assert outage.recovered_at is None
        assert outage.end == END_EVIDENCE_LOST
        assert outage.last_down_observed_at == at(30)

    def test_still_down_at_the_end_of_the_range(self) -> None:
        events = [event(10, "DOWN", 5, "UP"), event(58, "DOWN", 53, "DOWN")]
        [outage] = derive(events)

        assert outage.end == END_DOWN_AT_RANGE_END
        assert outage.recovered_at is None

    def test_evidence_that_stops_long_before_the_range_end_is_not_ongoing_downtime(
        self,
    ) -> None:
        [outage] = derive([event(10, "DOWN", 5, "UP")], end=600)
        assert outage.end == END_EVIDENCE_LOST


class TestCarriedIntoTheRange:
    """CV-19-005: an outage must not vanish because the window begins mid-outage."""

    def test_down_before_the_range_and_recovered_inside_it(self) -> None:
        [outage] = derive([event(5, "UP", -5, "DOWN")], carried=Sample(at(-5), "DOWN"))

        assert outage.started_before_range
        assert outage.started_at is None
        assert not outage.start_confirmed
        assert outage.recovery_confirmed
        assert (outage.recovery_not_before, outage.recovered_at) == (at(-5), at(5))
        assert outage.end == END_RECOVERED
        # The start is not known, so neither is the duration.
        assert outage.duration_bounds_seconds is None

    def test_down_before_the_range_then_unknown_inside_it(self) -> None:
        [outage] = derive([event(5, "UNKNOWN", -5, "DOWN")], carried=Sample(at(-5), "DOWN"))

        assert outage.started_before_range
        assert outage.end == END_EVIDENCE_LOST

    def test_down_before_the_range_with_no_observation_inside_it(self) -> None:
        [outage] = derive([], end=10, carried=Sample(at(-5), "DOWN"))

        assert outage.started_before_range
        assert outage.last_down_observed_at == at(-5)
        # Five minutes before the start still describes a ten-minute range.
        assert outage.end == END_DOWN_AT_RANGE_END

    def test_a_carried_in_down_whose_evidence_runs_out_is_evidence_lost(self) -> None:
        [outage] = derive([], end=60, carried=Sample(at(-5), "DOWN"))
        assert outage.end == END_EVIDENCE_LOST

    def test_down_throughout_is_one_outage(self) -> None:
        events = [event(58, "DOWN", 53, "DOWN")]
        [outage] = derive(events, carried=Sample(at(-5), "DOWN"))

        assert outage.started_before_range
        assert outage.evidence_gaps == 0
        assert outage.end == END_DOWN_AT_RANGE_END

    def test_a_predecessor_older_than_the_threshold_says_nothing(self) -> None:
        stale = Sample(at(-16), "DOWN")
        assert derive([event(5, "UP", None, None)], carried=stale) == []

    def test_exactly_at_the_threshold_still_counts(self) -> None:
        edge = Sample(at(-15), "DOWN")
        [outage] = derive([event(5, "UP", -15, "DOWN")], carried=edge)
        assert outage.started_before_range

    def test_up_going_in_and_down_inside_is_a_new_outage(self) -> None:
        [outage] = derive([event(5, "DOWN", -5, "UP")], carried=Sample(at(-5), "UP"))

        assert not outage.started_before_range
        assert outage.start_confirmed
        assert outage.started_at == at(5)
