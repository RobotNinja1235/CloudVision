"""Outages and recoveries from a line's observation history.

Pure. The input is not every observation - that would grow without bound - but
the *events* of one line's history inside a range: each observation whose status
differs from the one before it, or that follows a gap, plus the first and last
observation in the range. Each event carries the observation before it, so the
walker knows both what changed and how certain the change is.

It also takes the **carried-in** sample: the line's last observation before the
range, if that observation is recent enough to still describe the range's first
instant. A line that was down going into the range was in an outage *during* the
range, whatever the first in-range observation says - including a recovery. An
outage must not vanish because the chosen window happens to begin mid-outage.

The rules, which are about evidence rather than about networking:

* ``UP -> DOWN`` with no gap is a **confirmed** outage start. The failure
  happened after the UP observation and by the DOWN one, and both bounds are
  reported.
* ``DOWN`` after a gap, after ``UNKNOWN``, or as the first thing ever seen is an
  outage whose start is **not** confirmed: the line was observed down, and when
  it went down is not known.
* Down going into the range is an outage that **started before the range**.
* ``DOWN -> DOWN`` is the same outage. Repeated failures are not repeated
  outages; a gap between two DOWN observations is counted, not split.
* ``DOWN -> UP`` with no gap is a **confirmed** recovery.
* ``DOWN`` followed by ``UNKNOWN`` or by a gap ends what can be said: the outage
  is closed as *evidence lost*, with no recovery time.
* A gap is never downtime. Only observed DOWN is.

**Duration** is reported only when it is actually known: both ends confirmed and
no gap inside. Then it is a pair of bounds, because the truth lies between the
observations that bracket each end. An outage with a gap inside it has no
duration at all - the line may have recovered and failed again unseen, so even
its "at least" would count unobserved time as downtime.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime

from app.services.dci import contract

END_RECOVERED = "recovered"
END_EVIDENCE_LOST = "evidence_lost"
END_DOWN_AT_RANGE_END = "down_at_range_end"


@dataclass(frozen=True)
class Event:
    observed_at: datetime
    status: str
    prev_observed_at: datetime | None
    prev_status: str | None


@dataclass(frozen=True)
class Sample:
    observed_at: datetime
    status: str


@dataclass
class Outage:
    #: None when the line was already down before the range began.
    started_at: datetime | None
    start_not_before: datetime | None
    start_confirmed: bool
    started_before_range: bool
    last_down_observed_at: datetime
    recovered_at: datetime | None = None
    recovery_not_before: datetime | None = None
    recovery_confirmed: bool = False
    end: str = END_DOWN_AT_RANGE_END
    evidence_gaps: int = 0

    @property
    def duration_bounds_seconds(self) -> tuple[float, float] | None:
        """``(at least, at most)`` - only when the outage was watched throughout."""
        if not (self.start_confirmed and self.recovery_confirmed) or self.evidence_gaps:
            return None
        assert self.started_at and self.start_not_before
        assert self.recovered_at and self.recovery_not_before
        least = (self.recovery_not_before - self.started_at).total_seconds()
        most = (self.recovered_at - self.start_not_before).total_seconds()
        return (max(least, 0.0), most)


def derive_outages(
    events: Sequence[Event],
    *,
    gap_seconds: int,
    range_start: datetime,
    range_end: datetime,
    carried_in: Sample | None = None,
) -> list[Outage]:
    outages: list[Outage] = []
    current: Outage | None = None
    last_seen: datetime | None = None

    if (
        carried_in is not None
        and carried_in.status == contract.STATUS_DOWN
        and carried_in.observed_at < range_start
        and (range_start - carried_in.observed_at).total_seconds() <= gap_seconds
    ):
        current = Outage(
            started_at=None,
            start_not_before=None,
            start_confirmed=False,
            started_before_range=True,
            last_down_observed_at=carried_in.observed_at,
        )
        outages.append(current)
        last_seen = carried_in.observed_at

    for event in sorted(events, key=lambda item: item.observed_at):
        gap = (
            event.prev_observed_at is None
            or (event.observed_at - event.prev_observed_at).total_seconds() > gap_seconds
        )
        last_seen = event.observed_at
        if event.status == contract.STATUS_DOWN:
            if current is None:
                confirmed = not gap and event.prev_status == contract.STATUS_UP
                current = Outage(
                    started_at=event.observed_at,
                    start_not_before=event.prev_observed_at if confirmed else None,
                    start_confirmed=confirmed,
                    started_before_range=False,
                    last_down_observed_at=event.observed_at,
                )
                outages.append(current)
            else:
                if gap:
                    current.evidence_gaps += 1
                current.last_down_observed_at = event.observed_at
            continue

        if current is None:
            continue
        if event.prev_status == contract.STATUS_DOWN and event.prev_observed_at is not None:
            current.last_down_observed_at = max(
                current.last_down_observed_at, event.prev_observed_at
            )
        if (
            event.status == contract.STATUS_UP
            and not gap
            and event.prev_status == (contract.STATUS_DOWN)
        ):
            current.recovered_at = event.observed_at
            current.recovery_not_before = event.prev_observed_at
            current.recovery_confirmed = True
            current.end = END_RECOVERED
        else:
            current.end = END_EVIDENCE_LOST
        current = None

    if current is not None:
        # Still down at the last observation. If that observation is too old
        # to describe the end of the range, what is known ends there.
        reference = last_seen or current.last_down_observed_at
        if (range_end - reference).total_seconds() > gap_seconds:
            current.end = END_EVIDENCE_LOST
        else:
            current.end = END_DOWN_AT_RANGE_END
    return outages


__all__ = [
    "END_DOWN_AT_RANGE_END",
    "END_EVIDENCE_LOST",
    "END_RECOVERED",
    "Event",
    "Outage",
    "Sample",
    "derive_outages",
]
