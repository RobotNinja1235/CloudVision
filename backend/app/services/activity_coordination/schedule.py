"""The coordination board's activities for a window of dates.

**Half-open overlap, on planned schedule.** An activity belongs to a window when
some part of its planned interval falls inside it::

    start_date < window_end AND end_date > window_start

which is deliberately not the inclusive test the original calendar sketch used.
Under the inclusive form an activity ending exactly at Sunday 00:00 would also
occupy Sunday, and one starting at the window's exclusive end would appear in a
window it does not touch. An activity that began before the window and is still
running inside it *is* included - the board clips its visual segment, not its
membership.

**The window is dates, resolved in a named zone.** The browser asks for local
calendar dates and names the zone; the boundaries are that zone's midnights,
turned into instants here. A local week is not seven times twenty-four hours
across a clock change, so no arithmetic is done on instants.

**Cancellation is a configured `u_state` rule.** Excluded states come from
settings. A NULL `u_state` is never excluded: an activity whose lifecycle is
unknown is not a cancelled one, and `u_state NOT IN (...)` would silently drop
it, because NULL compared with anything is unknown.

**A broken schedule is reported, never drawn.** An activity with one endpoint
missing, or ending before it starts, has no interval to paint. It is returned
separately so the page can say so, rather than inventing a bar or vanishing.
"""

from __future__ import annotations

from collections.abc import Collection
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from sqlalchemy import and_, func, or_, select, true
from sqlalchemy.orm import Session
from sqlalchemy.sql.elements import ColumnElement

from app.models.common import SOURCE_SERVICENOW
from app.models.servicenow import ChangeRequest
from app.models.sync import SyncRun

#: The widest window one request may ask for. A six-row month grid is 42 dates;
#: the margin keeps an honest month view inside the bound without letting the
#: endpoint become an export.
MAX_RANGE_DAYS = 62

#: How many activities one window may return before the response says it is
#: partial. Far above anything a planning window holds - it exists so that a
#: runaway query degrades into a truthful "partial", never into a silent cut.
MAX_ACTIVITIES = 5000

#: Schedule problems are listed for explanation, not rendered; a bounded list
#: with an exact count is enough to say what is wrong.
MAX_SCHEDULE_ISSUES = 200


class RangeError(ValueError):
    """A requested window that cannot be answered."""


@dataclass(frozen=True)
class DateWindow:
    """Local calendar dates ``[start_date, end_date_exclusive)`` in ``timezone``."""

    start_date: date
    end_date_exclusive: date
    timezone: str

    @property
    def start(self) -> datetime:
        return _local_midnight(self.start_date, self.timezone)

    @property
    def end(self) -> datetime:
        return _local_midnight(self.end_date_exclusive, self.timezone)

    @property
    def days(self) -> int:
        return (self.end_date_exclusive - self.start_date).days


def _local_midnight(day: date, timezone: str) -> datetime:
    """The instant a local calendar day begins, in UTC."""
    return datetime(day.year, day.month, day.day, tzinfo=ZoneInfo(timezone)).astimezone(UTC)


def resolve_window(start_date: date, end_date_exclusive: date, timezone: str) -> DateWindow:
    """Validate a requested window. Raises :class:`RangeError`, never repairs."""
    try:
        ZoneInfo(timezone)
    except (ZoneInfoNotFoundError, ValueError) as exc:
        raise RangeError("timezone is not a known IANA zone") from exc
    if end_date_exclusive <= start_date:
        raise RangeError("end_date_exclusive must be later than start_date")
    window = DateWindow(start_date, end_date_exclusive, timezone)
    if window.days > MAX_RANGE_DAYS:
        raise RangeError(f"a window may span at most {MAX_RANGE_DAYS} days")
    return window


@dataclass(frozen=True)
class ActivitySummary:
    """One activity as the board needs it - and nothing heavier."""

    sys_id: str
    number: str | None
    title: str | None
    team: str | None
    service: str | None
    planned_start: datetime
    planned_end: datetime
    u_state: int | None
    u_type: int | None
    change_type: str | None
    updated_at: datetime | None


@dataclass(frozen=True)
class ScheduleIssue:
    """An activity in the window whose planned schedule cannot be drawn."""

    sys_id: str
    number: str | None
    title: str | None
    team: str | None
    #: ``missing`` - one endpoint is absent; ``invalid`` - the end is not after
    #: the start (the source contract has no milestone concept).
    problem: str
    planned_start: datetime | None
    planned_end: datetime | None


@dataclass(frozen=True)
class WindowActivities:
    items: list[ActivitySummary]
    total: int
    #: ``complete`` or ``partial``. Partial only when the window held more than
    #: :data:`MAX_ACTIVITIES`; the items are then the deterministic first slice.
    coverage: str
    issues: list[ScheduleIssue]
    issue_count: int
    #: When the Change mirror last completed a successful synchronisation, or
    #: None if it never has. A data timestamp, not a claim of live freshness.
    as_of: datetime | None


def not_excluded(excluded_states: Collection[int]) -> ColumnElement[bool]:
    """The cancellation rule, NULL-safe.

    ``u_state NOT IN (...)`` alone is unknown for a NULL state and would drop
    an activity whose lifecycle simply is not recorded.
    """
    if not excluded_states:
        return true()
    return or_(
        ChangeRequest.u_state.is_(None),
        ChangeRequest.u_state.notin_(sorted(excluded_states)),
    )


def overlaps(window: DateWindow) -> ColumnElement[bool]:
    """A valid planned interval intersecting the half-open window."""
    return and_(
        ChangeRequest.start_date.isnot(None),
        ChangeRequest.end_date.isnot(None),
        ChangeRequest.end_date > ChangeRequest.start_date,
        ChangeRequest.start_date < window.end,
        ChangeRequest.end_date > window.start,
    )


def _inside(column: ColumnElement[datetime], window: DateWindow) -> ColumnElement[bool]:
    return and_(column >= window.start, column < window.end)


def _issue_predicate(window: DateWindow) -> ColumnElement[bool]:
    start, end = ChangeRequest.start_date, ChangeRequest.end_date
    missing = or_(
        and_(start.isnot(None), end.is_(None), _inside(start, window)),
        and_(start.is_(None), end.isnot(None), _inside(end, window)),
    )
    inverted = and_(
        start.isnot(None),
        end.isnot(None),
        end <= start,
        or_(_inside(start, window), _inside(end, window)),
    )
    return or_(missing, inverted)


def last_successful_sync(session: Session) -> datetime | None:
    return session.execute(
        select(func.max(SyncRun.finished_at)).where(
            SyncRun.source_name == SOURCE_SERVICENOW,
            SyncRun.source_table == ChangeRequest.__tablename__,
            SyncRun.status == "succeeded",
        )
    ).scalar_one_or_none()


def list_window(
    session: Session, window: DateWindow, *, excluded_states: Collection[int]
) -> WindowActivities:
    """Every non-excluded activity overlapping ``window``, plus its broken neighbours."""
    keep = not_excluded(excluded_states)

    total = session.execute(
        select(func.count()).select_from(ChangeRequest).where(overlaps(window), keep)
    ).scalar_one()

    rows = session.execute(
        select(
            ChangeRequest.sys_id,
            ChangeRequest.number,
            ChangeRequest.short_description,
            ChangeRequest.assignment_group,
            ChangeRequest.business_service,
            ChangeRequest.start_date,
            ChangeRequest.end_date,
            ChangeRequest.u_state,
            ChangeRequest.u_type,
            ChangeRequest.db_change_type,
            ChangeRequest.sys_updated_on,
        )
        .where(overlaps(window), keep)
        # Deterministic: a refresh of the same data must paint the same board.
        .order_by(
            ChangeRequest.start_date,
            ChangeRequest.end_date.desc(),
            ChangeRequest.sys_id,
        )
        .limit(MAX_ACTIVITIES)
    ).all()

    items = [
        ActivitySummary(
            sys_id=row.sys_id,
            number=row.number,
            title=row.short_description,
            team=_clean(row.assignment_group),
            service=_clean(row.business_service),
            planned_start=row.start_date,
            planned_end=row.end_date,
            u_state=row.u_state,
            u_type=row.u_type,
            change_type=row.db_change_type,
            updated_at=row.sys_updated_on,
        )
        for row in rows
    ]

    issue_filter = and_(_issue_predicate(window), keep)
    issue_count = session.execute(
        select(func.count()).select_from(ChangeRequest).where(issue_filter)
    ).scalar_one()
    issue_rows = session.execute(
        select(
            ChangeRequest.sys_id,
            ChangeRequest.number,
            ChangeRequest.short_description,
            ChangeRequest.assignment_group,
            ChangeRequest.start_date,
            ChangeRequest.end_date,
        )
        .where(issue_filter)
        .order_by(ChangeRequest.number, ChangeRequest.sys_id)
        .limit(MAX_SCHEDULE_ISSUES)
    ).all()
    issues = [
        ScheduleIssue(
            sys_id=row.sys_id,
            number=row.number,
            title=row.short_description,
            team=_clean(row.assignment_group),
            problem=("missing" if row.start_date is None or row.end_date is None else "invalid"),
            planned_start=row.start_date,
            planned_end=row.end_date,
        )
        for row in issue_rows
    ]

    return WindowActivities(
        items=items,
        total=total,
        coverage="complete" if total <= MAX_ACTIVITIES else "partial",
        issues=issues,
        issue_count=issue_count,
        as_of=last_successful_sync(session),
    )


def _clean(value: str | None) -> str | None:
    """A display value, or None when it carries nothing."""
    if value is None:
        return None
    stripped = value.strip()
    return stripped or None


def window_for_days(start: date, days: int, timezone: str) -> DateWindow:
    """Convenience for tests and callers holding a start and a length."""
    return resolve_window(start, start + timedelta(days=days), timezone)


__all__ = [
    "MAX_ACTIVITIES",
    "MAX_RANGE_DAYS",
    "MAX_SCHEDULE_ISSUES",
    "ActivitySummary",
    "DateWindow",
    "RangeError",
    "ScheduleIssue",
    "WindowActivities",
    "last_successful_sync",
    "list_window",
    "not_excluded",
    "overlaps",
    "resolve_window",
    "window_for_days",
]
