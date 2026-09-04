"""Change-activity aggregation, computed in PostgreSQL.

Every number this module returns is produced by the database. Nothing here
sends rows to a caller to be added up, and nothing here recomputes a Phase 06
derived value - `db_actual_unused_percents`, `db_actual_percents_exceeded` and
`db_delay_duration` arrive already correct and are only aggregated.

Two decisions govern the whole module.

**Two time axes, because there are two kinds of question.**

*Execution quality* - how much of a planned window went unused, how far a
change overran, how late it finished - is a property of a *finished* execution.
Phase 06 leaves those columns NULL until a change closes. So those metrics are
filtered on ``db_actual_end_date``: "activities completed in this period, and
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

from sqlalchemy import Integer, Select, func, select
from sqlalchemy.orm import Session

from app.models.change_analysis import ChangeTypeValue
from app.models.servicenow import CHANGE_U_STATE_CANCELED, ChangeRequest
from app.schemas.time_range import TimeRange
from app.services.analytics.common import (
    MAPPING_AMBIGUOUS,
    MAPPING_MAPPED,
    MAPPING_NONE,
    MAPPING_UNMAPPED,
    Average,
    TeamMapping,
    bucket_expression,
    bucket_series,
    bucket_size,
    build_average,
)

#: The column each metric group is filtered on. Named rather than implied,
#: because the difference between them is the difference between two answers.
EXECUTION_AXIS = ChangeRequest.db_actual_end_date
PLANNED_AXIS = ChangeRequest.start_date


def change_team(group: str | None) -> TeamMapping:
    """How one Change assignment group should be presented.

    The stored value **is** the team name. Change was realigned onto the
    ServiceNow reference's display value, so "Software" arrives as "Software"
    and there is nothing left to resolve.

    This used to call :func:`team_resolution`, which maps a ``sys_id`` to a
    local ``teams`` row. That was correct while the column held identities and
    became silently wrong when it stopped: a display value matches no key in a
    map of sys_ids, every Change team resolved to *unmapped*, and the page
    rendered "צוות לא ממופה" for work whose team was sitting unread in the
    column. With no local teams configured at all - the ordinary case - that
    was every Change on the page.

    Incident, Problem and Request Item still store identities and still resolve
    through the mapping table. This function is Change's alone, which is why it
    lives here rather than in the shared module.
    """
    if group is None or not group.strip():
        # Not a mapping failure: work ServiceNow never assigned to anyone.
        return TeamMapping(MAPPING_NONE, None)
    return TeamMapping(MAPPING_MAPPED, group.strip())


#: Canceled activities contribute to no Change chart or statistic.
#:
#: Written into each endpoint's own population rather than applied afterwards.
#: A post-filter would still let a canceled row into a COUNT, an AVG or a
#: denominator - and a denominator is exactly where an excluded row does the
#: most damage while being hardest to see.
CANCELED_STATE = CHANGE_U_STATE_CANCELED

#: Upper bound on the longest-delayed list, whatever a caller asks for.
MAX_ACTIVITY_LIMIT = 50
DEFAULT_ACTIVITY_LIMIT = 10

#: Sort position for a stored change type the lookup table does not name.
#:
#: Not an "unclassified" bucket - under ChangeForge a change with no
#: classification does not contribute to a type metric at all. This is the
#: narrower case of a value that is in the column but not in the lookup, which
#: the foreign key makes almost impossible and which is therefore shown as
#: itself, last, rather than dropped: a silently under-reporting chart has no
#: visible symptom.
UNKNOWN_TYPE_SORT = 10_000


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
    """Planned duration, in seconds, from ``db_duration``.

    The ChangeForge planned-duration authority. Deliberately **not**
    ``end_date - start_date``, which was the pre-amendment definition and is
    now superseded: ``end_date`` is ServiceNow's recalculated planned end, and
    it serves delay alone.

    A non-positive duration yields NULL rather than zero. It would be a
    divide-by-zero or a negative divisor, and substituting a second to keep the
    arithmetic alive would fabricate a percentage.
    """
    return func.nullif(func.greatest(func.extract("epoch", ChangeRequest.db_duration), 0), 0)


def _active(*predicates: Any) -> list[Any]:
    """A metric population: the given predicates, plus "not canceled".

    Every Change query goes through here, so the exclusion cannot be forgotten
    on the one endpoint where it matters most. A canceled activity is not a
    zero-delay success and not a fast completion; it is an activity that did
    not happen, and averaging it in either direction states something false.

    ``IS DISTINCT FROM``, not ``!=``. Plain inequality evaluates to NULL for a
    row whose ``u_state`` is NULL, so such a row would be filtered out of every
    chart on this page - and a change with an unknown state is not a canceled
    change. That is the silent under-reporting this codebase keeps refusing:
    the record is real, it simply has not told us what state it is in.

    Reads ``u_state``, the custom field the instance actually keeps the Change
    lifecycle in. The built-in ``state`` column is no longer mirrored for
    Change at all, so this cannot silently fall back to it.
    """
    return [*predicates, ChangeRequest.u_state.is_distinct_from(CANCELED_STATE)]


#: The shared builder, under this module's historical name.
_average = build_average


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
    on_time_flag = func.sum(func.cast(ChangeRequest.db_delay_duration == timedelta(0), Integer))

    statement: Select[Any] = (
        select(
            ChangeRequest.assignment_group,
            func.count().label("records"),
            func.avg(ChangeRequest.db_actual_unused_percents).label("unused_avg"),
            func.count(ChangeRequest.db_actual_unused_percents).label("unused_n"),
            func.avg(ChangeRequest.db_actual_percents_exceeded).label("exceeded_avg"),
            func.count(ChangeRequest.db_actual_percents_exceeded).label("exceeded_n"),
            func.avg(_seconds(ChangeRequest.db_delay_duration)).label("delay_avg"),
            func.count(ChangeRequest.db_delay_duration).label("delay_n"),
            func.avg(_planned_duration_seconds()).label("planned_avg"),
            func.count(_planned_duration_seconds()).label("planned_n"),
            func.avg(_seconds(ChangeRequest.db_actual_duration)).label("actual_avg"),
            func.count(ChangeRequest.db_actual_duration).label("actual_n"),
            on_time_flag.label("on_time_n"),
        )
        .where(*_active(*_in_range(range_, EXECUTION_AXIS)))
        .group_by(ChangeRequest.assignment_group)
        .order_by(func.count().desc(), ChangeRequest.assignment_group)
    )

    results: list[TeamMetrics] = []
    for row in session.execute(statement).all():
        group = row.assignment_group
        mapping = change_team(group)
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
    delay_n_col = func.count(ChangeRequest.db_delay_duration)
    on_time_col = func.sum(func.cast(ChangeRequest.db_delay_duration == timedelta(0), Integer))
    completed = session.execute(
        select(
            func.count().label("records"),
            func.avg(ChangeRequest.db_actual_unused_percents).label("unused_avg"),
            func.count(ChangeRequest.db_actual_unused_percents).label("unused_n"),
            func.avg(ChangeRequest.db_actual_percents_exceeded).label("exceeded_avg"),
            func.count(ChangeRequest.db_actual_percents_exceeded).label("exceeded_n"),
            func.avg(_seconds(ChangeRequest.db_delay_duration)).label("delay_avg"),
            delay_n_col.label("delay_n"),
            on_time_col.label("on_time_n"),
        ).where(*_active(*_in_range(range_, EXECUTION_AXIS)))
    ).one()

    scheduled = int(
        session.execute(
            select(func.count())
            .select_from(ChangeRequest.__table__)
            .where(*_active(*_in_range(range_, PLANNED_AXIS)))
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

    Reads ``change_request.db_change_type`` directly. Only an accepted
    classification writes that column - a below-threshold attempt is recorded
    but never promoted - so it already is the accepted-classification
    authority, and no confidence filter or join is needed.

    A NULL classification is **excluded**, per the ChangeForge metric
    eligibility rule: a row contributes to a metric only when the field that
    metric needs is present. Putting unclassified activity in a bucket of its
    own would make "how many of each type" answer a question it was not asked,
    and after cutover it would dominate the chart with the entire retained
    baseline - which is deliberately unclassified, because CloudVision never
    observed those classifications under this contract.
    """
    rows = session.execute(
        select(ChangeRequest.db_change_type, func.count().label("count"))
        .where(
            *_active(*_in_range(range_, PLANNED_AXIS)),
            ChangeRequest.db_change_type.isnot(None),
        )
        .group_by(ChangeRequest.db_change_type)
    ).all()

    labels = _type_labels(session)
    buckets: list[dict[str, Any]] = []
    total = 0
    for key, count in rows:
        label, order = labels.get(key, (key, UNKNOWN_TYPE_SORT))
        buckets.append(
            {
                "type_key": key,
                "label": label,
                "sort_order": order,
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
        .where(*_active(*_in_range(range_, PLANNED_AXIS)))
        .group_by(ChangeRequest.assignment_group)
        .order_by(func.count().desc(), ChangeRequest.assignment_group)
    ).all()

    buckets: list[dict[str, Any]] = []
    total = 0
    for group, count in rows:
        mapping = change_team(group)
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


#: Trend helpers, shared with the incident dashboard so the two dashboards
#: cannot disagree about when a week starts. `bucket_expression` takes the axis
#: as an argument; this one always buckets the planned-start column.
def _bucket_expression(size: str, timezone: str) -> Any:
    return bucket_expression(size, timezone, PLANNED_AXIS)


_bucket_series = bucket_series


def type_trend(session: Session, range_: TimeRange) -> dict[str, Any]:
    """Change-type mix over time, bucketed in the application timezone."""
    size = bucket_size(range_)
    bucket = _bucket_expression(size, range_.timezone)

    rows = session.execute(
        select(bucket.label("bucket"), ChangeRequest.db_change_type, func.count().label("count"))
        .where(
            *_active(*_in_range(range_, PLANNED_AXIS)),
            ChangeRequest.db_change_type.isnot(None),
        )
        .group_by(bucket, ChangeRequest.db_change_type)
    ).all()

    labels = _type_labels(session)
    counted: dict[datetime, dict[str, int]] = {}
    seen_keys: set[str] = set()
    for row in rows:
        key = row.db_change_type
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
            "type_key": key,
            "label": labels.get(key, (key, UNKNOWN_TYPE_SORT))[0],
            "sort_order": labels.get(key, (key, UNKNOWN_TYPE_SORT))[1],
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
            _seconds(ChangeRequest.db_delay_duration).label("delay_seconds"),
        )
        .where(
            *_active(*_in_range(range_, EXECUTION_AXIS)),
            ChangeRequest.db_delay_duration.isnot(None),
        )
        .order_by(ChangeRequest.db_delay_duration.desc(), ChangeRequest.sys_id)
        .limit(bounded)
    ).all()

    activities: list[dict[str, Any]] = []
    for row in rows:
        mapping = change_team(row.assignment_group)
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
    "Average",
    "TeamMapping",
    "change_team",
    "TeamMetrics",
    "bucket_size",
    "longest_delayed",
    "summary",
    "team_metrics",
    "type_counts",
    "type_trend",
    "volume_by_team",
]
