"""Analytics rules shared by more than one dashboard.

Only three families live here, and each earned its place by having been a
review finding on the Change Activity dashboard: Sunday-aligned week bucketing,
four-state team resolution, and averages that keep NULL as NULL. Every one is a
rule a second implementation would plausibly get wrong while still looking
reasonable — two dashboards whose "last week" starts on different days, or one
that resolves a contested team mapping by picking the lower row id.

Nothing else is shared. Response envelopes, endpoint shapes and panel
components differ between dashboards, and a shared abstraction over two callers
would couple them for no correctness gain.

This module is a **behaviour-neutral relocation** of code that shipped and was
accepted in Phase 13. The only interface change is that the bucket expression
now takes the timestamp column as an argument instead of binding one directly,
because the second caller filters on a different column.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Any
from zoneinfo import ZoneInfo

from sqlalchemy import Integer, func, select
from sqlalchemy.orm import Session

from app.models.organization import Team
from app.schemas.time_range import TimeRange

#: Trend granularity, decided from the span so a frontend label and a backend
#: bucket cannot describe different periods.
DAY_BUCKET_MAX_DAYS = 31
WEEK_BUCKET_MAX_DAYS = 184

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


def build_average(value: Any, qualifying: int, contributing: int) -> Average:
    """Build an average, keeping NULL as None.

    Coercing a missing measurement to zero is the single most tempting mistake
    in analytics code: it makes a chart look complete and silently drags every
    aggregate towards zero.
    """
    return Average(
        average=float(value) if value is not None else None,
        qualifying=qualifying,
        contributing=contributing,
    )


def team_resolution(session: Session) -> dict[str, TeamMapping]:
    """ServiceNow assignment-group sys_id to how it resolves locally.

    Read as a small dictionary and applied **after** aggregation, on purpose.
    ``teams.servicenow_group_sys_id`` carries no unique constraint, so joining
    it to a mirror table before grouping would multiply rows and inflate every
    count and average whenever two team rows map to the same group. A duplicate
    mapping can then only affect a label, never a number.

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


def resolve_team(group: str | None, resolution: dict[str, TeamMapping]) -> TeamMapping:
    """How one assignment group should be presented.

    A group absent from the map has no active local team; a NULL group is not a
    mapping failure at all, but work ServiceNow never assigned. Those are
    different facts and they get different states.
    """
    if group is None:
        return TeamMapping(MAPPING_NONE, None)
    return resolution.get(group, TeamMapping(MAPPING_UNMAPPED, None))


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


def bucket_expression(size: str, timezone: str, axis: Any) -> Any:
    """The bucket a row falls into, computed in the application timezone.

    Bucketing in UTC would put several hours of every local evening into the
    wrong day, and the bars would disagree with the preset that produced them.

    Week alignment is computed rather than delegated: PostgreSQL's
    ``date_trunc('week', ...)`` starts on **Monday**, while the accepted
    CloudVision week - and the Phase 12 ``Last week`` preset - starts on
    Sunday. Using it directly produces a trend that silently disagrees, by one
    day, with the filter that generated it.

    ``axis`` is the timestamp column being bucketed. It is a parameter rather
    than a fixed column because two dashboards bucket different timestamps; the
    alignment arithmetic is identical for both, which is the whole reason this
    lives in one place.
    """
    local = func.timezone(timezone, axis)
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


def bucket_series(range_: TimeRange, size: str) -> list[datetime]:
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


__all__ = [
    "DAY_BUCKET_MAX_DAYS",
    "MAPPING_AMBIGUOUS",
    "MAPPING_MAPPED",
    "MAPPING_NONE",
    "MAPPING_UNMAPPED",
    "WEEK_BUCKET_MAX_DAYS",
    "Average",
    "TeamMapping",
    "bucket_expression",
    "bucket_series",
    "bucket_size",
    "build_average",
    "resolve_team",
    "team_resolution",
]
