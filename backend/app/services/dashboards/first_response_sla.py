"""How long a ticket waited for its first answer, against what its SLA allows.

The support team's own table, one row per SLA level: the first answer **turns yellow** after one
time and **red** after a longer one.

| SLA    | yellow after | red after |
|--------|--------------|-----------|
| Low    | 24 hours     | 48 hours  |
| Normal | 12 hours     | 24 hours  |
| High   | 1 hour       | 3 hours   |
| Urgent | 15 minutes   | 30 minutes|

All of it is plain elapsed time, from the moment the ticket was opened to the moment it was first
answered - there is no working calendar to keep, and no weekend or night is taken out. (The table
the owner first wrote counted Low and Normal in working time; the owner then changed it to these
figures so that nothing has to know the support team's hours.) The same figures are written beside
the SLA filter in the browser (`SLA_FIRST_RESPONSE` in `features/dashboards/constants.ts`); the two
must agree.

The state is a reading of one ticket against one rule; it is not stored, changes nothing and is
recomputed from the same two instants the duration is.
"""

from __future__ import annotations

from datetime import datetime

STATE_OK = "ok"
STATE_WARN = "warn"
STATE_LATE = "late"

#: Per impact key: (yellow after, red after), in seconds of elapsed time.
THRESHOLDS: dict[str, tuple[int, int]] = {
    "low": (24 * 3600, 48 * 3600),
    "normal": (12 * 3600, 24 * 3600),
    "high": (3600, 3 * 3600),
    "urgent": (15 * 60, 30 * 60),
}


def first_response_state(
    impact: str | None, opened_at: datetime | None, responded_at: datetime | None
) -> str | None:
    """``ok``, ``warn`` (past yellow) or ``late`` (past red); None when it cannot be told.

    Nothing is said for a ticket with no impact, no first answer or a negative interval: there is
    no rule to read it against, or nothing to read. Exactly on a line is not past it.
    """
    if impact is None or impact not in THRESHOLDS or opened_at is None or responded_at is None:
        return None
    if responded_at < opened_at:
        return None
    yellow, red = THRESHOLDS[impact]
    elapsed = (responded_at - opened_at).total_seconds()
    if elapsed > red:
        return STATE_LATE
    if elapsed > yellow:
        return STATE_WARN
    return STATE_OK


__all__ = ["STATE_LATE", "STATE_OK", "STATE_WARN", "THRESHOLDS", "first_response_state"]
