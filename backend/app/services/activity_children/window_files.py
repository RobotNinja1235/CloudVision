"""The files of the activities the round pulled: one list per cycle, never a list of every activity.

**What it is.** Every cycle (once per hourly slot; a start-up inside the same hour finds the
slot's claim and asks for nothing) the files are read in ONE request, and that request names only
what changed - no list of every activity of the window, no list of all the sys_ids there are:

.. code-block:: text

    GET sys_attachment ? table_name IN ...  ^ table_sys_id IN <the activities pulled since the read>
                         ^NQ
                         table_name IN ...  ^ sys_updated_on >= <the files' own position> ^ <= T

* **the activities this round pulled** (the owner's rule, 2026-11-06): the Change mirror has just
  pulled every activity whose ``sys_updated_on`` moved since the last round, so the files of exactly
  those activities are listed - *all* their files, which is the complete answer to "which files do
  these activities have now": a file the list does not name is a file the source no longer has. Who
  they are is read from the local mirror - the activities whose ``sys_updated_on`` lies between the
  cohort's own position and the mirror's - not from "what this very process pulled", so a cycle that
  ran before the mirror published, or after a night asleep, takes nothing less and nothing twice;
* **the files that changed on their own** - a file added to an activity does not touch the
  activity's own ``sys_updated_on`` - are the second branch: the attachment table's own clock, from
  its own position to the round's moment. They are *added or updated*; because such an activity's
  list
  is not complete, a file it does not name is never read as gone.

The two positions (``sys_attachment#activities`` on the mirror's clock, ``sys_attachment#files`` on
the attachment table's) move only after a complete answer has been applied, in the same transaction.
A failed or blocked round leaves both where they were; the next one asks for the whole gap.

New files, replaced files and deleted files are applied from that one answer
(:func:`.refresh.apply_file_listing`), to the same permanent copy the record is served from, and the
bytes of what is new or newer are fetched by the same content step that fetches every other file's.

**What it is not.** It is not triggered by anything a person does. Loading the coordination page,
using its filters, opening a record or a file asks ServiceNow nothing; the page reads PostgreSQL,
which this keeps current. And it does not list the files of activities nobody has touched: their
files were listed when they last changed (or by the explicit catch-up, ``--cycle``).

**Complete, or nothing.** The instance's own ``X-Total-Count`` must equal the rows received, and be
below the instance's own default page (the request names no ``sysparm_limit``). An answer that is
not is *not* applied and nothing is concluded from it.

**How many.** A request names at most ``activity_files_window_max_activities`` activities, because
the list is in the request's address. When more were pulled the oldest are listed and the cohort's
position moves only as far as the last of them, so the rest are the next round's - never split into
more requests, never forgotten.

Everything read here is a GET, in the scheduled context, with the purpose ``files_window_list``.
"""

from __future__ import annotations

import time
from collections.abc import Collection, Sequence
from dataclasses import dataclass, field
from datetime import UTC, date, datetime, timedelta
from itertools import groupby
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
from app.services.activity_coordination import metadata, related, schedule
from app.services.servicenow import access, completeness
from app.services.servicenow.client import ServiceNowClient
from app.services.servicenow.conversion import format_servicenow_timestamp
from app.services.servicenow.exceptions import ServiceNowError
from app.services.servicenow.sanitizer import sanitize_message
from app.services.sync import watermark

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

#: The two positions of the files read, kept in ``sync_state`` under the children's own source. The
#: first is on the Change mirror's clock (the activities whose files were listed whole, up to it),
#: the second on the attachment table's own (the files seen, up to it).
COHORT_POSITION = "sys_attachment#activities"
FILES_POSITION = "sys_attachment#files"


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
    """The dates whose files are fetched first, as of ``now`` on the clock in ``timezone``.

    ``past_days`` back and ``future_months`` ahead, each end then moved outward to the end of its
    week (Sunday to Saturday): a reader who reaches any date of the window gets the whole of
    that date's week, not the part of it the window happened to cut. The window no longer decides
    which files are *listed* (every activity the round pulled has its files listed); it decides
    whose *bytes* are downloaded first, and what the board's status line speaks of.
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
    """What one files refresh did: counts, never a name or a byte."""

    state: str = STATE_OK
    window: FilesWindow | None = None
    #: The activities the round pulled (changed since the cohort's position) / of those, how many
    #: the copy had published and so were listed.
    activities: int = 0
    listed_activities: int = 0
    skipped_unpublished: int = 0
    #: Requests and what they returned. Pages are never read: one request, whatever it holds.
    list_requests: int = 0
    rows: int = 0
    files_added: int = 0
    files_changed: int = 0
    files_retired: int = 0
    removals_pending: int = 0
    #: Activities whose files could not be listed completely this time, and left as they were.
    incomplete_activities: int = 0
    #: Activities pulled but left for the next round because more than one request may name (the
    #: oldest are listed first; the cohort's position stops at the last of them, so none is lost).
    truncated: int = 0
    #: Files that came by their own clock, on activities the round did not pull.
    files_from_own_clock: int = 0
    errors: list[str] = field(default_factory=list)
    fetched_at: datetime | None = None
    elapsed_ms: int = 0

    @property
    def complete(self) -> bool:
        return self.state == STATE_OK and self.truncated == 0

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
            "truncated": self.truncated,
            "files_from_own_clock": self.files_from_own_clock,
            "errors": self.errors[:5],
            "fetched_at": self.fetched_at.isoformat() if self.fetched_at else None,
            "elapsed_ms": self.elapsed_ms,
        }


def _scope() -> str:
    """The files of an activity: the paperclip's, and the file columns' (``ZZ_YY`` + the table)."""
    table = metadata.CHANGE_TABLE
    return f"table_nameIN{table},{metadata.FIELD_ATTACHMENT_PREFIX}{table}"


def build_query(activity_ids: Sequence[str], *, files_from: datetime, window_to: datetime) -> str:
    """The one query: the whole list of the pulled activities, and the files that changed.

    ``^NQ`` starts a new query, so the scope is written on **both** branches. The first branch (only
    when some activity was pulled) names those activities; the second carries no identity at all -
    it is the attachment table's own window, from the files' position to the round's moment.
    """
    scope = _scope()
    branches: list[str] = []
    if activity_ids:
        branches.append(f"{scope}^table_sys_idIN{','.join(activity_ids)}")
    branches.append(
        f"{scope}^sys_updated_on>={format_servicenow_timestamp(files_from)}"
        f"^sys_updated_on<={format_servicenow_timestamp(window_to)}"
    )
    return "^NQ".join(branches) + "^ORDERBYsys_created_on^ORDERBYsys_id"


def _list_files(
    client: ServiceNowClient, query: str
) -> tuple[list[dict[str, Any]], bool, int | None]:
    """ONE list request: ``(rows, complete, total)``.

    Complete means the answer is *shown* to be the whole list (``completeness.judge``): the
    instance's own count of matching rows is exactly the rows received, they are fewer than the
    instance's default page, and no next page is named. No count, a different one, or a next page
    is not complete - a page's length is never taken for a total. A list is always judged with the
    count required: a file it does not name is read as a file the source no longer has, which only
    an exact list can say. The request names no ``sysparm_limit``.
    """
    answer = client.get_records_envelope(
        "sys_attachment",
        query=query,
        fields=list(streams.ATTACHMENT_FIELDS),
        limit=None,
        display_value="false",
    )
    verdict = completeness.judge(answer, limit=None, require_total=True)
    return answer.rows, verdict.complete, answer.total


@dataclass(frozen=True)
class Cohort:
    """The activities this round lists whole, and where their position goes afterwards."""

    ids: tuple[str, ...]
    #: The cohort's new position on the mirror's clock (None: it does not move).
    position: datetime | None
    #: How many pulled activities were left for the next round (more than one request may name).
    deferred: int
    #: Pulled activities the copy has not published (their first refresh reads their files).
    unpublished: int


#: The most activities one list names even when a single second holds more than the limit.
HARD_MAX_ACTIVITIES = 200


def _whole_seconds(
    published: Sequence[tuple[str, datetime]], limit: int
) -> list[tuple[str, datetime]]:
    """The oldest activities, up to ``limit``, never splitting the activities of one second.

    The position is a time, not a row: cutting a second in two would leave the second half to be
    re-selected behind the first for ever (the same first rows would be named every round). So the
    list ends at a second's end. When one second alone holds more than ``limit`` it is named whole,
    up to :data:`HARD_MAX_ACTIVITIES` (the address has to fit).
    """
    chosen: list[tuple[str, datetime]] = []
    for _moment, group in groupby(published, key=lambda item: item[1]):
        members = list(group)
        if chosen and len(chosen) + len(members) > limit:
            break
        chosen.extend(members)
        if len(chosen) >= limit:
            break
    return chosen[:HARD_MAX_ACTIVITIES]


def pulled_activities(
    session: Session,
    *,
    after: datetime,
    through: datetime,
    overlap: timedelta,
    limit: int,
) -> Cohort:
    """The activities whose ``sys_updated_on`` moved in ``(after - overlap, through]``.

    ``through`` is the mirror's own position: everything at or before it is in the mirror, so the
    cohort is exactly what the mirror pulled. Oldest first; when more than ``limit`` the position
    stops at the last one named, so the rest are the next round's. A tie on the boundary second is
    safe - the overlap reads it again.
    """
    rows = session.execute(
        select(
            ChangeRequest.sys_id,
            ChangeRequest.sys_updated_on,
            ActivityChildState.synced_at,
        )
        .outerjoin(ActivityChildState, ActivityChildState.activity_sys_id == ChangeRequest.sys_id)
        .where(
            ChangeRequest.sys_updated_on > after - overlap,
            ChangeRequest.sys_updated_on <= through,
        )
        .order_by(ChangeRequest.sys_updated_on, ChangeRequest.sys_id)
    ).all()
    published = [(sys_id, moved) for sys_id, moved, synced in rows if synced is not None]
    unpublished = len(rows) - len(published)
    if len(published) > limit:
        chosen = _whole_seconds(published, limit)
        return Cohort(
            ids=tuple(sys_id for sys_id, _ in chosen),
            position=chosen[-1][1],
            deferred=len(published) - len(chosen),
            unpublished=unpublished,
        )
    return Cohort(
        ids=tuple(sys_id for sys_id, _ in published),
        position=through,
        deferred=0,
        unpublished=unpublished,
    )


def refresh_window_files(
    client: ServiceNowClient,
    session_factory: sessionmaker[Session],
    settings: Settings,
    *,
    instance: str,
    now: datetime,
    single_request: bool = False,
) -> WindowOutcome:
    """List the pulled activities' files and the files that changed, in one request. Never raises.

    ``single_request`` (the strict mode, the hourly budget) is a promise of exactly one request:
    more pulled activities than ``activity_files_window_max_activities`` are not read in more
    requests - the oldest are listed, the cohort's position stops there, and the rest are counted
    as ``truncated`` and are the next round's - and an activity a file moved away from is not marked
    to be read again (nothing would read it).
    """
    started = time.monotonic()
    window = files_window(
        now,
        timezone=settings.app_timezone,
        past_days=settings.activity_files_window_past_days,
        future_months=settings.activity_files_window_future_months,
    )
    outcome = WindowOutcome(window=window, fetched_at=now)
    overlap = timedelta(seconds=settings.servicenow_sync_overlap_seconds)
    window_to = now.astimezone(UTC).replace(microsecond=0)

    with session_factory() as session:
        mirror = watermark.get_watermark(session, source_table=metadata.CHANGE_TABLE)
        cohort_from = watermark.get_watermark(
            session, source_table=COHORT_POSITION, source_name=SOURCE_NAME
        )
        files_from = watermark.get_watermark(
            session, source_table=FILES_POSITION, source_name=SOURCE_NAME
        )
        # No position yet (the first round of this algorithm): from now. What the earlier hourly
        # lists already applied is current, and an older activity's files come when it next moves.
        if cohort_from is None:
            cohort_from = mirror
        cohort = Cohort((), None, 0, 0)
        if mirror is not None and cohort_from is not None and mirror > cohort_from - overlap:
            cohort = pulled_activities(
                session,
                after=cohort_from,
                through=mirror,
                overlap=overlap,
                limit=settings.activity_files_window_max_activities,
            )
        session.commit()
    if files_from is None:
        files_from = window_to - overlap
    outcome.activities = len(cohort.ids) + cohort.deferred + cohort.unpublished
    outcome.listed_activities = len(cohort.ids)
    outcome.skipped_unpublished = cohort.unpublished
    outcome.truncated = cohort.deferred
    if cohort.deferred:
        outcome.errors.append(
            f"{cohort.deferred} pulled activities were left for the next round "
            f"(a list names at most {settings.activity_files_window_max_activities}); "
            "none is forgotten - the position stops at the last one listed"
        )

    query = build_query(
        cohort.ids, files_from=min(files_from - overlap, window_to), window_to=window_to
    )
    rows: list[dict[str, Any]] = []
    complete = False
    with access.purpose(access.PURPOSE_FILES_WINDOW):
        try:
            rows, complete, total = _list_files(client, query)
            if not complete:
                outcome.errors.append(
                    f"the files do not fit one complete list (rows {len(rows)}, total {total})"
                )
        except ServiceNowError as error:
            outcome.errors.append(sanitize_message(error))
        outcome.list_requests += 1
    if not complete:
        outcome.incomplete_activities = len(cohort.ids)
        outcome.state = STATE_FAILED
        return _finish(outcome, started)

    outcome.rows = len(rows)
    confirm_after = timedelta(minutes=settings.activity_children_removal_confirm_minutes)
    cohort_ids = set(cohort.ids)
    with session_factory() as session:
        seen_on = {related.identity(row.get("table_sys_id")) for row in rows}
        extra_ids = seen_on - cohort_ids
        published_extra = set(
            session.execute(
                select(ActivityChildState.activity_sys_id).where(
                    ActivityChildState.activity_sys_id.in_(sorted(extra_ids)),
                    ActivityChildState.synced_at.is_not(None),
                )
            ).scalars()
        )
        wanted = sorted(cohort_ids | published_extra)
        states = {
            state.activity_sys_id: state
            for state in session.execute(
                select(ActivityChildState).where(ActivityChildState.activity_sys_id.in_(wanted))
            ).scalars()
        }
        applied = refresh.RefreshOutcome()
        moved_from: set[str] = set()
        changes = refresh.apply_file_listing(
            session,
            ids=wanted,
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
            # Only the pulled activities' lists are whole; the files that came by their own
            # clock are added or updated, and never taken for the activity's whole list.
            complete_ids=cohort_ids,
        )
        if not single_request:
            _mark_waiting(session, moved_from, now)
        # The positions move with the rows they describe: together, or not at all.
        if cohort.position is not None:
            watermark.set_watermark(
                session,
                source_table=COHORT_POSITION,
                watermark=cohort.position,
                source_name=SOURCE_NAME,
            )
        watermark.set_watermark(
            session, source_table=FILES_POSITION, watermark=window_to, source_name=SOURCE_NAME
        )
        session.commit()
    outcome.files_added += changes.added
    outcome.files_changed += changes.changed
    outcome.files_retired += changes.retired
    outcome.removals_pending += applied.removals_pending
    outcome.files_from_own_clock = len(
        {
            row.get("sys_id")
            for row in rows
            if related.identity(row.get("table_sys_id")) in published_extra
        }
    )
    return _finish(outcome, started)


def _finish(outcome: WindowOutcome, started: float) -> WindowOutcome:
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
            "truncated": outcome.truncated,
            "files_from_own_clock": outcome.files_from_own_clock,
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
    "COHORT_POSITION",
    "EXTRA_KEY",
    "FILES_POSITION",
    "Cohort",
    "FilesWindow",
    "STATE_DISABLED",
    "STATE_FAILED",
    "STATE_NEVER",
    "STATE_OK",
    "WindowOutcome",
    "WindowStatus",
    "build_query",
    "failed_outcome",
    "files_window",
    "in_window",
    "pulled_activities",
    "refresh_window_files",
    "status",
    "window_activity_ids",
]
