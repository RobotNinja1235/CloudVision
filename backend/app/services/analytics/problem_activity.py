"""Problem analytics, computed in PostgreSQL.

A Problem is an internal fault or outage the company had. It is not a customer
ticket - that is `incident`, and the two are never mixed here, in the labels or
in the population.

Four decisions govern the module.

**One population, one axis.** Everything range-scoped on this page counts the
same set: problems whose ``opened_at`` falls in the selected window. The KPI
cards, the trend, all three distributions and the resolution ranking are cuts
of that one set, so two numbers on the page can always be compared. The single
exception is the longest-open snapshot, which takes no range at all - "what is
still open now" is not a question about a past window, and CloudVision stores
no problem state history to answer one with.

**``active`` decides open from closed; ``state`` describes the lifecycle.** The
source contract documents ``active`` as whether the record is open, and it
cannot drift when the instance adds a choice - a hardcoded list of open state
numbers certainly would. ``state`` carries the detail, and the two can and do
disagree in real data. That disagreement is *counted and reported*, never
silently resolved in favour of one of them: see :func:`summary`.

**A duration is only a duration when it is one.** ``resolved_at - opened_at``
is reported only where both endpoints exist and the interval is strictly
positive. An inverted or zero pair is a source fault; the problem stays in
every list and count it belongs to, and contributes nothing to the average.

**WhatsApp cannot reach any of this.** Not one query below joins the
correlation tables, so no amount of message traffic can move a problem count.
Messages appear in :func:`detail` alone, under one problem, deduplicated by
canonical message identity.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Literal

from sqlalchemy import Select, case, distinct, func, nullslast, select, true
from sqlalchemy.orm import Session

from app.models.correlation import MessageRecordLink
from app.models.organization import Team
from app.models.servicenow import (
    PROBLEM_RESOLVED_STATES,
    PROBLEM_TABLE,
    CmdbCiService,
    Problem,
)
from app.models.sync import SourceRecord
from app.models.whatsapp import WhatsAppMessage
from app.schemas.time_range import TimeRange
from app.services.analytics.common import (
    MAPPING_MAPPED,
    MAPPING_NONE,
    MAPPING_UNMAPPED,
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
from app.services.whatsapp.source_key import occurred_at

#: The timestamp every range-scoped figure on this page filters on. Named
#: rather than implied: a chart that quietly used another one would describe a
#: different population while sitting beside these.
OPENED_AXIS = Problem.opened_at

#: The source system whose identities `source_records` indexes for the mirror.
SERVICENOW = "servicenow"

#: Bounds on the record lists. These endpoints exist so a chart has a path back
#: to the problems behind it, not so the browser can hold the mirror table.
MAX_RECORD_LIMIT = 50
DEFAULT_RECORD_LIMIT = 10


@dataclass(frozen=True)
class Narrowing:
    """How one chart dimension narrows the drill-down.

    Three states, deliberately not two. `None` cannot mean both "the caller did
    not filter on this" and "the caller wants the rows whose value is NULL" -
    and when it was asked to, the drill-down behind every NULL bar silently
    returned the entire population.

    Build one with :data:`ANY_VALUE`, :func:`only` or :data:`NULL_BUCKET`; the
    constructor is not meant to be called directly.
    """

    kind: Literal["any", "value", "null"]
    value: Any = None


#: No filtering on this dimension.
ANY_VALUE = Narrowing("any")

#: The rows whose value for this dimension is SQL NULL.
NULL_BUCKET = Narrowing("null")


def only(value: Any) -> Narrowing:
    """The rows whose value for this dimension equals ``value``."""
    return Narrowing("value", value)


def _narrow(column: Any, chosen: Narrowing) -> list[Any]:
    """One dimension's predicate, or none at all.

    ``IS NULL`` rather than ``= NULL``: the second is never true in SQL, so a
    NULL bucket built that way returns nothing and looks like an empty period.
    """
    if chosen.kind == "any":
        return []
    if chosen.kind == "null":
        return [column.is_(None)]
    return [column == chosen.value]


@dataclass(frozen=True)
class ResolutionDuration:
    """The average resolution duration, with the counts that qualify it."""

    average_seconds: float | None
    qualifying: int
    contributing: int


def state_label(state: int | None) -> tuple[str, str | None]:
    """The Hebrew label for a problem state, and its verified English display.

    Three outcomes, deliberately distinct. A known state gets its Hebrew label
    and the English display value discovery read from the instance. A state the
    instance has since added is shown as its raw number - visible, unclaimed,
    and never remapped onto a neighbouring meaning. A NULL state is neither.
    """
    if state is None:
        return "מצב לא ידוע", None
    display = servicenow_vocabulary.state_ladder("problem", hebrew=False).get(state)
    if display is None:
        return f"מצב {state}", None
    return servicenow_vocabulary.state_ladder("problem", hebrew=True)[state], display


def _seconds(expression: Any) -> Any:
    """An interval as a number of seconds, kept in ``numeric``."""
    return func.extract("epoch", expression)


def _in_range(range_: TimeRange, axis: Any = OPENED_AXIS) -> list[Any]:
    """The half-open predicates for the selected window.

    Delegated to Phase 12's ``applies_to`` so the ``>= from`` / ``< to``
    bracket is written in exactly one place in the codebase.
    """
    return range_.applies_to(axis)


def _resolution_seconds() -> Any:
    """Resolution duration in seconds, or NULL when there is no measurement.

    Three outcomes, and the distinction between the last two is the point.

    **NULL when an endpoint is missing.** Subtracting from NULL yields NULL, so
    a problem with no opening or no resolution is simply unmeasured.

    **NULL when the interval is inverted.** A resolution before its opening is
    arithmetic nonsense presented as a measurement. The problem stays in the
    qualifying population and contributes nothing, which is what makes the gap
    between the two counts visible.

    **Zero when the two are equal.** This is a *measured* duration, not a
    missing one: the source says the problem was opened and resolved in the
    same second. An earlier version wrapped this in ``NULLIF(..., 0)`` and lost
    it, which dropped real rows out of the ranking and biased the average
    upward by silently removing its smallest members.
    """
    delta = _seconds(Problem.resolved_at - Problem.opened_at)
    return case((delta >= 0, delta), else_=None)


def _disagrees() -> Any:
    """Whether this row's ``active`` and ``state`` tell different stories.

    Open with a finished lifecycle state, or closed with an unfinished one.
    Neither is impossible in ServiceNow and both appear in real data; what
    would be wrong is to pick a winner and show a clean number that hides it.
    """
    finished = Problem.state.in_(PROBLEM_RESOLVED_STATES)
    return (Problem.active.is_(True) & finished) | (
        Problem.active.is_(False) & Problem.state.isnot(None) & ~finished
    )


def summary(session: Session, range_: TimeRange, *, team: str | None = None) -> dict[str, Any]:
    """The headline figures, all cut from the one selected population.

    `team` narrows that population to one assignment group; every figure below
    is then about that group's problems and nothing else.

    "Opened" is the population. "Open now" and "closed now" are that same
    population split by its current ``active`` flag, which is why they add up
    to it once the unknown count is included - and why neither is a claim about
    every open problem in the instance. A problem opened last March and still
    open today is not counted here at all; that question is the snapshot's.

    ``active IS NULL`` is neither open nor closed. It is reported on its own so
    the three numbers reconcile without anyone having to assume where it went.
    """
    row = session.execute(
        select(
            func.count().label("opened"),
            func.count().filter(Problem.active.is_(True)).label("still_open"),
            func.count().filter(Problem.active.is_(False)).label("closed"),
            func.count().filter(Problem.active.is_(None)).label("unknown_active"),
            func.count().filter(_disagrees()).label("disagreeing"),
            func.count()
            .filter(Problem.resolved_at.isnot(None), Problem.opened_at.isnot(None))
            .label("with_endpoints"),
            func.avg(_resolution_seconds()).label("duration_avg"),
            func.count(_resolution_seconds()).label("duration_n"),
        )
        .select_from(Problem.__table__)
        .where(*_in_range(range_), *team_filter(Problem.assignment_group, team))
    ).one()

    return {
        "opened_count": int(row.opened),
        "still_open_count": int(row.still_open),
        "closed_count": int(row.closed),
        "unknown_active_count": int(row.unknown_active),
        "state_disagreement_count": int(row.disagreeing),
        "resolution_duration": ResolutionDuration(
            average_seconds=float(row.duration_avg) if row.duration_avg is not None else None,
            qualifying=int(row.with_endpoints),
            contributing=int(row.duration_n),
        ),
    }


def opened_trend(session: Session, range_: TimeRange, *, team: str | None = None) -> dict[str, Any]:
    """Problems opened over time, one series on one axis.

    Granularity is decided from the span by the shared rule, so a bar and the
    filter that produced it can never describe different periods. Empty buckets
    are generated rather than omitted: a quiet week is a visible zero, not a
    gap the chart interpolates through.
    """
    size = bucket_size(range_)
    bucket = bucket_expression(size, range_.timezone, OPENED_AXIS)
    statement: Select[Any] = (
        select(bucket.label("bucket"), func.count().label("count"))
        .where(*_in_range(range_), *team_filter(Problem.assignment_group, team))
        .group_by(bucket)
    )
    counted = {row.bucket: int(row.count) for row in session.execute(statement).all()}

    points: list[dict[str, Any]] = []
    total = 0
    for start in bucket_series(range_, size):
        opened = counted.get(start, 0)
        total += opened
        points.append({"bucket_start": start.isoformat(), "opened": opened})

    return {"bucket": size, "points": points, "opened_total": total}


def opened_by_state(
    session: Session, range_: TimeRange, *, team: str | None = None
) -> tuple[list[dict[str, Any]], int]:
    """The selected population, by the lifecycle state each row carries now.

    Ordered by the raw value with NULL last, so `101, 102, 107` cannot come
    back as `101, 107, 102`. The order is numeric rather than a lifecycle
    sequence: nothing in the source establishes that 103 follows 102, and
    asserting one in a chart would be an inference dressed as a fact.
    """
    rows = session.execute(
        select(Problem.state, func.count().label("count"))
        .where(*_in_range(range_), *team_filter(Problem.assignment_group, team))
        .group_by(Problem.state)
        .order_by(nullslast(Problem.state.asc()))
    ).all()

    buckets: list[dict[str, Any]] = []
    total = 0
    for index, (state, count) in enumerate(rows):
        value = int(state) if state is not None else None
        label, display = state_label(value)
        buckets.append(
            {
                "state": value,
                "label": label,
                "display_value": display,
                "sort_order": index,
                "count": int(count),
            }
        )
        total += int(count)
    return buckets, total


def opened_by_team(
    session: Session, range_: TimeRange, *, team: str | None = None
) -> tuple[list[dict[str, Any]], int]:
    """The selected population, by the owning assignment group.

    Grouped by the stable ServiceNow identity and named afterwards.
    ``teams.servicenow_group_sys_id`` carries no unique constraint, so joining
    it before grouping would multiply rows and inflate a count whenever two
    team rows claim one group. Resolving after aggregation means a duplicate
    mapping can only ever affect a label.

    The identity is returned whether or not it resolves. A group with no local
    team is a real owner CloudVision cannot yet name, and dropping those rows
    would under-report the teams that own the most faults.
    """
    rows = session.execute(
        select(Problem.assignment_group, func.count().label("count"))
        .where(*_in_range(range_), *team_filter(Problem.assignment_group, team))
        .group_by(Problem.assignment_group)
        .order_by(func.count().desc(), nullslast(Problem.assignment_group.asc()))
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


def opened_by_service(
    session: Session, range_: TimeRange, *, team: str | None = None
) -> tuple[list[dict[str, Any]], int]:
    """The selected population, by the affected cloud service.

    ``problem.business_service`` is a reference to ``cmdb_ci_service``, which is
    the catalogue's own authority, so the name comes from there and from
    nowhere else. CloudVision does not keep a second service list to label a
    chart with, and it never writes this one.

    The join is a left join from the aggregate, for the same reason the team
    labels are applied after grouping: a service row that is missing from the
    mirror must leave the count alone and cost only a name. ``sys_id`` is the
    catalogue's primary key, so it cannot multiply a row - but the count is
    computed first regardless, because that property is the catalogue's to keep
    and not this module's to depend on.
    """
    counted = (
        select(Problem.business_service.label("service_id"), func.count().label("count"))
        .where(*_in_range(range_), *team_filter(Problem.assignment_group, team))
        .group_by(Problem.business_service)
        .subquery()
    )
    rows = session.execute(
        select(counted.c.service_id, counted.c.count, CmdbCiService.name)
        .select_from(counted)
        .outerjoin(CmdbCiService, CmdbCiService.sys_id == counted.c.service_id)
        .order_by(counted.c.count.desc(), nullslast(counted.c.service_id.asc()))
    ).all()

    buckets: list[dict[str, Any]] = []
    total = 0
    for service_id, count, name in rows:
        buckets.append(
            {
                "service_id": service_id,
                "service_name": name,
                # Three states, like the team mapping beside it: named, present
                # but unknown to the catalogue, or never set on the record.
                "mapping_status": (
                    MAPPING_NONE
                    if service_id is None
                    else MAPPING_MAPPED
                    if name is not None
                    else MAPPING_UNMAPPED
                ),
                "count": int(count),
            }
        )
        total += int(count)
    return buckets, total


def _claimants_lateral() -> Any:
    """Every active team display name claiming this row's assignment group.

    Aggregated *before* the join, which is what makes it structurally
    impossible for a duplicate mapping row to duplicate a problem in a list.
    """
    return (
        select(func.array_agg(distinct(Team.display_name)).label("names"))
        .where(
            Team.servicenow_group_sys_id == Problem.assignment_group,
            Team.active.is_(True),
        )
        .lateral("claimants")
    )


def longest_open(
    session: Session, *, limit: int = DEFAULT_RECORD_LIMIT, team: str | None = None
) -> dict[str, Any]:
    """The longest-standing currently open problems, in one statement.

    A snapshot, so it takes no range: "still open now" cannot be answered for a
    past instant, because CloudVision stores one synchronised row per problem
    and no state history.

    **One statement, because a snapshot is a claim about one instant.** The
    capture time, the ranked rows, each row's age and both exclusion counts all
    derive from the same ``capture`` CTE. Reading the clock separately would
    leave ``age_seconds`` measured against an instant the rest of the response
    never saw, and the response would still look perfectly reasonable.

    A row whose ``opened_at`` is in the future is invalid source data. It is
    excluded and counted rather than clamped: turning a negative age into zero
    would present a data fault as a brand-new outage, which is both wrong and
    invisible.
    """
    bounded = max(1, min(limit, MAX_RECORD_LIMIT))
    owned = team_filter(Problem.assignment_group, team)
    capture = select(func.statement_timestamp().label("captured_at")).cte("capture")

    counts = (
        select(
            func.count().filter(Problem.opened_at.is_(None)).label("missing"),
            func.count().filter(Problem.opened_at > capture.c.captured_at).label("future"),
        )
        .select_from(Problem.__table__)
        .join(capture, true())
        .where(Problem.active.is_(True), *owned)
        .cte("counts")
    )

    claimants = _claimants_lateral()
    eligible = (
        select(
            Problem.sys_id.label("sys_id"),
            Problem.number.label("number"),
            Problem.short_description.label("short_description"),
            Problem.state.label("state"),
            Problem.assignment_group.label("assignment_group"),
            Problem.business_service.label("business_service"),
            CmdbCiService.name.label("service_name"),
            Problem.opened_at.label("opened_at"),
            _seconds(capture.c.captured_at - Problem.opened_at).label("age_seconds"),
            claimants.c.names.label("team_names"),
            source_group_name(Problem.assignment_group).label("source_team_name"),
        )
        .select_from(Problem.__table__)
        .join(capture, true())
        .outerjoin(claimants, true())
        .outerjoin(CmdbCiService, CmdbCiService.sys_id == Problem.business_service)
        .where(
            Problem.active.is_(True),
            Problem.opened_at.isnot(None),
            Problem.opened_at <= capture.c.captured_at,
            *owned,
        )
        .order_by(Problem.opened_at.asc(), Problem.sys_id.asc())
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
            eligible.c.state,
            eligible.c.assignment_group,
            eligible.c.business_service,
            eligible.c.service_name,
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

    problems = [_ranked_row(row, age=float(row.age_seconds)) for row in rows if row.sys_id]
    first = _capture_row(rows, "/open/longest")
    return {
        "captured_at": first.captured_at,
        "problems": problems,
        "missing_opened_at_count": int(first.missing),
        "invalid_future_opened_at_count": int(first.future),
    }


def longest_resolution(
    session: Session,
    range_: TimeRange,
    *,
    limit: int = DEFAULT_RECORD_LIMIT,
    team: str | None = None,
) -> dict[str, Any]:
    """The selected population's slowest resolutions.

    Ranked on ``resolved_at - opened_at`` and on nothing else. ``sys_updated_on``
    is not a resolution time - it moves whenever anything on the record moves,
    including a comment added months later - so a problem missing either real
    endpoint is excluded and counted rather than measured against a substitute.

    Same population as every other range panel: opened in the window. A problem
    opened before it and resolved inside it is not here, because this ranks how
    long the problems of this period took, not what happened to land in it.
    """
    bounded = max(1, min(limit, MAX_RECORD_LIMIT))
    owned = team_filter(Problem.assignment_group, team)
    duration = _seconds(Problem.resolved_at - Problem.opened_at)

    excluded = int(
        session.execute(
            select(func.count())
            .select_from(Problem.__table__)
            .where(*_in_range(range_), *owned, _resolution_seconds().is_(None))
        ).scalar_one()
    )

    claimants = _claimants_lateral()
    rows = session.execute(
        select(
            Problem.sys_id,
            Problem.number,
            Problem.short_description,
            Problem.state,
            Problem.assignment_group,
            Problem.business_service,
            CmdbCiService.name.label("service_name"),
            Problem.opened_at,
            Problem.resolved_at,
            duration.label("resolution_seconds"),
            claimants.c.names.label("team_names"),
            source_group_name(Problem.assignment_group).label("source_team_name"),
        )
        .select_from(Problem.__table__)
        .outerjoin(claimants, true())
        .outerjoin(CmdbCiService, CmdbCiService.sys_id == Problem.business_service)
        .where(*_in_range(range_), *owned, _resolution_seconds().isnot(None))
        .order_by(duration.desc(), Problem.sys_id.asc())
        .limit(bounded)
    ).all()

    return {
        "problems": [_ranked_row(row, resolution=float(row.resolution_seconds)) for row in rows],
        "excluded_count": excluded,
    }


def _ranked_row(
    row: Any, *, age: float | None = None, resolution: float | None = None
) -> dict[str, Any]:
    """One record as every ranked list returns it.

    The same shape for both tables, so the frontend renders one row component
    and neither list can quietly grow a field the other lacks.
    """
    mapping = mapping_from_claimants(row.assignment_group, row.team_names, row.source_team_name)
    label, display = state_label(int(row.state) if row.state is not None else None)
    return {
        "sys_id": row.sys_id,
        "number": row.number,
        "short_description": row.short_description,
        "state": int(row.state) if row.state is not None else None,
        "state_label": label,
        "state_display_value": display,
        "team_id": row.assignment_group,
        "team_name": mapping.name,
        "mapping_status": mapping.status,
        "service_id": row.business_service,
        "service_name": row.service_name,
        "opened_at": row.opened_at.isoformat() if row.opened_at else None,
        "age_seconds": age,
        "resolution_seconds": resolution,
    }


def _capture_row(rows: list[Any], endpoint: str) -> Any:
    """The capture row every snapshot statement is guaranteed to return.

    The statement cross-joins a one-row ``capture`` CTE, so PostgreSQL always
    yields at least one row even when nothing matches the outer join. An empty
    result means the statement was not the one this function built, and the
    honest response is to say so rather than to invent a capture instant.
    """
    if not rows:
        raise RuntimeError(f"{endpoint} snapshot returned no capture row")
    return rows[0]


def records(
    session: Session,
    range_: TimeRange,
    *,
    state: Narrowing = ANY_VALUE,
    team: Narrowing = ANY_VALUE,
    service: Narrowing = ANY_VALUE,
    limit: int = DEFAULT_RECORD_LIMIT,
) -> dict[str, Any]:
    """The problems behind one chart value.

    The drill-down seam. Every filter here names a dimension one of the charts
    groups by, applied over the same population with the same predicates, so
    the list a reader opens from a bar contains exactly the rows that bar
    counted - and ``total`` says so even when the returned list is capped.

    Each dimension takes a :class:`Narrowing` rather than an optional value,
    which is what makes the NULL bar openable: the chart groups NULL into its
    own bucket, so the drill-down needs a way to ask for exactly that bucket
    and not for "everything".

    The filters are deliberately identity-based. A team is a ``sys_id`` and a
    service is a ``sys_id``; matching on a display name would fail for every
    group CloudVision cannot yet name, which is most of them.
    """
    bounded = max(1, min(limit, MAX_RECORD_LIMIT))
    predicates: list[Any] = [
        *_in_range(range_),
        *_narrow(Problem.state, state),
        *_narrow(Problem.assignment_group, team),
        *_narrow(Problem.business_service, service),
    ]

    total = int(
        session.execute(
            select(func.count()).select_from(Problem.__table__).where(*predicates)
        ).scalar_one()
    )

    claimants = _claimants_lateral()
    rows = session.execute(
        select(
            Problem.sys_id,
            Problem.number,
            Problem.short_description,
            Problem.state,
            Problem.assignment_group,
            Problem.business_service,
            CmdbCiService.name.label("service_name"),
            Problem.opened_at,
            Problem.resolved_at,
            claimants.c.names.label("team_names"),
            source_group_name(Problem.assignment_group).label("source_team_name"),
        )
        .select_from(Problem.__table__)
        .outerjoin(claimants, true())
        .outerjoin(CmdbCiService, CmdbCiService.sys_id == Problem.business_service)
        .where(*predicates)
        .order_by(Problem.opened_at.desc(), Problem.sys_id.asc())
        .limit(bounded)
    ).all()

    return {
        "problems": [
            _ranked_row(row)
            | {"resolved_at": row.resolved_at.isoformat() if row.resolved_at else None}
            for row in rows
        ],
        "total": total,
    }


def correlated_messages(session: Session, sys_id: str) -> list[dict[str, Any]]:
    """The WhatsApp messages linked to one problem.

    The join runs through ``source_records``, which is the cross-source
    identity index, because that is what ``message_record_links`` points at. It
    is the established mapping and there is no second one: a link is
    ``(canonical message, source record)``, and the source record for a problem
    is ``(servicenow, problem, sys_id)``.

    Canonical message identity, never occurrence identity. The same message can
    arrive through several WhatsApp exports and
    ``whatsapp_message_occurrences`` records each arrival; joining that would
    show one human sentence three times because it was exported three times.

    Evidence only. Nothing here can change a state, a timestamp, an owning team
    or an affected service - and nothing that counts problems calls this.
    """
    rows = session.execute(
        select(
            WhatsAppMessage.id,
            # The time is the key's high bits; the sender as written is the
            # only sender stored. See `services.whatsapp.source_key`.
            WhatsAppMessage.source_key,
            WhatsAppMessage.sender_raw,
            WhatsAppMessage.message_text,
            MessageRecordLink.correlation_status,
            MessageRecordLink.confidence,
        )
        .select_from(SourceRecord)
        .join(MessageRecordLink, MessageRecordLink.source_record_id == SourceRecord.id)
        .join(WhatsAppMessage, WhatsAppMessage.id == MessageRecordLink.whatsapp_message_id)
        .where(
            SourceRecord.source_name == SERVICENOW,
            SourceRecord.source_table == PROBLEM_TABLE,
            SourceRecord.source_record_id == sys_id,
            # A rejected link is a reviewed decision that these are unrelated.
            # Showing it as context would put the reviewer's "no" on the page
            # as if it were a "yes".
            MessageRecordLink.correlation_status != "rejected",
        )
        # Chronological by construction: the key's high bits are the timestamp
        # and its low bits the within-second source order, so this is a total
        # order with no undated case to push to the end.
        .order_by(WhatsAppMessage.source_key.asc())
    ).all()

    return [
        {
            "message_id": row.id,
            "message_timestamp": occurred_at(row.source_key).isoformat(),
            "sender": row.sender_raw,
            "text": row.message_text,
            "correlation_status": row.correlation_status,
            "confidence": float(row.confidence) if row.confidence is not None else None,
        }
        for row in rows
    ]


def detail(session: Session, sys_id: str) -> dict[str, Any] | None:
    """One problem, with everything an operator needs to understand it.

    Returns ``None`` when no such problem is mirrored, so the caller can answer
    404 rather than an empty record that looks like a problem with no fields.

    The correlated messages are fetched separately rather than joined. A join
    would return one row per message and the problem's own fields would repeat
    down them - harmless to read and exactly the shape that turns into a
    double count the first time somebody aggregates over it.
    """
    claimants = _claimants_lateral()
    description = getattr(Problem, servicenow_vocabulary.problem_description_column())
    row = session.execute(
        select(
            Problem.sys_id,
            Problem.number,
            Problem.short_description,
            description.label("description"),
            Problem.cause_notes,
            Problem.state,
            Problem.active,
            Problem.opened_at,
            Problem.resolved_at,
            Problem.assignment_group,
            Problem.assigned_to,
            Problem.business_service,
            CmdbCiService.name.label("service_name"),
            claimants.c.names.label("team_names"),
            source_group_name(Problem.assignment_group).label("source_team_name"),
            # The same rule as everywhere else, from the same helper: a
            # second copy of this expression is a second place for zero to go
            # missing.
            _resolution_seconds().label("resolution_seconds"),
        )
        .select_from(Problem.__table__)
        .outerjoin(claimants, true())
        .outerjoin(CmdbCiService, CmdbCiService.sys_id == Problem.business_service)
        .where(Problem.sys_id == sys_id)
    ).one_or_none()

    if row is None:
        return None

    mapping = mapping_from_claimants(row.assignment_group, row.team_names, row.source_team_name)
    label, display = state_label(int(row.state) if row.state is not None else None)
    return {
        "sys_id": row.sys_id,
        "number": row.number,
        "short_description": row.short_description,
        "description": row.description,
        "cause_notes": row.cause_notes,
        "state": int(row.state) if row.state is not None else None,
        "state_label": label,
        "state_display_value": display,
        "active": row.active,
        "opened_at": row.opened_at.isoformat() if row.opened_at else None,
        "resolved_at": row.resolved_at.isoformat() if row.resolved_at else None,
        "resolution_seconds": (
            float(row.resolution_seconds) if row.resolution_seconds is not None else None
        ),
        "team_id": row.assignment_group,
        "team_name": mapping.name,
        "mapping_status": mapping.status,
        # The referenced user's identity. CloudVision mirrors no `sys_user`
        # table, so there is no name to resolve it to and none is invented.
        "assigned_to_id": row.assigned_to,
        "service_id": row.business_service,
        "service_name": row.service_name,
        "messages": correlated_messages(session, sys_id),
    }


__all__ = [
    "ANY_VALUE",
    "DEFAULT_RECORD_LIMIT",
    "MAX_RECORD_LIMIT",
    "NULL_BUCKET",
    "OPENED_AXIS",
    "Narrowing",
    "ResolutionDuration",
    "correlated_messages",
    "detail",
    "longest_open",
    "longest_resolution",
    "opened_by_service",
    "opened_by_state",
    "opened_by_team",
    "only",
    "opened_trend",
    "records",
    "state_label",
    "summary",
]
