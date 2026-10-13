"""The files of the activities from last week to next month: one list per cycle.

**What it is.** Every cycle (the ServiceNow cadence, ten minutes), the activities whose planned
schedule touches the window - from ``activity_files_window_past_days`` days ago to
``activity_files_window_future_months`` months ahead, **widened to whole weeks** so a week the
reader reaches is complete - have their files read in ONE request:

    GET sys_attachment ? table_sys_id IN <every activity of the window> ^ table_name IN ...

That list is the complete answer to "which files do these activities have now": a file it does
not name is a file the source no longer has. So new files, replaced files and deleted files are
all applied from that one answer (:func:`.refresh.apply_file_listing`), to the same permanent copy
the record is served from, and the bytes of what is new or newer are fetched by the same content
step that fetches every other file's - first, ahead of files outside the window.

**What it is not.** It is not triggered by anything a person does. Loading the coordination page,
using its filters, opening a record or a file asks ServiceNow nothing; the page reads PostgreSQL,
which this keeps current. And it is not a scan for changes: the cursors in :mod:`.detect` find
changed rows, which cannot prove a file list complete or see a deletion.

**Complete, or nothing.** The instance's own ``X-Total-Count`` must equal the rows received, and
be within the request's limit. An answer that is not (more rows than one request returns, no
count) is *not* applied and nothing is concluded from it: the request is split in two and each
half read, down to one activity; an activity whose files cannot be listed in one request is left
as it was and reported. A failed request leaves what it covered as it was, too.

**Which activities.** The board's: a valid planned interval touching the window, and not in a
cancelled state (the same predicates as the board's own query, so the files are kept for exactly
the activities a week of the board shows). An activity the copy has never published is not in the
list - its first refresh reads all its files whatever their timestamps. A request names at most
``activity_files_window_max_activities`` of them, because the list is in the request's address; more
than that are several requests, each complete on its own.

Everything read here is a GET, in the scheduled context, with the purpose ``files_window_list``.
"""

from __future__ import annotations

import time
from collections.abc import Collection, Sequence
from dataclasses import dataclass, field
from datetime import UTC, date, datetime, timedelta
from typing import Any
from zoneinfo import ZoneInfo

from sqlalchemy import select
from sqlalchemy.orm import Session, sessionmaker
from sqlalchemy.sql.elements import ColumnElement

from app.core.config import Settings
from app.core.logging import get_logger
from app.models.activity_children import ActivityAttachmentFile, ActivityChildState
from app.models.servicenow import ChangeRequest
from app.models.sync import SyncRun
from app.services.activity_children import refresh, streams
from app.services.activity_children.mapping import SOURCE_NAME
from app.services.activity_coordination import metadata, schedule
from app.services.servicenow import access
from app.services.servicenow.client import ServiceNowClient
from app.services.servicenow.exceptions import ServiceNowError
from app.services.servicenow.sanitizer import sanitize_message

logger = get_logger(__name__)

COMPONENT = "activity_children"

#: What a window refresh leaves in its cycle's run record (``extra``), and what the page reads.
EXTRA_KEY = "files_window"

STATE_OK = "ok"
STATE_FAILED = "failed"
STATE_NEVER = "never"
STATE_DISABLED = "disabled"

#: How many cycles back the status looks for the last attempt and the last complete one.
STATUS_LOOKBACK_RUNS = 200


# --- the window --------------------------------------------------------------------------


@dataclass(frozen=True)
class FilesWindow:
    """Local calendar dates ``[start_date, end_date_exclusive)`` whose files are kept current."""

    start_date: date
    end_date_exclusive: date
    timezone: str

    def dates(self) -> schedule.DateWindow:
        return schedule.DateWindow(self.start_date, self.end_date_exclusive, self.timezone)


def _add_months(day: date, months: int) -> date:
    """``day`` moved ``months`` calendar months on, the day of the month kept or clamped."""
    index = day.year * 12 + (day.month - 1) + months
    year, month = divmod(index, 12)
    month += 1
    last = (date(year + (month == 12), month % 12 + 1, 1) - timedelta(days=1)).day
    return date(year, month, min(day.day, last))


def _week_start(day: date) -> date:
    """The Sunday on or before ``day``: a week of the board begins on Sunday."""
    return day - timedelta(days=(day.weekday() + 1) % 7)


def files_window(
    now: datetime, *, timezone: str, past_days: int, future_months: int
) -> FilesWindow:
    """The dates whose files are kept current, as of ``now`` on the clock in ``timezone``.

    ``past_days`` back and ``future_months`` ahead, each end then moved outward to the end of its
    week (Sunday to Saturday): a reader who reaches any date of the window gets the whole of
    that date's week, not the part of it the window happened to cut.
    """
    today = now.astimezone(ZoneInfo(timezone)).date()
    first = _week_start(today - timedelta(days=past_days))
    last = _add_months(today, future_months)
    after_last = _week_start(last) + timedelta(days=7)
    return FilesWindow(first, after_last, timezone)


def window_activity_ids(
    session: Session, window: FilesWindow, excluded_states: Collection[int]
) -> list[str]:
    """The window's activities, in the order they start: the board's own selection."""
    dates = window.dates()
    return list(
        session.execute(
            select(ChangeRequest.sys_id)
            .where(schedule.overlaps(dates), schedule.not_excluded(excluded_states))
            .order_by(ChangeRequest.start_date, ChangeRequest.sys_id)
        ).scalars()
    )


def in_window(window: FilesWindow, excluded_states: Collection[int]) -> ColumnElement[bool]:
    """SQL: a file's activity is one of the window's (what the content step does first)."""
    dates = window.dates()
    return ActivityAttachmentFile.activity_sys_id.in_(
        select(ChangeRequest.sys_id).where(
            schedule.overlaps(dates), schedule.not_excluded(excluded_states)
        )
    )


# --- one refresh -------------------------------------------------------------------------


@dataclass
class WindowOutcome:
    """What one window refresh did: counts, never a name or a byte."""

    state: str = STATE_OK
    window: FilesWindow | None = None
    #: Activities of the window / of those, how many the copy had published and so were listed.
    activities: int = 0
    listed_activities: int = 0
    skipped_unpublished: int = 0
    #: Requests and what they returned. Pages are never read: a list that does not fit one
    #: request is split by activities instead.
    list_requests: int = 0
    rows: int = 0
    files_added: int = 0
    files_changed: int = 0
    files_retired: int = 0
    removals_pending: int = 0
    #: Activities whose files could not be listed completely this time, and left as they were.
    incomplete_activities: int = 0
    errors: list[str] = field(default_factory=list)
    fetched_at: datetime | None = None
    elapsed_ms: int = 0

    @property
    def complete(self) -> bool:
        return self.state == STATE_OK

    def as_dict(self) -> dict[str, Any]:
        window = self.window
        return {
            "complete": self.complete,
            "state": self.state,
            "start_date": window.start_date.isoformat() if window else None,
            "end_date_exclusive": window.end_date_exclusive.isoformat() if window else None,
            "timezone": window.timezone if window else None,
            "activities": self.activities,
            "listed_activities": self.listed_activities,
            "skipped_unpublished": self.skipped_unpublished,
            "list_requests": self.list_requests,
            "rows": self.rows,
            "files_added": self.files_added,
            "files_changed": self.files_changed,
            "files_retired": self.files_retired,
            "removals_pending": self.removals_pending,
            "incomplete_activities": self.incomplete_activities,
            "errors": self.errors[:5],
            "fetched_at": self.fetched_at.isoformat() if self.fetched_at else None,
            "elapsed_ms": self.elapsed_ms,
        }


def _list_files(
    client: ServiceNowClient, ids: Sequence[str]
) -> tuple[list[dict[str, Any]], bool, int | None]:
    """ONE list request for these activities' files: ``(rows, complete, total)``.

    Complete means the instance's own count of matching rows is exactly the rows received and fits
    the request's limit: nothing was cut. No count, or a bigger one, is not complete - a page's
    length is never taken for a total.
    """
    table = metadata.CHANGE_TABLE
    rows, total = client.get_records_page(
        "sys_attachment",
        query=(
            f"table_sys_idIN{','.join(ids)}"
            f"^table_nameIN{table},{metadata.FIELD_ATTACHMENT_PREFIX}{table}"
            "^ORDERBYsys_created_on^ORDERBYsys_id"
        ),
        fields=list(streams.ATTACHMENT_FIELDS),
        limit=streams.ATTACHMENT_ROWS,
        display_value="false",
    )
    return rows, total is not None and total == len(rows) <= streams.ATTACHMENT_ROWS, total


def _read(
    client: ServiceNowClient, ids: list[str], outcome: WindowOutcome
) -> list[tuple[list[str], list[dict[str, Any]]]]:
    """The complete lists that could be had for ``ids``, as ``(activities, rows)`` pieces.

    One request when it is enough. A list that is not complete is split in two by activities and
    each half read again - a bounded descent, ending at one activity - and an activity that cannot
    be listed completely (or whose request failed) contributes nothing: it keeps what it had.
    """
    try:
        rows, complete, total = _list_files(client, ids)
    except ServiceNowError as error:
        outcome.list_requests += 1
        outcome.incomplete_activities += len(ids)
        outcome.errors.append(sanitize_message(error))
        return []
    outcome.list_requests += 1
    if complete:
        outcome.rows += len(rows)
        return [(ids, rows)]
    if len(ids) == 1:
        outcome.incomplete_activities += 1
        outcome.errors.append(
            f"the files of one activity do not fit one list (rows {len(rows)}, total {total})"
        )
        return []
    middle = len(ids) // 2
    return _read(client, ids[:middle], outcome) + _read(client, ids[middle:], outcome)


def refresh_window_files(
    client: ServiceNowClient,
    session_factory: sessionmaker[Session],
    settings: Settings,
    *,
    instance: str,
    now: datetime,
) -> WindowOutcome:
    """List the window's files in one request and apply the answer. Never raises on a read."""
    started = time.monotonic()
    window = files_window(
        now,
        timezone=settings.app_timezone,
        past_days=settings.activity_files_window_past_days,
        future_months=settings.activity_files_window_future_months,
    )
    outcome = WindowOutcome(window=window, fetched_at=now)
    with session_factory() as session:
        ids = window_activity_ids(session, window, settings.activity_coordination_excluded_u_states)
        published = set(
            session.execute(
                select(ActivityChildState.activity_sys_id).where(
                    ActivityChildState.activity_sys_id.in_(ids),
                    ActivityChildState.synced_at.is_not(None),
                )
            ).scalars()
        )
        session.commit()
    outcome.activities = len(ids)
    listed = [sys_id for sys_id in ids if sys_id in published]
    outcome.skipped_unpublished = len(ids) - len(listed)
    outcome.listed_activities = len(listed)

    per_request = settings.activity_files_window_max_activities
    pieces: list[tuple[list[str], list[dict[str, Any]]]] = []
    with access.purpose(access.PURPOSE_FILES_WINDOW):
        for first in range(0, len(listed), per_request):
            pieces.extend(_read(client, listed[first : first + per_request], outcome))

    confirm_after = timedelta(minutes=settings.activity_children_removal_confirm_minutes)
    for covered, rows in pieces:
        with session_factory() as session:
            states = {
                state.activity_sys_id: state
                for state in session.execute(
                    select(ActivityChildState).where(
                        ActivityChildState.activity_sys_id.in_(covered)
                    )
                ).scalars()
            }
            applied = refresh.RefreshOutcome()
            moved_from: set[str] = set()
            changes = refresh.apply_file_listing(
                session,
                ids=covered,
                listing=rows,
                instance=instance,
                now=now,
                states=states,
                confirm_after=confirm_after,
                max_fraction=settings.activity_children_max_removal_fraction,
                outcome=applied,
                moved_from=moved_from,
                # Somebody deleting an activity's only file is the commonest deletion there is;
                # a lost permission shows as many files vanishing at once, which is held back.
                emptied_is_suspect=False,
            )
            _mark_waiting(session, moved_from, now)
            session.commit()
        outcome.files_added += changes.added
        outcome.files_changed += changes.changed
        outcome.files_retired += changes.retired
        outcome.removals_pending += applied.removals_pending

    if outcome.incomplete_activities:
        outcome.state = STATE_FAILED
    outcome.elapsed_ms = int((time.monotonic() - started) * 1000)
    logger.info(
        "activity_files_window_refreshed",
        extra={
            "component": COMPONENT,
            "state": outcome.state,
            "activities": outcome.activities,
            "listed_activities": outcome.listed_activities,
            "list_requests": outcome.list_requests,
            "rows": outcome.rows,
            "files_added": outcome.files_added,
            "files_changed": outcome.files_changed,
            "files_retired": outcome.files_retired,
            "removals_pending": outcome.removals_pending,
            "incomplete_activities": outcome.incomplete_activities,
            "elapsed_ms": outcome.elapsed_ms,
        },
    )
    return outcome


def _mark_waiting(session: Session, activities: set[str], now: datetime) -> None:
    """An activity a file moved away from is read again by the fill, as the batch refresh does."""
    if not activities:
        return
    left = {
        state.activity_sys_id: state
        for state in session.execute(
            select(ActivityChildState).where(
                ActivityChildState.activity_sys_id.in_(sorted(activities))
            )
        ).scalars()
    }
    for activity in sorted(activities):
        state = left.get(activity)
        if state is None:
            session.add(ActivityChildState(activity_sys_id=activity, dirty_since=now))
        elif state.dirty_since is None:
            state.dirty_since = now


def failed_outcome(window: FilesWindow | None, error: str) -> WindowOutcome:
    """The record of a refresh that stopped on something unexpected."""
    return WindowOutcome(state=STATE_FAILED, window=window, errors=[error])


# --- what the page reads ----------------------------------------------------------------


@dataclass(frozen=True)
class WindowStatus:
    state: str
    window: FilesWindow
    #: When the last COMPLETE list was received, and when the latest attempt was made.
    refreshed_at: datetime | None
    attempted_at: datetime | None
    activities: int | None
    files: int | None


def _moment(value: object) -> datetime | None:
    if not isinstance(value, str):
        return None
    try:
        parsed = datetime.fromisoformat(value)
    except ValueError:
        return None
    return parsed if parsed.tzinfo else parsed.replace(tzinfo=UTC)


def status(session: Session, settings: Settings, *, now: datetime | None = None) -> WindowStatus:
    """The window, and how the last attempts to refresh its files went: PostgreSQL only."""
    moment = now or datetime.now(UTC)
    window = files_window(
        moment,
        timezone=settings.app_timezone,
        past_days=settings.activity_files_window_past_days,
        future_months=settings.activity_files_window_future_months,
    )
    if not settings.activity_files_window_enabled:
        return WindowStatus(STATE_DISABLED, window, None, None, None, None)
    runs = session.execute(
        select(SyncRun.extra)
        .where(SyncRun.source_name == SOURCE_NAME, SyncRun.extra.has_key(EXTRA_KEY))
        .order_by(SyncRun.id.desc())
        .limit(STATUS_LOOKBACK_RUNS)
    ).scalars()
    attempted: datetime | None = None
    latest_ok = False
    complete: dict[str, Any] | None = None
    seen_any = False
    for extra in runs:
        entry = extra.get(EXTRA_KEY) if isinstance(extra, dict) else None
        if not isinstance(entry, dict):
            continue
        if not seen_any:
            seen_any = True
            attempted = _moment(entry.get("fetched_at"))
            latest_ok = bool(entry.get("complete"))
        if entry.get("complete"):
            complete = entry
            break
    if not seen_any:
        return WindowStatus(STATE_NEVER, window, None, None, None, None)
    refreshed = _moment(complete.get("fetched_at")) if complete else None
    return WindowStatus(
        STATE_OK if latest_ok else STATE_FAILED,
        window,
        refreshed,
        attempted,
        _int(complete.get("activities")) if complete else None,
        _int(complete.get("rows")) if complete else None,
    )


def _int(value: object) -> int | None:
    return value if isinstance(value, int) and not isinstance(value, bool) else None


__all__ = [
    "EXTRA_KEY",
    "FilesWindow",
    "STATE_DISABLED",
    "STATE_FAILED",
    "STATE_NEVER",
    "STATE_OK",
    "WindowOutcome",
    "WindowStatus",
    "failed_outcome",
    "files_window",
    "in_window",
    "refresh_window_files",
    "status",
    "window_activity_ids",
]
