"""Change-activity aggregation, computed in PostgreSQL.

Every number this module returns is produced by the database. Nothing here
sends rows to a caller to be added up, and nothing here recomputes a Phase 06
derived value - `unused_percent_actual_db`, `exceeded_percent_actual_db` and
`duration_delay_db` arrive already correct and are only aggregated.

Two decisions govern the whole module.

**Two time axes, because there are two kinds of question.**

*Execution quality* - how much of a planned window went unused, how far a
change overran, how late it finished - is a property of a *finished* execution.
Phase 06 leaves those columns NULL until a change closes. So those metrics are
filtered on ``date_end_actual_db``: "activities completed in this period, and
how they went". Filtering them by planned start would place a change that ran
in January and closed in March into January, reporting a delay that was not
knowable there.

*Volume and mix* - how many activities, of which types - is a question about
what was scheduled. Most of the corpus has no observed transition history at
all (the one-time historical import produces none), so putting volume on the
execution axis would silently discard most of it. Those metrics filter on
``start_date``.

Membership is by point, not overlap: an activity spanning the range but
starting before it does not appear. Overlap semantics belong to the Phase 18
calendar, which has a real reason for them.

**A missing metric is not zero.** `AVG` skips NULL, which is right, but the
skipping has to be *visible*: every average is returned with the size of its
population and the number of records that actually carried a value. A NULL
average stays None.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timedelta
from typing import Any
from zoneinfo import ZoneInfo

from sqlalchemy import Integer, Select, func, select
from sqlalchemy.orm import Session

from app.models.change_analysis import ChangeTypeValue
from app.models.organization import Team
from app.models.servicenow import ChangeRequest
from app.schemas.time_range import TimeRange

#: The column each metric group is filtered on. Named rather than implied,
#: because the difference between them is the difference between two answers.
EXECUTION_AXIS = ChangeRequest.date_end_actual_db
PLANNED_AXIS = ChangeRequest.start_date

#: Upper bound on the longest-delayed list, whatever a caller asks for.
MAX_ACTIVITY_LIMIT = 50
DEFAULT_ACTIVITY_LIMIT = 10

#: Trend granularity, decided from the span so the frontend cannot label a
#: bucket differently from the way the backend built it.
DAY_BUCKET_MAX_DAYS = 31
WEEK_BUCKET_MAX_DAYS = 184

#: The key used for records with no accepted classification.
UNCLASSIFIED_KEY = ""
UNCLASSIFIED_LABEL = "לא סווג"
#: Sorted after every real type, which all use the Phase 07 seed order.
UNCLASSIFIED_SORT = 10_000

#: How an assignment group resolved against the local team table. Four states,
#: not one boolean: "we have no team for this group" and "we have two teams
#: claiming it and cannot tell which" are different problems for whoever has to
#: fix the mapping, and collapsing them hides the one that is actionable.
MAPPING_MAPPED = "mapped"
MAPPING_UNMAPPED = "unmapped"
MAPPING_AMBIGUOUS = "ambiguous"
MAPPING_NONE = "none"


@dataclass(frozen=True)
class TeamMapping:
    """How one assignment group resolves, and the name to use if it does."""

    status: str
    name: str | None


@dataclass(frozen=True)
class Average:
    """An average plus the two counts needed to read it honestly."""

    average: float | None
    qualifying: int
    contributing: int


@dataclass
class TeamMetrics:
    """Every execution-quality average for one assignment group."""

    team_id: str | None
    team_name: str | None
    mapping_status: str
    record_count: int = 0
    unused: Average = field(default_factory=lambda: Average(None, 0, 0))
    exceeded: Average = field(default_factory=lambda: Average(None, 0, 0))
    delay: Average = field(default_factory=lambda: Average(None, 0, 0))
    planned_duration: Average = field(default_factory=lambda: Average(None, 0, 0))
    actual_duration: Average = field(default_factory=lambda: Average(None, 0, 0))
    on_time: Average = field(default_factory=lambda: Average(None, 0, 0))


def _seconds(column: Any) -> Any:
    """An interval column as a number of seconds.

    Charts need a numeric axis, and averaging seconds keeps the arithmetic in
    ``numeric`` rather than routing it through a float representation.
    """
    return func.extract("epoch", column)


def _planned_duration_seconds() -> Any:
    """Planned duration, in seconds, per the Phase 06 definition.

    ``end_date - start_date``, and deliberately **not** ``calendar_duration``:
    that is a mirrored ServiceNow source fact whose business semantics
    discovery never established. A non-positive window yields NULL rather than
    zero, matching Phase 06's refusal to fabricate a divisor.
    """
    delta = ChangeRequest.end_date - ChangeRequest.start_date
    return func.nullif(func.greatest(func.extract("epoch", delta), 0), 0)


def _team_resolution(session: Session) -> dict[str, TeamMapping]:
    """ServiceNow assignment-group sys_id to how it resolves locally.

    Read as a small dictionary and applied **after** aggregation, on purpose.
    ``teams.servicenow_group_sys_id`` carries no unique constraint, so joining
    it to ``change_request`` before grouping would multiply rows and inflate
    every count and average whenever two team rows map to the same group. A
    duplicate mapping can then only affect a label, never a number.

    What that label may be is the harder question, and it is answered here
    rather than papered over.

    Two active teams claiming one assignment group is a local data problem with
    no correct answer in the data. Picking the lower ``teams.id`` would produce
    a stable label, but stability is not correctness: nothing makes the older
    row the true owner, and a confident team name shown against another team's
    work is worse than admitting the mapping is broken - it is wrong in a way
    the reader cannot see.

    So a conflict is reported as a conflict. The single exception is objective:
    if every active claimant carries the *same* display name, the answer does
    not depend on which row is chosen, so there is nothing to be ambiguous
    about and the shared name is used.
    """
    rows = session.execute(
        select(Team.servicenow_group_sys_id, Team.display_name)
        .where(Team.servicenow_group_sys_id.isnot(None), Team.active.is_(True))
        .order_by(Team.servicenow_group_sys_id, Team.id)
    ).all()

    claimants: dict[str, set[str]] = {}
    for group, name in rows:
        if group:
            claimants.setdefault(group, set()).add(name)

    resolved: dict[str, TeamMapping] = {}
    for group, names in claimants.items():
        if len(names) == 1:
            resolved[group] = TeamMapping(MAPPING_MAPPED, next(iter(names)))
        else:
            # Deliberately no name. There is no basis for choosing one, and
            # every candidate would be an assertion the data does not support.
            resolved[group] = TeamMapping(MAPPING_AMBIGUOUS, None)
    return resolved


def _resolve_team(group: str | None, resolution: dict[str, TeamMapping]) -> TeamMapping:
    """How one assignment group should be presented.

    A group absent from the map has no active local team; a NULL group is not a
    mapping failure at all, but work ServiceNow never assigned. Those are
    different facts and they get different states.
    """
    if group is None:
        return TeamMapping(MAPPING_NONE, None)
    return resolution.get(group, TeamMapping(MAPPING_UNMAPPED, None))


def _average(value: Any, qualifying: int, contributing: int) -> Average:
    """Build an average, keeping NULL as None.

    Coercing a missing measurement to zero is the single most tempting mistake
    in this module: it makes a chart look complete and silently drags every
    aggregate towards zero.
    """
    return Average(
        average=float(value) if value is not None else None,
        qualifying=qualifying,
        contributing=contributing,
    )


def _in_range(range_: TimeRange, axis: Any) -> list[Any]:
    """The half-open predicates for one axis.

    Delegated to Phase 12's ``applies_to`` so the ``>= from`` / ``< to``
    bracket is written in exactly one place in the codebase.
    """
    return range_.applies_to(axis)


#
# There is deliberately no "records excluded from this range for want of an
# axis" count here.
#
# A record whose axis timestamp is NULL is not *in* the selected range and not
# *outside* it either - it has no position on that axis at all, so no window
# can exclude it. Counting every NULL-axis row in the corpus and presenting the
# total beside a range-scoped metric asserted something the data cannot
# support: the number did not change when the range did, because it was never
# about the range.
#
# Coverage of the selected population is already reported truthfully, per
# metric, by `qualifying` and `contributing` on every Average. A corpus-wide
# data-quality census is a real and useful thing, but it is a different
# question from "what happened in this period", and it does not belong in a
# response whose every other field is scoped to a window.
#


def team_metrics(session: Session, range_: TimeRange) -> list[TeamMetrics]:
    """Execution-quality averages per team, over executions completed in range."""
    on_time_flag = func.sum(func.cast(ChangeRequest.duration_delay_db == timedelta(0), Integer))

    statement: Select[Any] = (
        select(
            ChangeRequest.assignment_group,
            func.count().label("records"),
            func.avg(ChangeRequest.unused_percent_actual_db).label("unused_avg"),
            func.count(ChangeRequest.unused_percent_actual_db).label("unused_n"),
            func.avg(ChangeRequest.exceeded_percent_actual_db).label("exceeded_avg"),
            func.count(ChangeRequest.exceeded_percent_actual_db).label("exceeded_n"),
            func.avg(_seconds(ChangeRequest.duration_delay_db)).label("delay_avg"),
            func.count(ChangeRequest.duration_delay_db).label("delay_n"),
            func.avg(_planned_duration_seconds()).label("planned_avg"),
            func.count(_planned_duration_seconds()).label("planned_n"),
            func.avg(_seconds(ChangeRequest.duration_actual_db)).label("actual_avg"),
            func.count(ChangeRequest.duration_actual_db).label("actual_n"),
            on_time_flag.label("on_time_n"),
        )
        .where(*_in_range(range_, EXECUTION_AXIS))
        .group_by(ChangeRequest.assignment_group)
        .order_by(func.count().desc(), ChangeRequest.assignment_group)
    )

    resolution = _team_resolution(session)
    results: list[TeamMetrics] = []
    for row in session.execute(statement).all():
        group = row.assignment_group
        mapping = _resolve_team(group, resolution)
        # An assignment group with no local mapping is reported as itself.
        # Dropping it would remove real work from the page; naming it would be
        # an invention.
        delay_n = int(row.delay_n)
        on_time_count = int(row.on_time_n or 0)
        results.append(
            TeamMetrics(
                team_id=group,
                team_name=mapping.name,
                mapping_status=mapping.status,
                record_count=int(row.records),
                unused=_average(row.unused_avg, int(row.records), int(row.unused_n)),
                exceeded=_average(row.exceeded_avg, int(row.records), int(row.exceeded_n)),
                delay=_average(row.delay_avg, int(row.records), delay_n),
                planned_duration=_average(row.planned_avg, int(row.records), int(row.planned_n)),
                actual_duration=_average(row.actual_avg, int(row.records), int(row.actual_n)),
                # A NULL delay means no planned end existed. That is neither on
                # time nor late, so it leaves both sides of the ratio.
                on_time=_average(
                    (on_time_count / delay_n) if delay_n else None,
                    int(row.records),
                    delay_n,
                ),
            )
        )
    return results


def summary(session: Session, range_: TimeRange) -> dict[str, Any]:
    """Headline numbers across every team, on both axes."""
    delay_n_col = func.count(ChangeRequest.duration_delay_db)
    on_time_col = func.sum(func.cast(ChangeRequest.duration_delay_db == timedelta(0), Integer))
    completed = session.execute(
        select(
            func.count().label("records"),
            func.avg(ChangeRequest.unused_percent_actual_db).label("unused_avg"),
            func.count(ChangeRequest.unused_percent_actual_db).label("unused_n"),
            func.avg(ChangeRequest.exceeded_percent_actual_db).label("exceeded_avg"),
            func.count(ChangeRequest.exceeded_percent_actual_db).label("exceeded_n"),
            func.avg(_seconds(ChangeRequest.duration_delay_db)).label("delay_avg"),
            delay_n_col.label("delay_n"),
            on_time_col.label("on_time_n"),
        ).where(*_in_range(range_, EXECUTION_AXIS))
    ).one()

    scheduled = int(
        session.execute(
            select(func.count())
            .select_from(ChangeRequest.__table__)
            .where(*_in_range(range_, PLANNED_AXIS))
        ).scalar_one()
    )

    records = int(completed.records)
    delay_n = int(completed.delay_n)
    on_time_count = int(completed.on_time_n or 0)
    return {
        "completed_count": records,
        "scheduled_count": scheduled,
        "unused": _average(completed.unused_avg, records, int(completed.unused_n)),
        "exceeded": _average(completed.exceeded_avg, records, int(completed.exceeded_n)),
        "delay": _average(completed.delay_avg, records, delay_n),
        "on_time": _average((on_time_count / delay_n) if delay_n else None, records, delay_n),
    }


def _type_labels(session: Session) -> dict[str, tuple[str, int]]:
    """Canonical change-type key to its Hebrew label and stable order."""
    rows = session.execute(
        select(ChangeTypeValue.key, ChangeTypeValue.display_name_he, ChangeTypeValue.sort_order)
    ).all()
    return {key: (label, int(order)) for key, label, order in rows}


def type_counts(session: Session, range_: TimeRange) -> tuple[list[dict[str, Any]], int]:
    """Scheduled-activity counts by change type.

    Reads ``change_request.change_type_db`` directly. Only an accepted Phase 07
    classification writes that column - a below-threshold attempt is recorded
    but never promoted - so it already is the accepted-classification
    authority, and no confidence filter or join is needed. A NULL value is an
    explicit unclassified bucket, never merged into a real type.
    """
    rows = session.execute(
        select(ChangeRequest.change_type_db, func.count().label("count"))
        .where(*_in_range(range_, PLANNED_AXIS))
        .group_by(ChangeRequest.change_type_db)
    ).all()

    labels = _type_labels(session)
    buckets: list[dict[str, Any]] = []
    total = 0
    for key, count in rows:
        label, order = labels.get(key or "", (UNCLASSIFIED_LABEL, UNCLASSIFIED_SORT))
        buckets.append(
            {
                "type_key": key,
                "label": label if key else UNCLASSIFIED_LABEL,
                "sort_order": order if key else UNCLASSIFIED_SORT,
                "count": int(count),
            }
        )
        total += int(count)
    # Stable category order, so a bar does not move because a count changed.
    buckets.sort(key=lambda bucket: (bucket["sort_order"], bucket["label"]))
    return buckets, total


def volume_by_team(session: Session, range_: TimeRange) -> tuple[list[dict[str, Any]], int]:
    """Scheduled-activity volume per team."""
    rows = session.execute(
        select(ChangeRequest.assignment_group, func.count().label("count"))
        .where(*_in_range(range_, PLANNED_AXIS))
        .group_by(ChangeRequest.assignment_group)
        .order_by(func.count().desc(), ChangeRequest.assignment_group)
    ).all()

    resolution = _team_resolution(session)
    buckets: list[dict[str, Any]] = []
    total = 0
    for group, count in rows:
        mapping = _resolve_team(group, resolution)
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


def bucket_size(range_: TimeRange) -> str:
    """Trend granularity, decided from the span.

    Deterministic rather than a caller's choice, so a frontend label and a
    backend bucket cannot describe different periods.
    """
    span = range_.end_utc - range_.start_utc
    if span <= timedelta(days=DAY_BUCKET_MAX_DAYS):
        return "day"
    if span <= timedelta(days=WEEK_BUCKET_MAX_DAYS):
        return "week"
    return "month"


def _bucket_expression(size: str, timezone: str) -> Any:
    """The bucket a row falls into, computed in the application timezone.

    Bucketing in UTC would put several hours of every local evening into the
    wrong day, and the bars would disagree with the preset that produced them.

    Week alignment is computed rather than delegated: PostgreSQL's
    ``date_trunc('week', ...)`` starts on **Monday**, while the accepted
    CloudVision week - and the Phase 12 ``Last week`` preset - starts on
    Sunday. Using it directly produces a trend that silently disagrees, by one
    day, with the filter that generated it.
    """
    local = func.timezone(timezone, PLANNED_AXIS)
    if size == "day":
        truncated = func.date_trunc("day", local)
    elif size == "month":
        truncated = func.date_trunc("month", local)
    else:
        day = func.date_trunc("day", local)
        offset = func.cast(func.extract("dow", local), Integer)
        truncated = day - func.make_interval(0, 0, 0, offset)
    # Back to an absolute instant, so the caller never sees a naive local time.
    return func.timezone(timezone, truncated)


def _bucket_series(range_: TimeRange, size: str) -> list[datetime]:
    """Every bucket start in the range, including the empty ones.

    Generated in Python against the application zone so a quiet period is a
    visible zero rather than a gap the chart interpolates through.
    """
    zone = ZoneInfo(range_.timezone)
    start_local = range_.start_utc.astimezone(zone)
    end_local = range_.end_utc.astimezone(zone)

    def start_of_day(moment: datetime) -> datetime:
        return moment.replace(hour=0, minute=0, second=0, microsecond=0)

    cursor = start_of_day(start_local)
    if size == "week":
        # Sunday-aligned: Python's weekday() calls Monday 0, so Sunday is 6.
        cursor -= timedelta(days=(cursor.weekday() + 1) % 7)
    elif size == "month":
        cursor = cursor.replace(day=1)

    buckets: list[datetime] = []
    while cursor < end_local:
        buckets.append(cursor)
        if size == "day":
            cursor = start_of_day(cursor + timedelta(days=1, hours=12))
        elif size == "week":
            cursor = start_of_day(cursor + timedelta(days=7, hours=12))
        else:
            year, month = divmod(cursor.month, 12)
            cursor = cursor.replace(year=cursor.year + year, month=month + 1, day=1)
    return buckets


def type_trend(session: Session, range_: TimeRange) -> dict[str, Any]:
    """Change-type mix over time, bucketed in the application timezone."""
    size = bucket_size(range_)
    bucket = _bucket_expression(size, range_.timezone)

    rows = session.execute(
        select(bucket.label("bucket"), ChangeRequest.change_type_db, func.count().label("count"))
        .where(*_in_range(range_, PLANNED_AXIS))
        .group_by(bucket, ChangeRequest.change_type_db)
    ).all()

    labels = _type_labels(session)
    counted: dict[datetime, dict[str, int]] = {}
    seen_keys: set[str] = set()
    for row in rows:
        key = row.change_type_db or UNCLASSIFIED_KEY
        seen_keys.add(key)
        counted.setdefault(row.bucket, {})[key] = int(row.count)

    points: list[dict[str, Any]] = []
    for start in _bucket_series(range_, size):
        counts = counted.get(start, {})
        filled = {key: counts.get(key, 0) for key in sorted(seen_keys)}
        points.append(
            {
                "bucket_start": start.isoformat(),
                "counts": filled,
                "total": sum(filled.values()),
            }
        )

    series = [
        {
            "type_key": key or None,
            "label": labels.get(key, (UNCLASSIFIED_LABEL, UNCLASSIFIED_SORT))[0]
            if key
            else UNCLASSIFIED_LABEL,
            "sort_order": labels.get(key, (UNCLASSIFIED_LABEL, UNCLASSIFIED_SORT))[1]
            if key
            else UNCLASSIFIED_SORT,
            "count": sum(point["counts"].get(key, 0) for point in points),
        }
        for key in sorted(seen_keys)
    ]
    series.sort(key=lambda item: (item["sort_order"], item["label"]))

    return {
        "bucket": size,
        "points": points,
        "types": series,
    }


def longest_delayed(
    session: Session, range_: TimeRange, *, limit: int = DEFAULT_ACTIVITY_LIMIT
) -> list[dict[str, Any]]:
    """The most delayed executions completed in the range.

    A bounded list, and the only endpoint on this page that returns records at
    all. It exists as the concrete path from a chart back to the changes behind
    it, which is what keeps an aggregate explainable without building a
    drill-down product.
    """
    bounded = max(1, min(limit, MAX_ACTIVITY_LIMIT))
    rows = session.execute(
        select(
            ChangeRequest.sys_id,
            ChangeRequest.number,
            ChangeRequest.short_description,
            ChangeRequest.assignment_group,
            _seconds(ChangeRequest.duration_delay_db).label("delay_seconds"),
        )
        .where(
            *_in_range(range_, EXECUTION_AXIS),
            ChangeRequest.duration_delay_db.isnot(None),
        )
        .order_by(ChangeRequest.duration_delay_db.desc(), ChangeRequest.sys_id)
        .limit(bounded)
    ).all()

    resolution = _team_resolution(session)
    activities: list[dict[str, Any]] = []
    for row in rows:
        mapping = _resolve_team(row.assignment_group, resolution)
        activities.append(
            {
                "sys_id": row.sys_id,
                "number": row.number,
                "short_description": row.short_description,
                "team_id": row.assignment_group,
                "team_name": mapping.name,
                "mapping_status": mapping.status,
                "delay_seconds": float(row.delay_seconds),
            }
        )
    return activities


__all__ = [
    "DEFAULT_ACTIVITY_LIMIT",
    "MAPPING_AMBIGUOUS",
    "MAPPING_MAPPED",
    "MAPPING_NONE",
    "MAPPING_UNMAPPED",
    "EXECUTION_AXIS",
    "MAX_ACTIVITY_LIMIT",
    "PLANNED_AXIS",
    "UNCLASSIFIED_LABEL",
    "Average",
    "TeamMapping",
    "TeamMetrics",
    "bucket_size",
    "longest_delayed",
    "summary",
    "team_metrics",
    "type_counts",
    "type_trend",
    "volume_by_team",
]
