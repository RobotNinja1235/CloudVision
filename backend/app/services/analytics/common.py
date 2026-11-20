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
from app.models.servicenow import SysUserGroup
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
    """ServiceNow assignment-group sys_id to how it resolves.

    Read as a small dictionary and applied **after** aggregation, on purpose.
    ``teams.servicenow_group_sys_id`` carries no unique constraint, so joining
    it to a mirror table before grouping would multiply rows and inflate every
    count and average whenever two team rows map to the same group. A duplicate
    mapping can then only affect a label, never a number.

    Two sources answer the question, in a deliberate order.

    **The local mapping wins where it exists.** ``teams`` is CloudVision's own
    table: a row there is somebody having decided what this group should be
    called here, and a curated decision outranks the source's own label.

    Two active teams claiming one assignment group is a local data problem with
    no correct answer in the *local* data. Picking the lower ``teams.id`` would
    produce a stable label, but stability is not correctness: nothing makes the
    older row the true owner, and a confident team name shown against another
    team's work is worse than admitting the mapping is broken - it is wrong in a
    way the reader cannot see. So a conflict is still reported as a conflict,
    and deliberately **not** quietly resolved by falling through to the mirror:
    two rows disagreeing about how to label a group is a thing an operator has
    to fix, and silently papering over it with ServiceNow's name would remove
    the only symptom. The single exception is objective: if every active
    claimant carries the *same* display name, the answer does not depend on
    which row is chosen, so there is nothing to be ambiguous about.

    **Otherwise the authoritative group name is used.** This is what Phase 17.1
    added, and it is the whole reason ``sys_user_group`` is mirrored. Before it,
    a group with no local team row was simply ``unmapped`` - and since ``teams``
    is empty, that was *every* group on Problems, Tickets and Requests: ten
    distinct owning teams on the Tickets page all rendering as
    "צוות לא ממופה · <short id>", truthfully distinguished and none of them
    named. The names existed the whole time, on the other side of a reference
    CloudVision did not mirror.

    A group that is in neither source stays ``unmapped`` with its identity, and
    a NULL group is not a mapping failure at all. Both states are preserved
    exactly as before: this widens what can be *named*, and narrows nothing.

    Two small SELECTs, both bounded and neither per-row. The caller resolves
    every bucket against the returned dictionary, so adding the second source
    costs one query per request and never one per team.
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

    # The authoritative source, for every group the local table did not claim.
    # A blank or whitespace-only name is not a name: it would render as an empty
    # label that looks like a rendering bug, and "unresolved, here is the
    # identity" is the more useful truth.
    authoritative = session.execute(
        select(SysUserGroup.sys_id, SysUserGroup.name).where(SysUserGroup.name.isnot(None))
    ).all()
    for group, name in authoritative:
        if group in resolved or not (name or "").strip():
            continue
        resolved[group] = TeamMapping(MAPPING_MAPPED, name.strip())

    return resolved


def mapping_from_claimants(
    group: str | None,
    names: list[str] | None,
    source_name: str | None = None,
) -> TeamMapping:
    """The four-state rule, from names collected inside one SQL statement.

    The snapshot endpoints - "oldest open", "open by state" - answer a question
    about a single instant, so they resolve everything in one statement rather
    than reading the team table separately. That makes this the SQL-side twin of
    :func:`resolve_team`, and the two must agree exactly.

    They must agree so exactly that this lived as three byte-identical private
    copies, one per dashboard, until Phase 17.1 added the authoritative source
    and updated only the copy a test happened to cover. The other two kept
    reporting groups as unmapped that the same request had just named elsewhere
    on the page. Three copies of a rule that must not diverge is the exact
    condition this module exists for, so there is now one.

    ``names`` are the active local claimants, aggregated per row.
    ``source_name`` is the authoritative ServiceNow group name, or None. The
    precedence matches :func:`team_resolution` exactly: one local claimant wins;
    several claimants sharing a name win, because the answer does not depend on
    which row is chosen; differing names are ambiguous, carry **no** name, and
    are deliberately *not* rescued by the source, because a local conflict is a
    local problem whose only symptom is that it is visible; with no local
    claimant the authoritative name applies; with neither, the group is
    unmapped and keeps its identity. A NULL group is not a mapping failure at
    all, but work ServiceNow never assigned.
    """
    if group is None:
        return TeamMapping(MAPPING_NONE, None)
    unique = {name for name in (names or []) if name is not None}
    if len(unique) == 1:
        return TeamMapping(MAPPING_MAPPED, next(iter(unique)))
    if len(unique) > 1:
        return TeamMapping(MAPPING_AMBIGUOUS, None)
    if source_name and source_name.strip():
        return TeamMapping(MAPPING_MAPPED, source_name.strip())
    return TeamMapping(MAPPING_UNMAPPED, None)


def source_group_name(group_column: Any) -> Any:
    """Scalar subquery: the authoritative name for this row's assignment group.

    For the single-statement snapshot endpoints, which cannot read the mirror
    separately without describing two different instants. Correlated on the
    caller's own column, and scalar by construction - ``sys_id`` is the primary
    key, so it yields at most one row and can never multiply the outer result
    the way a join to an unconstrained mapping table would.
    """
    return select(SysUserGroup.name).where(SysUserGroup.sys_id == group_column).scalar_subquery()


def resolve_team(group: str | None, resolution: dict[str, TeamMapping]) -> TeamMapping:
    """How one assignment group should be presented.

    A group absent from the map has no active local team; a NULL group is not a
    mapping failure at all, but work ServiceNow never assigned. Those are
    different facts and they get different states.
    """
    if group is None:
        return TeamMapping(MAPPING_NONE, None)
    return resolution.get(group, TeamMapping(MAPPING_UNMAPPED, None))


def team_filter(column: Any, team: str | None) -> list[Any]:
    """The predicate that narrows a statement to one assignment group, or none.

    The filter is the group's **identity** - its ServiceNow ``sys_id`` - and not
    its name. A name is resolved after aggregation and can be absent, shared or
    ambiguous; the identity is what every grouped panel already counts by, so a
    page narrowed to one team describes exactly the rows that team's bar counts.

    Absent or empty means every team. An identity that matches nothing is not an
    error: it is a team with no work in this population, and the honest answer
    is an empty one.
    """
    return [column == team] if team else []


def team_options(session: Session, column: Any) -> list[dict[str, Any]]:
    """Every assignment group a mirror table holds, named for a selector.

    Not range-scoped, for the reason the Change selector is not: the selector
    narrows the whole page, so a team whose work all falls outside the current
    window must still be selectable - otherwise choosing it would be impossible
    exactly when someone widens the range to find it.

    Each option carries the identity, the resolved name and the mapping state, so
    the page labels a team exactly as its charts do. A group nobody can name is
    still offered, under its identity: dropping it would make the work it owns
    impossible to isolate.

    Ordered by name, with unnamed groups last and the identity as the tie-break,
    so two requests can never disagree about the order.
    """
    groups = [
        group
        for (group,) in session.execute(select(column).where(column.isnot(None)).distinct()).all()
    ]
    resolution = team_resolution(session)
    options: list[dict[str, Any]] = []
    for group in groups:
        mapping = resolve_team(group, resolution)
        options.append(
            {"team_id": group, "team_name": mapping.name, "mapping_status": mapping.status}
        )
    options.sort(
        key=lambda option: (
            option["team_name"] is None,
            (option["team_name"] or "").casefold(),
            option["team_id"],
        )
    )
    return options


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


#: The most words one search takes into account, and the longest a word may be.
MAX_SEARCH_WORDS = 8
MAX_SEARCH_WORD_LENGTH = 64


def search_words(query: str | None) -> list[str]:
    """The words typed in a search box: at most eight, each cut short; every one must match."""
    return [word[:MAX_SEARCH_WORD_LENGTH] for word in (query or "").split()][:MAX_SEARCH_WORDS]


def like_pattern(word: str) -> str:
    """``word`` as the middle of a ``LIKE`` pattern, with its own wildcards made literal.

    Used with ``escape="\\"``: a ``%`` or ``_`` typed is a character to find, not a wildcard.
    """
    escaped = word.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
    return f"%{escaped}%"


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
    "like_pattern",
    "search_words",
    "mapping_from_claimants",
    "resolve_team",
    "source_group_name",
    "team_filter",
    "team_options",
    "team_resolution",
]
