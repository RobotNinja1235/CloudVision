"""The general sync: the system's first sync, one pass over the last twelve months.

The hourly sync reads what *changed* since a position and so cannot start on an empty database: it
has no position. This is the sync that comes first (the owner, 2026-11-10). It reads, of every table
the system reads, every record **created** in the last twelve months - instead of the
``sys_updated_on`` windows of the hourly rounds - once, in pages, and gives the hourly sync its
position when it is done:

.. code-block:: text

    anchor = now (whole seconds)         one upper bound for every table of the run
    window = [anchor - 12 months, anchor] on sys_created_on
      └─ per table, in this order
           mirrors   problem, change_request, incident, sc_req_item
           feeds     kb_category, task_sla (the two SLA definitions only), contract_sla
           children  the activity's six related tables, then its files
           journal   the Urgent tickets' first answer
              └─ page: GET (keyset after the last row) -> write -> keep the position
           └─ loaded -> the hourly position placed at the anchor (where it has none)

**Why the hourly sync continues from the anchor and not from the moment the pass ended.** A pass
that reads for an hour has read a row at the beginning of it and not seen that row change in the
last minutes. Everything the pass read, it read *as of the anchor*; whatever changed after the
anchor is what the hourly sync reads next, from the first round on. Handing over at the end would
lose the changes of the hour the pass took. The moment the pass ended is kept and shown beside the
anchor.

**Resumable.** The run, and each table's position, are kept in the database (see
:mod:`~app.services.sync.general_sync.store`): a pass that is interrupted, or a table that fails, is
continued with the same window by running it again. Another run, with a new window, is begun only
when the last one succeeded and the operator asks.

**Not on the hourly budget.** A first sync is, by nature, many requests to an instance other
people are using. It is an operator's deliberate act
(``python -m app.jobs.servicenow_general_sync --confirm``), each request is recorded as unbudgeted,
and it is asked of the instance gently: a bounded page, a pause between requests. It is GET only,
like everything here.
"""

from __future__ import annotations

import contextlib
import time
from collections.abc import Callable, Iterator, Sequence
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from typing import Any

from sqlalchemy import Engine
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session, sessionmaker

from app.core.config import Settings
from app.core.logging import get_logger
from app.models.servicenow_general_sync import (
    FAMILY_CHILDREN,
    FAMILY_FILES,
    RUN_FAILED,
    RUN_PARTIAL,
    RUN_RUNNING,
    RUN_SUCCEEDED,
    TABLE_FAILED,
    TABLE_HANDED_OVER,
    TABLE_LOADED,
    TABLE_PENDING,
    TABLE_SKIPPED,
)
from app.services.activity_children.mapping import (
    STREAM_ATTACHMENTS,
    SectionMapping,
    foreign_sections,
    load_mappings,
)
from app.services.activity_children.refresh import sections_to_read
from app.services.servicenow import access, registry
from app.services.servicenow.client import ServiceNowClient
from app.services.servicenow.config import configured_instance
from app.services.servicenow.exceptions import ServiceNowError
from app.services.servicenow.importer import IMPORT_ORDER, InitialServiceNowImporter
from app.services.servicenow.sanitizer import sanitize_message
from app.services.servicenow.source_schema import ResolvedServiceNowSchema
from app.services.sync import audit, feeds, sla_response
from app.services.sync.cursor import closed_through
from app.services.sync.general_sync.context import GeneralContext
from app.services.sync.general_sync.gate import MIRROR_TABLES
from app.services.sync.general_sync.loaders import (
    ChildSectionLoader,
    FeedLoader,
    FilesLoader,
    JournalLoader,
    Loader,
    MirrorLoader,
    SlaResponseLoader,
    hand_over_children,
)
from app.services.sync.general_sync.store import GeneralSyncStore, RunState, TableState
from app.services.sync.general_sync.window import (
    GENERAL_DATE_FIELD,
    GeneralWindow,
    WindowReadError,
    page_query,
    read_pages,
)
from app.services.sync.locking import advisory_lock_key, servicenow_sync_lock
from app.services.sync.plan_support import CapabilityMissing
from app.services.sync.servicenow_sync import ServiceNowSyncService

logger = get_logger(__name__)

RUN_TYPE_GENERAL = "general_sync"
GENERAL_LOCK_KEY = advisory_lock_key("cloudvision:servicenow:general_sync")

STATUS_ALREADY_RUNNING = "already_running"


class GeneralSyncError(RuntimeError):
    """The general sync cannot do what was asked."""


class AlreadyCompleted(GeneralSyncError):
    """The last run succeeded; another is begun only on purpose."""


class Aborted(GeneralSyncError):
    """The instance cannot be reached or refuses us: the rest of the run is not tried."""


@dataclass
class TableOutcome:
    table: str
    family: str
    status: str
    requests: int = 0
    rows_received: int = 0
    rows_written: int = 0
    rows_failed: int = 0
    expected_rows: int | None = None
    error: str | None = None
    detail: dict[str, Any] = field(default_factory=dict)


@dataclass
class RunResult:
    status: str
    run: RunState | None = None
    tables: list[TableOutcome] = field(default_factory=list)
    handover_at: datetime | None = None
    notes: list[str] = field(default_factory=list)

    @property
    def succeeded(self) -> bool:
        return self.status == RUN_SUCCEEDED


@dataclass
class DryTable:
    """What one table of the window would hold, from one request that asks for the count only."""

    table: str
    family: str
    query: str
    total: int | None = None
    error: str | None = None
    skipped: str | None = None


def utc_now() -> datetime:
    return datetime.now(tz=UTC)


class GeneralSyncService:
    def __init__(
        self,
        client: ServiceNowClient,
        session_factory: sessionmaker[Session],
        schema: ResolvedServiceNowSchema,
        settings: Settings,
        *,
        engine: Engine | None = None,
        clock: Callable[[], datetime] = utc_now,
        sleep: Callable[[float], None] = time.sleep,
        page_limit: int | None = None,
        pause_seconds: float | None = None,
    ) -> None:
        self._client = client
        self._session_factory = session_factory
        self._schema = schema
        self._settings = settings
        self._engine = engine
        self._clock = clock
        self._sleep = sleep
        self._page_limit = page_limit or settings.servicenow_general_sync_page_size
        self._pause = (
            settings.servicenow_general_sync_pause_seconds
            if pause_seconds is None
            else pause_seconds
        )
        self._store = GeneralSyncStore(session_factory)
        self._instance = configured_instance(settings)

    # -- what is read --------------------------------------------------------------------------

    def loaders(self) -> tuple[list[Loader], list[str]]:
        """The tables of a pass, in the order they are read, and what was left out and why."""
        notes: list[str] = []
        chosen: list[Loader] = []
        sync = ServiceNowSyncService(
            self._client,
            self._session_factory,
            self._schema,
            engine=self._engine,
            page_size=self._page_limit,
            classification_service=None,
            search_service=None,
        )
        importer = InitialServiceNowImporter(
            self._client,
            self._session_factory,
            self._schema,
            page_size=self._page_limit,
            page_writer=sync.load_page,
        )
        for dataset in IMPORT_ORDER:
            resolved = self._schema.tables.get(dataset)
            if resolved is None or not registry.table_enabled(resolved.internal_name):
                continue
            chosen.append(MirrorLoader(resolved, sync, importer))

        reg = registry.get_registry()
        response_on = sla_response.wanted(reg, self._settings)
        for spec in feeds.ALL_FEEDS:
            if not reg.source(spec.table).enabled:
                continue
            if spec.table == "contract_sla" and (
                self._settings.false_urgent_sla_sys_id
                or (response_on and not sla_response.combined(reg, self._settings))
            ):
                # The definitions are given by their ids (the settings), or the SLA rows are read
                # for the first answers and the staged feed the definitions serve is not built: the
                # table is never read.
                continue
            if response_on and spec.table == sla_response.TABLE:
                # The first answer is read from the same table by its own loader (one owner).
                continue
            chosen.append(FeedLoader(spec))
        if response_on:
            chosen.append(SlaResponseLoader())

        if self._settings.activity_children_sync_enabled:
            mappings = self._children_mappings(notes)
            for key, mapping in sections_to_read(mappings).items():
                chosen.append(ChildSectionLoader(key, mapping))
            if mappings:
                chosen.append(FilesLoader())

        if reg.source("first_response").enabled and not response_on:
            # (With the SLA definitions named the first answer comes from them, not the journal.)
            chosen.append(JournalLoader(self._settings))
        return chosen, notes

    def _children_mappings(self, notes: list[str]) -> dict[str, SectionMapping]:
        with self._session_factory() as session:
            mappings = load_mappings(session)
            session.commit()
        if not mappings:
            notes.append(
                "the activity's related tables and files were not read: no mapping of them is "
                "stored - run python -m app.jobs.activity_children_sync --discover --accept, "
                "then this command again"
            )
            return {}
        foreign = foreign_sections(mappings, self._client.host)
        if foreign:
            notes.append(
                "the activity's related tables and files were not read: the stored mapping of "
                + ", ".join(foreign)
                + " was verified against another instance"
            )
            return {}
        return mappings

    # -- the count, without writing ------------------------------------------------------------

    def dry_run(
        self, *, months: int | None = None
    ) -> tuple[GeneralWindow, list[DryTable], list[str]]:
        """One request per table that asks for the count only; nothing is written or kept."""
        window = GeneralWindow.at(
            self._clock(), months or self._settings.servicenow_general_sync_months
        )
        loaders, notes = self.loaders()
        ctx = self._context(self._placeholder_run(window), window)
        tables: list[DryTable] = []
        for loader in loaders:
            query = page_query(window, None, windowed=loader.windowed, scope=loader.scope())
            item = DryTable(table=loader.table, family=loader.family, query=query)
            try:
                reason = loader.prepare(ctx)
                if reason and loader.family == "journal":
                    item.skipped = reason
                    tables.append(item)
                    continue
                # A read of the count, not a pass: it is not what the window shows as last request.
                with access.purpose(access.PURPOSE_COMPARE):
                    answer = self._client.get_records_envelope(
                        loader.table,
                        query=query,
                        fields=loader.fields(),
                        limit=1,
                        display_value=loader.display_value(),
                    )
                item.total = answer.total
            except ServiceNowError as exc:
                item.error = sanitize_message(exc)
            tables.append(item)
        return window, tables, notes

    @staticmethod
    def _placeholder_run(window: GeneralWindow) -> RunState:
        now = utc_now()
        return RunState(
            id=0,
            source_instance="",
            status=RUN_RUNNING,
            window=window,
            handover_at=None,
            started_at=now,
            finished_at=None,
        )

    # -- the pass ------------------------------------------------------------------------------

    @contextlib.contextmanager
    def _lock(self) -> Iterator[bool]:
        if self._engine is None:
            yield True
            return
        with servicenow_sync_lock(self._engine, GENERAL_LOCK_KEY) as acquired:
            yield acquired

    def _context(self, run: RunState, window: GeneralWindow) -> GeneralContext:
        skew = timedelta(seconds=self._settings.servicenow_sync_clock_skew_seconds)
        return GeneralContext(
            client=self._client,
            session_factory=self._session_factory,
            settings=self._settings,
            store=self._store,
            run=run,
            handover_at=closed_through(window.anchor, skew),
            clock=self._clock,
            sleep=self._sleep,
            page_limit=self._page_limit,
            pause_seconds=self._pause,
            max_pages=self._settings.servicenow_general_sync_max_pages,
        )

    def _choose_run(self, *, new_run: bool, months: int | None) -> tuple[RunState, bool]:
        """The run to go on with, and whether it is a resumed one."""
        latest = self._store.latest(self._instance)
        if latest is not None and latest.status != RUN_SUCCEEDED:
            return self._store.reopen(latest.id), True
        if latest is not None and not new_run:
            raise AlreadyCompleted(
                f"the general sync of {latest.finished_at or latest.started_at:%Y-%m-%d %H:%M} "
                "already succeeded; begin another on purpose with --new-run"
            )
        window = GeneralWindow.at(
            self._clock(), months or self._settings.servicenow_general_sync_months
        )
        return self._store.begin(self._instance, window), False

    def run(
        self,
        *,
        new_run: bool = False,
        months: int | None = None,
        only: Sequence[str] | None = None,
    ) -> RunResult:
        """One pass: begin a run or go on with the one that did not end; every table, in order."""
        with self._lock() as acquired:
            if not acquired:
                return RunResult(status=STATUS_ALREADY_RUNNING)
            run, resumed = self._choose_run(new_run=new_run, months=months)
            ctx = self._context(run, run.window)
            loaders, notes = self.loaders()
            if only:
                wanted = set(only)
                unknown = wanted - {loader.table for loader in loaders}
                if unknown:
                    raise GeneralSyncError(
                        "not a table of the general sync here: " + ", ".join(sorted(unknown))
                    )
            result = RunResult(status=RUN_RUNNING, run=run, notes=notes)
            logger.info(
                "servicenow_general_sync_started",
                extra={
                    "component": "servicenow_general_sync",
                    "run_id": run.id,
                    "resumed": resumed,
                    "window_from": run.window.lower.isoformat(),
                    "anchor": run.window.anchor.isoformat(),
                    "tables": [loader.table for loader in loaders],
                },
            )
            aborted: str | None = None
            planned = {loader.table for loader in loaders}
            try:
                for loader in loaders:
                    if only and loader.table not in set(only):
                        continue
                    state = self._store.ensure_table(
                        run.id,
                        loader.table,
                        family=loader.family,
                        date_field=GENERAL_DATE_FIELD,
                        window_from=run.window.lower if loader.windowed else None,
                        scope=loader.scope() or None,
                    )
                    if state.status == TABLE_HANDED_OVER:
                        continue
                    if state.status == TABLE_LOADED:
                        self._hand_over(ctx, loader)
                        continue
                    waiting = self._waiting_for(ctx, loader, planned)
                    if waiting:
                        # Not begun: what it reads from is not all there yet. It is looked at
                        # again when the run is gone on with - as is a table that was skipped,
                        # whose reason may have gone with the tables it waited for.
                        self._store.mark(
                            run.id,
                            loader.table,
                            TABLE_PENDING,
                            detail={"reason": "waits for " + ", ".join(waiting)},
                        )
                        continue
                    self._load(ctx, loader, state)
                self._finish_children(ctx, loaders)
            except Aborted as exc:
                aborted = str(exc)
            result.handover_at = ctx.handover_at
            self._close(ctx, loaders, result, aborted)
            return result

    # -- one table -----------------------------------------------------------------------------

    def _load(self, ctx: GeneralContext, loader: Loader, state: TableState) -> None:
        run = ctx.run
        store = self._store
        store.start_table(run.id, loader.table)
        try:
            reason = loader.prepare(ctx)
        except (ServiceNowError, SQLAlchemyError, ValueError) as exc:
            store.mark(run.id, loader.table, TABLE_FAILED, error=sanitize_message(exc))
            return
        if reason:
            store.mark(run.id, loader.table, TABLE_SKIPPED, detail={"reason": reason})
            logger.info(
                "servicenow_general_sync_table_skipped",
                extra={"component": "servicenow_general_sync", "sn_table": loader.table},
            )
            return
        audit_id = self._open_audit(ctx, loader)
        ctx.audit_runs[loader.table] = audit_id
        try:
            with access.purpose(access.PURPOSE_GENERAL_SYNC):
                for page in read_pages(
                    self._client,
                    table=loader.table,
                    fields=loader.fields(),
                    display_value=loader.display_value(),
                    window=run.window,
                    page_limit=ctx.page_limit,
                    windowed=loader.windowed,
                    scope=loader.scope(),
                    resume=state.continuation,
                    pause_seconds=ctx.pause_seconds,
                    max_pages=ctx.max_pages,
                    sleep=ctx.sleep,
                ):
                    written = loader.write(ctx, page.rows) if page.rows else None
                    store.record_page(
                        run.id,
                        loader.table,
                        received=len(page.rows),
                        written=written.written if written else 0,
                        failed=written.failed if written else 0,
                        position=page.position,
                        expected_rows=page.total,
                    )
                    self._bump_audit(audit_id, page.rows, written)
                    if written is not None and written.failures:
                        store.add_failures(run.id, loader.table, written.failures)
                detail = loader.finalize(ctx)
        except Aborted:
            raise
        except _GLOBAL as exc:
            message = sanitize_message(exc)
            store.mark(run.id, loader.table, TABLE_FAILED, error=message)
            self._close_audit(audit_id, audit.STATUS_FAILED, message)
            raise Aborted(message) from exc
        except (
            ServiceNowError,
            WindowReadError,
            CapabilityMissing,
            ValueError,
            SQLAlchemyError,
        ) as exc:
            message = sanitize_message(exc)
            store.mark(run.id, loader.table, TABLE_FAILED, error=message)
            self._close_audit(audit_id, audit.STATUS_FAILED, message)
            logger.error(
                "servicenow_general_sync_table_failed",
                extra={
                    "component": "servicenow_general_sync",
                    "sn_table": loader.table,
                    "error": message,
                },
            )
            return
        store.mark(run.id, loader.table, TABLE_LOADED, detail=detail or None)
        self._close_audit(audit_id, audit.STATUS_SUCCEEDED, None)
        logger.info(
            "servicenow_general_sync_table_loaded",
            extra={"component": "servicenow_general_sync", "sn_table": loader.table},
        )
        self._hand_over(ctx, loader)

    def _waiting_for(self, ctx: GeneralContext, loader: Loader, planned: set[str]) -> list[str]:
        """The tables of this run that ``loader`` reads from and that are not loaded yet."""
        missing = []
        for table in loader.after:
            if table not in planned:
                continue  # not read here at all: nothing to wait for
            found = self._store.table(ctx.run.id, table)
            if found is None or found.status not in (TABLE_LOADED, TABLE_HANDED_OVER):
                missing.append(table)
        return missing

    def _hand_over(self, ctx: GeneralContext, loader: Loader) -> None:
        """The hourly sync's position of a table that is loaded (a group waits for its members)."""
        if loader.family in (FAMILY_CHILDREN, FAMILY_FILES):
            return
        try:
            loader.hand_over(ctx)
        except (ServiceNowError, SQLAlchemyError, ValueError) as exc:
            self._store.mark(
                ctx.run.id, loader.table, TABLE_FAILED, error=f"hand-over: {sanitize_message(exc)}"
            )
            return
        self._store.mark(ctx.run.id, loader.table, TABLE_HANDED_OVER)
        self._store.set_handover(ctx.run.id, ctx.handover_at)

    def _finish_children(self, ctx: GeneralContext, loaders: Sequence[Loader]) -> None:
        """When the related tables and the files are all loaded: positions, and the activities."""
        group = [loader for loader in loaders if loader.family in (FAMILY_CHILDREN, FAMILY_FILES)]
        if not group:
            return
        states = {state.source_table: state for state in self._store.tables(ctx.run.id)}
        ready = (TABLE_LOADED, TABLE_HANDED_OVER)
        activities = states.get("change_request")
        if any(loader.table == "change_request" for loader in loaders) and (
            activities is None or activities.status not in ready
        ):
            return  # an activity is published only when the activity itself is there
        if any(
            states.get(loader.table) is None or states[loader.table].status not in ready
            for loader in group
        ):
            return  # an activity is published only when everything that hangs on it was read
        pending = [loader for loader in group if states[loader.table].status == TABLE_LOADED]
        if not pending:
            return
        with self._session_factory() as session:
            mappings = load_mappings(session)
            session.commit()
        streams = [loader.table for loader in group if loader.family == FAMILY_CHILDREN]
        if any(loader.family == FAMILY_FILES for loader in group):
            streams.append(STREAM_ATTACHMENTS)
        try:
            detail = hand_over_children(ctx, mappings, streams)
        except (ServiceNowError, SQLAlchemyError, ValueError) as exc:
            for loader in pending:
                self._store.mark(
                    ctx.run.id,
                    loader.table,
                    TABLE_FAILED,
                    error=f"hand-over: {sanitize_message(exc)}",
                )
            return
        for loader in pending:
            self._store.mark(ctx.run.id, loader.table, TABLE_HANDED_OVER, detail=detail)
        self._store.set_handover(ctx.run.id, ctx.handover_at)

    # -- the run's end -------------------------------------------------------------------------

    def _close(
        self,
        ctx: GeneralContext,
        loaders: Sequence[Loader],
        result: RunResult,
        aborted: str | None,
    ) -> None:
        states = {state.source_table: state for state in self._store.tables(ctx.run.id)}
        expected = [loader.table for loader in loaders]
        done = [
            table
            for table in expected
            if states.get(table) and states[table].status in (TABLE_HANDED_OVER, TABLE_SKIPPED)
        ]
        failed = [
            table
            for table in expected
            if states.get(table) and states[table].status == TABLE_FAILED
        ]
        if len(done) == len(expected):
            status = RUN_SUCCEEDED
        elif any(
            states.get(table) and states[table].status == TABLE_HANDED_OVER for table in expected
        ):
            status = RUN_PARTIAL
        else:
            status = RUN_FAILED
        note = aborted
        if failed and note is None:
            note = "not loaded: " + ", ".join(failed)
        run = self._store.finish(ctx.run.id, status, note=note)
        result.run = run
        result.status = status
        result.tables = [self._outcome(states[table]) for table in expected if table in states]
        if status == RUN_SUCCEEDED:
            self._mark_baseline(run)
        logger.info(
            "servicenow_general_sync_finished",
            extra={
                "component": "servicenow_general_sync",
                "run_id": run.id,
                "status": status,
                "tables_done": len(done),
                "tables_failed": failed,
            },
        )

    def _mark_baseline(self, run: RunState) -> None:
        """The baseline the rest of the system asks about is there (the initial import's marker)."""
        with self._session_factory() as session:
            audit.upsert_initial_import_marker(
                session,
                status=audit.STATUS_SUCCEEDED,
                metadata={
                    "general_sync_run": run.id,
                    "window_from": run.window.lower.isoformat(),
                    "anchor_at": run.window.anchor.isoformat(),
                },
            )
            session.commit()

    @staticmethod
    def _outcome(state: TableState) -> TableOutcome:
        return TableOutcome(
            table=state.source_table,
            family=state.family,
            status=state.status,
            requests=state.requests,
            rows_received=state.rows_received,
            rows_written=state.rows_written,
            rows_failed=state.rows_failed,
            expected_rows=state.expected_rows,
            error=state.error,
            detail=dict(state.detail),
        )

    # -- the audit trail -----------------------------------------------------------------------

    def _open_audit(self, ctx: GeneralContext, loader: Loader) -> int:
        with self._session_factory() as session:
            row = audit.start_run(
                session,
                run_type=RUN_TYPE_GENERAL,
                source_table=loader.table,
                watermark_from=ctx.run.window.lower if loader.windowed else None,
                watermark_to=ctx.run.window.anchor,
                metadata={
                    "general_sync_run": ctx.run.id,
                    "family": loader.family,
                    "date_field": GENERAL_DATE_FIELD,
                    "page_limit": ctx.page_limit,
                },
            )
            session.commit()
            return row.id

    def _bump_audit(self, run_id: int, rows: Sequence[Any], written: Any) -> None:
        from sqlalchemy import select

        from app.models.sync import SyncRun

        with self._session_factory() as session:
            run = session.execute(select(SyncRun).where(SyncRun.id == run_id)).scalar_one()
            audit.update_run_counts(
                run, seen=len(rows), inserted=written.written if written is not None else 0
            )
            session.commit()

    def _close_audit(self, run_id: int, status: str, error: str | None) -> None:
        from sqlalchemy import select

        from app.models.sync import SyncRun

        with self._session_factory() as session:
            run = session.execute(select(SyncRun).where(SyncRun.id == run_id)).scalar_one()
            audit.finish_run(run, status, error_summary=error)
            session.commit()


#: Failures that make going on to the next table pointless or harmful: the same list the rounds use.
_GLOBAL = feeds.GLOBAL_FAILURES

__all__ = [
    "GENERAL_LOCK_KEY",
    "MIRROR_TABLES",
    "RUN_TYPE_GENERAL",
    "STATUS_ALREADY_RUNNING",
    "AlreadyCompleted",
    "DryTable",
    "GeneralSyncError",
    "GeneralSyncService",
    "RunResult",
    "TableOutcome",
]
