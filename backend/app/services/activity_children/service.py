"""The activity children synchronisation: one cycle, and the nightly comparison.

**A cycle** (once per hourly slot, a head start behind the ServiceNow mirror's turn):

1. make sure there is a stored mapping (the first time, discovery proposes one);
2. *detect* - walk each stream from its cursor and mark the activities whose related
   data changed as waiting. Each stream is one request per slot (see :mod:`.detect`);
3. *fill* - refresh the waiting activities and the ones the copy has never published,
   the nearest upcoming first, a batch at a time, until none is left or the cycle's
   time budget is spent. The first fill is many batches; the budget is what turns it
   into several cycles instead of one that does not end.

**The nightly comparison** (03:00 Israel time) finds what detection cannot: rows the
source stopped returning. See :mod:`.reconcile`. It marks activities waiting and the
same fill then corrects them.

Both are guarded by one advisory lock, so two of them - or a cycle and a comparison -
never run at once, and a second process (a stray CLI) is safe.

**What is on the hourly budget.** The detection streams and the files window's one list are claimed
per table and slot (``servicenow_request_claims``), so a start-up after a restart inside the same
hour asks ServiceNow for neither again. In the strict single-request mode (the default of a
deployment) that is all a cycle asks of a table: the detection streams read the approved columns
and *apply* the rows (:mod:`.delta`), so a changed row is learned from the one request and there is
no fill. The fill - reading the related tables of the waiting activities in batches - is the
explicit catch-up's (``activity_children_sync --cycle``, not strict): it is how an activity that
existed before the streams started gets its first look, and it is a second request to every table
it touches, which is why it is not scheduled. The files' bytes remain one request per file, a
separately bounded budget (see :mod:`.content`).

Everything read from ServiceNow is a GET.
"""

from __future__ import annotations

import time
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from zoneinfo import ZoneInfo

from sqlalchemy import DateTime, Engine, and_, case, func, literal, literal_column, or_, select
from sqlalchemy.orm import Session, sessionmaker
from sqlalchemy.sql.elements import ColumnElement

from app.core.config import Settings, get_settings
from app.core.logging import get_logger
from app.models.activity_children import KEY_FILES, ActivityChildState
from app.models.servicenow import ChangeRequest
from app.models.servicenow_plans import CLAIM_COMPLETED, CLAIM_FAILED
from app.models.sync import SyncRun
from app.services.activity_children import (
    content,
    delta,
    dependents,
    detect,
    reconcile,
    refresh,
    window_files,
)
from app.services.activity_children.mapping import (
    SOURCE_NAME,
    STREAM_ATTACHMENTS,
    DiscoveryReport,
    SectionMapping,
    discover,
    foreign_sections,
    load_mappings,
    required_version,
)
from app.services.activity_coordination import related
from app.services.servicenow import access, completeness
from app.services.servicenow.client import ServiceNowClient
from app.services.servicenow.sanitizer import sanitize_message
from app.services.sync import audit
from app.services.sync.locking import advisory_lock, advisory_lock_key
from app.services.sync.slots import Claim, SlotBudget

logger = get_logger(__name__)

COMPONENT = "activity_children"
#: The table the files window's one list reads (claimed once per hourly slot).
FILES_TABLE = "sys_attachment"
RUN_TYPE_SYNC = "activity_children_sync"
RUN_TYPE_RECONCILE = "activity_children_reconcile"

LOCK_KEY = advisory_lock_key("cloudvision:activity_children")

#: The business clock of the nightly comparison, whatever the host's own zone is.
RECONCILE_ZONE = ZoneInfo(get_settings().app_timezone)
RECONCILE_HOUR = 3
#: A retry of a failed comparison is allowed until this local hour, and this many
#: times a night.
RECONCILE_RETRY_UNTIL_HOUR = 6
RECONCILE_MAX_ATTEMPTS = 3

#: A run still ``running`` after this long belongs to a process that ended.
STALE_RUN_AFTER = timedelta(hours=2)

#: Statuses of a run, beyond the audit's own.
STATUS_ALREADY_RUNNING = "already_running"
STATUS_DISABLED = "disabled"
STATUS_NOT_DUE = "not_due"


def utc_now() -> datetime:
    return datetime.now(tz=UTC)


def _requests_by_table() -> dict[str, int]:
    """The requests this execution has made so far, per source table (empty outside one)."""
    context = access.current()
    return context.ledger.by_table() if context is not None else {}


@dataclass
class CycleResult:
    status: str
    run_id: int | None = None
    reason: str | None = None
    detect: detect.DetectOutcome | None = None
    refreshed: int = 0
    failed: int = 0
    rows_seen: int = 0
    files_seen: int = 0
    removals_pending: int = 0
    removals_applied: int = 0
    remaining: int = 0
    elapsed_ms: int = 0
    discovery: DiscoveryReport | None = None
    #: What the execution did to the files' bytes.
    attachments: content.ContentOutcome | None = None
    #: What the files window's one list did: the new, changed and deleted files it found.
    files_window: window_files.WindowOutcome | None = None
    #: Activities created after the streams started that the delta completed (see :mod:`.delta`).
    published_new: int = 0
    #: The word that says why the files list was sent or skipped this hour
    #: (:mod:`app.services.sync.quiet`); None when no decision was made (the catch-up, files off).
    files_decision: str | None = None


@dataclass
class ReconcileResult:
    status: str
    run_id: int | None = None
    reason: str | None = None
    local_date: str | None = None
    comparison: reconcile.ReconcileOutcome | None = None
    refreshed: int = 0
    elapsed_ms: int = 0
    notes: list[str] = field(default_factory=list)
    attachments: content.ContentOutcome | None = None


def local_reconcile_date(moment: datetime) -> str:
    """The business date of a moment: the date on a clock in Israel, DST included."""
    return moment.astimezone(RECONCILE_ZONE).date().isoformat()


def _require_mappings(mappings: dict[str, SectionMapping]) -> None:
    """Refuse to read anything on a mapping that could not be established.

    Nothing is read - and nothing is published as complete - without one.
    """
    unknown = [spec.key for spec in related.SECTIONS if spec.key not in mappings]
    if unknown:
        raise RuntimeError(f"no mapping could be established for: {', '.join(unknown)}")


class ActivityChildrenSyncService:
    def __init__(
        self,
        client: ServiceNowClient,
        session_factory: sessionmaker[Session],
        settings: Settings,
        *,
        engine: Engine | None = None,
        clock: Callable[[], datetime] = utc_now,
        slot_budget: SlotBudget | None = None,
        strict_single_request: bool = False,
        strict_page_limit: int = completeness.SERVER_DEFAULT_LIMIT,
        require_total_count: bool = True,
    ) -> None:
        self._client = client
        self._session_factory = session_factory
        self._settings = settings
        self._engine = engine
        self._clock = clock
        #: One request per detection stream and per files-window list, per hourly slot - only
        #: while the strict single request is on (an operator's catch-up pages, with no budget).
        self._strict = strict_single_request
        self._strict_limit = strict_page_limit
        #: An answer with no count of matching rows is not shown to be the whole window.
        self._require_total = require_total_count
        self._slot_budget = slot_budget if strict_single_request else None
        #: The instance every stored file belongs to - the one this client reads. A file
        #: is ``(instance, sys_id)``, never a name or a bare ``sys_id``.
        self._instance = client.host

    @property
    def instance(self) -> str:
        return self._instance

    # --- mapping ---------------------------------------------------------------

    def discover(self, *, accept: bool = False) -> DiscoveryReport:
        with access.purpose(access.PURPOSE_SCHEMA):
            return discover(
                self._client,
                self._session_factory,
                overrides=self._settings.activity_children_parent_override_map,
                accept=accept,
            )

    def _mappings(self) -> tuple[dict[str, SectionMapping], DiscoveryReport | None]:
        with self._session_factory() as session:
            mappings = load_mappings(session)
            session.commit()
        report: DiscoveryReport | None = None
        if not mappings:
            if self._slot_budget is not None:
                # Discovery reads the instance's metadata tables - dozens of requests, some to the
                # same table twice. The hourly budget has no room for them, and the gate would
                # refuse them one by one; the operator does it once, deliberately.
                raise RuntimeError(
                    "no mapping of the related tables is stored; discover and verify it once with "
                    "python -m app.jobs.activity_children_sync --discover --accept"
                )
            report = self.discover()
            with self._session_factory() as session:
                mappings = load_mappings(session)
                session.commit()
        foreign = foreign_sections(mappings, self._instance)
        if foreign:
            raise RuntimeError(
                "the stored mapping of "
                + ", ".join(foreign)
                + " was verified against another instance; verify it against this one first "
                "(python -m app.jobs.activity_children_sync --discover --accept)"
            )
        return mappings, report

    # --- what is waiting -------------------------------------------------------

    def pending(self, limit: int, *, now: datetime, version: int) -> list[str]:
        """The activities to refresh next: the waiting ones, then the unpublished.

        Upcoming activities before past ones, nearest first - the meeting is about
        what is coming. An activity that just failed backs off for as many minutes as
        two to the power of its failures, capped at an hour.
        """
        state = ActivityChildState
        due = refresh.removal_due(now, self._confirm_after())
        waiting = or_(
            state.activity_sys_id.is_(None),
            state.synced_at.is_(None),
            state.dirty_since.is_not(None),
            state.mapping_version < version,
            due,
        )
        backed_off = and_(
            state.attempted_at.is_not(None),
            state.failure_count > 0,
            state.attempted_at
            > literal(now, type_=DateTime(timezone=True))
            - func.least(60, func.power(2, state.failure_count))
            * literal_column("interval '1 minute'"),
        )
        start = ChangeRequest.start_date
        epoch = func.extract("epoch", start)
        statement = (
            select(ChangeRequest.sys_id)
            .outerjoin(state, state.activity_sys_id == ChangeRequest.sys_id)
            .where(waiting, ~func.coalesce(backed_off, False))
            .order_by(
                case((or_(state.dirty_since.is_not(None), due), 0), else_=1),
                case((start >= now, 0), else_=1),
                case((start >= now, epoch), else_=-epoch).nulls_last(),
                ChangeRequest.sys_id,
            )
            .limit(limit)
        )
        with self._session_factory() as session:
            ids = list(session.execute(statement).scalars())
            session.commit()
        return ids

    def _confirm_after(self) -> timedelta:
        return timedelta(minutes=self._settings.activity_children_removal_confirm_minutes)

    def count_unpublished(self, *, version: int, now: datetime | None = None) -> int:
        state = ActivityChildState
        due = refresh.removal_due(now or self._clock(), self._confirm_after())
        statement = (
            select(func.count())
            .select_from(ChangeRequest)
            .outerjoin(state, state.activity_sys_id == ChangeRequest.sys_id)
            .where(
                or_(
                    state.activity_sys_id.is_(None),
                    state.synced_at.is_(None),
                    state.dirty_since.is_not(None),
                    state.mapping_version < version,
                    due,
                )
            )
        )
        with self._session_factory() as session:
            count = int(session.execute(statement).scalar_one())
            session.commit()
        return count

    # --- audit -----------------------------------------------------------------

    def abandon_stale_runs(self) -> int:
        """Close runs a dead process left ``running``, so they stop looking alive.

        Called by whoever holds the lock: a run that is still ``running`` after
        :data:`STALE_RUN_AFTER` and is not this one belongs to a process that ended
        before finishing. It is closed as failed with that reason - it neither counts
        as a success nor blocks the retry that follows.
        """
        cutoff = self._clock() - STALE_RUN_AFTER
        closed = 0
        with self._session_factory() as session:
            for run in session.execute(
                select(SyncRun).where(
                    SyncRun.source_name == SOURCE_NAME,
                    SyncRun.status == audit.STATUS_RUNNING,
                    SyncRun.started_at < cutoff,
                )
            ).scalars():
                audit.finish_run(
                    run,
                    audit.STATUS_FAILED,
                    error_summary="abandoned: the process ended before the run finished",
                )
                closed += 1
            session.commit()
        return closed

    def _open_run(self, run_type: str, metadata: dict[str, object]) -> int:
        with self._session_factory() as session:
            run = audit.start_run(
                session,
                source_name=SOURCE_NAME,
                run_type=run_type,
                metadata=metadata,
            )
            session.commit()
            return run.id

    def _close_run(
        self,
        run_id: int,
        status: str,
        *,
        seen: int,
        error: str | None,
        extra: dict[str, object],
    ) -> None:
        with self._session_factory() as session:
            run = session.get(SyncRun, run_id)
            if run is None:  # pragma: no cover - we just wrote it
                return
            audit.update_run_counts(run, seen=seen)
            run.extra = {**(run.extra or {}), **extra}
            audit.finish_run(run, status, error_summary=error)
            session.commit()

    # --- filling ---------------------------------------------------------------

    def _fill(
        self,
        mappings: dict[str, SectionMapping],
        *,
        budget_seconds: float,
        started: float,
    ) -> refresh.RefreshOutcome:
        total = refresh.RefreshOutcome()
        version = required_version(mappings)
        batch = self._settings.activity_children_batch_size
        attempted: set[str] = set()
        while time.monotonic() - started < budget_seconds:
            ids = [
                i
                for i in self.pending(batch, now=self._clock(), version=version)
                if i not in attempted
            ]
            if not ids:
                break
            attempted.update(ids)
            with access.purpose(access.PURPOSE_PARENT_REFRESH):
                outcome = refresh.refresh_activities(
                    self._client,
                    self._session_factory,
                    mappings,
                    ids,
                    instance=self._instance,
                    page_size=self._settings.activity_children_page_size,
                    concurrency=self._settings.activity_children_concurrency,
                    now=self._clock(),
                    confirm_after=timedelta(
                        minutes=self._settings.activity_children_removal_confirm_minutes
                    ),
                    max_fraction=self._settings.activity_children_max_removal_fraction,
                )
            total.merge(outcome)
        return total

    # --- what the delta completes ------------------------------------------------

    def _publish_what_the_delta_completes(
        self, mappings: dict[str, SectionMapping], detected: detect.DetectOutcome | None
    ) -> int:
        """Publish the activities created after the streams started, once every stream has read.

        An activity that did not exist when the streams started has every related row in the delta
        they apply (a child is stamped after its parent exists), so it needs no first look - and a
        first look is a second request to a table the slot has spent. One created *before* the
        streams started is not complete by this reasoning; it stays unpublished (the status counts
        it) until the explicit catch-up. Published only when every related-table stream succeeded
        in this very cycle: a stream that was blocked, failed or skipped has not read through.
        """
        if detected is None:
            return 0
        wanted = {mapping.table for mapping in refresh.sections_to_read(mappings).values()}
        read = {item.stream: item for item in detected.streams if item.stream in wanted}
        succeeded = all(item.status == audit.STATUS_SUCCEEDED for item in read.values())
        if len(read) != len(wanted) or not succeeded:
            return 0
        moment = self._clock()
        with self._session_factory() as session:
            if delta.streams_started_at(session) is None:
                # Streams that were running before this was recorded: start from now, which is
                # the conservative answer (nothing older than this is called complete).
                delta.remember_streams_started(session, moment, only_if_absent=True)
            started = delta.streams_started_at(session)
            published = 0
            if started is not None:
                published = delta.publish_new_activities(
                    session,
                    started_at=started,
                    now=moment,
                    mapping_version=required_version(mappings),
                )
            session.commit()
        return published

    # --- the files window --------------------------------------------------------

    def _files_window(self, result: CycleResult) -> window_files.WindowOutcome | None:
        """List the window's files in one request and apply the answer (see :mod:`.window_files`).

        Never raises: whatever goes wrong is the outcome's, and the cycle goes on. In the strict
        hourly cycle the list is skipped when nothing gives a reason to send it
        (:mod:`app.services.sync.quiet`): no claim is spent, no outcome is recorded (the page's
        status keeps speaking of the last list that was sent), and both positions stay, so the next
        list asks for everything since.
        """
        settings = self._settings
        if not settings.activity_files_window_enabled:
            return None
        if self._strict:
            decision = dependents.decide_files(self._session_factory, settings)
            result.files_decision = decision.reason
            if decision.skip:
                logger.info(
                    "activity_files_window_quiet",
                    extra={
                        "component": COMPONENT,
                        "sn_table": FILES_TABLE,
                        "reason": decision.reason,
                    },
                )
                return None
        claim: Claim | None = None
        run_id = detect.bound_run_id()
        if self._slot_budget is not None:
            # Claimed before the list is sent: a start-up after a restart inside the same hour
            # finds the claim and asks for the list again no more than for a stream. Not an
            # error and not an attempt - the cycle simply has no window outcome of its own.
            claim = self._slot_budget.claim(FILES_TABLE, run_id=run_id)
            if not claim.granted:
                logger.info(
                    "activity_files_window_slot_claimed",
                    extra={
                        "component": COMPONENT,
                        "sn_table": FILES_TABLE,
                        "slot_start": claim.slot.start.isoformat(),
                        "claim_state": claim.existing_state,
                    },
                )
                return None
        try:
            outcome = window_files.refresh_window_files(
                self._client,
                self._session_factory,
                settings,
                instance=self._instance,
                now=self._clock(),
                single_request=self._strict,
            )
        except Exception as exc:  # noqa: BLE001 - the metadata cycle still stands
            logger.exception("activity_files_window_crashed", extra={"component": COMPONENT})
            outcome = window_files.failed_outcome(None, sanitize_message(exc))
        if claim is not None and claim.granted and self._slot_budget is not None:
            self._slot_budget.finish(
                FILES_TABLE,
                CLAIM_COMPLETED if outcome.state == window_files.STATE_OK else CLAIM_FAILED,
                slot=claim.slot,
                run_id=run_id,
            )
        return outcome

    def _window_first(self) -> ColumnElement[bool] | None:
        """SQL for "this file belongs to an activity of the files window", or None when off."""
        settings = self._settings
        if not settings.activity_files_window_enabled:
            return None
        window = window_files.files_window(
            self._clock(),
            timezone=settings.app_timezone,
            past_days=settings.activity_files_window_past_days,
            future_months=settings.activity_files_window_future_months,
        )
        return window_files.in_window(window, settings.activity_coordination_excluded_u_states)

    # --- the files' bytes ------------------------------------------------------

    def _attachments(
        self, *, budget_seconds: float, max_bytes: int, revalidate: bool = True
    ) -> content.ContentOutcome:
        """Fetch the bytes of every file whose current version is not stored yet.

        The files of the window's activities go first. ``revalidate`` False is the scheduled
        cycle's in the strict single-request mode: the read that checks the downloaded versions
        would be a second request to ``sys_attachment`` in the slot.
        """
        settings = self._settings
        if not settings.activity_attachments_download_enabled:
            # Metadata only: the files are listed and kept, no byte is requested. Said once, in the
            # run's own record, so "nothing was downloaded" is not read as "nothing is owed".
            logger.info(
                "activity_attachments_download_disabled",
                extra={"component": "activity_children"},
            )
            return content.ContentOutcome(stopped_by="download_disabled")
        # The download and the revalidation inside say their own, narrower purpose.
        return content.sync_attachment_content(
            self._client,
            self._session_factory,
            instance=self._instance,
            concurrency=settings.activity_attachments_concurrency,
            round_files=settings.activity_attachments_round_files,
            budget_seconds=budget_seconds,
            max_bytes=max_bytes,
            retry_cap_minutes=settings.activity_attachments_retry_cap_minutes,
            attempts_per_run=settings.activity_attachments_attempts_per_run,
            clock=self._clock,
            prefer=self._window_first(),
            revalidate=revalidate,
        )

    def run_attachments(
        self, *, trigger: str = "manual", repair_budget: bool = True
    ) -> CycleResult:
        """Only the files' bytes: backfill or repair, as an explicit manual execution.

        The same code, the same lock and the same bounds as the cycle's content phase;
        ``repair_budget`` gives it the nightly comparison's larger budget, because an
        operator who asks for it is waiting for it.
        """
        started = time.monotonic()
        if not self._settings.activity_children_sync_enabled:
            return CycleResult(status=STATUS_DISABLED, reason="sync_disabled")
        if self._engine is None:
            return self._only_attachments(trigger, started, repair_budget)
        with advisory_lock(self._engine, LOCK_KEY, component=COMPONENT) as acquired:
            if not acquired:
                return CycleResult(status=STATUS_ALREADY_RUNNING, reason="lock_held")
            return self._only_attachments(trigger, started, repair_budget)

    def _only_attachments(self, trigger: str, started: float, repair_budget: bool) -> CycleResult:
        self.abandon_stale_runs()
        run_id = self._open_run(RUN_TYPE_SYNC, {"trigger": trigger, "scope": "attachments"})
        bound = access.bind_run(run_id)
        result = CycleResult(status=audit.STATUS_SUCCEEDED, run_id=run_id)
        error: str | None = None
        factor = 4 if repair_budget else 1
        try:
            result.attachments = self._attachments(
                budget_seconds=self._settings.activity_attachments_cycle_budget_seconds * factor,
                max_bytes=self._settings.activity_attachments_cycle_max_bytes * factor,
            )
        except Exception as exc:  # noqa: BLE001 - recorded, never raised
            result.status = audit.STATUS_FAILED
            error = sanitize_message(exc)
            logger.exception(
                "activity_attachments_run_crashed",
                extra={"component": COMPONENT, "run_id": run_id, "error": error},
            )
        result.elapsed_ms = int((time.monotonic() - started) * 1000)
        access.unbind_run(bound)
        self._close_run(
            run_id,
            result.status,
            seen=0,
            error=error,
            extra={"attachments": result.attachments.as_dict() if result.attachments else None},
        )
        return result

    # --- the cycle -------------------------------------------------------------

    def run_cycle(self, *, trigger: str = "manual") -> CycleResult:
        started = time.monotonic()
        if not self._settings.activity_children_sync_enabled:
            return CycleResult(status=STATUS_DISABLED, reason="sync_disabled")
        if self._engine is None:
            return self._cycle(trigger, started)
        with advisory_lock(self._engine, LOCK_KEY, component=COMPONENT) as acquired:
            if not acquired:
                return CycleResult(status=STATUS_ALREADY_RUNNING, reason="lock_held")
            return self._cycle(trigger, started)

    def _cycle(self, trigger: str, started: float) -> CycleResult:
        self.abandon_stale_runs()
        run_id = self._open_run(RUN_TYPE_SYNC, {"trigger": trigger})
        bound = access.bind_run(run_id)
        result = CycleResult(status=audit.STATUS_SUCCEEDED, run_id=run_id)
        error: str | None = None
        try:
            mappings, discovery = self._mappings()
            result.discovery = discovery
            _require_mappings(mappings)
            has_file_columns = bool(mappings.get(KEY_FILES) and mappings[KEY_FILES].columns)
            # Strict single request: the rows a detection stream reads are applied from that one
            # read (see :mod:`.delta`). A second look at the same tables - the fill - would be a
            # second request to tables the slot's budget has already spent, and so would the
            # Change's file columns. Both are the explicit catch-up's (``--cycle``, not strict).
            delta_mode = self._strict
            # Which dependent reads are worth sending this hour (the strict hourly cycle only; the
            # explicit catch-up asks every table). A skipped read only waits: its position stays.
            decisions = (
                dependents.decide_streams(self._session_factory, mappings, self._settings)
                if delta_mode
                else {}
            )
            with access.purpose(access.PURPOSE_DELTA_SCAN):
                result.detect = detect.detect_changes(
                    self._client,
                    self._session_factory,
                    mappings,
                    instance=self._instance,
                    page_size=self._settings.activity_children_page_size,
                    clock_skew_seconds=self._settings.servicenow_sync_clock_skew_seconds,
                    has_file_columns=has_file_columns and not delta_mode,
                    skip_streams=(
                        frozenset({STREAM_ATTACHMENTS})
                        if self._settings.activity_files_window_enabled
                        else frozenset()
                    ),
                    now=self._clock(),
                    slot_budget=self._slot_budget,
                    strict_single_request=self._strict,
                    strict_page_limit=self._strict_limit,
                    require_total_count=self._require_total,
                    delta_mode=delta_mode,
                    overlap_seconds=self._settings.servicenow_sync_overlap_seconds,
                    decisions=decisions,
                )
            if delta_mode:
                filled = refresh.RefreshOutcome()
                result.published_new = self._publish_what_the_delta_completes(
                    mappings, result.detect
                )
            else:
                filled = self._fill(
                    mappings,
                    budget_seconds=self._settings.activity_children_cycle_budget_seconds,
                    started=started,
                )
            result.refreshed = len(filled.refreshed)
            result.failed = len(filled.failed)
            result.rows_seen = filled.rows_seen
            result.files_seen = filled.files_seen
            result.removals_pending = filled.removals_pending
            result.removals_applied = filled.removals_applied
            result.remaining = self.count_unpublished(version=required_version(mappings))
            # The window's files: ONE list, after the fill so the activities it just published
            # are in it, and before the bytes so what it finds new is fetched in this very cycle.
            with access.purpose(access.PURPOSE_FILES_WINDOW):
                result.files_window = self._files_window(result)
            # The bytes come after the metadata is published: the work they are is
            # already recorded on the files, so a crash here loses none of it.
            try:
                result.attachments = self._attachments(
                    budget_seconds=self._settings.activity_attachments_cycle_budget_seconds,
                    max_bytes=self._settings.activity_attachments_cycle_max_bytes,
                    revalidate=not self._strict,
                )
            except Exception as exc:  # noqa: BLE001 - the metadata cycle still stands
                logger.exception(
                    "activity_attachments_crashed",
                    extra={"component": COMPONENT, "run_id": run_id},
                )
                result.status = audit.STATUS_PARTIAL
                error = f"attachments: {sanitize_message(exc)}"
            problems = result.detect.failed
            if problems or filled.failed:
                result.status = (
                    audit.STATUS_PARTIAL
                    if (filled.refreshed or len(problems) < len(result.detect.streams))
                    else audit.STATUS_FAILED
                )
                error = "; ".join(
                    [f"{s.stream}: {s.error}" for s in problems]
                    + ([f"{len(filled.failed)} activities not refreshed"] if filled.failed else [])
                    + ([error] if error else [])
                )
        except Exception as exc:  # noqa: BLE001 - recorded, never raised into the scheduler
            result.status = audit.STATUS_FAILED
            error = sanitize_message(exc)
            logger.exception(
                "activity_children_cycle_crashed",
                extra={"component": COMPONENT, "run_id": run_id, "error": error},
            )
        result.elapsed_ms = int((time.monotonic() - started) * 1000)
        access.unbind_run(bound)
        self._close_run(
            run_id,
            result.status,
            seen=result.rows_seen + result.files_seen,
            error=error,
            extra={
                "refreshed": result.refreshed,
                "failed": result.failed,
                "remaining": result.remaining,
                "removals_pending": result.removals_pending,
                "removals_applied": result.removals_applied,
                "published_new": result.published_new,
                # What the transport saw this execution ask, per table - the evidence a table was
                # asked once, and not the claims (a claim is what was *reserved*).
                "requests_by_table": _requests_by_table(),
                "attachments": result.attachments.as_dict() if result.attachments else None,
                window_files.EXTRA_KEY: (
                    result.files_window.as_dict() if result.files_window else None
                ),
                # Why the files list was sent or skipped this hour (None: no decision was made).
                "files_decision": result.files_decision,
                "streams": [
                    {
                        "stream": s.stream,
                        "status": s.status,
                        "pages": s.pages,
                        "rows_seen": s.rows_seen,
                        "activities_marked": s.activities_marked,
                        "rows_applied": s.rows_applied,
                        "activities_touched": s.activities_touched,
                        "blockage": s.blockage,
                        "decision": s.decision,
                        "cursor_before": s.started_at.isoformat() if s.started_at else None,
                        "cursor_after": s.ended_at.isoformat() if s.ended_at else None,
                    }
                    for s in (result.detect.streams if result.detect else [])
                ],
            },
        )
        logger.info(
            "activity_children_cycle_finished",
            extra={
                "component": COMPONENT,
                "run_id": run_id,
                "status": result.status,
                "refreshed": result.refreshed,
                "failed": result.failed,
                "remaining": result.remaining,
                "elapsed_ms": result.elapsed_ms,
            },
        )
        return result

    # --- the nightly comparison -------------------------------------------------

    def reconcile_due(self, *, now: datetime, force: bool = False) -> tuple[bool, str | None, int]:
        """Whether a comparison may start for today's business date, and why not.

        Returns ``(due, reason, attempts_today)``. One successful comparison per local
        date; a failed one is retried a few times, and only until early morning - a
        comparison that was missed is *not* run in the middle of the day.
        """
        local = local_reconcile_date(now)
        if force:
            return True, None, 0
        with self._session_factory() as session:
            runs = session.execute(
                select(SyncRun).where(
                    SyncRun.source_name == SOURCE_NAME, SyncRun.run_type == RUN_TYPE_RECONCILE
                )
            ).scalars()
            today = [run for run in runs if (run.extra or {}).get("local_date") == local]
            session.commit()
        if any(run.status == audit.STATUS_SUCCEEDED for run in today):
            return False, "already_done_today", len(today)
        fresh_running = [
            run
            for run in today
            if run.status == audit.STATUS_RUNNING and now - run.started_at < timedelta(hours=2)
        ]
        if fresh_running:
            return False, "already_running", len(today)
        if len(today) >= RECONCILE_MAX_ATTEMPTS:
            return False, "attempts_exhausted", len(today)
        if now.astimezone(RECONCILE_ZONE).hour >= RECONCILE_RETRY_UNTIL_HOUR:
            return False, "outside_window", len(today)
        return True, None, len(today)

    def run_reconcile(self, *, trigger: str = "schedule", force: bool = False) -> ReconcileResult:
        started = time.monotonic()
        now = self._clock()
        local = local_reconcile_date(now)
        if not self._settings.activity_children_sync_enabled:
            return ReconcileResult(status=STATUS_DISABLED, reason="sync_disabled", local_date=local)
        due, reason, attempts = self.reconcile_due(now=now, force=force)
        if not due:
            return ReconcileResult(status=STATUS_NOT_DUE, reason=reason, local_date=local)
        if self._engine is None:
            return self._reconcile(trigger, local, attempts, started)
        with advisory_lock(self._engine, LOCK_KEY, component=COMPONENT) as acquired:
            if not acquired:
                return ReconcileResult(
                    status=STATUS_ALREADY_RUNNING, reason="lock_held", local_date=local
                )
            return self._reconcile(trigger, local, attempts, started)

    def _reconcile(
        self, trigger: str, local: str, attempts: int, started: float
    ) -> ReconcileResult:
        self.abandon_stale_runs()
        run_id = self._open_run(
            RUN_TYPE_RECONCILE,
            {"trigger": trigger, "local_date": local, "attempt": attempts + 1},
        )
        bound = access.bind_run(run_id)
        result = ReconcileResult(status=audit.STATUS_SUCCEEDED, run_id=run_id, local_date=local)
        error: str | None = None
        try:
            mappings, _ = self._mappings()
            # The mapping is compared with the instance first: a changed parent
            # column or a retyped column stops the section's publication before the
            # comparison reads it, and is reported for an operator.
            report = self.discover()
            for item in report.needs_review:
                result.notes.append(f"{item.key}: {item.action} - {item.detail}")
            mappings, _ = self._mappings()
            _require_mappings(mappings)
            with access.purpose(access.PURPOSE_RECONCILIATION):
                result.comparison = reconcile.reconcile(
                    self._client,
                    self._session_factory,
                    mappings,
                    instance=self._instance,
                    page_size=self._settings.activity_children_page_size,
                    max_removal_fraction=self._settings.activity_children_max_removal_fraction,
                    now=self._clock(),
                )
            filled = self._fill(
                mappings,
                budget_seconds=self._settings.activity_children_cycle_budget_seconds * 4,
                started=started,
            )
            result.refreshed = len(filled.refreshed)
            # Repair: files whose bytes are missing or older than the observed version
            # are fetched (with a larger budget than a cycle); files that are complete
            # are not touched, whatever the inventory says.
            try:
                result.attachments = self._attachments(
                    budget_seconds=self._settings.activity_attachments_cycle_budget_seconds * 4,
                    max_bytes=self._settings.activity_attachments_cycle_max_bytes * 4,
                )
            except Exception as exc:  # noqa: BLE001
                logger.exception(
                    "activity_attachments_crashed",
                    extra={"component": COMPONENT, "run_id": run_id},
                )
                result.notes.append(f"attachments: {sanitize_message(exc)}")
            problems = result.comparison.problems
            if problems or report.needs_review or filled.failed or result.notes:
                result.status = audit.STATUS_PARTIAL
                error = "; ".join(
                    [f"{s.stream}: {s.verdict} {s.error or ''}".strip() for s in problems]
                    + result.notes
                    + ([f"{len(filled.failed)} activities not refreshed"] if filled.failed else [])
                )
        except Exception as exc:  # noqa: BLE001
            result.status = audit.STATUS_FAILED
            error = sanitize_message(exc)
            logger.exception(
                "activity_children_reconcile_crashed",
                extra={"component": COMPONENT, "run_id": run_id, "error": error},
            )
        result.elapsed_ms = int((time.monotonic() - started) * 1000)
        access.unbind_run(bound)
        self._close_run(
            run_id,
            result.status,
            seen=sum(
                s.source_rows for s in (result.comparison.streams if result.comparison else [])
            ),
            error=error,
            extra={
                "refreshed": result.refreshed,
                "attachments": result.attachments.as_dict() if result.attachments else None,
                "streams": [
                    {
                        "stream": s.stream,
                        "status": s.status,
                        "verdict": s.verdict,
                        "source_rows": s.source_rows,
                        "held_rows": s.held_rows,
                        "missing": s.missing,
                        "added": s.added,
                        "changed": s.changed,
                        "activities_marked": s.activities_marked,
                    }
                    for s in (result.comparison.streams if result.comparison else [])
                ],
            },
        )
        logger.info(
            "activity_children_reconcile_finished",
            extra={
                "component": COMPONENT,
                "run_id": run_id,
                "status": result.status,
                "local_date": local,
                "refreshed": result.refreshed,
                "elapsed_ms": result.elapsed_ms,
            },
        )
        return result


__all__ = [
    "LOCK_KEY",
    "RECONCILE_HOUR",
    "RECONCILE_MAX_ATTEMPTS",
    "RECONCILE_RETRY_UNTIL_HOUR",
    "RECONCILE_ZONE",
    "RUN_TYPE_RECONCILE",
    "RUN_TYPE_SYNC",
    "STATUS_ALREADY_RUNNING",
    "STATUS_DISABLED",
    "STATUS_NOT_DUE",
    "ActivityChildrenSyncService",
    "CycleResult",
    "ReconcileResult",
    "local_reconcile_date",
]
