"""Incident analytics, computed in PostgreSQL.

Every number here is produced by the database. Nothing sends rows to a caller
to be added up, and the only records that cross the wire are the bounded
oldest-open list, which exists so a chart has a path back to the tickets behind
it.

Three decisions govern the module.

**Two range axes, because there are two kinds of question.** Arrival is
filtered on ``opened_at`` - what came in during this period. Completion is
filtered on ``resolved_at`` - which tickets currently carry a resolution
timestamp in this period. They are different populations, and an incident
opened in January and resolved in March belongs to one of them on each axis. So
the two counts are never presented as a single total.

**``resolved_at`` is current-mirror authority, not event history.** CloudVision
stores one synchronised row per incident and no transition history - there is
no incident equivalent of ``change_state_history``. So the resolved figures
describe the timestamp each row carries *now*. A ticket resolved, reopened and
resolved again contributes once, according to its current row; the earlier
cycle is not recorded anywhere and is never reconstructed from ``state``,
``active`` or ``sys_updated_on``.

**Current state is not history.** "How many are open" is answerable from
``active`` and is genuinely useful, but it is a snapshot. It is served by
functions that take no range at all, so it cannot be filtered by a date window
by accident.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from typing import Any

from sqlalchemy import Select, distinct, func, nullslast, select, true
from sqlalchemy.orm import Session

from app.models.organization import Team
from app.models.servicenow import Incident
from app.schemas.time_range import TimeRange
from app.services.analytics.common import (
    bucket_expression,
    bucket_series,
    bucket_size,
    mapping_from_claimants,
    resolve_team,
    source_group_name,
    team_filter,
    team_resolution,
)
from app.services.servicenow import vocabulary as servicenow_vocabulary

#: The column each population is filtered on. Named rather than implied,
#: because the difference between them is the difference between two answers.
OPENED_AXIS = Incident.opened_at
RESOLVED_AXIS = Incident.resolved_at

#: Upper bound on the oldest-open list, whatever a caller asks for.
MAX_OLDEST_LIMIT = 50
DEFAULT_OLDEST_LIMIT = 10

#: Priority display. The number is real; its meaning is not established by any
#: accepted source, so it is shown as a number and never as a severity name.
UNKNOWN_PRIORITY_LABEL = "ללא עדיפות"


def _seconds(expression: Any) -> Any:
    """An interval as a number of seconds.

    Charts need a numeric axis, and extracting the epoch keeps the arithmetic
    in ``numeric`` rather than routing it through a float representation.
    """
    return func.extract("epoch", expression)


def _in_range(range_: TimeRange, axis: Any) -> list[Any]:
    """The half-open predicates for one axis.

    Delegated to Phase 12's ``applies_to`` so the ``>= from`` / ``< to``
    bracket is written in exactly one place in the codebase.
    """
    return range_.applies_to(axis)


def _resolution_seconds() -> Any:
    """Resolution duration in seconds, or NULL when the interval is invalid.

    Only a strictly positive interval is a duration. An equal or inverted pair
    is a source data-quality fault: it stays in the qualifying population, and
    it contributes nothing. It must not contribute zero - that would look like
    an instant resolution and drag the average down - and it must not
    contribute a negative, which is arithmetic nonsense presented as a
    measurement.

    ``NULLIF`` on the sign does the work: a non-positive difference becomes
    NULL, and ``AVG`` skips NULL.
    """
    delta = _seconds(Incident.resolved_at - Incident.opened_at)
    return func.nullif(func.greatest(delta, 0), 0)


def state_label(state: int | None) -> tuple[str, str | None]:
    """The Hebrew label for a state, and the verified English display value.

    An unrecognised state is shown as its raw number rather than dropped. The
    instance can add a choice at any time, and a dashboard that silently
    discarded those records would under-report with no visible symptom.
    """
    if state is None:
        return "מצב לא ידוע", None
    display = servicenow_vocabulary.state_ladder("incident", hebrew=False).get(state)
    if display is None:
        return f"מצב {state}", None
    return servicenow_vocabulary.state_ladder("incident", hebrew=True)[state], display


def priority_label(priority: int | None) -> str:
    """A priority as text: the stored number, presented as a number.

    Discovery captured no choice metadata for `priority`, so CloudVision holds
    no evidence of what the values mean. The number is shown; no severity name
    is asserted, and no value is claimed to outrank another.
    """
    if priority is None:
        return UNKNOWN_PRIORITY_LABEL
    return f"עדיפות {priority}"


@dataclass(frozen=True)
class ResolutionDuration:
    """The average resolution duration, with the counts that qualify it."""

    average_seconds: float | None
    qualifying: int
    contributing: int


def summary(session: Session, range_: TimeRange, *, team: str | None = None) -> dict[str, Any]:
    """R1, R2 and R3 - three figures on two different axes.

    Deliberately returned as three separately labelled results rather than one
    total. Opened and resolved are different populations, and the caller is
    responsible for saying which axis each came from.

    `team` narrows both populations to one assignment group, and changes neither
    axis.
    """
    owned = team_filter(Incident.assignment_group, team)
    opened = int(
        session.execute(
            select(func.count())
            .select_from(Incident.__table__)
            .where(*_in_range(range_, OPENED_AXIS), *owned)
        ).scalar_one()
    )

    resolved = session.execute(
        select(
            func.count().label("records"),
            func.avg(_resolution_seconds()).label("duration_avg"),
            func.count(_resolution_seconds()).label("duration_n"),
        ).where(*_in_range(range_, RESOLVED_AXIS), *owned)
    ).one()

    qualifying = int(resolved.records)
    contributing = int(resolved.duration_n)
    return {
        "opened_count": opened,
        "resolved_count": qualifying,
        "resolution_duration": ResolutionDuration(
            average_seconds=float(resolved.duration_avg)
            if resolved.duration_avg is not None
            else None,
            qualifying=qualifying,
            contributing=contributing,
        ),
    }


def opened_by_team(
    session: Session, range_: TimeRange, *, team: str | None = None
) -> tuple[list[dict[str, Any]], int]:
    """R4 - incidents opened in the range, grouped by assignment group.

    Grouped by the stable ServiceNow identity, and named afterwards.
    ``teams.servicenow_group_sys_id`` has no unique constraint, so joining it
    before grouping would multiply rows and inflate every count whenever two
    team rows map to one group.
    """
    rows = session.execute(
        select(Incident.assignment_group, func.count().label("count"))
        .where(*_in_range(range_, OPENED_AXIS), *team_filter(Incident.assignment_group, team))
        .group_by(Incident.assignment_group)
        .order_by(func.count().desc(), Incident.assignment_group)
    ).all()

    resolution = team_resolution(session)
    buckets: list[dict[str, Any]] = []
    total = 0
    for group, count in rows:
        mapping = resolve_team(group, resolution)
        buckets.append(
            {
                "team_id": group,
                "team_name": mapping.name,
                "mapping_status": mapping.status,
                "count": int(count),
            }
        )
        total += int(count)
    return buckets, total


def opened_by_priority(
    session: Session, range_: TimeRange, *, team: str | None = None
) -> tuple[list[dict[str, Any]], int]:
    """R5 - incidents opened in the range, grouped by the raw priority integer.

    Ordered numerically ascending with NULL last. The ordering carries no
    severity meaning: it exists so `1, 2, 10` does not come back as `1, 10, 2`
    or in whatever order the planner chose.

    **NULL-last is structural, not a sentinel.** An earlier version sorted the
    no-priority bucket with the magic value 1,000,000, which only works while
    no real priority exceeds it. The column is a PostgreSQL `integer` and the
    contract explicitly preserves unknown values, so a perfectly valid
    `2000000000` would have sorted *after* NULL. `NULLS LAST` has no such
    ceiling.

    `sort_order` is therefore the row's ordinal position in that ordering - a
    display index - rather than a number derived from the priority itself.
    Nothing downstream re-sorts; the database's order is authoritative.
    """
    rows = session.execute(
        select(Incident.priority, func.count().label("count"))
        .where(*_in_range(range_, OPENED_AXIS), *team_filter(Incident.assignment_group, team))
        .group_by(Incident.priority)
        .order_by(nullslast(Incident.priority.asc()))
    ).all()

    buckets: list[dict[str, Any]] = []
    total = 0
    for index, (priority, count) in enumerate(rows):
        value = int(priority) if priority is not None else None
        buckets.append(
            {
                "priority": value,
                "label": priority_label(value),
                "sort_order": index,
                "count": int(count),
            }
        )
        total += int(count)
    return buckets, total


def opened_resolved_trend(
    session: Session, range_: TimeRange, *, team: str | None = None
) -> dict[str, Any]:
    """R6 - arrival against completion over time.

    Two series on two axes, in one chart, because the comparison *is* the
    metric. Each is counted independently on its own timestamp, and the
    response labels them so the pair can never be read as one total.

    A period with arrivals but no completions is not an empty trend: the other
    series is a real zero. Emptiness is decided by whether anything happened at
    all, which the caller reads from the totals.
    """
    size = bucket_size(range_)
    counted: dict[datetime, dict[str, int]] = {}

    for key, axis in (("opened", OPENED_AXIS), ("resolved", RESOLVED_AXIS)):
        bucket = bucket_expression(size, range_.timezone, axis)
        statement: Select[Any] = (
            select(bucket.label("bucket"), func.count().label("count"))
            .where(*_in_range(range_, axis), *team_filter(Incident.assignment_group, team))
            .group_by(bucket)
        )
        for row in session.execute(statement).all():
            counted.setdefault(row.bucket, {})[key] = int(row.count)

    points: list[dict[str, Any]] = []
    opened_total = 0
    resolved_total = 0
    for start in bucket_series(range_, size):
        found = counted.get(start, {})
        opened = found.get("opened", 0)
        resolved = found.get("resolved", 0)
        opened_total += opened
        resolved_total += resolved
        points.append(
            {
                "bucket_start": start.isoformat(),
                "opened": opened,
                "resolved": resolved,
            }
        )

    return {
        "bucket": size,
        "points": points,
        "opened_total": opened_total,
        "resolved_total": resolved_total,
    }


def lifecycle(
    session: Session, range_: TimeRange, *, team: str | None = None
) -> tuple[list[dict[str, Any]], int]:
    """The incidents opened in the range, by the state each carries now.

    The lifecycle strip's counts: how many of this period's arrivals are still
    new, in progress, on hold, resolved or closed. Same population as every other
    arrival panel - ``opened_at`` in the window - so the strip's total is the
    opened count and the two can be compared at a glance.

    Every state, closed ones included. "Open now" is the snapshot's question and
    carries ``active``; this one is "where did the period's arrivals end up", and
    an incident resolved last week is exactly what it is for.

    Ordered by the raw value with NULL last. The numbers are ServiceNow's own and
    the order is numeric, which happens to be the lifecycle's order for the five
    states that matter; nothing here asserts that it always will be.
    """
    rows = session.execute(
        select(Incident.state, func.count().label("count"))
        .where(*_in_range(range_, OPENED_AXIS), *team_filter(Incident.assignment_group, team))
        .group_by(Incident.state)
        .order_by(nullslast(Incident.state.asc()))
    ).all()

    buckets: list[dict[str, Any]] = []
    total = 0
    for state, count in rows:
        value = int(state) if state is not None else None
        label, display = state_label(value)
        buckets.append(
            {"state": value, "label": label, "display_value": display, "count": int(count)}
        )
        total += int(count)
    return buckets, total


def longest_resolution(
    session: Session,
    range_: TimeRange,
    *,
    limit: int = DEFAULT_OLDEST_LIMIT,
    team: str | None = None,
) -> dict[str, Any]:
    """The incidents whose handling took longest, among those resolved in the range.

    Ranked on ``resolved_at - opened_at`` and nothing else. ``sys_updated_on`` is
    not a resolution time - it moves whenever anything on the record moves - so a
    row missing either endpoint, or whose interval is not strictly positive, is
    excluded and **counted** rather than measured against a substitute.

    The population is the resolved axis, the same one the resolved count and the
    average resolution use, so the list is a view of exactly the rows that average
    was taken over. That is a different population from the arrival panels and
    the response says so (``axis_field``).

    Bounded, like the other lists here: it exists so an average has a path back to
    the tickets behind it.
    """
    bounded = max(1, min(limit, MAX_OLDEST_LIMIT))
    owned = team_filter(Incident.assignment_group, team)
    measured = _resolution_seconds()

    excluded = int(
        session.execute(
            select(func.count())
            .select_from(Incident.__table__)
            .where(*_in_range(range_, RESOLVED_AXIS), *owned, measured.is_(None))
        ).scalar_one()
    )

    rows = session.execute(
        select(
            Incident.sys_id,
            Incident.number,
            Incident.short_description,
            Incident.assignment_group,
            Incident.opened_at,
            Incident.resolved_at,
            measured.label("resolution_seconds"),
        )
        .where(*_in_range(range_, RESOLVED_AXIS), *owned, measured.isnot(None))
        .order_by(measured.desc(), Incident.sys_id.asc())
        .limit(bounded)
    ).all()

    resolution = team_resolution(session)
    incidents: list[dict[str, Any]] = []
    for row in rows:
        mapping = resolve_team(row.assignment_group, resolution)
        incidents.append(
            {
                "sys_id": row.sys_id,
                "number": row.number,
                "short_description": row.short_description,
                "team_id": row.assignment_group,
                "team_name": mapping.name,
                "mapping_status": mapping.status,
                "opened_at": row.opened_at.isoformat(),
                "resolved_at": row.resolved_at.isoformat(),
                "resolution_seconds": float(row.resolution_seconds),
            }
        )
    return {"incidents": incidents, "excluded_count": excluded}


def _snapshot_row(rows: list[Any], endpoint: str) -> Any:
    """The capture row every snapshot statement is guaranteed to return.

    The statement cross-joins a one-row `capture` CTE, so PostgreSQL always
    yields at least one row even when nothing matches the outer join. An empty
    result means the statement was not the one this function built, and the
    honest response is to say so rather than to invent a capture instant.
    """
    if not rows:
        raise RuntimeError(f"{endpoint} snapshot returned no capture row")
    return rows[0]


def open_by_state(session: Session, *, team: str | None = None) -> dict[str, Any]:
    """S1 - a current-state snapshot, in exactly one database statement.

    Membership is ``active IS TRUE``. That is the field the sync contract
    documents as "whether the record is open", and it will not drift if the
    instance adds a state - which a hardcoded list of open state numbers
    certainly would. ``active IS NULL`` is neither open nor closed: it is
    unknown, reported separately, and never counted as either.

    **One statement, because a snapshot is a claim about one instant.** An
    earlier version read the clock, then the state buckets, then the unknown
    count as three separate statements. At READ COMMITTED each of those sees
    its own snapshot, so a commit landing between them would leave
    ``captured_at`` timestamping a database state the response never reflected -
    and the response would still look perfectly reasonable. The CTEs below are
    evaluated within a single statement, so the clock, the buckets and the
    counts all describe the same instant.

    The bucket join is an outer join from the capture row, so a database with
    no open incidents still returns the capture instant and the unknown count
    rather than no rows at all.
    """
    capture = select(func.statement_timestamp().label("captured_at")).cte("capture")
    owned = team_filter(Incident.assignment_group, team)
    totals = (
        select(
            func.count().filter(Incident.active.is_(True)).label("total_open"),
            func.count().filter(Incident.active.is_(None)).label("unknown_active"),
        )
        .select_from(Incident.__table__)
        .where(*owned)
        .cte("totals")
    )
    buckets = (
        select(Incident.state.label("state"), func.count().label("count"))
        .where(Incident.active.is_(True), *owned)
        .group_by(Incident.state)
        .cte("buckets")
    )

    rows = session.execute(
        select(
            capture.c.captured_at,
            totals.c.total_open,
            totals.c.unknown_active,
            buckets.c.state,
            buckets.c.count,
        )
        .select_from(capture)
        .join(totals, true())
        .outerjoin(buckets, true())
        .order_by(buckets.c.state)
    ).all()

    states: list[dict[str, Any]] = []
    for row in rows:
        if row.state is None and row.count is None:
            # The outer join's placeholder: no open incidents at all.
            continue
        value = int(row.state) if row.state is not None else None
        label, display = state_label(value)
        states.append(
            {
                "state": value,
                "label": label,
                "display_value": display,
                "count": int(row.count),
            }
        )

    first = _snapshot_row(rows, "/open")
    return {
        "captured_at": first.captured_at,
        "states": states,
        "total_open": int(first.total_open),
        "unknown_active_count": int(first.unknown_active),
    }


def oldest_open(
    session: Session, *, limit: int = DEFAULT_OLDEST_LIMIT, team: str | None = None
) -> dict[str, Any]:
    """S2 - the longest-standing currently open incidents, in one statement.

    A bounded list, and the only place Phase 14 returns records at all. It
    exists as the concrete path from a chart back to the tickets behind it,
    which is what keeps an aggregate explainable without building a drill-down
    product.

    **One statement, for the same reason as S1.** Every fact here is derived
    from the same ``capture`` CTE: the ranked rows, the two exclusion counts,
    the eligibility predicate and each row's age. A clock read in its own
    statement would leave ``age_seconds`` measured against an instant the rest
    of the response never saw.

    Team display names are resolved inside that statement too, through a
    lateral that aggregates the *distinct* active display names claiming each
    group. That keeps the four-state mapping rule exactly as it is elsewhere -
    one name maps, several identical names map, differing names are ambiguous
    with no name, a NULL group is unassigned - while making it structurally
    impossible for a duplicate mapping row to multiply an incident into the
    list. Aggregating before joining is the same protection the grouped
    endpoints get from resolving names after aggregation.

    A row whose ``opened_at`` is in the future is invalid source data. It is
    excluded and counted rather than clamped: turning a negative age into zero
    would present a data fault as a brand-new incident, which is both wrong and
    invisible.
    """
    bounded = max(1, min(limit, MAX_OLDEST_LIMIT))
    owned = team_filter(Incident.assignment_group, team)

    capture = select(func.statement_timestamp().label("captured_at")).cte("capture")

    counts = (
        select(
            func.count().filter(Incident.opened_at.is_(None)).label("missing"),
            func.count().filter(Incident.opened_at > capture.c.captured_at).label("future"),
        )
        .select_from(Incident.__table__)
        .join(capture, true())
        .where(Incident.active.is_(True), *owned)
        .cte("counts")
    )

    # One row per group, holding every active display name that claims it. The
    # aggregate is what prevents a duplicate mapping from duplicating an
    # incident; the four-state rule is applied to the result below.
    claimants = (
        select(func.array_agg(distinct(Team.display_name)).label("names"))
        .where(
            Team.servicenow_group_sys_id == Incident.assignment_group,
            Team.active.is_(True),
        )
        .lateral("claimants")
    )

    eligible = (
        select(
            Incident.sys_id.label("sys_id"),
            Incident.number.label("number"),
            Incident.short_description.label("short_description"),
            Incident.assignment_group.label("assignment_group"),
            Incident.opened_at.label("opened_at"),
            _seconds(capture.c.captured_at - Incident.opened_at).label("age_seconds"),
            claimants.c.names.label("team_names"),
            # Resolved in the same statement as everything else, so the name and
            # the instant it describes cannot come from two different snapshots.
            source_group_name(Incident.assignment_group).label("source_team_name"),
        )
        .select_from(Incident.__table__)
        .join(capture, true())
        .outerjoin(claimants, true())
        .where(
            Incident.active.is_(True),
            Incident.opened_at.isnot(None),
            Incident.opened_at <= capture.c.captured_at,
            *owned,
        )
        .order_by(Incident.opened_at.asc(), Incident.sys_id.asc())
        .limit(bounded)
        .cte("eligible")
    )

    rows = session.execute(
        select(
            capture.c.captured_at,
            counts.c.missing,
            counts.c.future,
            eligible.c.sys_id,
            eligible.c.number,
            eligible.c.short_description,
            eligible.c.assignment_group,
            eligible.c.opened_at,
            eligible.c.age_seconds,
            eligible.c.team_names,
            eligible.c.source_team_name,
        )
        .select_from(capture)
        .join(counts, true())
        .outerjoin(eligible, true())
        # Repeated on the outer select: a CTE's internal ordering is not
        # guaranteed to survive, and the tie-break is required rather than
        # decorative - without it the "oldest ten" can reshuffle between two
        # identical requests.
        .order_by(eligible.c.opened_at.asc(), eligible.c.sys_id.asc())
    ).all()

    incidents: list[dict[str, Any]] = []
    for row in rows:
        if row.sys_id is None:
            # The outer join's placeholder: nothing eligible to rank.
            continue
        mapping = mapping_from_claimants(row.assignment_group, row.team_names, row.source_team_name)
        incidents.append(
            {
                "sys_id": row.sys_id,
                "number": row.number,
                "short_description": row.short_description,
                "team_id": row.assignment_group,
                "team_name": mapping.name,
                "mapping_status": mapping.status,
                "opened_at": row.opened_at.isoformat(),
                "age_seconds": float(row.age_seconds),
            }
        )

    first = _snapshot_row(rows, "/open/oldest")
    return {
        "captured_at": first.captured_at,
        "incidents": incidents,
        "missing_opened_at_count": int(first.missing),
        "invalid_future_opened_at_count": int(first.future),
    }


__all__ = [
    "DEFAULT_OLDEST_LIMIT",
    "MAX_OLDEST_LIMIT",
    "OPENED_AXIS",
    "RESOLVED_AXIS",
    "ResolutionDuration",
    "lifecycle",
    "longest_resolution",
    "oldest_open",
    "open_by_state",
    "opened_by_priority",
    "opened_by_team",
    "opened_resolved_trend",
    "priority_label",
    "state_label",
    "summary",
]
