"""The source round: every ServiceNow table that is not mirrored, read once per round.

Some of what CloudVision shows is not in the mirrored tables - what a request's catalogue form
said, the first answer to an Urgent ticket, the SLAs a ticket carries. Each of those has
**one plan**: one table, one request per round, one place the answer goes. A round runs the
plans the registry (``config/servicenow_schema.toml``) switches on, one after another, under one
lock and one request ledger, so a table cannot be asked for twice however many things want it:

.. code-block:: text

    round T (one fixed moment, shared by every plan)
      └─ per plan, in one lock
           baseline?     none -> the table is not read (see "Baselines")
           slot budget   claimed BEFORE the request leaves; a second caller in the slot is refused
           └─ ONE GET     (no paging, no retry)
                  ├─ the answer may be cut off -> blocked_capacity: nothing written, position kept
                  ├─ it is not the shape asked for -> capability_missing: the same
                  └─ complete -> write the plan's sink + move the position + close the run
                                 (one transaction)

The plans are in their own modules: :mod:`app.services.sync.variables_plan` (the request
variables, into ``request_variables``), :mod:`app.services.sync.first_response_plan` (the Urgent
tickets' journal, in memory, into ``incident_first_responses``) and, in this module, the generic
window plan that stages ``task_sla`` and ``contract_sla`` rows into ``servicenow_feed_rows`` - which
is **off** (the owner cancelled that pull; the registry keeps it ``enabled = false``).

**The window** of a staged feed is the same compound ``(sys_updated_on, sys_id)`` position the
Change mirror uses (:mod:`app.services.sync.cursor`): everything after that exact row, up to the
round's own moment ``T``, with ``T`` on **both** branches of the ``^NQ`` query. The position is
sealed below ``closed_through(T)`` - the newest second the source can no longer write into - so it
is never a claim about a second still open, and ``T`` is never the moment the round *ended*. A
failed round leaves the position where it was; the next one asks for the whole gap. A table is
never filtered by a state (``active``, ``open``): a row that was closed or changed must still
arrive.

**One request, honestly.** The Table API cuts an answer at the limit, and may cut it before access
rules remove rows, so a short answer is not proof of completeness. An answer that fills the limit,
or that the instance's own ``X-Total-Count`` says is not the whole, blocks the table
(``blocked_capacity``): nothing is written and the position does not move, because a partial answer
passed off as the window is how rows get skipped for good. No request names a ``sysparm_limit``
(the owner's rule, 2026-11-06): the instance's own default page applies, and an answer is held
against it. What clears a block is a narrower window, never a second request.

**Baselines.** A plan that reads by time has no baseline until one is written. "Everything from now"
and "everything" are both guesses, and the wrong one loses data without a sign.
``python -m app.jobs.servicenow_feed --bootstrap`` writes it, once, deliberately, and says which it
was: ``from_now`` - history is *not* covered - or ``since`` - the operator named a start and the
first round reads from there, in the one request, or is blocked if that is too much.

**Deletions.** None are read, and nothing is removed because a later answer did not mention a row.
Staged event rows are pruned by *age* (housekeeping of the staging area), which says nothing about
the source.
"""

from __future__ import annotations

import time
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from typing import Any, Protocol

from sqlalchemy import Engine, delete, func, select
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session, sessionmaker

from app.core.logging import get_logger
from app.models.servicenow_feed import ServiceNowFeedBaseline, ServiceNowFeedRow
from app.models.servicenow_plans import CLAIM_COMPLETED, CLAIM_FAILED
from app.models.sync import SyncRun
from app.services.servicenow import access, completeness, registry
from app.services.servicenow.client import ServiceNowClient
from app.services.servicenow.conversion import parse_servicenow_datetime
from app.services.servicenow.exceptions import (
    ServiceNowAuthenticationError,
    ServiceNowAuthorizationError,
    ServiceNowConnectionError,
    ServiceNowError,
    ServiceNowRateLimitError,
    ServiceNowSchemaMismatchError,
    ServiceNowUnavailableError,
)
from app.services.servicenow.sanitizer import sanitize_message
from app.services.sync import audit, quiet, sla_scope, watermark
from app.services.sync.cursor import (
    SyncCursor,
    build_single_query,
    closed_through,
    cursor_of,
    source_value,
)
from app.services.sync.locking import advisory_lock_key, servicenow_sync_lock
from app.services.sync.plan_support import (
    BASELINE_MISSING,
    CAPABILITY_MISSING,
    DISABLED,
    NOT_DUE,
    REASON_FAILED,
    REASON_FORBIDDEN,
    REASON_UNAVAILABLE,
    SLOT_CLAIMED,
    STATUS_SKIPPED,
    CapabilityMissing,
    CutOff,
    PlanTableResult,
    refuse_incomplete,
)
from app.services.sync.quiet import QUIET_DEPENDENT
from app.services.sync.results import BLOCKED_CAPACITY, STATUS_FAILED, STATUS_SUCCEEDED
from app.services.sync.slots import Claim, SlotBudget

logger = get_logger(__name__)

#: ``sync_state.source_name`` of every plan position, apart from the mirror's.
FEED_SOURCE = "servicenow_feed"
RUN_TYPE_FEED = "feed_sync"
FEED_LOCK_KEY = advisory_lock_key("cloudvision:servicenow:feed_sync")

KIND_EVENT = "event"
KIND_DIMENSION = "dimension"

MODE_FROM_NOW = "from_now"
MODE_SINCE = "since"

STATUS_ALREADY_RUNNING = "already_running"
#: Every plan was waiting (no baseline, slot already claimed, switched off): nothing was asked.
STATUS_IDLE = "idle"

#: ``REASON_*`` re-exported: the words a failed table is described in, shared by every plan.
REASON_FEED_FAILED = REASON_FAILED

#: A plan that keeps several logical positions (the ownership row, the answer it points at and the
#: question the answer is to) files them under these ``sync_state`` table names. A baseline names
#: the first.
PLAN_CURSOR_TABLES: dict[str, tuple[str, ...]] = {
    "sc_item_option_mtom": (
        "sc_item_option_mtom",
        "sc_item_option_mtom#option",
        "sc_item_option_mtom#definition",
    ),
}

#: Failures that make continuing to the next table pointless or harmful (as the mirror's).
GLOBAL_FAILURES = (
    ServiceNowAuthenticationError,
    ServiceNowConnectionError,
    ServiceNowRateLimitError,
    ServiceNowUnavailableError,
)

#: One table's outcome, in the words every plan uses (see :mod:`app.services.sync.plan_support`).
FeedTableResult = PlanTableResult


@dataclass(frozen=True)
class FeedSpec:
    """One staged source table, what is read of it, and who reads it.

    ``date_field`` is the field the position is kept in. ``sys_updated_on`` wherever the row can
    change; ``sys_created_on`` only for a table whose rows are written once and never edited (a
    journal entry), which is the explicit exception and is named as one.
    """

    table: str
    fields: tuple[str, ...]
    consumers: tuple[str, ...]
    kind: str = KIND_EVENT
    date_field: str = "sys_updated_on"
    #: An extra encoded-query condition, put on both branches of the window query.
    scope: str = ""
    #: The same, when it depends on the deployment's settings (the SLA definitions' ids): asked for
    #: each time the request is built, so a changed setting needs no new process. Wins over
    #: ``scope``.
    scope_of: Callable[[], str] | None = None
    #: What the answer holds that the scope should have kept out, by name. An instance that does not
    #: understand a condition ignores it and answers with the whole table; a non-empty result
    #: refuses
    #: the answer (nothing is written, the position stays).
    unexpected_of: Callable[[Sequence[dict[str, Any]]], list[str]] | None = None

    @property
    def requested(self) -> list[str]:
        return list(dict.fromkeys(["sys_id", "sys_created_on", "sys_updated_on", *self.fields]))

    @property
    def condition(self) -> str:
        """The scope of this request: the setting-dependent one when there is one."""
        return self.scope_of() if self.scope_of is not None else self.scope


#: The staged feeds. Both are **off** unless the registry says otherwise: the owner cancelled the
#: ``task_sla`` pull, and the False Urgent card's base (a ticket carries the configured SLA) is the
#: one thing that depends on it - reported, not silently re-enabled.
FEEDS: tuple[FeedSpec, ...] = (
    # Only the two definitions an incident is given when it opens (the owner, 2026-11-10): see
    # :mod:`app.services.sync.sla_scope`.
    FeedSpec(
        "task_sla",
        ("task", "sla"),
        consumers=("sla_matches",),
        scope_of=sla_scope.task_sla_scope,
        unexpected_of=sla_scope.unexpected_definitions,
    ),
    FeedSpec("contract_sla", ("name",), consumers=("sla_matches",), kind=KIND_DIMENSION),
)

#: The service categories (weekly): a service is a category under a team's category (see
#: :mod:`app.services.record_facts.service_names`). Kept apart from the SLA feeds above, which a
#: service object built by hand reads by default.
SERVICE_FEEDS: tuple[FeedSpec, ...] = (
    FeedSpec(
        "kb_category",
        ("label", "value", "parent_id", "parent_table", "active"),
        consumers=("service_names",),
        kind=KIND_DIMENSION,
    ),
)

#: Every staged feed the registry can switch on.
ALL_FEEDS: tuple[FeedSpec, ...] = (*FEEDS, *SERVICE_FEEDS)

FEED_TABLES: tuple[str, ...] = tuple(spec.table for spec in ALL_FEEDS)


def feed_by_table(table: str) -> FeedSpec:
    for spec in ALL_FEEDS:
        if spec.table == table:
            return spec
    raise KeyError(table)


def feeds_for(consumer: str) -> tuple[FeedSpec, ...]:
    return tuple(spec for spec in ALL_FEEDS if consumer in spec.consumers)


def baseline_tables() -> tuple[str, ...]:
    """Every table a baseline can be written for: the staged feeds and the two-clock plans."""
    return (*FEED_TABLES, *PLAN_CURSOR_TABLES)


def utc_now() -> datetime:
    return datetime.now(tz=UTC)


# --- the round --------------------------------------------------------------------------------


@dataclass
class RoundContext:
    """What a plan needs of the round it runs in."""

    client: ServiceNowClient
    session_factory: sessionmaker[Session]
    limit: int
    #: The round's one moment, whole seconds: the upper bound of every window.
    window_to: datetime
    skew: timedelta
    #: How far back a window starts beyond its position, for a row committed after its timestamp.
    overlap: timedelta
    clock: Callable[[], datetime]
    slot_budget: SlotBudget | None = None
    #: Where the plans' own positions and baselines live (``sync_state.source_name``).
    source_name: str = FEED_SOURCE
    #: An answer without the instance's count of matching rows is not taken for the whole window
    #: (see :mod:`app.services.servicenow.completeness`); False is the deployment's decision for an
    #: instance that cannot send one.
    require_total: bool = True
    #: A table with ``refresh_every_hours`` waits for its turn on the schedule; a person's run
    #: (``servicenow_feed --once``) reads it whenever it is run.
    honour_cadence: bool = True

    def claim(self, table: str) -> Claim | None:
        """Claim the table's request in the slot, before it is sent. None = no budget configured."""
        if self.slot_budget is None:
            return None
        return self.slot_budget.claim(table, source_name=self.source_name)

    def settle(self, table: str, claim: Claim | None, *, ok: bool, run_id: int | None) -> None:
        if claim is None or self.slot_budget is None or not claim.granted:
            return
        self.slot_budget.finish(
            table,
            CLAIM_COMPLETED if ok else CLAIM_FAILED,
            slot=claim.slot,
            run_id=run_id,
            source_name=self.source_name,
        )

    def attempts(self, table: str) -> int:
        context = access.current()
        return context.ledger.attempts(table) if context is not None else 0


class Plan(Protocol):
    """One table's request in one round."""

    table: str

    def run(self, ctx: RoundContext) -> PlanTableResult: ...


class Aborted(RuntimeError):
    """A global failure; the rest of the round is abandoned rather than retried."""

    def __init__(self, message: str, outcome: PlanTableResult) -> None:
        super().__init__(message)
        self.outcome = outcome


def global_failure(outcome: PlanTableResult, exc: Exception) -> Aborted:
    """Describe a failure that stops the round (no sleep, no retry, no queue)."""
    message = sanitize_message(exc)
    outcome.status = STATUS_FAILED
    outcome.error_summary = message
    outcome.reason = (
        REASON_FORBIDDEN if isinstance(exc, ServiceNowAuthenticationError) else REASON_UNAVAILABLE
    )
    return Aborted(message, outcome)


def table_failure(outcome: PlanTableResult, exc: Exception) -> None:
    """Describe one table's failure: the position stays, the others carry on."""
    outcome.status = STATUS_FAILED
    outcome.error_summary = sanitize_message(exc)
    outcome.reason = (
        REASON_FORBIDDEN if isinstance(exc, ServiceNowAuthorizationError) else REASON_FAILED
    )


@dataclass
class FeedRunResult:
    started_at: datetime
    window_to: datetime | None = None
    status: str = STATUS_SUCCEEDED
    tables: list[PlanTableResult] = field(default_factory=list)
    #: Attempts at a table the round had already asked for, refused before they left.
    duplicate_request_prevented: int = 0

    @property
    def planned(self) -> int:
        return len(self.tables)

    @property
    def fetched(self) -> int:
        return sum(1 for table in self.tables if table.requests)

    @property
    def requests(self) -> int:
        return sum(table.requests for table in self.tables)

    @property
    def blocked(self) -> list[PlanTableResult]:
        return [table for table in self.tables if table.blockage and not table.waiting]

    @property
    def waiting(self) -> list[PlanTableResult]:
        return [table for table in self.tables if table.waiting]

    @property
    def not_advanced(self) -> list[PlanTableResult]:
        return [table for table in self.tables if not table.succeeded]

    def resolve_status(self) -> str:
        """``succeeded`` / ``partial`` / ``failed``, or ``idle`` when every plan was waiting.

        A plan that is waiting (no baseline yet, slot already claimed, switched off) is not a
        failure and not a success: it asked for nothing. Only what actually failed or was blocked
        makes a round partial.
        """
        if not self.tables:
            return STATUS_IDLE
        broken = [table for table in self.tables if not table.succeeded and not table.waiting]
        done = [table for table in self.tables if table.succeeded]
        if not broken:
            return STATUS_SUCCEEDED if done else STATUS_IDLE
        return "partial" if done else STATUS_FAILED


class FeedSyncService:
    """Runs a set of plans once per round: the staged feeds, plus any plan handed in."""

    def __init__(
        self,
        client: ServiceNowClient,
        session_factory: sessionmaker[Session],
        *,
        engine: Engine | None = None,
        feeds: Sequence[FeedSpec] = FEEDS,
        plans: Sequence[Plan] = (),
        limit: int = completeness.SERVER_DEFAULT_LIMIT,
        clock_skew_seconds: int = 1,
        overlap_seconds: int = 300,
        keep_days: int = 400,
        clock: Callable[[], datetime] = utc_now,
        slot_budget: SlotBudget | None = None,
        require_total_count: bool = True,
    ) -> None:
        self._client = client
        self._session_factory = session_factory
        self._engine = engine
        self._feeds = tuple(feeds)
        self._plans: tuple[Plan, ...] = (*plans, *(FeedPlan(spec) for spec in self._feeds))
        self._limit = limit
        self._skew = timedelta(seconds=clock_skew_seconds)
        self._overlap = timedelta(seconds=overlap_seconds)
        self._keep = timedelta(days=keep_days)
        self._clock = clock
        self._slot_budget = slot_budget
        self._require_total = require_total_count

    @property
    def tables(self) -> tuple[str, ...]:
        return tuple(plan.table for plan in self._plans)

    # -- the round -----------------------------------------------------------

    def run_round(self, *, trigger: str = "interval") -> FeedRunResult:
        """One round across every plan, under the cross-process lock.

        A round that cannot take the lock does nothing: another round already owns these tables,
        and queueing behind it would only stack up work it is already doing.
        """
        if self._engine is None:
            return self._round(trigger)
        with servicenow_sync_lock(self._engine, FEED_LOCK_KEY) as acquired:
            if not acquired:
                return FeedRunResult(started_at=self._clock(), status=STATUS_ALREADY_RUNNING)
            return self._round(trigger)

    def _round(self, trigger: str) -> FeedRunResult:
        started = self._clock()
        # One moment for the round, whole seconds: the source's own resolution.
        window_to = started.replace(microsecond=0)
        result = FeedRunResult(started_at=started, window_to=window_to)
        ctx = RoundContext(
            client=self._client,
            session_factory=self._session_factory,
            limit=self._limit,
            window_to=window_to,
            skew=self._skew,
            overlap=self._overlap,
            clock=self._clock,
            slot_budget=self._slot_budget,
            require_total=self._require_total,
            honour_cadence=trigger in ("interval", "startup"),
        )
        aborted: str | None = None
        begun = time.perf_counter()

        with access.single_request_per_table():
            for plan in self._plans:
                if aborted is not None:
                    result.tables.append(
                        PlanTableResult(
                            plan.table,
                            status=STATUS_SKIPPED,
                            error_summary=f"round aborted before this table: {aborted}",
                        )
                    )
                    continue
                try:
                    result.tables.append(plan.run(ctx))
                except Aborted as exc:
                    aborted = str(exc)
                    result.tables.append(exc.outcome)

        context = access.current()
        if context is not None:
            result.duplicate_request_prevented = context.ledger.duplicates_prevented
        result.status = result.resolve_status()
        self._prune(window_to)
        logger.info(
            "servicenow_feed_round_completed",
            extra={
                "component": "servicenow_feed",
                "trigger": trigger,
                "status": result.status,
                "tables_planned": result.planned,
                "tables_fetched": result.fetched,
                "tables_succeeded": sum(1 for t in result.tables if t.succeeded),
                "tables_blocked": len(result.blocked),
                "tables_waiting": len(result.waiting),
                "http_requests": result.requests,
                "duplicate_request_prevented": result.duplicate_request_prevented,
                "tables_not_advanced": [
                    f"{t.table}:{t.blockage or t.status}" for t in result.not_advanced
                ],
                "total_elapsed_ms": round((time.perf_counter() - begun) * 1000, 2),
            },
        )
        return result

    def _prune(self, now: datetime) -> None:
        """Drop staged event rows older than the lookback: housekeeping of the staging area only."""
        events = [spec.table for spec in self._feeds if spec.kind == KIND_EVENT]
        if not events:
            return
        floor = now - self._keep
        try:
            with self._session_factory() as session, session.begin():
                session.execute(
                    delete(ServiceNowFeedRow).where(
                        ServiceNowFeedRow.source_table.in_(events),
                        ServiceNowFeedRow.sys_updated_on < floor,
                    )
                )
        except Exception as exc:  # noqa: BLE001 - housekeeping must never fail a round
            logger.warning(
                "servicenow_feed_prune_failed",
                extra={"component": "servicenow_feed", "error": sanitize_message(exc)},
            )


# --- the generic window plan (staged feeds) ---------------------------------------------------


def _payload_of(record: dict[str, Any], names: Sequence[str]) -> dict[str, str | None]:
    """The fields the local jobs asked for, each reduced to its raw text (a reference to its id)."""
    payload: dict[str, str | None] = {}
    for name in names:
        value = source_value(record.get(name))
        if value is None or value == "":
            payload[name] = None
        else:
            payload[name] = str(value)
    return payload


def staged_row(spec: FeedSpec, record: dict[str, Any]) -> dict[str, Any]:
    """The row of ``servicenow_feed_rows`` one answer record becomes (without its run).

    Shared by the hourly window plan and the general sync, so a row staged by either is the same
    row: the raw payload the local jobs asked for, the source's own two clocks, the table and id.
    """
    return {
        "source_table": spec.table,
        "sys_id": str(source_value(record.get("sys_id"))),
        "sys_created_on": parse_servicenow_datetime(source_value(record.get("sys_created_on"))),
        "sys_updated_on": parse_servicenow_datetime(source_value(record.get("sys_updated_on"))),
        "payload": _payload_of(record, spec.fields),
    }


def upsert_staged(session: Session, rows: Sequence[dict[str, Any]], *, run_id: int | None) -> None:
    """Write staged rows in the caller's transaction: by (table, id), never an older over a
    newer."""
    for start in range(0, len(rows), 500):
        chunk = [{**row, "run_id": run_id} for row in rows[start : start + 500]]
        statement = pg_insert(ServiceNowFeedRow).values(chunk)
        session.execute(
            statement.on_conflict_do_update(
                index_elements=[ServiceNowFeedRow.source_table, ServiceNowFeedRow.sys_id],
                set_={
                    "sys_created_on": statement.excluded.sys_created_on,
                    "sys_updated_on": statement.excluded.sys_updated_on,
                    "payload": statement.excluded.payload,
                    "run_id": statement.excluded.run_id,
                    "read_at": func.now(),
                },
                # Never let an older answer replace a newer row of the staging area.
                where=(
                    ServiceNowFeedRow.sys_updated_on.is_(None)
                    | (ServiceNowFeedRow.sys_updated_on <= statement.excluded.sys_updated_on)
                ),
            )
        )


def _shape(query: str) -> str:
    from app.services.servicenow.client import query_shape

    return query_shape(query) or ""


def cursor_text(cursor: SyncCursor | None) -> str | None:
    if cursor is None:
        return None
    suffix = f"|{cursor.sys_id}" if cursor.sys_id else ""
    return f"{cursor.updated_at.isoformat()}{suffix}"


class FeedPlan:
    """One staged table: changed since its exact position, up to the round's moment."""

    def __init__(self, spec: FeedSpec) -> None:
        self._spec = spec
        self.table = spec.table

    def run(self, ctx: RoundContext) -> PlanTableResult:
        spec = self._spec
        outcome = PlanTableResult(spec.table, window_to=ctx.window_to)
        position = self._position(ctx)
        if position is None:
            # No baseline: not read, not guessed. The bootstrap command writes one.
            outcome.status = STATUS_FAILED
            outcome.blockage = BASELINE_MISSING
            outcome.error_summary = (
                f"{spec.table}: no baseline. Run `python -m app.jobs.servicenow_feed --bootstrap` "
                "to say where this feed's coverage starts; it is not read until then."
            )
            logger.warning(
                "servicenow_feed_baseline_missing",
                extra={"component": "servicenow_feed", "sn_table": spec.table},
            )
            return outcome

        if ctx.honour_cadence and not self._due(ctx):
            # Its week has not passed: nothing is asked, and the position stays where it is.
            outcome.status = STATUS_SKIPPED
            outcome.blockage = NOT_DUE
            return outcome

        decision = self._quiet_decision(ctx, position)
        if decision is not None:
            outcome.detail["decision"] = decision.reason
            if decision.skip:
                # The table this one hangs on gave no output: nothing is asked, no claim is spent
                # and the position stays - the next read that is sent asks for the whole gap.
                outcome.status = STATUS_SKIPPED
                outcome.blockage = QUIET_DEPENDENT
                return outcome

        claim = ctx.claim(spec.table)
        if claim is not None and not claim.granted:
            outcome.status = STATUS_SKIPPED
            outcome.blockage = SLOT_CLAIMED
            outcome.error_summary = (
                f"{spec.table}: already requested in the slot starting {claim.slot.start}"
            )
            return outcome

        outcome.position_before = position
        outcome.window_from = position.updated_at
        # Read from a little before the position: a row that became visible late, at or before it,
        # is behind the position the moment it appears (see watermark.resolve_read_cursor).
        read = watermark.resolve_read_cursor(position, int(ctx.overlap.total_seconds()))
        query = build_single_query(spec.date_field, read, ctx.window_to, scope=spec.condition)
        outcome.run_id = self._open_run(ctx, outcome, query)
        before = ctx.attempts(spec.table)

        try:
            try:
                page = ctx.client.get_records_envelope(
                    spec.table,
                    query=query,
                    fields=spec.requested,
                    limit=None,
                    display_value="false",
                )
            finally:
                outcome.requests = ctx.attempts(spec.table) - before
            records = page.rows
            outcome.received = len(records)
            refuse_incomplete(spec.table, page, ctx.limit, require_total=ctx.require_total)
            self._refuse_unasked(records)
            rows, ends_at = self._window_rows(records, position, read)
            sealed = self._seal(ctx, ends_at, position)
            outcome.written = self._commit(ctx, outcome, rows, sealed)
            outcome.position_after = sealed
        except GLOBAL_FAILURES as exc:
            aborted = global_failure(outcome, exc)
            self._close_run(ctx, outcome, STATUS_FAILED)
            ctx.settle(spec.table, claim, ok=False, run_id=outcome.run_id)
            raise aborted from exc
        except CapabilityMissing as exc:
            # The instance answered with rows the request did not ask for: it did not apply the
            # condition. Nothing was written and the position did not move.
            outcome.status = STATUS_FAILED
            outcome.blockage = CAPABILITY_MISSING
            outcome.error_summary = str(exc)
            self._close_run(ctx, outcome, STATUS_FAILED)
            ctx.settle(spec.table, claim, ok=False, run_id=outcome.run_id)
            logger.error(
                "servicenow_feed_table_capability_missing",
                extra={
                    "component": "servicenow_feed",
                    "sn_table": spec.table,
                    "error": outcome.error_summary,
                },
            )
            return outcome
        except CutOff as exc:
            outcome.status = STATUS_FAILED
            outcome.blockage = exc.blockage
            outcome.error_summary = str(exc)
            self._close_run(ctx, outcome, STATUS_FAILED)
            ctx.settle(spec.table, claim, ok=False, run_id=outcome.run_id)
            logger.error(
                "servicenow_feed_table_blocked",
                extra={
                    "component": "servicenow_feed",
                    "sn_table": spec.table,
                    "blockage": exc.blockage,
                    "reason": exc.reason,
                    "page_limit": ctx.limit,
                    "records_received": outcome.received,
                },
            )
            return outcome
        except (ServiceNowError, ValueError, SQLAlchemyError) as exc:
            # One table's failure (a missing table, a payload that is not the shape asked for, a
            # database error while writing it - which rolled back the rows and the position): the
            # position stays, the other tables carry on, and the next round asks again.
            table_failure(outcome, exc)
            self._close_run(ctx, outcome, STATUS_FAILED)
            ctx.settle(spec.table, claim, ok=False, run_id=outcome.run_id)
            logger.error(
                "servicenow_feed_table_failed",
                extra={
                    "component": "servicenow_feed",
                    "sn_table": spec.table,
                    "error": outcome.error_summary,
                },
            )
            return outcome

        ctx.settle(spec.table, claim, ok=True, run_id=outcome.run_id)
        logger.info(
            "servicenow_feed_table_completed",
            extra={
                "component": "servicenow_feed",
                "sn_table": spec.table,
                "run_id": outcome.run_id,
                "http_requests": outcome.requests,
                "records_received": outcome.received,
                "records_written": outcome.written,
                "window_from": outcome.window_from.isoformat() if outcome.window_from else None,
                "window_to": ctx.window_to.isoformat(),
                "page_limit": ctx.limit,
            },
        )
        return outcome

    # -- what a plan with a parent table or its own sink changes -----------------

    def _quiet_decision(self, ctx: RoundContext, position: SyncCursor) -> quiet.Decision | None:
        """Whether the read waits for a table it hangs on. None: this feed hangs on nothing."""
        return None

    def _prepare(self, record: dict[str, Any], sys_id: str) -> dict[str, Any]:
        """What one answer record becomes before it is written: a row of the staging area."""
        return {**staged_row(self._spec, record), "sys_id": sys_id}

    def _store(
        self,
        session: Session,
        ctx: RoundContext,
        outcome: PlanTableResult,
        rows: list[dict[str, Any]],
    ) -> int:
        """Write the prepared rows in the round's transaction; how many were written."""
        upsert_staged(session, rows, run_id=outcome.run_id)
        return len(rows)

    # -- reading the answer ------------------------------------------------------

    def _refuse_unasked(self, records: Sequence[dict[str, Any]]) -> None:
        """Refuse an answer that holds rows the scope should have kept out."""
        spec = self._spec
        if spec.unexpected_of is None:
            return
        stray = spec.unexpected_of(records)
        if stray:
            raise CapabilityMissing(
                f"{spec.table}: the answer holds rows of {len(stray)} definition(s) the request "
                "did not ask for - the instance did not apply the condition; nothing was written"
            )

    def _window_rows(
        self, records: Sequence[dict[str, Any]], position: SyncCursor, read: SyncCursor
    ) -> tuple[list[dict[str, Any]], SyncCursor]:
        """The rows the window read, ready to write, and where the position ends.

        The boundary is decided again locally on what arrived: an answer can be broader than
        asked for, and a row before where the read began is not part of it. A row between where the
        read began (the overlap) and the position was read before; it is written again - the
        upsert absorbs it - and it does not move the position, which never goes backwards.
        """
        spec = self._spec
        rows: list[dict[str, Any]] = []
        ends = position
        for record in records:
            moment, sys_id = cursor_of(record, spec.date_field)
            if not read.precedes(moment, sys_id):
                continue
            ends = ends.advanced_to(moment, sys_id)
            rows.append(self._prepare(record, sys_id))
        if records and not rows:
            raise ServiceNowSchemaMismatchError(
                f"{spec.table}: the source returned {len(records)} row(s) at or before the "
                "requested position, so the feed cannot make progress"
            )
        return rows, ends

    @staticmethod
    def _seal(ctx: RoundContext, ends: SyncCursor, position: SyncCursor) -> SyncCursor:
        """The position to write down: the last row read, sealed below the open seconds.

        An empty, complete answer moves the position to the newest closed second of the window,
        which is what the source has said nothing was written into. It is never ``window_to``
        itself: that second may still gain rows.
        """
        closed = closed_through(ctx.window_to, ctx.skew)
        if ends == position:
            if closed > position.updated_at:
                return SyncCursor(updated_at=closed, sys_id=None)
            return position
        return ends.sealed_below(closed)

    # -- persistence -------------------------------------------------------------

    def _due(self, ctx: RoundContext) -> bool:
        """Whether the table's turn has come: it is read every round unless the registry says
        ``refresh_every_hours`` - then once that long after its last successful read (ten minutes
        of slack: a round reads the clock when it begins). Never read: due."""
        every = registry.refresh_every_hours(self.table)
        if every is None:
            return True
        with ctx.session_factory() as session:
            last = session.execute(
                select(SyncRun.finished_at)
                .where(
                    SyncRun.run_type == RUN_TYPE_FEED,
                    SyncRun.source_table == self.table,
                    SyncRun.status == STATUS_SUCCEEDED,
                    SyncRun.finished_at.is_not(None),
                )
                .order_by(SyncRun.finished_at.desc())
                .limit(1)
            ).scalar_one_or_none()
        if last is None:
            return True
        return ctx.clock() - last >= timedelta(hours=every) - timedelta(minutes=10)

    def _position(self, ctx: RoundContext) -> SyncCursor | None:
        with ctx.session_factory() as session:
            baseline = session.get(ServiceNowFeedBaseline, self.table)
            if baseline is None:
                return None
            try:
                return watermark.require_cursor(
                    session, source_table=self.table, source_name=ctx.source_name
                )
            except watermark.SyncWatermarkMissingError:
                return None

    def _open_run(self, ctx: RoundContext, outcome: PlanTableResult, query: str) -> int:
        spec = self._spec
        with ctx.session_factory() as session:
            run = audit.start_run(
                session,
                run_type=RUN_TYPE_FEED,
                source_table=spec.table,
                watermark_from=outcome.window_from,
                watermark_to=outcome.window_to,
                metadata={
                    "feed": spec.table,
                    "date_field": spec.date_field,
                    "consumers": list(spec.consumers),
                    "page_limit": ctx.limit,
                    "strict_single_request": True,
                    "window_from": outcome.window_from.isoformat() if outcome.window_from else None,
                    "window_to": outcome.window_to.isoformat() if outcome.window_to else None,
                    "query_shape": _shape(query),
                },
            )
            session.commit()
            return run.id

    @staticmethod
    def _close_run(ctx: RoundContext, outcome: PlanTableResult, status: str) -> None:
        with ctx.session_factory() as session:
            run = session.execute(select(SyncRun).where(SyncRun.id == outcome.run_id)).scalar_one()
            run.extra = {
                **(run.extra or {}),
                "http_requests": outcome.requests,
                "records_received": outcome.received,
                "blockage": outcome.blockage,
                "position_before": cursor_text(outcome.position_before),
                "position_after": cursor_text(outcome.position_after),
                **outcome.detail,
            }
            audit.update_run_counts(run, seen=outcome.received)
            audit.finish_run(run, status, error_summary=outcome.error_summary)
            session.commit()

    def _commit(
        self,
        ctx: RoundContext,
        outcome: PlanTableResult,
        rows: list[dict[str, Any]],
        sealed: SyncCursor,
    ) -> int:
        """The rows, the position and the run record, in one transaction.

        A failure anywhere in it leaves none of the three: the position does not describe rows
        that are not there, and the rows are read again next round.
        """
        with ctx.session_factory() as session, session.begin():
            written = self._store(session, ctx, outcome, rows)
            watermark.set_cursor(
                session,
                source_table=self.table,
                cursor=sealed,
                run_id=outcome.run_id,
                source_name=ctx.source_name,
            )
            run = session.execute(select(SyncRun).where(SyncRun.id == outcome.run_id)).scalar_one()
            outcome.position_after = sealed
            run.extra = {
                **(run.extra or {}),
                "http_requests": outcome.requests,
                "records_received": outcome.received,
                "blockage": None,
                "position_before": cursor_text(outcome.position_before),
                "position_after": cursor_text(sealed),
                # What a plan with its own sink counted (nothing for a staged feed).
                **outcome.detail,
            }
            audit.update_run_counts(run, seen=outcome.received, inserted=written)
            audit.finish_run(run, STATUS_SUCCEEDED)
        return written


# --- baselines --------------------------------------------------------------------------------


def bootstrap(
    session_factory: sessionmaker[Session],
    table: str,
    *,
    since: datetime | None,
    now: datetime | None = None,
    clock_skew_seconds: int = 1,
    note: str | None = None,
    covered_from: datetime | None = None,
) -> ServiceNowFeedBaseline:
    """Say where a plan's coverage starts. Writes no row of data and makes no request.

    ``since=None`` is ``from_now``: history is deliberately not covered, and what predates the
    baseline stays unresolved for the local jobs. A date is ``since``: the first round reads from
    it, in its one request, and the table is blocked if that is more than one answer holds.
    Refuses to move a baseline that exists - a baseline is not edited after rows were read.
    A plan with two logical positions (the request variables) gets both set to the same start.

    ``covered_from`` is for a table somebody already read before the first round: the general sync
    loaded every row created since the window's lower end, so the table's *coverage* begins there
    while its *position* (the cursor, where the hourly round reads from) is ``since``. Without it
    the coverage began at the hand-over and every ticket opened before it was called "not looked
    at" for ever (2026-11-19: ``incident_sla_checks`` stayed empty after a first sync).
    """
    if table not in baseline_tables():
        raise KeyError(table)  # a table that is not a plan has no baseline
    moment = (now or utc_now()).astimezone(UTC).replace(microsecond=0)
    if since is None:
        start = closed_through(moment, timedelta(seconds=clock_skew_seconds))
        mode = MODE_FROM_NOW
    else:
        if since.tzinfo is None:
            raise ValueError("a baseline must be a timezone-aware time")
        start = since.astimezone(UTC).replace(microsecond=0)
        mode = MODE_SINCE
    with session_factory() as session, session.begin():
        existing = session.get(ServiceNowFeedBaseline, table)
        if existing is not None:
            raise ValueError(
                f"{table} already has a baseline ({existing.mode}, "
                f"{existing.baseline_at.isoformat()}); it is not moved once rows were read "
                "against it"
            )
        covers = start
        if covered_from is not None and since is not None:
            if covered_from.tzinfo is None:
                raise ValueError("a baseline must be a timezone-aware time")
            covers = min(start, covered_from.astimezone(UTC).replace(microsecond=0))
        baseline = ServiceNowFeedBaseline(
            source_table=table, baseline_at=covers, mode=mode, note=note
        )
        session.add(baseline)
        for cursor_table in PLAN_CURSOR_TABLES.get(table, (table,)):
            watermark.set_cursor(
                session,
                source_table=cursor_table,
                cursor=SyncCursor(updated_at=start, sys_id=None),
                source_name=FEED_SOURCE,
            )
        session.flush()
        session.expunge(baseline)
    return baseline


def baselines(session: Session) -> dict[str, ServiceNowFeedBaseline]:
    return {
        row.source_table: row for row in session.execute(select(ServiceNowFeedBaseline)).scalars()
    }


__all__ = [
    "BASELINE_MISSING",
    "BLOCKED_CAPACITY",
    "DISABLED",
    "ALL_FEEDS",
    "FEEDS",
    "FEED_LOCK_KEY",
    "FEED_SOURCE",
    "FEED_TABLES",
    "SERVICE_FEEDS",
    "KIND_DIMENSION",
    "KIND_EVENT",
    "MODE_FROM_NOW",
    "MODE_SINCE",
    "PLAN_CURSOR_TABLES",
    "REASON_FEED_FAILED",
    "REASON_FORBIDDEN",
    "REASON_UNAVAILABLE",
    "SLOT_CLAIMED",
    "STATUS_ALREADY_RUNNING",
    "STATUS_IDLE",
    "Aborted",
    "FeedPlan",
    "FeedRunResult",
    "FeedSpec",
    "FeedSyncService",
    "FeedTableResult",
    "Plan",
    "RoundContext",
    "staged_row",
    "upsert_staged",
    "baseline_tables",
    "baselines",
    "bootstrap",
    "cursor_text",
    "feed_by_table",
    "feeds_for",
    "global_failure",
    "table_failure",
]
