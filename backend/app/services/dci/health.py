"""Line, family and pair state - the one implementation of the health rule.

Phase 20 renders these states; it never recomputes them. Pure functions over
explicit inputs, including the clock.

**A line's effective state** is its latest reported status only while that
report is fresh *and* the latest accepted inventory still lists the line. An UP
reported an hour ago is not a statement about now, so a report older than the
freshness threshold makes the line ``UNKNOWN`` - never UP, and never DOWN
either, because "we have not heard" is not "it failed". The same holds for a
line the source stopped listing: it is kept through the absence grace period so
a flicker does not decommission it, but its last sample - however recent - was
not part of the answer the source just gave, so it is not current.

**A family** (DATA or OOB within one pair):

========  =======================================================
ABSENT    the pair has no line of this family - not a failure
UNKNOWN   some present line has no trustworthy current state
UP        every line fresh and UP
DOWN      every line fresh and DOWN
AT_RISK   fresh evidence, some lines DOWN, exactly one still UP
PARTIAL   fresh evidence, some lines DOWN, at least two still UP
========  =======================================================

**Lines are redundant, so how bad a failure is depends on how many are left.**
The circuits of one family between two sites back each other up, and they
rarely fail - so a failure is a rare event and its danger is the number of
*other* lines of the same kind that are still up. Two or more left: the
redundancy has absorbed it (``PARTIAL``). One left: the next failure is an
outage (``AT_RISK``). None: it is one (``DOWN``).

**A pair**, by precedence:

1. ``CRITICAL`` - a present family is completely DOWN. Every member of it is
   freshly confirmed down, so an unrelated gap elsewhere cannot soften it.
2. ``AT_RISK`` - otherwise, a present family has exactly one line left. Every
   member of it is fresh, so an unrelated gap elsewhere cannot soften this
   either - a confirmed danger is not made smaller by something we cannot see.
3. ``UNKNOWN`` - otherwise, some present family cannot be classified.
4. ``PARTIAL`` - otherwise, some present family is mixed.
5. ``HEALTHY`` - every present family is UP.

A pair with neither family has no lines and therefore does not exist; asking
for its state is an error, not a fifth state.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime

from app.services.dci import contract


@dataclass(frozen=True)
class LineState:
    state: str
    reported: str | None
    observed_at: datetime | None
    age_seconds: float | None
    is_stale: bool
    #: Why the state is UNKNOWN; None when it is UP or DOWN.
    unknown_reason: str | None


def effective_line_state(
    reported: str | None,
    observed_at: datetime | None,
    *,
    now: datetime,
    freshness_seconds: int,
    listed: bool = True,
) -> LineState:
    """``listed`` - whether the latest accepted inventory contained the line."""
    if reported is None or observed_at is None:
        return LineState(
            contract.STATUS_UNKNOWN, None, None, None, False, contract.UNKNOWN_NO_OBSERVATION
        )
    age = (now - observed_at).total_seconds()
    if not listed:
        return LineState(
            contract.STATUS_UNKNOWN,
            reported,
            observed_at,
            age,
            age > freshness_seconds,
            contract.UNKNOWN_MISSING,
        )
    # Exactly at the threshold is still fresh; one tick past it is not.
    if age > freshness_seconds:
        return LineState(
            contract.STATUS_UNKNOWN, reported, observed_at, age, True, contract.UNKNOWN_STALE
        )
    if reported == contract.STATUS_UNKNOWN:
        return LineState(
            contract.STATUS_UNKNOWN, reported, observed_at, age, False, contract.UNKNOWN_REPORTED
        )
    return LineState(reported, reported, observed_at, age, False, None)


def family_state(states: Sequence[str]) -> str:
    """The state of one family from its lines' effective states."""
    if not states:
        return contract.FAMILY_ABSENT
    if any(state == contract.STATUS_UNKNOWN for state in states):
        return contract.FAMILY_UNKNOWN
    if all(state == contract.STATUS_UP for state in states):
        return contract.FAMILY_UP
    if all(state == contract.STATUS_DOWN for state in states):
        return contract.FAMILY_DOWN
    # Mixed, and every line fresh: how many are still up is the whole question.
    if states.count(contract.STATUS_UP) == 1:
        return contract.FAMILY_AT_RISK
    return contract.FAMILY_PARTIAL


def pair_state(data: str, oob: str) -> tuple[str, str]:
    """``(state, reason)`` for a pair from its two family states."""
    present = {
        family: state
        for family, state in ((contract.FAMILY_DATA, data), (contract.FAMILY_OOB, oob))
        if state != contract.FAMILY_ABSENT
    }
    if not present:
        raise ValueError("a pair with no lines does not exist and has no state")

    down = [family for family, state in present.items() if state == contract.FAMILY_DOWN]
    if len(down) == 2:
        return contract.PAIR_CRITICAL, contract.REASON_ALL_FAMILIES_DOWN
    if down == [contract.FAMILY_DATA]:
        return contract.PAIR_CRITICAL, contract.REASON_DATA_FAMILY_DOWN
    if down == [contract.FAMILY_OOB]:
        return contract.PAIR_CRITICAL, contract.REASON_OOB_FAMILY_DOWN

    at_risk = [family for family, state in present.items() if state == contract.FAMILY_AT_RISK]
    if len(at_risk) == 2:
        return contract.PAIR_AT_RISK, contract.REASON_ALL_FAMILIES_LAST_LINE
    if at_risk == [contract.FAMILY_DATA]:
        return contract.PAIR_AT_RISK, contract.REASON_DATA_FAMILY_LAST_LINE
    if at_risk == [contract.FAMILY_OOB]:
        return contract.PAIR_AT_RISK, contract.REASON_OOB_FAMILY_LAST_LINE

    if contract.FAMILY_UNKNOWN in present.values():
        return contract.PAIR_UNKNOWN, contract.REASON_FAMILY_UNRESOLVED
    if contract.FAMILY_PARTIAL in present.values():
        return contract.PAIR_PARTIAL, contract.REASON_FAMILY_PARTIAL
    return contract.PAIR_HEALTHY, contract.REASON_ALL_UP


__all__ = ["LineState", "effective_line_state", "family_state", "pair_state"]
