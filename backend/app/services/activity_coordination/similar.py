"""Were there similar activities lately? - answered when asked, never stored.

The coordination meeting wants to know, for the activity in front of it, whether
the same kind of work was done on the same service not long ago: a database
upgrade scheduled a week after another database upgrade is a different
conversation from the first one in a year. The answer is a question about the
mirror, so it is asked of the mirror - and nothing is written. A stored flag would
be a second copy of a fact the mirror already holds, and it would go stale the
moment an activity was edited, cancelled or classified.

**Similar** is deliberately narrow and easy to say aloud: another activity on the
**same service** with the **same nature** (מהות הפעילות - the ChangeForge
classification, not ServiceNow's activity type), that is not cancelled, and whose
planned start falls in the window below. The nature is the *effective* one, the
category every other surface shows - an activity nobody has classified yet carries
the default, as it does on the dashboard - so what the meeting sees on two cards is
what is compared.

**Lately** is the two calendar months that end where the activity begins. For an
activity that has not started yet, they end *now* instead - "in the last two
months", as the owner put it - because an activity planned for next week does not
get to call something planned for the day after tomorrow "recent". A later activity
is never a precedent. The window is computed in the application's time zone, so
"two months" means two calendar months on the owner's wall clock.

**It cannot be answered** for an activity with no service or no planned start, and
says so rather than answering "no": *no similar activities* and *nothing to compare
by* are different statements.

**One statement per call.** The board's records are loaded in the background,
twenty at a time, so the question is asked for all of them at once: the activities
are a ``VALUES`` list joined to the mirror, and the answers are divided up by
activity afterwards. Each activity gets at most :data:`MAX_SIMILAR` rows - the
newest - together with the exact count, so a service with a hundred similar
activities is said to have a hundred without a hundred being sent.
"""

from __future__ import annotations

import calendar
from collections.abc import Collection, Mapping
from dataclasses import dataclass, field
from datetime import UTC, datetime
from zoneinfo import ZoneInfo

from sqlalchemy import DateTime, String, and_, column, func, or_, select, values
from sqlalchemy.orm import Session

from app.models.servicenow import CHANGE_U_STATE_LABELS, ChangeRequest
from app.services.activity_coordination.detail import MirrorSummary
from app.services.changeforge.change_type import effective_change_type, effective_change_type_of

#: How far back "lately" reaches, in calendar months.
LOOKBACK_MONTHS = 2

#: The most similar activities sent for one activity. The count is exact whatever
#: this is; only the list is bounded.
MAX_SIMILAR = 25

STATE_FOUND = "found"
STATE_NONE = "none"
STATE_UNKNOWN = "unknown"

REASON_NO_SERVICE = "no_service"
REASON_NO_PLANNED_START = "no_planned_start"


@dataclass(frozen=True)
class SimilarActivity:
    sys_id: str
    number: str | None
    title: str | None
    team: str | None
    planned_start: datetime | None
    planned_end: datetime | None
    u_state: int | None
    state_label: str | None


@dataclass(frozen=True)
class Similar:
    #: ``found`` / ``none`` / ``unknown``.
    state: str
    #: Why it cannot be answered, when ``state`` is ``unknown``.
    reason: str | None = None
    #: The window that was searched: ``[window_start, window_end)``.
    window_start: datetime | None = None
    window_end: datetime | None = None
    #: How many there are in all - which may be more than ``items`` holds.
    total: int = 0
    #: The newest first, at most :data:`MAX_SIMILAR`.
    items: list[SimilarActivity] = field(default_factory=list)


def months_before(moment: datetime, months: int, zone: ZoneInfo) -> datetime:
    """The same wall-clock moment `months` calendar months earlier, in `zone`.

    The day is kept where it exists and clamped where it does not - two months
    before 31 October is 31 August, before 30 April is 28 February - and the clock
    time is kept, so the answer is the *local* moment two months ago whatever the
    offset was then.
    """
    local = moment.astimezone(zone)
    index = local.year * 12 + (local.month - 1) - months
    year, month = index // 12, index % 12 + 1
    day = min(local.day, calendar.monthrange(year, month)[1])
    return local.replace(year=year, month=month, day=day).astimezone(UTC)


def window_for(planned_start: datetime, now: datetime, zone: ZoneInfo) -> tuple[datetime, datetime]:
    """The window "lately" means for an activity that starts at `planned_start`."""
    end = min(planned_start, now)
    return months_before(end, LOOKBACK_MONTHS, zone), end


def _unknown(reason: str) -> Similar:
    return Similar(state=STATE_UNKNOWN, reason=reason)


def read_similar(
    session: Session,
    subjects: Mapping[str, MirrorSummary],
    *,
    zone: ZoneInfo,
    excluded_states: Collection[int] = (),
    now: datetime | None = None,
) -> dict[str, Similar]:
    """The similar activities of every activity in `subjects`, in one statement.

    `excluded_states` are the ``u_state`` values the board leaves out (cancelled);
    they are left out here too, so a card the meeting cannot see is never offered
    as a precedent. An activity whose state is unknown is never excluded.
    """
    if not subjects:
        return {}
    moment = (now or datetime.now(UTC)).astimezone(UTC)

    answers: dict[str, Similar] = {}
    askable: list[tuple[str, str, str, datetime, datetime]] = []
    for sys_id, summary in subjects.items():
        if summary.planned_start is None:
            answers[sys_id] = _unknown(REASON_NO_PLANNED_START)
        elif summary.service is None:
            answers[sys_id] = _unknown(REASON_NO_SERVICE)
        else:
            low, high = window_for(summary.planned_start, moment, zone)
            nature = effective_change_type_of(summary.change_type)
            askable.append((sys_id, summary.service, nature, low, high))
    if not askable:
        return answers

    asked = values(
        column("subject", String),
        column("service", String),
        column("nature", String),
        column("low", DateTime(timezone=True)),
        column("high", DateTime(timezone=True)),
        name="asked",
    ).data(askable)

    conditions = [
        # The mirror holds a service as the name it was given; the summary's is the
        # same name trimmed, so both sides are.
        func.btrim(ChangeRequest.business_service) == asked.c.service,
        effective_change_type(ChangeRequest.db_change_type) == asked.c.nature,
        ChangeRequest.start_date >= asked.c.low,
        ChangeRequest.start_date < asked.c.high,
        ChangeRequest.sys_id != asked.c.subject,
    ]
    # Every window lies inside these two instants. Said once, as constants, the
    # planner can walk the planned-window index over just those months instead of
    # reading the whole mirror and discarding what the per-activity windows reject.
    earliest = min(low for *_, low, _high in askable)
    latest = max(high for *_, _low, high in askable)
    if excluded_states:
        conditions.append(
            or_(
                ChangeRequest.u_state.is_(None), ChangeRequest.u_state.not_in(list(excluded_states))
            )
        )

    ranked = (
        select(
            asked.c.subject.label("subject"),
            ChangeRequest.sys_id.label("sys_id"),
            ChangeRequest.number.label("number"),
            ChangeRequest.short_description.label("title"),
            ChangeRequest.assignment_group.label("team"),
            ChangeRequest.start_date.label("planned_start"),
            ChangeRequest.end_date.label("planned_end"),
            ChangeRequest.u_state.label("u_state"),
            func.count().over(partition_by=asked.c.subject).label("total"),
            func.row_number()
            .over(
                partition_by=asked.c.subject,
                order_by=(ChangeRequest.start_date.desc(), ChangeRequest.sys_id),
            )
            .label("rank"),
        )
        .select_from(asked)
        .join(ChangeRequest, and_(*conditions))
        .where(ChangeRequest.start_date >= earliest, ChangeRequest.start_date < latest)
        .subquery("ranked")
    )
    rows = session.execute(
        select(ranked).where(ranked.c.rank <= MAX_SIMILAR).order_by(ranked.c.subject, ranked.c.rank)
    ).all()

    found: dict[str, list[SimilarActivity]] = {}
    totals: dict[str, int] = {}
    for row in rows:
        totals[row.subject] = int(row.total)
        found.setdefault(row.subject, []).append(
            SimilarActivity(
                sys_id=row.sys_id,
                number=row.number,
                title=row.title,
                team=(row.team or "").strip() or None,
                planned_start=row.planned_start,
                planned_end=row.planned_end,
                u_state=row.u_state,
                state_label=(
                    None
                    if row.u_state is None
                    else CHANGE_U_STATE_LABELS.get(row.u_state, f"מצב {row.u_state}")
                ),
            )
        )

    for sys_id, _service, _nature, low, high in askable:
        items = found.get(sys_id, [])
        answers[sys_id] = Similar(
            state=STATE_FOUND if items else STATE_NONE,
            window_start=low,
            window_end=high,
            total=totals.get(sys_id, 0),
            items=items,
        )
    return answers


__all__ = [
    "LOOKBACK_MONTHS",
    "MAX_SIMILAR",
    "REASON_NO_PLANNED_START",
    "REASON_NO_SERVICE",
    "STATE_FOUND",
    "STATE_NONE",
    "STATE_UNKNOWN",
    "Similar",
    "SimilarActivity",
    "months_before",
    "read_similar",
    "window_for",
]
