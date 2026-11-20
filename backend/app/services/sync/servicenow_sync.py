"""Incremental ServiceNow synchronisation.

The cadence is once an hour (``SERVICENOW_SYNC_INTERVAL_MINUTES``), but the *query* is never
``sys_updated_on >= now - 1 hour``. A missed run, an outage or a restart
would then leave a permanent hole in the mirror. The window starts at the
persisted cursor instead, so a late run simply covers more ground.

**One request per table.** With ``strict_single_request`` (the scheduler's default) a table is
asked for once per cycle: no paging, no retry, and an answer that may be cut off - it fills the
limit, or the instance counts more rows than came - blocks the table instead of being written
(``blocked_capacity``; nothing written, the position unchanged). The window's moment is the
cycle's own, written on both branches of the query. Off, the walk below pages instead.

One cycle covers all four datasets. There is one scheduler, one interval
setting and one `SYNC_ORDER`, so the ChangeForge cadence change is global by
construction - and deliberately so: inventing a Change-only interval would mean
a second scheduler, which is a far larger change than the one being asked for.

One cycle:

.. code-block:: text

    cycle_sync_to = now()                 one upper boundary for every table
      └─ per table
           cursor = sync_state pair       raises if the table has none
           └─ page: GET from the cursor → convert
                    → drop rows at or before the cursor
                    → read the stored version of every sys_id in ONE query
                    → classify inserted / updated / unchanged / stale
                    → record observed state transitions
                    → upsert mirror + source_records
                    → advance the cursor to this page's last row
                    → commit

The cursor is ``(sys_updated_on, sys_id)`` - see
:mod:`app.services.sync.cursor` - and it advances inside each page's own
transaction, so the rows and the position that describes them commit together
or not at all. If page 5 of 10 fails, pages 1-4 are committed, the cursor sits
on the last row of page 4, and the next run resumes at page 5.

Phase 15.7 is what made that safe. The watermark used to be a timestamp alone
and advanced per *table*, because ``sys_updated_on`` has one-second resolution
and could not name a position part-way through a second that several rows
share: advancing per page would have stepped over the rest of that second and
lost those rows permanently. A compound cursor names the exact row, so the
resume point is exact and committed work is not read again.

Change derived values come from the ChangeForge lifecycle engine, which
compares the persisted OLD source row against the incoming NEW one. That
comparison happens inside the page transaction, before the upsert overwrites
the old row - the only moment it exists.

``change_state_history`` is still recorded, for audit. It is no longer the
authority for derived timing: a table of observed transitions cannot express
"the planner moved ``start_date`` yesterday", which under this contract
overrides an observed Implement timestamp.
"""

from __future__ import annotations

import time
from collections.abc import Callable, Iterator, Sequence
from datetime import UTC, datetime, timedelta
from typing import Any

from sqlalchemy import Engine, Table, and_, select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session, sessionmaker

from app.core.logging import get_logger
from app.db.base import Base
from app.db.upsert import upsert_rows
from app.models.change_analysis import ChangeStateHistory
from app.models.common import SOURCE_SERVICENOW
from app.models.servicenow import CHANGE_TABLE, SERVICE_TABLE
from app.models.servicenow_plans import CLAIM_COMPLETED, CLAIM_FAILED
from app.models.sync import SourceRecord, SyncRun
from app.services.change_classification.prompt import (
    classifier_fingerprint as classifier_fingerprint_of,
)
from app.services.change_classification.service import ChangeClassificationService
from app.services.changeforge import cutover as changeforge_cutover
from app.services.changeforge.sync import (
    DERIVED_COLUMNS,
    ChangeForgeOutcome,
    apply_derivations,
    load_change_state,
    partition_baseline,
)
from app.services.company_knowledge import publication
from app.services.search.service import SearchIndexService
from app.services.servicenow import access, completeness, registry
from app.services.servicenow.client import RecordsPage, ServiceNowClient
from app.services.servicenow.conversion import (
    ServiceNowRecordConversionError,
    convert_record,
)
from app.services.servicenow.exceptions import (
    ServiceNowAuthenticationError,
    ServiceNowConnectionError,
    ServiceNowError,
    ServiceNowRateLimitError,
    ServiceNowSchemaMismatchError,
    ServiceNowUnavailableError,
)
from app.services.servicenow.importer import (
    IMPORT_ORDER,
    REQUIRED_RESPONSE_FIELDS,
    VIRTUAL_COLUMN_TYPES,
    display_value_mode,
    get_importable_source_columns,
    requested_fields,
    upsert_batches,
)
from app.services.servicenow.models import LogicalDataset
from app.services.servicenow.sanitizer import sanitize_message
from app.services.servicenow.source_schema import ResolvedServiceNowSchema, ResolvedTable
from app.services.source_publication import join_source_publication
from app.services.sync import audit, watermark
from app.services.sync.cursor import (
    SyncCursor,
    build_first_query,
    build_forward_query,
    build_single_query,
    closed_through,
    cursor_of,
)
from app.services.sync.locking import servicenow_sync_lock
from app.services.sync.plan_support import SLOT_CLAIMED, blockage_for
from app.services.sync.results import (
    INCOMPLETE_RESPONSE,
    STATUS_FAILED,
    STATUS_SKIPPED,
    STATUS_SUCCEEDED,
    RecordCounts,
    SyncResult,
    TableSyncResult,
)
from app.services.sync.slots import Claim, SlotBudget

logger = get_logger(__name__)

RUN_TYPE_INCREMENTAL = "incremental_sync"

#: Same deterministic order as the historical import.
SYNC_ORDER: tuple[LogicalDataset, ...] = IMPORT_ORDER

#: The triggers of a round the schedule fires (the interval, and the catch-up at start-up): the ones
#: that leave out a table whose turn has not come. A manual run reads every table the registry
#: reads.
SCHEDULED_TRIGGERS = frozenset({"interval", "startup"})

#: A table due "every N hours" is due a little before: rounds read the clock when they begin.
DUE_SLACK = timedelta(minutes=10)

#: Failures that make continuing to the remaining tables pointless or harmful.
#: A 401 will be rejected identically for every table, and repeating it risks
#: locking the account; an unreachable or 5xx instance stays unreachable; and
#: continuing to poll a throttled instance is what produced the 429.
#:
#: 403 is deliberately *not* here: read access is granted per table, so one
#: forbidden table must not stop the other three from syncing.
GLOBAL_FAILURES = (
    ServiceNowAuthenticationError,
    ServiceNowConnectionError,
    ServiceNowRateLimitError,
    ServiceNowUnavailableError,
)

Clock = Callable[[], datetime]


def utc_now() -> datetime:
    return datetime.now(tz=UTC)


class SyncAborted(RuntimeError):
    """A global failure; the rest of the cycle is abandoned rather than retried."""


class SyncCapacityBlocked(RuntimeError):
    """The one answer a table was allowed is not shown to hold its whole window.

    Raised before anything of the window is written, so the table's position is where it was
    and the next round asks for the same window again. It is what STRICT_SINGLE_REQUEST does
    instead of paging: no row is skipped, and no partial answer is passed off as the window.
    ``reason`` says why (see :mod:`app.services.servicenow.completeness`) and ``blockage`` is the
    label the run carries: a window larger than the answer, or an answer that proves nothing.
    """

    def __init__(self, message: str, *, reason: str = completeness.REASON_AT_LIMIT) -> None:
        super().__init__(message)
        self.reason = reason

    @property
    def blockage(self) -> str:
        return blockage_for(self.reason)


class ServiceNowSyncService:
    """Keeps the PostgreSQL mirror aligned with ServiceNow.

    The scheduler and the manual CLI both call :meth:`run_cycle`. There is
    deliberately no second implementation path: a "quick" alternative would
    drift from this one on exactly the details that matter - the watermark,
    the lock and the transition capture.
    """

    def __init__(
        self,
        client: ServiceNowClient,
        session_factory: sessionmaker[Session],
        schema: ResolvedServiceNowSchema,
        *,
        engine: Engine | None = None,
        page_size: int = 500,
        overlap_seconds: int = 300,
        clock: Clock = utc_now,
        classification_service: ChangeClassificationService | None = None,
        search_service: SearchIndexService | None = None,
        classifier_fingerprint: str | None = None,
        clock_skew_seconds: int = 1,
        strict_single_request: bool = False,
        strict_page_limit: int = completeness.SERVER_DEFAULT_LIMIT,
        slot_budget: SlotBudget | None = None,
        require_total_count: bool = True,
    ) -> None:
        self._client = client
        self._session_factory = session_factory
        self._schema = schema
        self._engine = engine
        self._page_size = page_size
        #: STRICT_SINGLE_REQUEST: one request per table per cycle, no paging, no retry. A table
        #: whose answer fills the limit (or that the instance says holds more) is blocked, not
        #: written. Off (the default of the class, the scheduler turns it on from the settings),
        #: the walk is page after page.
        self._strict = strict_single_request
        #: The durable hourly budget: a table's request is claimed before it is sent, so a second
        #: worker, a start-up inside the same slot or a manual run does not ask again. Only in
        #: strict mode - the paging walk is a catch-up an operator chose, with no single request.
        self._slot_budget = slot_budget if strict_single_request else None
        #: What the last strict answer said about itself (count, next page); None otherwise.
        self._last_page: RecordsPage | None = None
        #: An answer with no count of matching rows is not shown to be the whole window.
        self._require_total = require_total_count
        if strict_single_request:
            self._page_size = strict_page_limit
        self._overlap_seconds = overlap_seconds
        #: How far this machine's clock may run ahead of the instance's, which
        #: is what decides when a source second is old enough to be called
        #: closed. See `closed_through`.
        self._clock_skew = timedelta(seconds=clock_skew_seconds)
        self._clock = clock
        #: Identifies the classification authority - pipeline, prompt,
        #: taxonomy and output schema. A result carrying a different one is
        #: stale by definition, and the acceptance guard rejects it. Injectable
        #: so a test can move the fingerprint without editing a module
        #: constant, but there is only one real value.
        self._classifier_fingerprint = classifier_fingerprint or classifier_fingerprint_of()
        #: None disables Phase 07 entirely - the default, and what a
        #: deployment with no approved local model runs with.
        self._classification_service = classification_service
        #: None disables the Phase 10 post-commit refresh. Also the default,
        #: and never a correctness question: reconciliation finds the same
        #: records by asking the index what it is missing, so this only
        #: decides whether they become searchable within seconds or by the
        #: next reconciliation pass.
        self._search_service = search_service

    def _baseline_cutoff(self) -> datetime | None:
        """The fixed ChangeForge baseline cutoff, or None before cutover.

        Read per cycle rather than cached: an operator completing the cutover
        while the scheduler runs should not need a restart for the boundary to
        take effect.
        """
        with self._session_factory() as session:
            row = session.get(
                changeforge_cutover.ChangeForgeCutover,
                changeforge_cutover.CUTOVER_SINGLETON_ID,
            )
            return row.baseline_cutoff_at if row is not None else None

    # -- entry point -------------------------------------------------------

    def run_cycle(
        self,
        *,
        datasets: Sequence[LogicalDataset] | None = None,
        dry_run: bool = False,
        trigger: str = "manual",
    ) -> SyncResult:
        """One cycle, guarded by the cross-process advisory lock.

        A dry run takes no lock: it writes nothing, so it cannot conflict with
        a real cycle, and blocking it would make the diagnostic unavailable at
        exactly the moment an operator wants to use it.

        ``trigger`` is forwarded to :meth:`sync_all` unchanged. It defaults to
        ``manual`` because this is the entry point a human uses; the scheduler
        passes its own value. The default used to be the *only* value any
        automatic run could produce - ``run_cycle`` accepted no trigger at all,
        so every scheduled cycle was logged as if somebody had typed it.
        """
        if dry_run or self._engine is None:
            return self.sync_all(datasets=datasets, dry_run=dry_run, trigger=trigger)

        # The ChangeForge maintenance fence, checked before the lock rather
        # than instead of it. The cutover holds this same lock, so contention
        # alone would usually be enough - but a cutover that crashed released
        # the lock and left the state behind, and resuming normal writes into a
        # half-cut-over population is exactly what the persisted state exists
        # to prevent.
        with self._session_factory() as session:
            if not changeforge_cutover.writes_permitted(session):
                logger.warning(
                    "servicenow_sync_fenced_by_cutover",
                    extra={"component": "servicenow_sync"},
                )
                return SyncResult.already_running(self._clock())

        with servicenow_sync_lock(self._engine) as acquired:
            if not acquired:
                # Not a failure. On a 10-minute schedule an overrunning cycle
                # is already covering this window.
                return SyncResult.already_running(self._clock())
            return self.sync_all(datasets=datasets, trigger=trigger)

    # -- cycle -------------------------------------------------------------

    def sync_all(
        self,
        *,
        datasets: Sequence[LogicalDataset] | None = None,
        dry_run: bool = False,
        trigger: str = "manual",
    ) -> SyncResult:
        """Run one synchronisation cycle across the selected tables.

        Every request it makes is a delta read, and says so in the request log and in the
        ``User-Agent`` (``purpose=delta_scan``), with the cycle's run record once it is open.
        """
        with (
            access.purpose(access.PURPOSE_DELTA_SCAN),
            access.single_request_per_table(self._strict),
        ):
            return self._sync_all(datasets=datasets, dry_run=dry_run, trigger=trigger)

    def _sync_all(
        self,
        *,
        datasets: Sequence[LogicalDataset] | None = None,
        dry_run: bool = False,
        trigger: str = "manual",
    ) -> SyncResult:
        """Run one synchronisation cycle across the selected tables.

        ``trigger`` names what caused this cycle - ``startup``, ``interval`` or
        ``manual`` - and is recorded on the cycle log events. Without it a slow
        cycle in a log cannot be told from the immediate run-on-start one, and
        those have different expected costs.
        """
        self._fetch_elapsed_ms = 0.0
        started_at = self._clock()
        # Tables an operator named are read as named. A round that names none reads what the
        # registry says is read - and, on the schedule, only when its turn has come.
        selected = (
            tuple(datasets)
            if datasets
            else self.scheduled_datasets(started_at, honour_cadence=trigger in SCHEDULED_TRIGGERS)
        )
        if not dry_run and self._slot_budget is not None and self._all_claimed(selected):
            # Every table was already requested in this slot (a start-up right after a round, a
            # second worker): the claim holder covers the window, and a second request is exactly
            # what the budget forbids. No run record, no request.
            logger.info(
                "servicenow_sync_slot_already_claimed",
                extra={"component": "servicenow_sync", "trigger": trigger},
            )
            return SyncResult.slot_claimed(started_at)
        # Captured once. Every table shares this upper boundary, so a cycle
        # describes one coherent moment of the source rather than a smear
        # across however long the cycle happened to take.
        cycle_sync_to = started_at
        result = SyncResult(started_at=started_at, sync_to=cycle_sync_to, dry_run=dry_run)

        if dry_run:
            for dataset in selected:
                result.tables.append(self._dry_run_table(dataset, cycle_sync_to))
            result.status = result.resolve_status()
            result.finished_at = self._clock()
            return result

        result.run_id = self._open_parent_run(cycle_sync_to, selected)
        access.bind_run(result.run_id)  # undone with the purpose block that encloses this
        cycle_started = time.perf_counter()
        logger.info(
            "servicenow_sync_started",
            extra={
                "component": "servicenow_sync",
                "run_id": result.run_id,
                "cycle_id": result.run_id,
                "trigger": trigger,
                "sync_to": cycle_sync_to.isoformat(),
                "datasets": [d.value for d in selected],
            },
        )

        aborted: str | None = None
        for dataset in selected:
            if aborted is not None:
                # Never contacted. "Skipped" rather than "failed" so the
                # operator can see which table actually broke.
                result.tables.append(
                    TableSyncResult(
                        dataset=dataset,
                        source_table=self._schema.table(dataset).internal_name,
                        sync_to=cycle_sync_to,
                        status=STATUS_SKIPPED,
                        error_summary=f"cycle aborted before this table: {aborted}",
                    )
                )
                continue
            try:
                result.tables.append(self._sync_table(dataset, cycle_sync_to, result.run_id))
            except SyncAborted as exc:
                aborted = str(exc)
                result.tables.append(
                    TableSyncResult(
                        dataset=dataset,
                        source_table=self._schema.table(dataset).internal_name,
                        sync_to=cycle_sync_to,
                        status=STATUS_FAILED,
                        error_summary=aborted,
                    )
                )

        result.status = result.resolve_status()
        result.error_summary = aborted
        result.finished_at = self._clock()
        self._close_parent_run(result)
        total_elapsed_ms = round((time.perf_counter() - cycle_started) * 1000, 2)
        logger.info(
            "servicenow_sync_cycle_completed",
            extra={
                "component": "servicenow_sync",
                "cycle_id": result.run_id,
                "trigger": trigger,
                "status": result.status,
                "tables_succeeded": sum(
                    1 for table in result.tables if table.status == STATUS_SUCCEEDED
                ),
                "tables_failed": sum(1 for table in result.tables if table.status == STATUS_FAILED),
                "records_seen_total": result.counts.seen,
                "total_elapsed_ms": total_elapsed_ms,
            },
        )
        logger.info(
            "servicenow_sync_finished",
            extra={
                "component": "servicenow_sync",
                "run_id": result.run_id,
                "trigger": trigger,
                "status": result.status,
                "total_elapsed_ms": total_elapsed_ms,
                "records_seen": result.counts.seen,
                "records_inserted": result.counts.inserted,
                "records_updated": result.counts.updated,
                "records_unchanged": result.counts.unchanged,
                "records_stale": result.counts.stale,
                "transitions": result.transitions_recorded,
            },
        )
        return result

    def scheduled_datasets(
        self, now: datetime, *, honour_cadence: bool
    ) -> tuple[LogicalDataset, ...]:
        """The tables a round with no named table reads, in the cycle's order.

        A table the registry switched off (``enabled = false``) is not read at all: the owner
        cancelled the read of the group names on 2026-11-07, and they come from the records
        instead. A table with ``refresh_every_hours`` (the service catalogue, weekly) is read only
        when that long has passed since its last successful read - and only on the schedule
        (``honour_cadence``): a person who runs a full cycle by hand gets every table the registry
        reads. Skipping is waiting, never forgetting: the next read is the same delta from the
        stored position.
        """
        chosen: list[LogicalDataset] = []
        for dataset in SYNC_ORDER:
            table = self._schema.tables.get(dataset)
            if table is None:
                chosen.append(dataset)  # not mapped here: the cycle reports it, as it always did
                continue
            if not registry.table_enabled(table.internal_name):
                continue
            every = registry.refresh_every_hours(table.internal_name)
            if (
                honour_cadence
                and every is not None
                and not self._due(table.internal_name, now, every)
            ):
                continue
            chosen.append(dataset)
        return tuple(chosen)

    def _due(self, table: str, now: datetime, every_hours: float) -> bool:
        """Whether ``table`` went ``every_hours`` without a successful read (never read: due)."""
        with self._session_factory() as session:
            last = session.execute(
                select(SyncRun.finished_at)
                .where(
                    SyncRun.source_name == SOURCE_SERVICENOW,
                    SyncRun.run_type == RUN_TYPE_INCREMENTAL,
                    SyncRun.source_table == table,
                    SyncRun.status == audit.STATUS_SUCCEEDED,
                    SyncRun.finished_at.is_not(None),
                )
                .order_by(SyncRun.finished_at.desc())
                .limit(1)
            ).scalar_one_or_none()
        if last is None:
            return True
        # A few minutes of slack: a round starts on its slot and reads the clock when it begins.
        return now - last >= timedelta(hours=every_hours) - DUE_SLACK

    def _open_parent_run(self, sync_to: datetime, selected: Sequence[LogicalDataset]) -> int:
        with self._session_factory() as session:
            parent = audit.start_run(
                session,
                run_type=RUN_TYPE_INCREMENTAL,
                watermark_to=sync_to,
                metadata={
                    "sync_to": sync_to.isoformat(),
                    "overlap_seconds": self._overlap_seconds,
                    "page_size": self._page_size,
                    "datasets": [d.value for d in selected],
                },
            )
            session.commit()
            return parent.id

    def _close_parent_run(self, result: SyncResult) -> None:
        with self._session_factory() as session:
            parent = session.execute(
                select(SyncRun).where(SyncRun.id == result.run_id)
            ).scalar_one()
            counts = result.counts
            audit.update_run_counts(
                parent,
                seen=counts.seen,
                inserted=counts.inserted,
                updated=counts.updated,
                unchanged=counts.unchanged,
            )
            parent.extra = {
                **(parent.extra or {}),
                "records_stale": counts.stale,
                "transitions_recorded": result.transitions_recorded,
            }
            unhealthy = [table for table in result.tables if not table.succeeded]
            summary = result.error_summary or (
                "; ".join(f"{t.source_table}: {t.error_summary}" for t in unhealthy) or None
            )
            audit.finish_run(parent, result.status, error_summary=summary)
            session.commit()

    # -- one table ---------------------------------------------------------

    def _dry_run_table(self, dataset: LogicalDataset, sync_to: datetime) -> TableSyncResult:
        """Resolve the window and validate the first page. Writes nothing."""
        resolved = self._schema.table(dataset)
        outcome = TableSyncResult(
            dataset=dataset, source_table=resolved.internal_name, sync_to=sync_to
        )
        try:
            with self._session_factory() as session:
                cursor = watermark.require_cursor(session, source_table=resolved.internal_name)
            outcome.watermark_from = cursor.updated_at
            outcome.cursor_advanced_to = cursor
            read_cursor = watermark.resolve_read_cursor(cursor, self._overlap_seconds)
            outcome.query_from = read_cursor.updated_at
            # Deliberately inclusive of the cursor's own second, where the real
            # walk would step past it. A dry run writes nothing, so re-offering
            # the last committed rows costs nothing - and it is the difference
            # between a preflight that validates real records and one that
            # validates an empty page whenever the table happens to be idle.
            outcome.query = build_forward_query(
                resolved.import_date_field, read_cursor, sync_to, inclusive=True
            )
            column_types = self._column_types(resolved)
            page = self._client.get_records(
                resolved.internal_name,
                query=outcome.query,
                fields=requested_fields(
                    resolved.internal_name,
                    list(get_importable_source_columns(resolved.internal_name)),
                ),
                display_value=display_value_mode(resolved.internal_name),
                limit=self._page_size,
            )
            self._validate_page(resolved.internal_name, page)
            for record in page:
                convert_record(resolved.internal_name, record, column_types)
            outcome.counts = RecordCounts(seen=len(page))
            outcome.pages = 1 if page else 0
        except (
            ServiceNowError,
            ServiceNowRecordConversionError,
            watermark.SyncWatermarkMissingError,
        ) as exc:
            outcome.status = STATUS_FAILED
            outcome.error_summary = sanitize_message(exc)
        return outcome

    def _sync_table(
        self,
        dataset: LogicalDataset,
        sync_to: datetime,
        parent_run_id: int | None,
    ) -> TableSyncResult:
        resolved = self._schema.table(dataset)
        table_started = time.perf_counter()
        # Reset per table, so the fetch share reported below belongs to this
        # table rather than accumulating across the cycle.
        self._fetch_elapsed_ms = 0.0
        logger.info(
            "servicenow_sync_table_started",
            extra={
                "component": "servicenow_sync",
                "sn_table": resolved.internal_name,
                "run_id": parent_run_id,
            },
        )
        outcome = TableSyncResult(
            dataset=dataset, source_table=resolved.internal_name, sync_to=sync_to
        )
        context = access.current()
        requests_before = (
            context.ledger.attempts(resolved.internal_name) if context is not None else 0
        )

        try:
            with self._session_factory() as session:
                start_cursor = watermark.require_cursor(
                    session, source_table=resolved.internal_name
                )
                outcome.watermark_from = start_cursor.updated_at
        except watermark.SyncWatermarkMissingError as exc:
            # Table-specific, and not something syncing can fix: the
            # historical import owns this. The other tables are unaffected.
            outcome.status = STATUS_FAILED
            outcome.error_summary = str(exc)
            logger.error(
                "servicenow_sync_watermark_missing",
                extra={"component": "servicenow_sync", "sn_table": resolved.internal_name},
            )
            return outcome

        claim: Claim | None = None
        if self._slot_budget is not None:
            # Claimed before anything is sent (and before a run record is opened for a request that
            # will not be made). A refusal is not a failure: the claim holder covers the window.
            claim = self._slot_budget.claim(resolved.internal_name)
            if not claim.granted:
                outcome.status = STATUS_SKIPPED
                outcome.blockage = SLOT_CLAIMED
                outcome.error_summary = (
                    f"{resolved.internal_name}: already requested in the slot starting "
                    f"{claim.slot.start.isoformat()}"
                )
                return outcome
        read_cursor = watermark.resolve_read_cursor(start_cursor, self._overlap_seconds)
        outcome.query_from = read_cursor.updated_at
        outcome.query = build_first_query(resolved.import_date_field, read_cursor, sync_to)
        outcome.run_id = self._open_table_run(resolved, outcome, sync_to, parent_run_id)

        try:
            for page_number, (page, ends_at, final) in enumerate(
                self._iter_pages(resolved, read_cursor, sync_to), 1
            ):
                # Two positions, deliberately. The walk continues from the
                # exact row it reached, because that is where the next page
                # starts; what gets *written down* is that position sealed - a
                # second the source may still be writing into keeps no
                # tie-breaker, so a restart re-reads it whole.
                closed = closed_through(sync_to, self._clock_skew)
                sealed = ends_at.sealed_below(closed)
                if final and sealed.updated_at < closed:
                    # The window ends with this page: it is closed in the transaction that writes
                    # its rows, so the rows and the position still commit together (see below).
                    sealed = SyncCursor(updated_at=closed, sys_id=None)
                counts, transitions = self._process_page(resolved, page, outcome.run_id, sealed)
                outcome.watermark_advanced_to = sealed.updated_at
                outcome.cursor_advanced_to = sealed
                outcome.counts = outcome.counts + counts
                outcome.transitions_recorded += transitions
                outcome.pages = page_number
                logger.info(
                    "servicenow_sync_page",
                    extra={
                        "component": "servicenow_sync",
                        "run_id": outcome.run_id,
                        "sn_table": resolved.internal_name,
                        "page": page_number,
                        "records_seen": counts.seen,
                        "records_inserted": counts.inserted,
                        "records_updated": counts.updated,
                        "records_unchanged": counts.unchanged,
                        "records_stale": counts.stale,
                        "transitions": transitions,
                    },
                )
        except GLOBAL_FAILURES as exc:
            message = sanitize_message(exc)
            self._count_requests(outcome, context, resolved.internal_name, requests_before)
            self._close_table_run(outcome, STATUS_FAILED, message)
            self._settle_claim(resolved.internal_name, claim, ok=False, run_id=outcome.run_id)
            raise SyncAborted(message) from exc
        except SyncCapacityBlocked as exc:
            # Nothing of the window was written and the position did not move. Not the source's
            # failure and not a partial success: the table is blocked until the limit or the
            # window changes, and the other tables carry on.
            message = str(exc)
            outcome.status = STATUS_FAILED
            outcome.blockage = exc.blockage
            outcome.error_summary = message
            self._count_requests(outcome, context, resolved.internal_name, requests_before)
            self._close_table_run(outcome, STATUS_FAILED, message)
            self._settle_claim(resolved.internal_name, claim, ok=False, run_id=outcome.run_id)
            logger.error(
                "servicenow_sync_table_blocked",
                extra={
                    "component": "servicenow_sync",
                    "run_id": outcome.run_id,
                    "sn_table": resolved.internal_name,
                    "blockage": exc.blockage,
                    "reason": exc.reason,
                    "page_limit": self._page_size,
                },
            )
            return outcome
        except (ServiceNowError, ServiceNowRecordConversionError) as exc:
            # Table-specific: a missing table, a malformed payload, schema
            # drift, or a value this table alone cannot convert. The remaining
            # tables still get their chance, and this table keeps the position
            # its last committed page reached, so the next run resumes there
            # rather than re-reading from the start of the window.
            #
            # Unresolvable state semantics no longer appear here. ChangeForge
            # compares raw integer state codes, so there is nothing left to
            # resolve at runtime and nothing left to fail.
            message = sanitize_message(exc)
            outcome.status = STATUS_FAILED
            outcome.error_summary = message
            self._count_requests(outcome, context, resolved.internal_name, requests_before)
            self._close_table_run(outcome, STATUS_FAILED, message)
            self._settle_claim(resolved.internal_name, claim, ok=False, run_id=outcome.run_id)
            logger.error(
                "servicenow_sync_table_failed",
                extra={
                    "component": "servicenow_sync",
                    "run_id": outcome.run_id,
                    "sn_table": resolved.internal_name,
                    "pages_completed": outcome.pages,
                },
            )
            return outcome

        # Every page committed its own position inside the transaction that wrote its rows, so
        # a table that failed on page five keeps the four pages it did commit instead of
        # re-reading them.
        #
        # A walk that reached the end of its window - every page, no cut-off answer - closes it:
        # the position moves to the newest *closed* second of the window, which the source has
        # said nothing more was written into (`closed_through`: the second `sync_to` falls in
        # and the clock-skew allowance are left open). It is emphatically not `sync_to`, which
        # may still gain rows, and the next read still reaches back by the overlap from it. What
        # it ends is a table that answers every round with the rows it already holds because its
        # newest row is old: a quiet table's next window is now empty.
        #
        # With rows, the last page's own transaction carries the closed position (above), so no
        # commit ever publishes the rows without the position or the position without the rows.
        # An answer with no rows has nothing to publish with it: only then is the position moved
        # on its own.
        if outcome.pages == 0:
            self._close_window(resolved.internal_name, sync_to, outcome)
        outcome.status = STATUS_SUCCEEDED
        self._count_requests(outcome, context, resolved.internal_name, requests_before)
        self._close_table_run(outcome, STATUS_SUCCEEDED, None)
        self._settle_claim(resolved.internal_name, claim, ok=True, run_id=outcome.run_id)
        total_elapsed_ms = round((time.perf_counter() - table_started) * 1000, 2)
        logger.info(
            "servicenow_sync_table_completed",
            extra={
                "component": "servicenow_sync",
                "sn_table": resolved.internal_name,
                "run_id": outcome.run_id,
                "status": outcome.status,
                "records_seen": outcome.counts.seen,
                "records_inserted": outcome.counts.inserted,
                "records_updated": outcome.counts.updated,
                "records_unchanged": outcome.counts.unchanged,
                "records_stale": outcome.counts.stale,
                "pages": outcome.pages,
                "http_requests": outcome.requests,
                "watermark_before": (
                    outcome.watermark_from.isoformat() if outcome.watermark_from else None
                ),
                # Where the table actually got to, which since Phase 15.7 is
                # the last row committed rather than the cycle's `sync_to`. A
                # run that reads nothing leaves the position exactly where it
                # found it, and the log now says so instead of claiming the
                # table was processed up to the moment the run started.
                "watermark_after": (
                    outcome.cursor_advanced_to.updated_at.isoformat()
                    if outcome.cursor_advanced_to is not None
                    else (outcome.watermark_from.isoformat() if outcome.watermark_from else None)
                ),
                # Source metadata, not a secret: `sys_id`s are already stored
                # in the mirror, in `source_records` and in
                # `change_state_history`. Without it the two halves of the
                # cursor cannot be read back from a log, and the tie-breaker
                # is exactly the half that goes wrong.
                "cursor_sys_id_after": (
                    outcome.cursor_advanced_to.sys_id
                    if outcome.cursor_advanced_to is not None
                    else None
                ),
                # Fetch time is the share spent waiting on ServiceNow; the
                # remainder is conversion and database work. Separating them is
                # what makes a slow cycle diagnosable rather than just slow.
                "fetch_elapsed_ms": round(self._fetch_elapsed_ms, 2),
                "processing_elapsed_ms": round(
                    max(total_elapsed_ms - self._fetch_elapsed_ms, 0.0), 2
                ),
                "total_elapsed_ms": total_elapsed_ms,
            },
        )
        return outcome

    def _all_claimed(self, selected: Sequence[LogicalDataset]) -> bool:
        """Whether every selected table already holds a claim in the current slot."""
        assert self._slot_budget is not None
        return all(
            self._slot_budget.is_claimed(self._schema.table(dataset).internal_name)
            for dataset in selected
        )

    def _settle_claim(
        self, table: str, claim: Claim | None, *, ok: bool, run_id: int | None
    ) -> None:
        """Record how a claimed request ended. The budget stays spent either way."""
        if claim is None or self._slot_budget is None or not claim.granted:
            return
        self._slot_budget.finish(
            table, CLAIM_COMPLETED if ok else CLAIM_FAILED, slot=claim.slot, run_id=run_id
        )

    def _open_table_run(
        self,
        resolved: ResolvedTable,
        outcome: TableSyncResult,
        sync_to: datetime,
        parent_run_id: int | None,
    ) -> int:
        with self._session_factory() as session:
            run = audit.start_run(
                session,
                run_type=RUN_TYPE_INCREMENTAL,
                source_table=resolved.internal_name,
                parent_run_id=parent_run_id,
                watermark_from=outcome.watermark_from,
                watermark_to=sync_to,
                metadata={
                    "query": outcome.query,
                    "query_from": outcome.query_from.isoformat() if outcome.query_from else None,
                    "sync_to": sync_to.isoformat(),
                    "overlap_seconds": self._overlap_seconds,
                    "date_field": resolved.import_date_field,
                },
            )
            session.commit()
            return run.id

    @staticmethod
    def _count_requests(
        outcome: TableSyncResult,
        context: Any,
        table: str,
        before: int,
    ) -> None:
        """What this table cost in this run, by the transport ledger (failed attempts count)."""
        if context is not None:
            outcome.requests = context.ledger.attempts(table) - before

    def _close_table_run(self, outcome: TableSyncResult, status: str, error: str | None) -> None:
        """Close the table run and, only on success, advance the watermark.

        Both happen in one transaction. If the watermark write fails the run
        is not recorded as succeeded either, so the audit never claims ground
        the watermark does not actually cover.
        """
        with self._session_factory() as session:
            run = session.execute(select(SyncRun).where(SyncRun.id == outcome.run_id)).scalar_one()
            counts = outcome.counts
            audit.update_run_counts(
                run,
                seen=counts.seen,
                inserted=counts.inserted,
                updated=counts.updated,
                unchanged=counts.unchanged,
            )
            run.extra = {
                **(run.extra or {}),
                "pages": outcome.pages,
                "records_stale": counts.stale,
                "transitions_recorded": outcome.transitions_recorded,
                "http_requests": outcome.requests,
                "blockage": outcome.blockage,
            }
            audit.finish_run(run, status, error_summary=error)
            session.commit()

    # -- pages -------------------------------------------------------------

    def _fetch_page(
        self, resolved: ResolvedTable, query: str, columns: list[str], shape: str
    ) -> tuple[list[dict[str, Any]], float]:
        """One page from ServiceNow, and how many milliseconds it took.

        Timed with :func:`time.perf_counter`, which is monotonic - a wall-clock
        difference can go backwards across an NTP correction and produce a
        negative duration in a log nobody would think to distrust.

        The transport already logs each HTTP round trip; this adds the number
        of records that came back, which is the field that makes a slow page
        interpretable. Two hundred milliseconds for five hundred records and
        for zero records are different facts.

        ``shape`` says which of the two queries was sent. It replaced the page
        offset, which since Phase 15.7 is always zero - the walk is keyset, so
        the boundary is carried in the query rather than counted from the start
        of a result set. A log field that is always the same value is worse
        than no field: it reads as information.
        """
        started = time.perf_counter()
        self._last_page = None
        if self._strict:
            # The same request, read for what the answer says about itself: the instance's own
            # count of the rows the query matches (X-Total-Count) and a next page, when it names
            # one.
            envelope = self._client.get_records_envelope(
                resolved.internal_name,
                query=query,
                fields=requested_fields(resolved.internal_name, columns),
                # No ``sysparm_limit``: the instance's own default page applies, and the answer is
                # judged against it (``self._page_size`` is the strict page limit, 10,000).
                limit=None,
                display_value=display_value_mode(resolved.internal_name),
            )
            page = envelope.rows
            self._last_page = envelope
        else:
            page = self._client.get_records(
                resolved.internal_name,
                query=query,
                fields=requested_fields(resolved.internal_name, columns),
                limit=self._page_size,
                display_value=display_value_mode(resolved.internal_name),
            )
        elapsed_ms = round((time.perf_counter() - started) * 1000, 2)
        logger.info(
            "servicenow_fetch_completed",
            extra={
                "component": "servicenow_sync",
                "sn_table": resolved.internal_name,
                "query_shape": shape,
                "records_returned": len(page),
                "elapsed_ms": elapsed_ms,
            },
        )
        return page, elapsed_ms

    def _iter_pages(
        self, resolved: ResolvedTable, cursor: SyncCursor, sync_to: datetime
    ) -> Iterator[tuple[list[dict[str, Any]], SyncCursor, bool]]:
        """Walk the window by position, yielding each page with where it ends.

        Keyset, not offset. Offset paging over a live table silently skips
        rows: a record updated while the walk is in progress moves within the
        ordering, every row behind it shifts by one, and the next offset steps
        straight over whichever row moved into the gap. Nothing detects it -
        the page looks full and ordered - and the row is only recovered if a
        later run happens to re-read that far back.

        Asking for "everything after the last row I committed" cannot skip,
        because the boundary travels with the data rather than counting from
        the start of a result set that is no longer the same result set.

        **One query per page** (see :mod:`app.services.sync.cursor`): everything after the
        cursor - the rest of its second *or* anything later, written as two branches of one
        ``^NQ`` query with the upper bound on both - ordered by ``sys_updated_on`` then
        ``sys_id``. A page that ends full may have stopped inside a shared second; the cursor is
        then the exact row it stopped on, and the next page is the same query from there. A
        short page ends the walk: the window holds nothing more. (Before, the rest of the second
        and everything later were two requests, and an idle cycle paid both.)
        """
        columns = list(get_importable_source_columns(resolved.internal_name))
        date_field = resolved.import_date_field

        while True:
            query = build_single_query(date_field, cursor, sync_to)
            raw, elapsed_ms = self._fetch_page(resolved, query, columns, "single")
            self._fetch_elapsed_ms += elapsed_ms
            if self._strict:
                self._refuse_a_cut_off_answer(resolved.internal_name, raw)
            self._validate_page(resolved.internal_name, raw)

            # The same boundary, decided again on what actually arrived. A
            # page can legitimately be broader than asked for - an inclusive
            # first query, a retry, a re-read - and this is what stops those
            # rows being processed twice.
            page = [record for record in raw if cursor.precedes(*cursor_of(record, date_field))]

            if raw and not page:
                # Every row came back at or before the boundary that was asked
                # for. The walk cannot advance, and repeating the same request
                # would spin for ever - so this fails loudly instead. It means
                # the instance did not honour the query's boundary, which is a
                # source-contract problem no amount of retrying fixes.
                raise ServiceNowSchemaMismatchError(
                    f"{resolved.internal_name}: the source returned "
                    f"{len(raw)} row(s) at or before the requested cursor "
                    "boundary, so synchronisation cannot make progress. "
                    "Re-run `python -m app.jobs.servicenow_discover` and "
                    "review the ordering contract for this table."
                )

            # The window ends with this answer: a short page says it holds nothing more, and a
            # strict walk is one request by construction.
            final = len(raw) < self._page_size or self._strict
            if page:
                ends_at = self._page_cursor(page, date_field, cursor)
                yield page, ends_at, final
                cursor = ends_at

            if len(raw) < self._page_size:
                return
            if self._strict:
                # Unreachable while `_refuse_a_cut_off_answer` holds; kept so that strict mode
                # can never turn into a second request.
                return

    def _refuse_a_cut_off_answer(self, table: str, raw: Sequence[dict[str, Any]]) -> None:
        """Block the table unless its one answer is shown to be the whole window.

        The proof is :func:`app.services.servicenow.completeness.judge`'s: a count equal to the
        rows received, fewer rows than the limit, no next page. An answer that merely looks short
        is not enough - a limit can be applied before access rules remove rows, and an instance
        that sends no count says nothing about what it left out. Nothing is written for a blocked
        table.
        """
        page = self._last_page
        if page is None:  # pragma: no cover - strict answers are always read as envelopes
            page = RecordsPage(rows=list(raw), total=None, total_state="absent")
        verdict = completeness.judge(page, limit=self._page_size, require_total=self._require_total)
        if verdict.complete:
            return
        assert verdict.reason is not None
        no_proof = blockage_for(verdict.reason) == INCOMPLETE_RESPONSE
        remedy = (
            "look at what the instance sends (X-Total-Count, Link), or decide with "
            "SERVICENOW_SYNC_REQUIRE_TOTAL_COUNT"
            if no_proof
            else "the window holds more than one answer can: set "
            "SERVICENOW_SYNC_STRICT_SINGLE_REQUEST=false for one catch-up run"
        )
        raise SyncCapacityBlocked(
            f"{table}: the one answer is not shown to be the whole window - {verdict.detail}. "
            f"Nothing was written and the position did not move; {remedy}.",
            reason=verdict.reason,
        )

    @staticmethod
    def _page_cursor(
        page: Sequence[dict[str, Any]], date_field: str, previous: SyncCursor
    ) -> SyncCursor:
        """Where this page ends, and a refusal to stand still.

        Derived from the rows themselves rather than from anything the response
        says about itself: the rows are what was committed, and they are the
        only thing entitled to move the boundary.

        A page that yields rows but no advance would loop for ever. That cannot
        happen while the ordering holds, which is exactly why it is worth
        failing loudly if it ever does.
        """
        advanced = previous
        for record in page:
            advanced = advanced.advanced_to(*cursor_of(record, date_field))
        if advanced == previous:
            raise ServiceNowSchemaMismatchError(
                "a synchronisation page returned rows that do not advance the "
                "cursor; the source ordering cannot be relied on"
            )
        return advanced

    @staticmethod
    def _validate_page(table_name: str, page: Sequence[dict[str, Any]]) -> None:
        """Fail loudly on schema drift rather than writing a half-record."""
        for record in page:
            missing = [name for name in REQUIRED_RESPONSE_FIELDS if name not in record]
            if missing:
                raise ServiceNowSchemaMismatchError(
                    f"{table_name}: response is missing required field(s) "
                    f"{', '.join(missing)}. Re-run "
                    "`python -m app.jobs.servicenow_discover` and review the "
                    "differences before syncing this table again."
                )

    def _column_types(self, resolved: ResolvedTable) -> dict[str, str]:
        """Mirror column name -> ServiceNow internal type.

        A column with no discovered type raises rather than defaulting to
        text: reading a timestamp as a string would fail later, at the
        database, with a far less useful message.
        """
        types: dict[str, str] = {}
        unknown: list[str] = []
        for column in get_importable_source_columns(resolved.internal_name):
            servicenow_type = resolved.field_types.get(column) or VIRTUAL_COLUMN_TYPES.get(column)
            if servicenow_type is None:
                unknown.append(column)
            else:
                types[column] = servicenow_type
        if unknown:
            raise ServiceNowSchemaMismatchError(
                f"{resolved.internal_name}: no discovered ServiceNow type for "
                f"column(s) {', '.join(sorted(unknown))}. Re-run "
                "`python -m app.jobs.servicenow_discover`."
            )
        return types

    def _process_page(
        self,
        resolved: ResolvedTable,
        page: Sequence[dict[str, Any]],
        run_id: int | None,
        ends_at: SyncCursor | None,
    ) -> tuple[RecordCounts, int]:
        """Convert, classify and persist one page in a single transaction.

        ``ends_at`` is the position the page moves the table to; ``None`` is a page of the first
        load (:meth:`load_page`), which is projected exactly like a delta page but moves no position
        - the hand-over places the delta's position, not the load.

        Mirror rows, cross-source identities and observed transitions commit
        together. A partial commit would leave history describing a record the
        mirror never received.
        """
        column_types = self._column_types(resolved)
        rows = [convert_record(resolved.internal_name, record, column_types) for record in page]
        rows = [row for row in rows if row.get("sys_id")]
        if not rows:
            return RecordCounts(), 0

        mirror: Table = Base.metadata.tables[resolved.internal_name]
        tracks_state = resolved.internal_name == CHANGE_TABLE
        changeforge = ChangeForgeOutcome()
        previous: dict[str, Any] = {}

        with self._session_factory() as session:
            existing = self._load_existing(session, mirror, [row["sys_id"] for row in rows])

            if tracks_state:
                # Baseline eligibility first: a Change created before the fixed
                # cutoff must not re-enter the population merely because its
                # sys_updated_on moved. Only unknown records are filtered -
                # one already admitted stays admitted.
                rows, out_of_baseline = partition_baseline(
                    rows, set(existing), self._baseline_cutoff()
                )
                changeforge.out_of_baseline = out_of_baseline
                if out_of_baseline:
                    logger.info(
                        "changeforge_out_of_baseline_skipped",
                        extra={
                            "component": "servicenow_sync",
                            "sn_table": resolved.internal_name,
                            "records_affected": len(out_of_baseline),
                        },
                    )
                if not rows:
                    # Every row on this page was outside the baseline, so
                    # there is nothing to write - but the page was still
                    # read, and the position has to move past it.
                    #
                    # It did not have to before Phase 15.7, when the whole
                    # table advanced to `sync_to` at the end regardless. Now
                    # the position comes from committed pages, and a page
                    # that returned here without committing one would leave a
                    # table whose out-of-baseline Changes are re-read on every
                    # cycle, for ever, making no progress.
                    #
                    if ends_at is not None:
                        self._advance_past(session, resolved, ends_at, run_id)
                    return RecordCounts(), 0
                # The OLD source and derived values, read before the upsert
                # overwrites them.
                previous = load_change_state(session, [row["sys_id"] for row in rows])

            counts, writable, transitions = self._classify(rows, existing, tracks_state)

            # Enrol in the source-publication barrier before the first
            # authoritative write, and hold it until this commit lands. It
            # exists so a search index cutover cannot activate a generation in
            # the middle of this page: either the page commits first and the
            # cutover's final proof sees it, or the page waits and its records
            # are indexed into the generation that is active afterwards.
            #
            # Taken here rather than at the top of the transaction so the reads
            # above - which no cutover cares about - do not hold it, and never
            # around the classification or indexing hooks below, which run
            # after the commit that releases it.
            join_source_publication(session)

            if writable:
                for update_columns, batch in upsert_batches(
                    resolved.internal_name,
                    list(get_importable_source_columns(resolved.internal_name)),
                    writable,
                ):
                    upsert_rows(
                        session,
                        mirror,
                        batch,
                        conflict_columns=["sys_id"],
                        update_columns=update_columns,
                        # Belt and braces. The classification already dropped
                        # stale rows; this makes it impossible for one to slip
                        # through and overwrite newer data.
                        only_if_newer_column="sys_updated_on",
                        merge_json_columns=("attributes",),
                    )
                self._register_source_records(session, resolved.internal_name, writable)

            if resolved.internal_name == SERVICE_TABLE and writable:
                # `cmdb_ci_service` is a source table whose *document* is
                # something else: the assembled `company_knowledge` service
                # profile. `refresh_targets` below therefore ignores it - and
                # correctly, because adding it as a direct ServiceNow RAG
                # document would put a bare catalogue row beside the profile
                # that already describes it.
                #
                # The consequence, until this existed, was that ServiceNow could
                # rename a service or move its owning team while the searchable
                # profile went on saying the old thing. Advancing the derived
                # document's revision here - inside the page transaction, beside
                # the mirror write it describes - is what makes that change owed
                # rather than lost. A process dying between this commit and the
                # refresh below leaves a database that already knows.
                self._mark_service_profiles(session, [row["sys_id"] for row in writable])

            recorded = self._record_transitions(session, transitions, run_id) if transitions else 0

            # The cursor, in the same transaction as the rows it describes.
            #
            # Separately would re-open the gap the transaction exists to close:
            # rows committed with a cursor that never moved are re-read on the
            # next run - wasteful but safe - while a cursor committed without
            # its rows is a permanent skip. Writing both or neither is the only
            # arrangement with no bad outcome.
            if ends_at is not None:
                watermark.set_cursor(
                    session,
                    source_table=resolved.internal_name,
                    cursor=ends_at,
                    run_id=run_id,
                )

            if tracks_state and writable:
                # ChangeForge derivation, inside the same transaction as the
                # source write. Every accepted row is derived, not only those
                # with a state change: an update that moves `u_duration`
                # changes the planned duration and therefore the percentages,
                # with no state change at all.
                #
                # Stale and unchanged rows never reach here. A stale payload
                # must not move derived values backwards, and an unchanged row
                # has identical inputs, so deriving it could only produce what
                # is already stored.
                changeforge = apply_derivations(
                    session,
                    writable,
                    previous,
                    fingerprint=self._classifier_fingerprint,
                )

            session.commit()

        # Phase 07, deliberately OUTSIDE the page transaction.
        #
        # Classification is enrichment; the mirror is authority. If it ran
        # inside the commit above, a local model that was slow or down would
        # roll back a perfectly good page, fail the table and hold its
        # watermark back - making ServiceNow freshness depend on LLM
        # availability, which is precisely backwards.
        # Only Changes whose classifier input actually moved. A state or
        # assignment-group edit is not a reason to call a model, and treating
        # it as one turns a 10-minute sync into a 10-minute inference bill.
        if tracks_state and changeforge.classification_targets:
            self._classify_changes(resolved, changeforge.classification_targets)

        # Phase 10, also outside the page transaction, and for a stronger
        # version of the same reason. Embedding is a call to a model that may
        # be slow, unreachable or wrong; letting it share the transaction that
        # commits ServiceNow data would make the authoritative mirror - and its
        # watermark - depend on the availability of a derived index.
        if writable:
            self._refresh_search_index(resolved, [row["sys_id"] for row in writable])
            if resolved.internal_name == SERVICE_TABLE:
                self._refresh_company_profiles([row["sys_id"] for row in writable])

        return counts, recorded

    def reproject_changes(self) -> int:
        """Derive the ChangeForge values of loaded Changes that never had any. No source read.

        For a first load made before the load was projected like a delta page: those rows hold only
        source columns. Only a Change whose derived columns are *all* empty is touched, and it is
        derived as a first sight of its current source state - history that was never observed is
        not invented. Returns how many Changes were derived. Running it again changes nothing.
        """
        table = Base.metadata.tables[CHANGE_TABLE]
        never_derived = [table.c[name].is_(None) for name in DERIVED_COLUMNS]
        derived = 0
        with self._session_factory() as session:
            rows = [
                dict(row)
                for row in session.execute(select(table).where(and_(*never_derived))).mappings()
            ]
            for begin in range(0, len(rows), 200):
                outcome = apply_derivations(
                    session,
                    rows[begin : begin + 200],
                    {},
                    fingerprint=self._classifier_fingerprint,
                )
                derived += outcome.derived
            session.commit()
        return derived

    def load_page(self, resolved: ResolvedTable, page: Sequence[dict[str, Any]]) -> RecordCounts:
        """A page of the first load: written and projected like a delta page, no position moved.

        The mirror rows, their cross-source identities, the ChangeForge derivation and the observed
        transitions commit together, as they do in the hourly round. A first load that wrote only
        the
        source columns would leave every Change without its derived timing until the Change changed.
        """
        counts, _ = self._process_page(resolved, page, None, None)
        return counts

    def _close_window(self, table: str, sync_to: datetime, outcome: TableSyncResult) -> None:
        """Move the position to the newest closed second of a window that was read to its end."""
        closed = closed_through(sync_to, self._clock_skew)
        with self._session_factory() as session:
            state = watermark.set_cursor(
                session,
                source_table=table,
                cursor=SyncCursor(updated_at=closed, sys_id=None),
                run_id=outcome.run_id,
            )
            session.commit()
            moved_to = state.last_successful_watermark
        if moved_to is not None and (
            outcome.watermark_advanced_to is None or moved_to > outcome.watermark_advanced_to
        ):
            outcome.watermark_advanced_to = moved_to
            outcome.cursor_advanced_to = SyncCursor(updated_at=moved_to, sys_id=None)

    def _advance_past(
        self,
        session: Session,
        resolved: ResolvedTable,
        ends_at: SyncCursor,
        run_id: int | None,
    ) -> None:
        """Commit the position of a page that wrote nothing.

        Deliberately not the source commit, and named so it cannot be mistaken
        for one. Nothing authoritative is published by moving a cursor, so it
        takes no source-publication barrier: that barrier orders *source
        writes* against a search-index cutover, and there are none here.
        """
        watermark.set_cursor(
            session,
            source_table=resolved.internal_name,
            cursor=ends_at,
            run_id=run_id,
        )
        session.commit()

    def _mark_service_profiles(self, session: Session, sys_ids: Sequence[str]) -> None:
        """Advance the revision of every company document these services appear in.

        The closure, not just the profiles: a service's name is rendered in the
        "uses cloud services" line of every customer system that consumes it, so
        a rename changes those documents too.

        Every writable row is marked rather than only those whose searchable
        fields moved. Deciding otherwise would mean teaching this layer which
        columns the profile builder happens to render, and being wrong in that
        direction is silent staleness. Being wrong in this direction costs a
        hash comparison, which is what stops a redundant mark from reaching the
        embedding backend.
        """
        publication.record(session, publication.closure(session, service_ids=list(sys_ids)))

    def _refresh_company_profiles(self, sys_ids: Sequence[str]) -> None:
        """Rebuild the affected service profiles, best effort, after the commit.

        Derived work with derived failure behaviour, exactly like the hook
        above: the mirror is committed, the revision is committed, and anything
        that goes wrong here leaves work the forward pass will find.
        """
        service = self._search_service
        if service is None or not sys_ids:
            return
        try:
            service.refresh_company_knowledge(service_ids=list(sys_ids))
        except Exception as exc:  # noqa: BLE001 - the mirror must survive anything
            logger.warning(
                "company_profile_refresh_skipped",
                extra={
                    "component": "servicenow_sync",
                    "sn_table": SERVICE_TABLE,
                    "reason": type(exc).__name__,
                    "records_affected": len(sys_ids),
                },
            )

    def _refresh_search_index(self, resolved: ResolvedTable, sys_ids: Sequence[str]) -> None:
        """Make this page's records searchable, best effort.

        Never raises, and nothing depends on it succeeding. The forward
        candidate query finds any record this misses, because it asks which
        records lack a current representation rather than which records were
        recently synchronised - so a dead embedding backend costs freshness,
        never correctness.
        """
        service = self._search_service
        if service is None or not sys_ids:
            return

        try:
            counters = service.refresh_targets(resolved.internal_name, list(sys_ids))
        except Exception as exc:  # noqa: BLE001 - the mirror must survive anything
            # Includes the ordinary cases: no active generation yet, and an
            # active generation this backend is not compatible with. Both mean
            # "no indexing right now", and neither is a synchronisation
            # problem, so the page stays committed and the cycle continues.
            logger.warning(
                "search_index_refresh_skipped",
                extra={
                    "component": "servicenow_sync",
                    "sn_table": resolved.internal_name,
                    "reason": type(exc).__name__,
                    "records_affected": len(sys_ids),
                },
            )
            return

        if counters.embedded or counters.failed:
            logger.info(
                "search_index_refresh_page",
                extra={
                    "component": "servicenow_sync",
                    "sn_table": resolved.internal_name,
                    **counters.as_dict(),
                },
            )

    def _classify_changes(self, resolved: ResolvedTable, change_sys_ids: Sequence[str]) -> None:
        """Best-effort local classification for changes this page accepted.

        Never raises. Every failure mode - model down, malformed answer, even
        a bug in the classifier - is logged and swallowed, because the page is
        already committed and the alternative is a synchronisation cycle that
        fails on a problem the source system knows nothing about.

        The service itself decides whether the model is needed at all: a
        record whose classification-relevant text is unchanged is skipped
        without any inference.
        """
        classifier = self._classification_service
        if classifier is None or not change_sys_ids:
            return

        try:
            # The factory, not a session: the service runs its claim, its
            # inference and each acceptance in separate short transactions, so
            # no lock is held while a model is thinking and the next cycle can
            # write these Changes meanwhile.
            outcome = classifier.classify_batch(self._session_factory, change_sys_ids)
        except Exception as exc:  # noqa: BLE001 - the mirror must survive anything
            # Last-resort net, for something the service could not attribute
            # to a single change - a database failure, say. ERROR with a
            # traceback rather than a warning: reaching here means an
            # unexpected defect, and the page is already committed, so nothing
            # else will ever report it.
            logger.exception(
                "change_classification_batch_failed",
                extra={
                    "component": "servicenow_sync",
                    "sn_table": resolved.internal_name,
                    "reason": type(exc).__name__,
                    "changes_affected": len(change_sys_ids),
                },
            )
            return

        if outcome.model_called:
            logger.info(
                "change_classification_page",
                extra={
                    "component": "servicenow_sync",
                    "sn_table": resolved.internal_name,
                    "scanned": outcome.scanned,
                    "eligible": outcome.eligible,
                    "skipped_current": outcome.skipped_current,
                    "model_called": outcome.model_called,
                    "accepted": outcome.accepted,
                },
            )

    @staticmethod
    def _load_existing(
        session: Session, mirror: Table, sys_ids: Sequence[str]
    ) -> dict[str, dict[str, Any]]:
        """Read the stored version of every incoming record in one query.

        One statement per page, never one per record: a 500-record page would
        otherwise cost 500 round trips to the database.
        """
        columns = [mirror.c.sys_id, mirror.c.sys_updated_on]
        # Whichever lifecycle column this mirror has. Change carries `u_state`
        # and the other three the built-in `state`; the transition recorder
        # reads whichever one came back, so projecting only `state` would leave
        # every Change comparison with a missing previous value - and a
        # transition from None is not a transition anybody can audit.
        for lifecycle in ("state", "u_state"):
            if lifecycle in mirror.c:
                columns.append(mirror.c[lifecycle])
        rows = session.execute(
            select(*columns).where(mirror.c.sys_id.in_(list(sys_ids)))
        ).mappings()
        return {row["sys_id"]: dict(row) for row in rows}

    @staticmethod
    def _classify(
        rows: Sequence[dict[str, Any]],
        existing: dict[str, dict[str, Any]],
        tracks_state: bool,
    ) -> tuple[RecordCounts, list[dict[str, Any]], list[dict[str, Any]]]:
        """Split incoming rows into inserted / updated / unchanged / stale.

        ``stale`` exists because the overlap window and offset pagination can
        hand back a version older than the one already stored. Writing it
        would move the mirror *backwards* and, worse, invent a reversed state
        transition that never happened.
        """
        counts = RecordCounts(seen=len(rows))
        writable: list[dict[str, Any]] = []
        transitions: list[dict[str, Any]] = []

        for row in rows:
            stored = existing.get(row["sys_id"])
            if stored is None:
                counts.inserted += 1
                writable.append(row)
                # No transition recorded. The previous state is genuinely
                # unknown, and "NULL -> state" here would be a fabricated
                # observation of a change CloudVision never saw.
                continue

            incoming_updated = row.get("sys_updated_on")
            stored_updated = stored.get("sys_updated_on")
            if incoming_updated is not None and stored_updated is not None:
                if incoming_updated < stored_updated:
                    counts.stale += 1
                    continue
                if incoming_updated == stored_updated:
                    # Same source version. The overlap window replays these
                    # every cycle; rewriting them would be pure churn.
                    counts.unchanged += 1
                    continue

            counts.updated += 1
            writable.append(row)

            if tracks_state:
                # `tracks_state` is Change and only Change, so the column is
                # `u_state` - the instance's own lifecycle field. Reading
                # `state` here would have found nothing after the realignment
                # and recorded no transitions at all, silently.
                previous_state = stored.get("u_state")
                new_state = row.get("u_state")
                if new_state is not None and previous_state != new_state:
                    transitions.append(
                        {
                            "change_sys_id": row["sys_id"],
                            "previous_state": previous_state,
                            "new_state": new_state,
                            "source_sys_updated_on": incoming_updated,
                        }
                    )

        return counts, writable, transitions

    @staticmethod
    def _record_transitions(
        session: Session, transitions: Sequence[dict[str, Any]], run_id: int | None
    ) -> int:
        """Insert observed transitions, ignoring any already recorded.

        Replay protection has two layers: the classification above skips a
        record whose stored version has not advanced, and this insert defers
        to ``uq_change_state_history_transition``. Either alone covers the
        common case; both together also cover two observers racing.
        """
        history = ChangeStateHistory.__table__
        observed_at = audit.utcnow()
        payload = [
            {**transition, "sync_run_id": run_id, "observed_at": observed_at, "metadata": {}}
            for transition in transitions
        ]
        statement = (
            insert(history)
            .values(payload)
            .on_conflict_do_nothing(constraint="uq_change_state_history_transition")
            .returning(history.c.id)
        )
        return len(session.execute(statement).scalars().all())

    @staticmethod
    def _register_source_records(
        session: Session, table_name: str, rows: Sequence[dict[str, Any]]
    ) -> None:
        """Keep the cross-source identity table in step with the mirror."""
        identities = [
            {
                "source_name": SOURCE_SERVICENOW,
                "source_table": table_name,
                "source_record_id": row["sys_id"],
                "source_record_number": row.get("number"),
            }
            for row in rows
        ]
        upsert_rows(
            session,
            SourceRecord.__table__,
            identities,
            conflict_columns=["source_name", "source_table", "source_record_id"],
            update_columns=["source_record_number", "updated_at"],
        )


__all__ = [
    "GLOBAL_FAILURES",
    "RUN_TYPE_INCREMENTAL",
    "SYNC_ORDER",
    "ServiceNowSyncService",
    "SyncAborted",
    "utc_now",
]
