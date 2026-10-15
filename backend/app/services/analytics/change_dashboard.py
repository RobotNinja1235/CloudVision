"""The redesigned Change dashboard's queries.

Four things are true of every query in this module, and they are written once
rather than repeated per endpoint:

**The team is ``assignment_group``, as stored.** The Change source realignment
made that column hold the ServiceNow reference's *display value* - "Software",
"Openspace" - so there is nothing left to resolve. The older Change analytics
still route the column through ``team_resolution``, which maps a ``sys_id`` to
a local ``teams`` row; against display values that map matches nothing, every
team resolves to "unmapped", and the page renders "צוות לא ממופה" for work
whose team is sitting in the column unread. Incident, Problem and Request Item
still store identities and still need that resolution, which is why it is
retained there and dropped only here.

**Three of the five queries are completed-only.** The delay, overrun and
type-distribution charts answer questions about work that finished: an activity
still in progress has no delay yet, and averaging its absent overrun into a
team's number would move that number without meaning anything. The lifecycle
strip is deliberately *not* completed-only - counting the other statuses is its
whole purpose.

**Completion is ``u_state == 3``, and nothing else.** Not a non-null
``db_actual_end_date``, not ``end_date`` in the past. Those correlate with
completion and are not it; a Change can carry an actual end and then move back
out of Closed, and the derived value survives the transition by design.

**The range predicate for completed analytics is
``db_actual_end_date``** - the existing ``EXECUTION_AXIS``, already the axis
for the accepted delay metrics. It makes the selected range mean "activities
that *completed* during this window", which is the only reading under which a
completed-performance chart and its Top-10 table can agree.
"""

from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal
from typing import Any

from sqlalchemy import Select, func, literal, nullslast, or_, select
from sqlalchemy.orm import Session

from app.models.servicenow import (
    CHANGE_U_STATE_CLOSED,
    CHANGE_U_STATE_LABELS,
    ChangeRequest,
)
from app.schemas.time_range import TimeRange
from app.services.changeforge.classification import effective_change_type

#: The axis these charts filter on: when the activity finished.
EXECUTION_AXIS = ChangeRequest.db_actual_end_date

#: The lifecycle strip's statuses, in the order the page draws them.
#:
#: Canceled (4) is deliberately absent. The strip shows the path an activity
#: takes, and a cancelled activity left that path; adding a sixth shape would
#: imply it is a stage rather than an exit.
LIFECYCLE_SEQUENCE: tuple[int, ...] = (-5, -2, -3, -1, CHANGE_U_STATE_CLOSED)

#: Shown for a completed activity the classifier has not labelled.
#:
#: Kept separate from the seven model outputs on purpose: an unclassified
#: activity is not a category, and folding it into one would report an AI
#: conclusion that was never reached.
UNCLASSIFIED_LABEL = "לא סווג"

#: Shown when ``assignment_group`` is genuinely absent.
UNASSIGNED_TEAM_LABEL = "צוות לא ממופה"

TOP_LIMIT = 10

#: How many teams each per-team chart returns.
#:
#: The charts had no limit at all: they returned every team with completed work
#: in the window, and the axis grew with the estate. Five is what the dashboard
#: is for - the teams a reader should look at first - and the ranking each
#: chart already applied decides which five.
#:
#: Applied after ordering, never in SQL. `GROUP BY` with a `LIMIT` would cut
#: the result before the rows are ranked in Python, and the five returned would
#: be five arbitrary teams rather than the worst or the busiest five.
TEAM_CHART_LIMIT = 5


def completed(*predicates: Any) -> list[Any]:
    """The completed-activity population, plus any extra predicates.

    One helper rather than ``ChangeRequest.u_state == 3`` copied into five
    queries: the rule is a business contract, and a contract spread across five
    call sites is five places for it to drift. Canceled is excluded by
    construction here - 4 is not 3 - so there is no separate exclusion to
    forget.
    """
    return [ChangeRequest.u_state == CHANGE_U_STATE_CLOSED, *predicates]


def team_filter(team: str | None) -> list[Any]:
    """Restrict to one team, or to none at all.

    ``None`` means "כל הצוותים" and adds no predicate. The comparison is
    against the stored display value directly, because that is what the column
    holds - there is no mapping step and no identity to look up.
    """
    if team is None:
        return []
    cleaned = team.strip()
    if not cleaned:
        return []
    return [ChangeRequest.assignment_group == cleaned]


def _scope(range_: TimeRange, team: str | None) -> list[Any]:
    """The full filter every completed-activity query shares.

    Completed **and** in range **and** optionally one team - combined, never
    substituted for one another.
    """
    return [*completed(*range_.applies_to(EXECUTION_AXIS)), *team_filter(team)]


def _team_label(value: str | None) -> str:
    """The name to show for one stored assignment group.

    The stored value *is* the name. Only a genuinely absent one falls back, and
    whitespace counts as absent: a column holding "   " tells us nothing that
    NULL does not.
    """
    if value is None or not value.strip():
        return UNASSIGNED_TEAM_LABEL
    return value.strip()


def _seconds(column: Any) -> Any:
    """An interval as numeric seconds, for a chart axis.

    The interval stays an interval in PostgreSQL; only the value crossing the
    API boundary is a number, so aggregation keeps exact interval semantics and
    the frontend never parses a duration string.
    """
    return func.extract("epoch", column)


@dataclass(frozen=True)
class TeamValue:
    """One team's aggregate, with the counts needed to read it honestly."""

    team: str
    value: float | None
    contributing: int


@dataclass(frozen=True)
class LifecycleCount:
    """One status in the lifecycle strip."""

    u_state: int
    label: str
    count: int


def distinct_teams(session: Session) -> list[str]:
    """Every real team name on the Change mirror, alphabetically.

    Not restricted to completed activities: the selector is a filter over the
    whole page, and a team whose work is all still in progress must still be
    selectable. Blank and NULL groups are omitted rather than offered as a
    choice - "filter to the activities with no team" is a different feature and
    nobody asked for it.
    """
    rows = session.execute(
        select(ChangeRequest.assignment_group)
        .where(ChangeRequest.assignment_group.isnot(None))
        .distinct()
    ).scalars()
    names = {value.strip() for value in rows if value and value.strip()}
    return sorted(names)


def lifecycle_counts(
    session: Session, range_: TimeRange, team: str | None = None
) -> list[LifecycleCount]:
    """How many activities sit in each lifecycle status.

    Deliberately **not** completed-only, and deliberately not filtered on
    ``db_actual_end_date``: an activity that has not finished has no value on
    that axis, so filtering the strip by it would leave every status except the
    last one empty. The strip is filtered on the planned start instead, which
    is the date an unfinished activity actually has.

    Statuses with no activities are still returned, with a count of zero. A
    lifecycle strip that hides its empty stages changes shape as the data
    changes, and the reader cannot tell an empty stage from a missing one.
    """
    statement: Select[Any] = (
        select(ChangeRequest.u_state, func.count().label("count"))
        .where(
            ChangeRequest.u_state.in_(LIFECYCLE_SEQUENCE),
            *range_.applies_to(ChangeRequest.start_date),
            *team_filter(team),
        )
        .group_by(ChangeRequest.u_state)
    )
    counted = {row.u_state: int(row.count) for row in session.execute(statement).all()}
    return [
        LifecycleCount(
            u_state=state,
            label=CHANGE_U_STATE_LABELS.get(state, str(state)),
            count=counted.get(state, 0),
        )
        for state in LIFECYCLE_SEQUENCE
    ]


def lifecycle_records(
    session: Session,
    range_: TimeRange,
    team: str | None = None,
    *,
    u_state: int,
    offset: int = 0,
    limit: int = 10,
) -> dict[str, Any]:
    """A page of the activities in one lifecycle status, by the strip's own filter.

    Exactly the population :func:`lifecycle_counts` counts for that status - the same statuses,
    the same planned-start window, the same team - so the total here is the number on the shape
    that was clicked. Newest planned start first. A status that is not on the strip (Canceled
    included) is a ``ValueError``: it has no number to reconcile with.
    """
    if u_state not in LIFECYCLE_SEQUENCE:
        raise ValueError(f"unknown lifecycle status {u_state!r}")
    where = [
        ChangeRequest.u_state == u_state,
        *range_.applies_to(ChangeRequest.start_date),
        *team_filter(team),
    ]
    size = max(1, min(limit, 50))
    total = int(
        session.execute(select(func.count()).select_from(ChangeRequest).where(*where)).scalar_one()
    )
    rows = session.execute(
        select(
            ChangeRequest.sys_id,
            ChangeRequest.number,
            ChangeRequest.short_description,
            ChangeRequest.assignment_group,
            ChangeRequest.start_date,
        )
        .where(*where)
        .order_by(ChangeRequest.start_date.desc().nullslast(), ChangeRequest.sys_id.asc())
        .offset(max(0, offset))
        .limit(size)
    ).all()
    return {
        "status_key": str(u_state),
        "status_label": CHANGE_U_STATE_LABELS.get(u_state, str(u_state)),
        "total": total,
        "offset": max(0, offset),
        "limit": size,
        "records": [
            {
                "team_id": row.assignment_group.strip() if row.assignment_group else None,
                "team_name": _team_label(row.assignment_group),
                "mapping_status": "mapped" if (row.assignment_group or "").strip() else "none",
                "sys_id": row.sys_id,
                "number": row.number,
                "short_description": row.short_description,
                "date": row.start_date.isoformat() if row.start_date else None,
            }
            for row in rows
        ],
    }


NO_TEAM = "none"
BAR_MEASURES = {
    "delay": "Delay",
    "overrun": "Overrun",
    "nature": "Type",
}


def bar_records(
    session: Session,
    range_: TimeRange,
    team: str | None = None,
    *,
    measure: str,
    group: str | None,
    change_type: str | None = None,
    offset: int = 0,
    limit: int = 10,
) -> dict[str, Any]:
    """A page of the completed activities behind one team's bar - or one type segment of it.

    The chart's own predicate: the completed activities of the range (and team), narrowed to the
    team the bar names (its stored name; ``none`` is the activities with no team), and, for the
    delay and overrun charts, to those that have the measure - so the total is the bar's own
    contributing count. The type chart counts every completed activity, so it narrows by the
    segment's type instead. Most affected first.
    """
    if measure not in BAR_MEASURES:
        raise ValueError(f"unknown measure {measure!r}")
    where = list(_scope(range_, team))
    if measure == "delay":
        value = _seconds(ChangeRequest.db_delay_duration)
        where.append(value.isnot(None))
    elif measure == "overrun":
        value = ChangeRequest.db_actual_percents_exceeded
        where.append(value.isnot(None))
    else:
        value = None
        if change_type:
            where.append(effective_change_type() == change_type)
    if group in (NO_TEAM, UNASSIGNED_TEAM_LABEL):
        where.append(
            or_(
                ChangeRequest.assignment_group.is_(None),
                func.btrim(ChangeRequest.assignment_group) == "",
            )
        )
    elif group:
        where.append(func.btrim(ChangeRequest.assignment_group) == group.strip())

    size = max(1, min(limit, 50))
    total = int(
        session.execute(select(func.count()).select_from(ChangeRequest).where(*where)).scalar_one()
    )
    order = [
        nullslast(value.desc())
        if value is not None
        else ChangeRequest.db_actual_end_date.desc().nullslast(),
        ChangeRequest.sys_id.asc(),
    ]
    rows = session.execute(
        select(
            ChangeRequest.sys_id,
            ChangeRequest.number,
            ChangeRequest.short_description,
            ChangeRequest.assignment_group,
            ChangeRequest.db_actual_end_date,
            (value if value is not None else literal(None)).label("measured"),
            effective_change_type().label("change_type"),
        )
        .where(*where)
        .order_by(*order)
        .offset(max(0, offset))
        .limit(size)
    ).all()
    return {
        "status_key": measure,
        "status_label": BAR_MEASURES[measure],
        "total": total,
        "offset": max(0, offset),
        "limit": size,
        "records": [
            {
                "team_id": row.assignment_group.strip() if row.assignment_group else None,
                "team_name": _team_label(row.assignment_group),
                "mapping_status": "mapped" if (row.assignment_group or "").strip() else "none",
                "sys_id": row.sys_id,
                "number": row.number,
                "short_description": row.short_description,
                "date": row.db_actual_end_date.isoformat() if row.db_actual_end_date else None,
                # Delay is seconds, overrun a percentage; the page says which by the chart opened.
                "quantity": float(row.measured) if row.measured is not None else None,
                "unit": {"delay": "seconds", "overrun": "percent"}.get(measure),
                "nature_label": row.change_type if measure == "nature" else None,
            }
            for row in rows
        ],
    }


def _average_by_team(
    session: Session, range_: TimeRange, team: str | None, value: Any
) -> list[TeamValue]:
    """Average one measure per team over the completed population."""
    statement: Select[Any] = (
        select(
            ChangeRequest.assignment_group,
            func.avg(value).label("average"),
            func.count(value).label("contributing"),
        )
        .where(*_scope(range_, team))
        .group_by(ChangeRequest.assignment_group)
    )
    rows = [
        TeamValue(
            team=_team_label(row.assignment_group),
            value=float(row.average) if row.average is not None else None,
            contributing=int(row.contributing),
        )
        for row in session.execute(statement).all()
    ]
    # Largest first: the question both charts ask is "who is worst", and an
    # alphabetical axis buries the answer in the middle. Truncated after that
    # sort, so the five returned are the five the question is about; a team
    # with no measurable value sorts last and is the first to fall off.
    ranked = sorted(rows, key=lambda item: (item.value is None, -(item.value or 0), item.team))
    return ranked[:TEAM_CHART_LIMIT]


def average_delay_by_team(
    session: Session, range_: TimeRange, team: str | None = None
) -> list[TeamValue]:
    """Average delay per team, in seconds, over completed activities."""
    return _average_by_team(session, range_, team, _seconds(ChangeRequest.db_delay_duration))


def average_overrun_by_team(
    session: Session, range_: TimeRange, team: str | None = None
) -> list[TeamValue]:
    """Average percentage overrun per team, over completed activities."""
    return _average_by_team(session, range_, team, ChangeRequest.db_actual_percents_exceeded)


def _top(
    session: Session, range_: TimeRange, team: str | None, measure: Any, positive: Any
) -> list[Any]:
    """The worst ten eligible activities by one measure.

    **The population is the eligible one, not the measured one.** Both tables
    rank the same set: the shared filters, completed, canceled already excluded
    by construction - ``u_state`` 4 is not 3, so there is no separate exclusion
    to forget and no way to rank first and remove canceled afterwards. Ten rows
    come back whenever ten eligible activities exist.

    **Only an activity that really was late, or really overran, is listed.** The
    owner asked for the tables to show no activity with 0.00 % overrun, with no
    delay, or with nothing (``-``) in either column: a table of *the biggest
    delays* has no business listing an activity that was not delayed, and an
    activity whose figure is missing has nothing to rank by. So ``positive``
    keeps a row only when its measure is greater than zero, which also drops
    NULL (unavailable). The table can therefore hold fewer than ten rows - or
    none - and says nothing is late rather than padding itself.

    Ordering is fully specified rather than left to the planner: the measure
    descending with NULLs last, then the completion timestamp descending so the
    most recent of two equal values leads, then ``sys_id`` so two activities
    that finished in the same second still order the same way on every request.
    """
    statement: Select[Any] = (
        select(
            ChangeRequest.number,
            ChangeRequest.sys_id,
            ChangeRequest.short_description,
            ChangeRequest.assignment_group,
            ChangeRequest.end_date,
            ChangeRequest.db_actual_end_date,
            _seconds(ChangeRequest.db_delay_duration).label("delay_seconds"),
            _seconds(ChangeRequest.db_duration).label("planned_seconds"),
            _seconds(ChangeRequest.db_actual_duration).label("actual_seconds"),
            ChangeRequest.db_actual_percents_exceeded,
        )
        .where(*_scope(range_, team), positive)
        .order_by(
            nullslast(measure.desc()),
            nullslast(ChangeRequest.db_actual_end_date.desc()),
            ChangeRequest.sys_id.asc(),
        )
        .limit(TOP_LIMIT)
    )
    return list(session.execute(statement).all())


def top_delayed(session: Session, range_: TimeRange, team: str | None = None) -> list[Any]:
    """The ten most delayed completed activities."""
    return _top(
        session,
        range_,
        team,
        ChangeRequest.db_delay_duration,
        _seconds(ChangeRequest.db_delay_duration) > 0,
    )


def top_overrun(session: Session, range_: TimeRange, team: str | None = None) -> list[Any]:
    """The ten completed activities that overran their plan by the most."""
    return _top(
        session,
        range_,
        team,
        ChangeRequest.db_actual_percents_exceeded,
        ChangeRequest.db_actual_percents_exceeded > 0,
    )


def types_by_team(
    session: Session, range_: TimeRange, team: str | None = None
) -> tuple[list[str], list[dict[str, Any]]]:
    """The AI classification mix per team, over completed activities.

    Returns the type labels present and one row per team, so the frontend can
    draw a stacked bar without deciding which categories exist. At most
    :data:`TEAM_CHART_LIMIT` teams, the busiest first.

    ``db_change_type``, never ``u_type``. They are different dimensions - one
    is CloudVision's inference about what the work was, the other is the
    instance's own activity type - and answering a question about one with the
    other's data would be wrong in a way no reader could detect.

    Every activity has a category. ``effective_change_type()`` falls back to
    ``תחזוקה`` for anything a model has not classified, so the chart has no
    "unclassified" bucket: an operator reading a type breakdown wants a
    number they can act on for every team, and a bucket meaning "we do not
    know" is not one. Whether a given ``תחזוקה`` was chosen or defaulted is a
    provenance question, answered in ``change_classifications``.
    """
    change_type = effective_change_type()
    statement: Select[Any] = (
        select(
            ChangeRequest.assignment_group,
            change_type.label("db_change_type"),
            func.count().label("count"),
        )
        .where(*_scope(range_, team))
        .group_by(ChangeRequest.assignment_group, change_type)
    )

    by_team: dict[str, dict[str, int]] = {}
    labels: list[str] = []
    for row in session.execute(statement).all():
        # Never None: the expression coalesces to the default category, so
        # every completed activity lands in one of the seven.
        label = row.db_change_type
        if label not in labels:
            labels.append(label)
        bucket = by_team.setdefault(_team_label(row.assignment_group), {})
        bucket[label] = bucket.get(label, 0) + int(row.count)

    ordered = sorted(labels)

    teams = [
        {
            "team": name,
            "counts": {label: buckets.get(label, 0) for label in ordered},
            "total": sum(buckets.values()),
        }
        for name, buckets in by_team.items()
    ]
    teams.sort(key=lambda item: (-item["total"], item["team"]))
    teams = teams[:TEAM_CHART_LIMIT]

    # The labels are recomputed from the teams that survived. Otherwise the
    # legend would name a category that only a truncated team had, and the
    # reader would look for a colour that appears in no bar.
    present = sorted({label for row in teams for label, count in row["counts"].items() if count})
    for row in teams:
        row["counts"] = {label: row["counts"].get(label, 0) for label in present}
    return present, teams


def as_decimal(value: Any) -> Decimal | None:
    """A percentage as a Decimal, or None. Never a coerced zero."""
    return None if value is None else Decimal(str(value))


__all__ = [
    "EXECUTION_AXIS",
    "LIFECYCLE_SEQUENCE",
    "TEAM_CHART_LIMIT",
    "TOP_LIMIT",
    "UNASSIGNED_TEAM_LABEL",
    "UNCLASSIFIED_LABEL",
    "LifecycleCount",
    "TeamValue",
    "average_delay_by_team",
    "average_overrun_by_team",
    "completed",
    "distinct_teams",
    "lifecycle_counts",
    "lifecycle_records",
    "team_filter",
    "top_delayed",
    "top_overrun",
    "types_by_team",
]
