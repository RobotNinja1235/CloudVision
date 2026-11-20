"""The first load of a ServiceNow table, kept apart from the hourly delta.

The delta reads what changed since a position. It never reads what was there before it, so a
database that starts at "now" holds nothing older - and "no old requests" cannot be concluded from a
new database. The first load is a different job: it reads the whole of a chosen scope, however old,
and that costs far more requests than one per hour. This module is that job's engine.

**Three ways in, one state machine.** An operator chooses how the baseline arrives:

``offline_import``
    A snapshot exported inside the closed network (JSON files of Table API rows, and a manifest) is
    loaded from disk. CloudVision sends nothing to ServiceNow; what must be proven is that the
    export is whole (the manifest's counts and checksums) and when it was taken.
``staged_api``
    One request per table per hourly slot, inside the ordinary budget: each *batch* reads up to
    ``page_limit`` rows after the last row it read, up to the moment the load began. It is slow by
    design - ``ceil(rows / page_limit)`` slots for a table - and exceeds nothing.
``api_exception``
    The same batches without the budget, for an operator who has been given an explicit exception
    (a ceiling on batches and rows). Every request is recorded as unbudgeted.

**Why batches are keyset, not offset.** A table that is being edited while it is read shifts under
an offset: a row updated mid-load leaves the window, the rows behind it move up one place, and
the one the page boundary skips is never read - and, being unchanged, is never picked up by the
delta either. A batch therefore continues *after the last row it read* (``sys_updated_on``,
``sys_id``), exactly the position the delta keeps, so the order of the table cannot move under it.

**The hand-over.** A load reads up to its anchor ``T0`` (the moment it began, or the moment a
snapshot was taken). The delta's position is then placed *at the anchor*, not at the end of the
load: whatever changed after ``T0`` - including rows already loaded and changed again - is what the
delta reads next. If that gap is larger than one request holds, the delta says so
(``blocked_capacity``) and a further pass of the same engine carries the catch-up in batches; the
planner says in advance whether the table can converge at all (changes per slot against the page
limit).

**What it will not do.** It does not reset a position, delete a row, read a second table's rows, or
call a load verified because it finished: ``VERIFIED`` needs a delta round that has read the window
since the anchor completely, and a load with rows it could not take is not verified without being
told to accept them.
"""

from __future__ import annotations

import hashlib
import json
import math
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.orm import Session, sessionmaker

from app.core.logging import get_logger
from app.db.base import Base
from app.db.upsert import EMPTY_COUNTS
from app.models.servicenow_bootstrap import (
    BOOTSTRAP_STRATEGIES,
    STATE_BASELINE_LOADED,
    STATE_BLOCKED,
    STATE_CATCHING_UP,
    STATE_NOT_STARTED,
    STATE_PAUSED,
    STATE_PLANNED,
    STATE_RUNNING,
    STATE_VERIFIED,
    STRATEGY_API_EXCEPTION,
    STRATEGY_OFFLINE_IMPORT,
    STRATEGY_STAGED_API,
    ServiceNowBootstrap,
)
from app.models.sync import SyncRun
from app.services.servicenow.conversion import (
    ServiceNowRecordConversionError,
    convert_record,
    parse_servicenow_datetime,
)
from app.services.servicenow.datasets import display_value_mode, requested_fields
from app.services.servicenow.exceptions import ServiceNowError
from app.services.servicenow.importer import (
    REQUIRED_RESPONSE_FIELDS,
    InitialServiceNowImporter,
    get_importable_source_columns,
)
from app.services.servicenow.sanitizer import sanitize_message
from app.services.servicenow.source_schema import ResolvedServiceNowSchema, ResolvedTable
from app.services.sync import watermark
from app.services.sync.cursor import SyncCursor, build_single_query, cursor_of, source_value

logger = get_logger(__name__)

#: ``sync_state.source_name`` / claim ``source_name`` of the staged batches (attribution only: the
#: budget is the instance's table, shared with the delta).
BATCH_SOURCE = "servicenow_bootstrap"

#: The oldest instant a "whole table" scope reads from.
EPOCH = datetime(1970, 1, 2, tzinfo=UTC)

#: Rows of a failed conversion kept on the row, with why. More are counted, not listed.
MAX_FAILURES_KEPT = 200

#: Rows written per transaction when a file is loaded.
FILE_BATCH_ROWS = 500

OUTCOME_LOADED = "loaded"
OUTCOME_DONE = "done"
OUTCOME_SLOT_CLAIMED = "slot_claimed"
OUTCOME_BLOCKED = "blocked"


class BootstrapError(RuntimeError):
    """The load cannot do what was asked in the state it is in."""


class IllegalTransition(BootstrapError):
    pass


class ScopeChanged(BootstrapError):
    """A load that has begun is not silently given another scope."""


#: Where each state may go. ``RUNNING -> RUNNING`` is a batch; ``PLANNED -> PLANNED`` a re-plan.
TRANSITIONS: dict[str, frozenset[str]] = {
    STATE_NOT_STARTED: frozenset({STATE_PLANNED}),
    STATE_PLANNED: frozenset({STATE_PLANNED, STATE_RUNNING}),
    STATE_RUNNING: frozenset({STATE_RUNNING, STATE_PAUSED, STATE_BLOCKED, STATE_BASELINE_LOADED}),
    STATE_PAUSED: frozenset({STATE_RUNNING, STATE_PLANNED}),
    STATE_BLOCKED: frozenset({STATE_RUNNING, STATE_PLANNED}),
    STATE_BASELINE_LOADED: frozenset({STATE_CATCHING_UP, STATE_RUNNING}),
    STATE_CATCHING_UP: frozenset({STATE_VERIFIED, STATE_RUNNING, STATE_BLOCKED}),
    STATE_VERIFIED: frozenset({STATE_PLANNED}),
}


def can_transition(old: str, new: str) -> bool:
    return new in TRANSITIONS.get(old, frozenset())


def utc_now() -> datetime:
    return datetime.now(UTC)


def moment_of(value: Any) -> datetime | None:
    """An instant from what this module writes (ISO 8601) or from ServiceNow's own text form."""
    if value is None or value == "":
        return None
    if isinstance(value, datetime):
        return value if value.tzinfo else value.replace(tzinfo=UTC)
    text = str(value)
    try:
        parsed = datetime.fromisoformat(text)
    except ValueError:
        return parse_servicenow_datetime(text)
    return parsed if parsed.tzinfo else parsed.replace(tzinfo=UTC)


# --- the plan: what each way in costs ---------------------------------------------------------


def estimate(
    *,
    rows: int,
    page_limit: int,
    avg_row_bytes: int = 4096,
    interval_minutes: int = 60,
    changes_per_day: int | None = None,
    exception_requests_per_minute: int = 20,
    export_rows_per_file: int = 50_000,
) -> dict[str, Any]:
    """What loading ``rows`` rows would take by each way. An estimate, labelled as one.

    ``rows`` and ``changes_per_day`` are the operator's figures (a list view's count, an export's
    row count): nothing here asks the instance. The staged way is one batch per table per slot, so
    its duration is the number of batches times the slot; the exception way is bounded by the
    request rate the operator allows; the offline way sends nothing at all.
    """
    if rows < 0 or page_limit < 1 or interval_minutes < 1:
        raise ValueError("rows must be >= 0, page_limit >= 1 and interval_minutes >= 1")
    batches = math.ceil(rows / page_limit) if rows else 0
    staged_hours = batches * interval_minutes / 60
    plan: dict[str, Any] = {
        "kind": "estimate",
        "inputs": {
            "rows": rows,
            "page_limit": page_limit,
            "avg_row_bytes": avg_row_bytes,
            "interval_minutes": interval_minutes,
            "changes_per_day": changes_per_day,
        },
        "bytes": rows * avg_row_bytes,
        "strategies": {
            STRATEGY_OFFLINE_IMPORT: {
                "requests_to_servicenow": 0,
                "files": math.ceil(rows / export_rows_per_file) if rows else 0,
                "needs": [
                    "an export taken inside the network, with its row count and checksums",
                    "the moment the export was taken (the anchor)",
                ],
                "proves": "the export is whole (manifest counts and checksums) - not that the "
                "export tool saw everything the instance holds",
            },
            STRATEGY_STAGED_API: {
                "requests_to_servicenow": batches,
                "batches": batches,
                "hours": staged_hours,
                "days": round(staged_hours / 24, 2),
                "within_hourly_budget": True,
                "needs": ["nothing beyond the schedule's own budget"],
            },
            STRATEGY_API_EXCEPTION: {
                "requests_to_servicenow": batches,
                "batches": batches,
                "minutes": round(batches / max(exception_requests_per_minute, 1), 1),
                "within_hourly_budget": False,
                "needs": [
                    "an explicit exception from the owner, with ceilings on batches and rows",
                    f"a request rate of at most {exception_requests_per_minute} per minute",
                ],
            },
        },
    }
    if changes_per_day is not None:
        per_slot = changes_per_day * interval_minutes / 1440
        converges = per_slot < page_limit
        changed_during_staged = math.ceil(changes_per_day * staged_hours / 24)
        plan["catch_up"] = {
            "changes_per_slot": round(per_slot, 2),
            "converges_in_staged_mode": converges,
            "rows_changed_during_a_staged_load": changed_during_staged,
            "catch_up_batches": math.ceil(changed_during_staged / page_limit)
            if converges
            else None,
            "note": "a catch-up that outpaces what one batch holds per slot cannot converge "
            "inside the budget: it needs a larger page limit, the exception way, or an offline "
            "snapshot taken closer to the hand-over",
        }
    return plan


def fingerprint(
    *,
    table: str,
    date_field: str,
    windowed: bool,
    lower_bound: datetime | None,
    columns: Sequence[str],
    contract_version: int,
) -> str:
    """What a load is *of*: a changed scope is a different load."""
    body = json.dumps(
        {
            "table": table,
            "date_field": date_field,
            "windowed": windowed,
            "lower_bound": lower_bound.isoformat() if lower_bound else None,
            "columns": sorted(columns),
            "contract_version": contract_version,
        },
        sort_keys=True,
    )
    return hashlib.sha256(body.encode("utf-8")).hexdigest()


# --- the durable state -------------------------------------------------------------------------


@dataclass(frozen=True)
class LoadState:
    """A detached copy of one table's load, for the code that decides what to do next."""

    source_table: str
    state: str
    strategy: str | None
    scope_fingerprint: str
    lower_bound_at: datetime | None
    anchor_at: datetime | None
    continuation: dict[str, Any] | None
    pass_number: int
    expected_rows: int | None
    batches: int
    rows_received: int
    rows_written: int
    rows_failed: int
    blockage: str | None
    plan: dict[str, Any] = field(default_factory=dict)
    evidence: dict[str, Any] = field(default_factory=dict)

    @classmethod
    def of(cls, row: ServiceNowBootstrap) -> LoadState:
        return cls(
            source_table=row.source_table,
            state=row.state,
            strategy=row.strategy,
            scope_fingerprint=row.scope_fingerprint,
            lower_bound_at=row.lower_bound_at,
            anchor_at=row.anchor_at,
            continuation=dict(row.continuation) if row.continuation else None,
            pass_number=row.pass_number,
            expected_rows=row.expected_rows,
            batches=row.batches,
            rows_received=row.rows_received,
            rows_written=row.rows_written,
            rows_failed=row.rows_failed,
            blockage=row.blockage,
            plan=dict(row.plan or {}),
            evidence=dict(row.evidence or {}),
        )

    def cursor(self) -> SyncCursor:
        """Where the next batch continues from."""
        if self.continuation and "updated_at" in self.continuation:
            moment = moment_of(self.continuation["updated_at"])
            if moment is not None:
                return SyncCursor(moment, self.continuation.get("sys_id"))
        return SyncCursor(self.lower_bound_at or EPOCH, None)


class BootstrapService:
    """The state machine: every change of a load is one locked transaction."""

    def __init__(
        self,
        session_factory: sessionmaker[Session],
        *,
        instance: str,
        clock: Callable[[], datetime] = utc_now,
    ) -> None:
        self._session_factory = session_factory
        self._instance = instance
        self._clock = clock

    # -- reading -------------------------------------------------------------------------------

    def state(self, table: str) -> LoadState:
        with self._session_factory() as session:
            row = self._row(session, table)
            return LoadState.of(row) if row else self._absent(table)

    def all(self) -> list[LoadState]:
        with self._session_factory() as session:
            rows = session.execute(
                select(ServiceNowBootstrap)
                .where(ServiceNowBootstrap.source_instance == self._instance)
                .order_by(ServiceNowBootstrap.source_table)
            ).scalars()
            return [LoadState.of(row) for row in rows]

    def _absent(self, table: str) -> LoadState:
        return LoadState(
            source_table=table,
            state=STATE_NOT_STARTED,
            strategy=None,
            scope_fingerprint="",
            lower_bound_at=None,
            anchor_at=None,
            continuation=None,
            pass_number=1,
            expected_rows=None,
            batches=0,
            rows_received=0,
            rows_written=0,
            rows_failed=0,
            blockage=None,
        )

    def _row(
        self, session: Session, table: str, *, lock: bool = False
    ) -> ServiceNowBootstrap | None:
        statement = select(ServiceNowBootstrap).where(
            ServiceNowBootstrap.source_instance == self._instance,
            ServiceNowBootstrap.source_table == table,
        )
        if lock:
            statement = statement.with_for_update()
        return session.execute(statement).scalar_one_or_none()

    def _require(self, session: Session, table: str, *allowed: str) -> ServiceNowBootstrap:
        row = self._row(session, table, lock=True)
        if row is None:
            raise BootstrapError(f"{table}: no load has been planned")
        if allowed and row.state not in allowed:
            raise BootstrapError(
                f"{table}: the load is {row.state}; this needs {' or '.join(allowed)}"
            )
        return row

    @staticmethod
    def _move(row: ServiceNowBootstrap, new: str, now: datetime) -> None:
        if not can_transition(row.state, new):
            raise IllegalTransition(f"{row.source_table}: {row.state} cannot become {new}")
        row.state = new
        row.updated_at = now

    # -- planning ------------------------------------------------------------------------------

    def plan(
        self,
        *,
        table: str,
        scope_fingerprint: str,
        columns: Sequence[str],
        lower_bound: datetime | None,
        strategy: str,
        plan: Mapping[str, Any],
        contract_version: int = 1,
        note: str | None = None,
    ) -> LoadState:
        if strategy not in BOOTSTRAP_STRATEGIES:
            raise BootstrapError(f"unknown strategy {strategy!r}")
        now = self._clock()
        with self._session_factory() as session, session.begin():
            row = self._row(session, table, lock=True)
            if row is None:
                row = ServiceNowBootstrap(
                    source_instance=self._instance,
                    source_table=table,
                    state=STATE_NOT_STARTED,
                    scope_fingerprint=scope_fingerprint,
                )
                session.add(row)
                session.flush()
            elif row.state not in (STATE_NOT_STARTED, STATE_PLANNED, STATE_PAUSED, STATE_BLOCKED):
                if row.scope_fingerprint != scope_fingerprint:
                    raise ScopeChanged(
                        f"{table}: the load is {row.state}; its scope cannot be changed. "
                        "Pause it and plan again, or leave it."
                    )
            if row.state in (STATE_PAUSED, STATE_BLOCKED) and row.scope_fingerprint != (
                scope_fingerprint
            ):
                # A new scope is a new plan: what was read under the old one is kept in the
                # mirror (nothing is deleted) but the continuation cannot be reused.
                row.continuation = None
                row.anchor_at = None
                row.batches = row.rows_received = row.rows_written = row.rows_failed = 0
                row.failures = []
            self._move(row, STATE_PLANNED, now)
            row.strategy = strategy
            row.scope_fingerprint = scope_fingerprint
            row.contract_version = contract_version
            row.field_projection = sorted(columns)
            row.lower_bound_at = lower_bound
            row.plan = dict(plan)
            row.note = note
            row.blockage = None
            return LoadState.of(row)

    def start(self, table: str, *, anchor: datetime | None = None) -> LoadState:
        """PLANNED -> RUNNING: the pass begins, and its moment is its upper bound."""
        now = self._clock()
        with self._session_factory() as session, session.begin():
            row = self._require(session, table, STATE_PLANNED)
            self._move(row, STATE_RUNNING, now)
            row.anchor_at = (anchor or now).replace(microsecond=0)
            row.started_at = row.started_at or now
            row.continuation = None
            return LoadState.of(row)

    def pause(self, table: str, note: str | None = None) -> LoadState:
        with self._session_factory() as session, session.begin():
            row = self._require(session, table, STATE_RUNNING)
            self._move(row, STATE_PAUSED, self._clock())
            row.note = note or row.note
            return LoadState.of(row)

    def resume(self, table: str) -> LoadState:
        with self._session_factory() as session, session.begin():
            row = self._require(session, table, STATE_PAUSED, STATE_BLOCKED)
            self._move(row, STATE_RUNNING, self._clock())
            row.blockage = None
            return LoadState.of(row)

    def block(self, table: str, reason: str) -> LoadState:
        with self._session_factory() as session, session.begin():
            row = self._require(session, table, STATE_RUNNING, STATE_CATCHING_UP)
            self._move(row, STATE_BLOCKED, self._clock())
            row.blockage = reason[:1000]
            return LoadState.of(row)

    def record_batch(
        self,
        table: str,
        *,
        received: int,
        written: int,
        failed: Sequence[Mapping[str, Any]],
        bytes_received: int,
        continuation: Mapping[str, Any] | None,
        expected_rows: int | None,
        done: bool,
    ) -> LoadState:
        """A batch happened: counters, the position, and - when it was the last - the pass's end."""
        now = self._clock()
        with self._session_factory() as session, session.begin():
            row = self._require(session, table, STATE_RUNNING)
            row.batches += 1
            row.rows_received += received
            row.rows_written += written
            row.rows_failed += len(failed)
            row.bytes_received += bytes_received
            if failed:
                kept = list(row.failures or [])
                room = MAX_FAILURES_KEPT - len(kept)
                row.failures = kept + [dict(item) for item in failed][: max(room, 0)]
            if continuation is not None:
                row.continuation = dict(continuation)
            if row.expected_rows is None and expected_rows is not None and row.batches == 1:
                row.expected_rows = expected_rows
            self._move(row, STATE_BASELINE_LOADED if done else STATE_RUNNING, now)
            if done:
                row.loaded_at = now
            return LoadState.of(row)

    def finish_import(
        self, table: str, *, anchor: datetime, expected_rows: int | None
    ) -> LoadState:
        """RUNNING -> BASELINE_LOADED for a snapshot: its anchor is the moment it was taken."""
        now = self._clock()
        with self._session_factory() as session, session.begin():
            row = self._require(session, table, STATE_RUNNING)
            self._move(row, STATE_BASELINE_LOADED, now)
            row.anchor_at = anchor
            row.expected_rows = expected_rows
            row.loaded_at = now
            return LoadState.of(row)

    # -- the hand-over -------------------------------------------------------------------------

    def hand_over(self, table: str) -> LoadState:
        """BASELINE_LOADED -> CATCHING_UP: the delta's position goes to the anchor.

        Never to the end of the load, and never backwards: a position already past the anchor (a
        delta that has been running) stays where it is.
        """
        now = self._clock()
        with self._session_factory() as session, session.begin():
            row = self._require(session, table, STATE_BASELINE_LOADED)
            if row.anchor_at is None:
                raise BootstrapError(f"{table}: the load has no anchor to hand over at")
            if row.rows_failed:
                raise BootstrapError(
                    f"{table}: {row.rows_failed} row(s) could not be loaded (see the failures); "
                    "look at them before handing over"
                )
            watermark.set_cursor(
                session,
                source_table=table,
                cursor=SyncCursor(row.anchor_at, None),
            )
            self._move(row, STATE_CATCHING_UP, now)
            row.evidence = {
                **(row.evidence or {}),
                "handed_over_at": now.isoformat(),
                "delta_position": row.anchor_at.isoformat(),
            }
            return LoadState.of(row)

    def verify(self, table: str, *, accept_failures: bool = False) -> LoadState:
        """CATCHING_UP -> VERIFIED, with the evidence that earns it.

        What is checked: the delta's position is at or past the anchor; a delta round after the
        hand-over completed and read a window that reaches the anchor; and nothing the load could
        not take is outstanding (unless the operator accepts it, and it is then said).
        """
        now = self._clock()
        with self._session_factory() as session, session.begin():
            row = self._require(session, table, STATE_CATCHING_UP)
            handed = moment_of((row.evidence or {}).get("handed_over_at"))
            anchor = row.anchor_at
            problems: list[str] = []
            try:
                position = watermark.require_cursor(session, source_table=table)
            except watermark.SyncWatermarkMissingError:
                position = None
            if position is None or anchor is None or position.updated_at < anchor:
                problems.append("the delta's position is not at the anchor yet")
            delta = (
                session.execute(
                    select(SyncRun)
                    .where(
                        SyncRun.source_table == table,
                        SyncRun.run_type == "incremental_sync",
                        SyncRun.status == "succeeded",
                        SyncRun.started_at >= (handed or now),
                        SyncRun.watermark_to >= anchor,
                    )
                    .order_by(SyncRun.id.desc())
                    .limit(1)
                ).scalar_one_or_none()
                if anchor is not None
                else None
            )
            if delta is None:
                problems.append(
                    "no delta round has completed since the hand-over over a window that reaches "
                    "the anchor"
                )
            if row.rows_failed and not accept_failures:
                problems.append(
                    f"{row.rows_failed} row(s) could not be loaded and are not accepted"
                )
            mirror = Base.metadata.tables.get(table)
            local_rows = (
                session.execute(select(func.count()).select_from(mirror)).scalar_one()
                if mirror is not None
                else None
            )
            evidence = {
                **(row.evidence or {}),
                "checked_at": now.isoformat(),
                "delta_run_id": delta.id if delta is not None else None,
                "delta_position": position.updated_at.isoformat() if position else None,
                "local_rows": local_rows,
                "expected_rows_at_first_batch": row.expected_rows,
                "rows_received": row.rows_received,
                "rows_written": row.rows_written,
                "rows_failed": row.rows_failed,
                "failures_accepted": bool(row.rows_failed and accept_failures),
                "shortfall_note": (
                    "rows received can be fewer than the first count: a row edited after the "
                    "anchor left the window and is read by the delta, not by this pass"
                ),
            }
            row.evidence = evidence
            if problems:
                row.blockage = "; ".join(problems)
                raise BootstrapError(f"{table}: not verified - {row.blockage}")
            row.blockage = None
            self._move(row, STATE_VERIFIED, now)
            row.verified_at = now
            return LoadState.of(row)

    def new_pass(self, table: str, *, anchor: datetime | None = None) -> LoadState:
        """A further pass for a catch-up the delta cannot carry in one request.

        The pass reads from the delta's own position (reached back by nothing: the position is the
        authority) up to a new anchor, in the same batches.
        """
        now = self._clock()
        with self._session_factory() as session, session.begin():
            row = self._require(session, table, STATE_BASELINE_LOADED, STATE_CATCHING_UP)
            try:
                position = watermark.require_cursor(session, source_table=table)
            except watermark.SyncWatermarkMissingError as exc:
                raise BootstrapError(
                    f"{table}: there is no delta position to continue from"
                ) from exc
            self._move(row, STATE_RUNNING, now)
            row.pass_number += 1
            row.anchor_at = (anchor or now).replace(microsecond=0)
            row.lower_bound_at = position.updated_at
            row.continuation = (
                {"updated_at": position.updated_at.isoformat(), "sys_id": position.sys_id}
                if position.sys_id
                else None
            )
            row.expected_rows = None
            row.batches = 0
            return LoadState.of(row)


# --- batches ------------------------------------------------------------------------------------


@dataclass
class BatchOutcome:
    table: str
    status: str
    rows: int = 0
    written: int = 0
    failed: int = 0
    remaining: int | None = None
    state: str = STATE_RUNNING
    blockage: str | None = None
    requests: int = 0


def _resolved(schema: ResolvedServiceNowSchema, table: str) -> ResolvedTable:
    for resolved in schema.tables.values():
        if resolved.internal_name == table:
            return resolved
    raise BootstrapError(f"{table}: not a mirrored table of this deployment")


def scope_of(
    schema: ResolvedServiceNowSchema,
    table: str,
    lower_bound: datetime | None,
    contract_version: int,
) -> tuple[ResolvedTable, list[str], str]:
    """The table, the columns a load of it writes, and the fingerprint of that scope."""
    resolved = _resolved(schema, table)
    columns = sorted(get_importable_source_columns(table))
    return (
        resolved,
        columns,
        fingerprint(
            table=table,
            date_field=resolved.baseline_date_field,
            windowed=resolved.windowed_baseline,
            lower_bound=lower_bound,
            columns=columns,
            contract_version=contract_version,
        ),
    )


def _good_and_failed(
    importer: InitialServiceNowImporter, resolved: ResolvedTable, rows: Sequence[dict[str, Any]]
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """Rows that convert, and - kept apart, with why - rows that do not."""
    types = importer.column_types(resolved)
    good: list[dict[str, Any]] = []
    failed: list[dict[str, Any]] = []
    for record in rows:
        try:
            convert_record(resolved.internal_name, record, types)
        except (ServiceNowRecordConversionError, ValueError, TypeError) as exc:
            failed.append(
                {
                    "sys_id": str(source_value(record.get("sys_id")) or "?"),
                    "reason": sanitize_message(exc)[:200],
                }
            )
        else:
            good.append(record)
    return good, failed


class StagedLoader:
    """Reads a table's first load, one batch per call, and writes it through the importer's path."""

    def __init__(
        self,
        service: BootstrapService,
        client: Any,
        importer: InitialServiceNowImporter,
        schema: ResolvedServiceNowSchema,
        *,
        page_limit: int,
        budget: Any | None = None,
    ) -> None:
        self._service = service
        self._client = client
        self._importer = importer
        self._schema = schema
        self._page_limit = page_limit
        self._budget = budget

    def run_batch(self, table: str) -> BatchOutcome:
        state = self._service.state(table)
        if state.state != STATE_RUNNING or state.anchor_at is None:
            raise BootstrapError(f"{table}: the load is {state.state}; a batch needs RUNNING")
        resolved = _resolved(self._schema, table)
        date_field = resolved.baseline_date_field
        query = build_single_query(date_field, state.cursor(), state.anchor_at)
        claim = (
            self._budget.claim(table, source_name=BATCH_SOURCE)
            if self._budget is not None
            else None
        )
        if claim is not None and not claim.granted:
            return BatchOutcome(table, OUTCOME_SLOT_CLAIMED, state=state.state)
        columns = list(get_importable_source_columns(table))
        try:
            page = self._client.get_records_envelope(
                table,
                query=query,
                fields=requested_fields(table, columns),
                limit=self._page_limit,
                display_value=display_value_mode(table),
            )
            self._check_shape(table, page.rows)
        except (ServiceNowError, BootstrapError) as exc:
            self._settle(table, claim, ok=False)
            loaded = self._service.block(table, sanitize_message(exc))
            return BatchOutcome(
                table, OUTCOME_BLOCKED, state=loaded.state, blockage=loaded.blockage, requests=1
            )
        rows = page.rows
        good, failed = _good_and_failed(self._importer, resolved, rows)
        counts = self._importer.write_page(resolved, good) if good else EMPTY_COUNTS
        continuation = None
        if rows:
            moment, sys_id = cursor_of(rows[-1], date_field)
            continuation = {"updated_at": moment.isoformat(), "sys_id": sys_id}
        remaining = None if page.total is None else max(page.total - len(rows), 0)
        done = len(rows) < self._page_limit or remaining == 0
        loaded = self._service.record_batch(
            table,
            received=len(rows),
            written=counts.inserted + counts.updated + counts.unchanged,
            failed=failed,
            bytes_received=len(json.dumps(rows, default=str)),
            continuation=continuation,
            expected_rows=page.total,
            done=done,
        )
        self._settle(table, claim, ok=True)
        return BatchOutcome(
            table,
            OUTCOME_DONE if done else OUTCOME_LOADED,
            rows=len(rows),
            written=counts.inserted + counts.updated + counts.unchanged,
            failed=len(failed),
            remaining=remaining,
            state=loaded.state,
            requests=1,
        )

    @staticmethod
    def _check_shape(table: str, rows: Sequence[Mapping[str, Any]]) -> None:
        for record in rows:
            missing = [name for name in REQUIRED_RESPONSE_FIELDS if name not in record]
            if missing:
                raise BootstrapError(
                    f"{table}: the answer lacks {', '.join(missing)}; the source schema may have "
                    "moved. Nothing was written."
                )

    def _settle(self, table: str, claim: Any, *, ok: bool) -> None:
        if self._budget is None or claim is None or not claim.granted:
            return
        from app.models.servicenow_plans import CLAIM_COMPLETED, CLAIM_FAILED

        self._budget.finish(
            table,
            CLAIM_COMPLETED if ok else CLAIM_FAILED,
            slot=claim.slot,
            run_id=None,
            source_name=BATCH_SOURCE,
        )


# --- the offline way in -------------------------------------------------------------------------


@dataclass
class FileImportOutcome:
    table: str
    files: int = 0
    rows: int = 0
    written: int = 0
    failed: int = 0
    state: str = STATE_RUNNING
    blockage: str | None = None


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1 << 20), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _read_rows(path: Path) -> list[dict[str, Any]]:
    """Table API rows from a file: ``{"result": [...]}``, a bare list, or one JSON row per line."""
    raw = path.read_text(encoding="utf-8")
    if path.suffix.lower() == ".jsonl":
        return [json.loads(line) for line in raw.splitlines() if line.strip()]
    body = json.loads(raw)
    if isinstance(body, dict) and "result" in body:
        body = body["result"]
    if not isinstance(body, list):
        raise BootstrapError(f"{path.name}: expected a list of rows or a {{'result': [...]}}")
    return body


def import_directory(
    service: BootstrapService,
    importer: InitialServiceNowImporter,
    schema: ResolvedServiceNowSchema,
    table: str,
    directory: Path,
    *,
    exported_at: datetime | None = None,
    batch_rows: int = FILE_BATCH_ROWS,
) -> FileImportOutcome:
    """Load an export from disk, resumably, and prove it is whole.

    The directory holds ``*.json`` / ``*.jsonl`` files of rows and, ideally, ``manifest.json``::

        {"table": "incident", "exported_at": "2026-10-20T09:00:00+00:00", "row_count": 120345,
         "files": [{"name": "incident-0001.json", "rows": 50000, "sha256": "..."}]}

    With a manifest the files' checksums and row counts are checked, and the total against
    ``row_count``; without one the operator must say when the export was taken (``exported_at``)
    and the load can show only that it read what was in the files. Resuming starts after the last
    batch that committed (``continuation``); a row written twice is the same row.
    """
    state = service.state(table)
    if state.state != STATE_RUNNING:
        raise BootstrapError(f"{table}: the load is {state.state}; a file import needs RUNNING")
    resolved = _resolved(schema, table)
    manifest_path = directory / "manifest.json"
    manifest: dict[str, Any] | None = None
    if manifest_path.is_file():
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
        if manifest.get("table") not in (None, table):
            raise BootstrapError(f"{table}: the manifest is of {manifest.get('table')!r}")
    declared = {item["name"]: item for item in (manifest or {}).get("files", [])}
    files = sorted(
        [
            path
            for path in directory.iterdir()
            if path.suffix.lower() in (".json", ".jsonl") and path.name != "manifest.json"
        ],
        key=lambda path: path.name,
    )
    outcome = FileImportOutcome(table=table)
    if not files:
        loaded = service.block(table, f"no export files found in {directory}")
        outcome.state, outcome.blockage = loaded.state, loaded.blockage
        return outcome
    moment = exported_at or moment_of((manifest or {}).get("exported_at"))
    if moment is None:
        loaded = service.block(
            table, "the moment the export was taken is unknown: pass exported_at or a manifest"
        )
        outcome.state, outcome.blockage = loaded.state, loaded.blockage
        return outcome
    problems: list[str] = []
    if manifest is not None:
        for path in files:
            item = declared.get(path.name)
            if item is None:
                problems.append(f"{path.name} is not in the manifest")
            elif item.get("sha256") and _sha256(path) != item["sha256"]:
                problems.append(f"{path.name}: checksum differs from the manifest")
        for name in declared:
            if not (directory / name).is_file():
                problems.append(f"{name} is in the manifest and missing")
    if problems:
        loaded = service.block(table, "; ".join(problems))
        outcome.state, outcome.blockage = loaded.state, loaded.blockage
        return outcome

    resume = state.continuation or {}
    start_file, start_row = int(resume.get("file", 0)), int(resume.get("row", 0))
    total_rows = 0
    for index, path in enumerate(files):
        rows = _read_rows(path)
        if manifest is not None and declared[path.name].get("rows") not in (None, len(rows)):
            loaded = service.block(
                table,
                f"{path.name}: {len(rows)} rows, the manifest says {declared[path.name]['rows']}",
            )
            outcome.state, outcome.blockage = loaded.state, loaded.blockage
            return outcome
        total_rows += len(rows)
        if index < start_file:
            continue
        outcome.files += 1
        offset = start_row if index == start_file else 0
        for begin in range(offset, len(rows), batch_rows):
            chunk = rows[begin : begin + batch_rows]
            good, failed = _good_and_failed(importer, resolved, chunk)
            counts = importer.write_page(resolved, good) if good else EMPTY_COUNTS
            written = counts.inserted + counts.updated + counts.unchanged
            last = begin + len(chunk) >= len(rows)
            next_position = (
                {"file": index + 1, "row": 0}
                if last
                else {"file": index, "row": begin + len(chunk)}
            )
            service.record_batch(
                table,
                received=len(chunk),
                written=written,
                failed=failed,
                bytes_received=len(json.dumps(chunk, default=str)),
                continuation=next_position,
                expected_rows=None,
                done=False,
            )
            outcome.rows += len(chunk)
            outcome.written += written
            outcome.failed += len(failed)
    expected = (manifest or {}).get("row_count")
    if expected is not None and int(expected) != total_rows:
        loaded = service.block(
            table, f"the files hold {total_rows} rows; the manifest says {expected}"
        )
        outcome.state, outcome.blockage = loaded.state, loaded.blockage
        return outcome
    finished = service.finish_import(table, anchor=moment, expected_rows=expected or total_rows)
    outcome.state = finished.state
    return outcome


__all__ = [
    "BATCH_SOURCE",
    "BatchOutcome",
    "BootstrapError",
    "BootstrapService",
    "EPOCH",
    "FileImportOutcome",
    "IllegalTransition",
    "LoadState",
    "OUTCOME_BLOCKED",
    "OUTCOME_DONE",
    "OUTCOME_LOADED",
    "OUTCOME_SLOT_CLAIMED",
    "ScopeChanged",
    "StagedLoader",
    "TRANSITIONS",
    "can_transition",
    "estimate",
    "moment_of",
    "fingerprint",
    "import_directory",
    "scope_of",
    "utc_now",
]
