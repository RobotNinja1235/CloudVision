"""Request analytics, computed in PostgreSQL.

Every number here is produced by the database. Nothing sends rows to a caller to
be added up, and the only records that cross the wire are the bounded
oldest-open list, which exists so a chart has a path back to the requests behind
it.

Three decisions govern the module, and each follows from the mirror rather than
from preference.

**One range axis, because ``sc_req_item`` offers exactly one.** Arrival is
filtered on ``opened_at``. There is no ``closed_at``, ``resolved_at`` or
``completed_at`` on this table - ``Incident`` carries ``resolved_at`` and
``RequestItem`` carries nothing equivalent - so there is no completion
population to count and no interval to average. Phase 15 reports no duration and
no closure throughput, and never derives one from ``sys_updated_on`` (the sync
watermark) or from ``active = false``, which says a row is closed *now* rather
than when it closed.

**Current state never filters a range metric.** Whether a request is open today
is a different question from whether it opened during the selected period, and a
request that has since closed did still open in that period. So R1-R5 select on
``opened_at`` alone. Mixing the snapshot's membership into a range query is an
easy and invisible error: the numbers stay plausible and simply under-report.
The one exception is *visibility*, decided by the owner: requests in the states the
registry hides (Closed Incomplete and On Hold) are in no figure at all - they are
still read and stored, so a request that leaves those states is followed.

**Raw integers are the identity; labels are a neutral function of them.**
Discovery captured request ``state`` choices from *sample records*, not from the
instance's choice dictionary - three partial values with unknown active flags,
and no terminal state among them - so unlike ``incident`` there is no accepted
label map. ``state``, ``urgency`` and ``priority`` are therefore displayed as
their number. The sampled strings are never promoted to labels, in English or in
translation, because the objection is to the authority of the mapping rather
than to its language.
"""

from __future__ import annotations

from datetime import datetime
from typing import Any

from sqlalchemy import Select, distinct, func, nullslast, select, true
from sqlalchemy.orm import Session

from app.models.organization import Team
from app.models.servicenow import RequestItem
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
from app.services.servicenow.request_names import request_name_expression
from app.services.servicenow.visibility import visible_requests

#: The one business-event column every range metric is filtered on. Named
#: rather than implied, so no query has to decide for itself.
OPENED_AXIS = RequestItem.opened_at

#: Upper bound on the oldest-open list, whatever a caller asks for.
MAX_OLDEST_LIMIT = 50
DEFAULT_OLDEST_LIMIT = 10

#: The neutral display contract. The label names the field and the value and
#: asserts nothing else: `דחיפות 1` means "the source recorded urgency 1", not
#: "urgent". No value maps to a severity name in any language.
NO_STATE_LABEL = "ללא מצב"
NO_URGENCY_LABEL = "ללא דחיפות"
NO_PRIORITY_LABEL = "ללא עדיפות"


def owned_by(team: str | None) -> list[Any]:
    """The requests a figure may rest on: the team's, and only those whose state may be shown.

    A request in Closed Incomplete or On Hold is read and stored but is in no figure, list or chart
    (``app.services.servicenow.visibility``).
    """
    return [*team_filter(RequestItem.assignment_group, team), *visible_requests(RequestItem.state)]


def _seconds(expression: Any) -> Any:
    """An interval as a number of seconds.

    Charts need a numeric axis, and extracting the epoch keeps the arithmetic
    in ``numeric`` rather than routing it through a float representation.
    """
    return func.extract("epoch", expression)


def _in_range(range_: TimeRange, axis: Any) -> list[Any]:
    """The half-open predicates for one axis.

    Delegated to Phase 12's ``applies_to`` so the ``>= from`` / ``< to`` bracket
    is written in exactly one place in the codebase.
    """
    return range_.applies_to(axis)


def state_label(state: int | None) -> str:
    """A request state as text: the stored number, presented as a number.

    Discovery captured this table's state choices from sample records rather
    than from the instance's choice dictionary, so CloudVision holds no
    authoritative evidence of what the values mean - and the captured set does
    not even contain a terminal state, which is itself evidence that unsampled
    states exist. The number is shown; no name is asserted.

    An unrecognised state is therefore not a special case here, because no state
    is recognised. Every value survives as itself, and a dashboard that silently
    discarded records it could not name would under-report with no visible
    symptom.
    """
    if state is None:
        return NO_STATE_LABEL
    return f"מצב {state}"


def urgency_label(urgency: int | None) -> str:
    """An urgency as text. The number is real; its meaning is not established."""
    if urgency is None:
        return NO_URGENCY_LABEL
    return f"דחיפות {urgency}"


def priority_label(priority: int | None) -> str:
    """A priority as text. No severity name, and no value outranks another."""
    if priority is None:
        return NO_PRIORITY_LABEL
    return f"עדיפות {priority}"


def summary(session: Session, range_: TimeRange, *, team: str | None = None) -> dict[str, Any]:
    """R1 - how many requested items were opened in the period.

    One figure on one axis. A row whose ``opened_at`` is NULL has no position on
    this axis and is in no window; it is not counted, and it is deliberately
    *not* reported as a range-scoped exclusion - a record with no timestamp is
    not "excluded from January" any more than from any other month.

    `team` narrows the population to one assignment group and changes nothing
    about the axis.
    """
    opened = int(
        session.execute(
            select(func.count())
            .select_from(RequestItem.__table__)
            .where(
                *_in_range(range_, OPENED_AXIS),
                *owned_by(team),
            )
        ).scalar_one()
    )
    return {"opened_count": opened}


def opened_by_team(
    session: Session, range_: TimeRange, *, team: str | None = None
) -> tuple[list[dict[str, Any]], int]:
    """R2 - requests opened in the range, grouped by assignment group.

    Grouped by the stable ServiceNow identity, and named afterwards.
    ``teams.servicenow_group_sys_id`` has no unique constraint, so joining it
    before grouping would multiply rows and inflate every count whenever two
    team rows map to one group. Resolving after aggregation means a duplicate
    mapping can only ever affect a label, never a number.

    **The buckets are an exhaustive partition of R1.** ``assignment_group IS
    NULL`` is itself a bucket - work ServiceNow never assigned, which is not a
    mapping failure - and the mapping state is decided after grouping, so no
    ``mapped``/``unmapped``/``ambiguous``/``none`` outcome can drop a row. The
    returned counts therefore sum to exactly the returned total.
    """
    rows = session.execute(
        select(RequestItem.assignment_group, func.count().label("count"))
        .where(
            *_in_range(range_, OPENED_AXIS),
            *owned_by(team),
        )
        .group_by(RequestItem.assignment_group)
        .order_by(func.count().desc(), nullslast(RequestItem.assignment_group.asc()))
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


def _grouped_by_number(
    session: Session,
    range_: TimeRange,
    column: Any,
    key: str,
    label: Any,
    team: str | None = None,
) -> tuple[list[dict[str, Any]], int]:
    """R3 and R4 - one raw nullable integer column, grouped and labelled.

    Ordered numerically ascending with NULL last. The ordering carries no
    business meaning: it exists so ``1, 2, 10`` does not come back as
    ``1, 10, 2`` or in whatever order the planner chose.

    **NULL-last is structural, never a sentinel.** The column is a PostgreSQL
    ``integer``, whose domain is the complete signed 32-bit range. It is
    bounded - but every value in it is a legal source value, so any sentinel
    chosen from inside it can collide with a real one. ``2147483647`` is not a
    safe sentinel; it is the largest value the source may legitimately carry.
    ``NULLS LAST`` has no such ceiling.

    ``sort_order`` is therefore the row's ordinal position in that ordering - a
    display index - rather than a number derived from the value itself. Nothing
    downstream re-sorts; the database's order is authoritative.

    NULL is an explicit bucket, so the buckets partition R1 exhaustively and
    their counts sum to exactly the returned total.
    """
    rows = session.execute(
        select(column, func.count().label("count"))
        .where(
            *_in_range(range_, OPENED_AXIS),
            *owned_by(team),
        )
        .group_by(column)
        .order_by(nullslast(column.asc()))
    ).all()

    buckets: list[dict[str, Any]] = []
    total = 0
    for index, (value, count) in enumerate(rows):
        number = int(value) if value is not None else None
        buckets.append(
            {
                key: number,
                "label": label(number),
                "sort_order": index,
                "count": int(count),
            }
        )
        total += int(count)
    return buckets, total


def opened_by_urgency(
    session: Session, range_: TimeRange, *, team: str | None = None
) -> tuple[list[dict[str, Any]], int]:
    """R3 - requests opened in the range, grouped by the raw urgency integer.

    This is the deterministic foundation of the priority-misuse question: how
    much of the intake is being marked urgent. It asserts nothing about whether
    any individual marking was correct, because nothing in the mirror supports
    that assertion - there is no completion signal and ``impact`` is not
    mirrored, so ServiceNow's own derivation cannot even be re-checked.
    """
    return _grouped_by_number(
        session, range_, RequestItem.urgency, "urgency", urgency_label, team=team
    )


def opened_by_priority(
    session: Session, range_: TimeRange, *, team: str | None = None
) -> tuple[list[dict[str, Any]], int]:
    """R4 - requests opened in the range, grouped by the raw priority integer.

    Kept separate from R3 rather than derived from it. They are different source
    fields, and with ``impact`` absent from this mirror there is no accepted
    rule relating them, so presenting one as a function of the other would be
    inventing the rule.
    """
    return _grouped_by_number(
        session, range_, RequestItem.priority, "priority", priority_label, team=team
    )


def opened_trend(session: Session, range_: TimeRange, *, team: str | None = None) -> dict[str, Any]:
    """R5 - request volume over time, as one series.

    One series, because this table offers one business axis. Phase 14's chart
    compares arrival against completion; there is no completion timestamp here,
    and inventing a second series would be false.

    Interior buckets are zero-filled, so a quiet week is a visible zero rather
    than a gap the eye interpolates across. The returned total is the sum of the
    returned points, and the caller decides emptiness from it.
    """
    size = bucket_size(range_)
    bucket = bucket_expression(size, range_.timezone, OPENED_AXIS)
    statement: Select[Any] = (
        select(bucket.label("bucket"), func.count().label("count"))
        .where(
            *_in_range(range_, OPENED_AXIS),
            *owned_by(team),
        )
        .group_by(bucket)
    )
    counted: dict[datetime, int] = {
        row.bucket: int(row.count) for row in session.execute(statement).all()
    }

    points: list[dict[str, Any]] = []
    total = 0
    for start in bucket_series(range_, size):
        opened = counted.get(start, 0)
        total += opened
        points.append({"bucket_start": start.isoformat(), "opened": opened})

    return {"bucket": size, "points": points, "opened_total": total}


def lifecycle(
    session: Session, range_: TimeRange, *, team: str | None = None
) -> tuple[list[dict[str, Any]], int]:
    """The requests opened in the range, by the state each carries now.

    The lifecycle strip's counts: where this period's arrivals ended up. Same
    population as every other panel - ``opened_at`` in the window - so the strip's
    total is the opened count and the two can be compared at a glance.

    Every state, closed ones included: "open now" is the snapshot's question and
    carries ``active``, while this one is about arrivals. Each state is shown as
    its number, because discovery captured this table's state choices from sample
    records and CloudVision holds no authoritative name for any of them. A state
    nobody has named is still a state, and dropping it would under-report.

    Ordered by the raw value with NULL last, so two requests can never disagree
    about the order.
    """
    rows = session.execute(
        select(RequestItem.state, func.count().label("count"))
        .where(
            *_in_range(range_, OPENED_AXIS),
            *owned_by(team),
        )
        .group_by(RequestItem.state)
        .order_by(nullslast(RequestItem.state.asc()))
    ).all()

    buckets: list[dict[str, Any]] = []
    total = 0
    for state, count in rows:
        value = int(state) if state is not None else None
        buckets.append({"state": value, "label": state_label(value), "count": int(count)})
        total += int(count)
    return buckets, total


def _snapshot_row(rows: list[Any], endpoint: str) -> Any:
    """The capture row every snapshot statement is guaranteed to return.

    The statement cross-joins a one-row ``capture`` CTE, so PostgreSQL always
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
    certainly would. It is also the only defensible choice here, because this
    table has no authoritative state labels at all, so there is no verified
    "closed" value to compare against. ``active IS NULL`` is neither open nor
    closed: it is unknown, reported separately, and never counted as either.

    **One statement, because a snapshot is a claim about one instant.** Reading
    the clock, then the state buckets, then the unknown count as three
    statements would give each its own READ COMMITTED snapshot, so a commit
    landing between them would leave ``captured_at`` timestamping a database
    state the response never reflected - and the response would still look
    perfectly reasonable. The CTEs below are evaluated within a single
    statement, so the clock, the buckets and the counts all describe the same
    instant.

    The bucket join is an outer join from the capture row, so a database with no
    open requests still returns the capture instant and the unknown count rather
    than no rows at all.
    """
    owned = owned_by(team)
    capture = select(func.statement_timestamp().label("captured_at")).cte("capture")
    totals = (
        select(
            func.count().filter(RequestItem.active.is_(True)).label("total_open"),
            func.count().filter(RequestItem.active.is_(None)).label("unknown_active"),
        )
        .select_from(RequestItem.__table__)
        .where(*owned)
        .cte("totals")
    )
    buckets = (
        select(RequestItem.state.label("state"), func.count().label("count"))
        .where(RequestItem.active.is_(True), *owned)
        .group_by(RequestItem.state)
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
        .order_by(nullslast(buckets.c.state.asc()))
    ).all()

    states: list[dict[str, Any]] = []
    for row in rows:
        if row.state is None and row.count is None:
            # The outer join's placeholder: no open requests at all.
            continue
        value = int(row.state) if row.state is not None else None
        states.append(
            {
                "state": value,
                "label": state_label(value),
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
    """S2 - the longest-standing currently open requests, in one statement.

    A bounded list, and the only place Phase 15 returns records at all. It
    exists as the concrete path from a chart back to the requests behind it,
    which is what keeps an aggregate explainable without building a drill-down
    product.

    **One statement, for the same reason as S1.** Every fact here is derived
    from the same ``capture`` CTE: the ranked rows, the two exclusion counts,
    the eligibility predicate and each row's age. A clock read in its own
    statement would leave ``age_seconds`` measured against an instant the rest
    of the response never saw.

    Team display names are resolved inside that statement too, through a lateral
    that aggregates the *distinct* active display names claiming each group.
    That keeps the four-state mapping rule exactly as it is elsewhere - one name
    maps, several identical names map, differing names are ambiguous with no
    name, a NULL group is unassigned - while making it structurally impossible
    for a duplicate mapping row to multiply a request into the list. Aggregating
    before joining is the same protection the grouped endpoints get from
    resolving names after aggregation.

    A row whose ``opened_at`` is in the future is invalid source data. It is
    excluded and counted rather than clamped: turning a negative age into zero
    would present a data fault as a brand-new request, which is both wrong and
    invisible.
    """
    bounded = max(1, min(limit, MAX_OLDEST_LIMIT))
    owned = owned_by(team)

    capture = select(func.statement_timestamp().label("captured_at")).cte("capture")

    counts = (
        select(
            func.count().filter(RequestItem.opened_at.is_(None)).label("missing"),
            func.count().filter(RequestItem.opened_at > capture.c.captured_at).label("future"),
        )
        .select_from(RequestItem.__table__)
        .join(capture, true())
        .where(RequestItem.active.is_(True), *owned)
        .cte("counts")
    )

    # One row per group, holding every active display name that claims it. The
    # aggregate is what prevents a duplicate mapping from duplicating a request;
    # the four-state rule is applied to the result below.
    claimants = (
        select(func.array_agg(distinct(Team.display_name)).label("names"))
        .where(
            Team.servicenow_group_sys_id == RequestItem.assignment_group,
            Team.active.is_(True),
        )
        .lateral("claimants")
    )

    eligible = (
        select(
            RequestItem.sys_id.label("sys_id"),
            RequestItem.number.label("number"),
            request_name_expression().label("short_description"),
            RequestItem.assignment_group.label("assignment_group"),
            RequestItem.opened_at.label("opened_at"),
            _seconds(capture.c.captured_at - RequestItem.opened_at).label("age_seconds"),
            claimants.c.names.label("team_names"),
            source_group_name(RequestItem.assignment_group).label("source_team_name"),
        )
        .select_from(RequestItem.__table__)
        .join(capture, true())
        .outerjoin(claimants, true())
        .where(
            RequestItem.active.is_(True),
            RequestItem.opened_at.isnot(None),
            RequestItem.opened_at <= capture.c.captured_at,
            *owned,
        )
        .order_by(RequestItem.opened_at.asc(), RequestItem.sys_id.asc())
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
        # guaranteed to survive into the enclosing query, and the tie-break is
        # required rather than decorative - without it the "oldest ten" can
        # reshuffle between two identical requests.
        .order_by(eligible.c.opened_at.asc(), eligible.c.sys_id.asc())
    ).all()

    requests: list[dict[str, Any]] = []
    for row in rows:
        if row.sys_id is None:
            # The outer join's placeholder: nothing eligible to rank.
            continue
        mapping = mapping_from_claimants(row.assignment_group, row.team_names, row.source_team_name)
        requests.append(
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
        "requests": requests,
        "missing_opened_at_count": int(first.missing),
        "invalid_future_opened_at_count": int(first.future),
    }


__all__ = [
    "DEFAULT_OLDEST_LIMIT",
    "MAX_OLDEST_LIMIT",
    "NO_PRIORITY_LABEL",
    "NO_STATE_LABEL",
    "NO_URGENCY_LABEL",
    "OPENED_AXIS",
    "lifecycle",
    "oldest_open",
    "open_by_state",
    "opened_by_priority",
    "opened_by_team",
    "opened_by_urgency",
    "opened_trend",
    "priority_label",
    "state_label",
    "summary",
    "urgency_label",
]
