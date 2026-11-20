"""Where a general sync stands, kept in the database so a run that stopped can be resumed.

One run (``servicenow_general_syncs``) and one row per table of it
(``servicenow_general_sync_tables``). Every change is its own short transaction: a page is written
by its loader, and *afterwards* the position of its last row is kept here, so a crash between the
two re-reads one page (the writes are upserts) and never skips one.

**A run is resumed, not restarted.** The window of a run - its anchor and its lower end - is fixed
when the run begins. A run that did not end (it was interrupted, or a table failed) is continued
with the same window, from each table's last committed page; a new window is a new run, and a new
run is only begun when the last one succeeded and the operator asked for it. The hourly sync has no
position until a table is handed over, so a table that never loaded never keeps another one waiting.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.orm import Session, sessionmaker

from app.models.servicenow_general_sync import (
    RUN_FAILED,
    RUN_PARTIAL,
    RUN_RUNNING,
    RUN_SUCCEEDED,
    TABLE_FAILED,
    TABLE_HANDED_OVER,
    TABLE_LOADED,
    TABLE_PENDING,
    TABLE_RUNNING,
    TABLE_SKIPPED,
    ServiceNowGeneralSync,
    ServiceNowGeneralSyncTable,
)
from app.services.sync.cursor import SyncCursor
from app.services.sync.general_sync.window import GeneralWindow


def _moment(value: Any) -> datetime | None:
    if value in (None, ""):
        return None
    if isinstance(value, datetime):
        return value if value.tzinfo else value.replace(tzinfo=UTC)
    parsed = datetime.fromisoformat(str(value))
    return parsed if parsed.tzinfo else parsed.replace(tzinfo=UTC)


@dataclass(frozen=True)
class RunState:
    """A detached copy of one run, for the code that decides what to do next."""

    id: int
    source_instance: str
    status: str
    window: GeneralWindow
    handover_at: datetime | None
    started_at: datetime
    finished_at: datetime | None


@dataclass(frozen=True)
class TableState:
    """A detached copy of one table of a run."""

    run_id: int
    source_table: str
    family: str
    status: str
    date_field: str
    window_from: datetime | None
    scope: str | None
    continuation: SyncCursor | None
    expected_rows: int | None
    requests: int
    rows_received: int
    rows_written: int
    rows_failed: int
    error: str | None
    detail: Mapping[str, Any]

    @property
    def done(self) -> bool:
        return self.status in (TABLE_LOADED, TABLE_HANDED_OVER, TABLE_SKIPPED)


def _run_state(row: ServiceNowGeneralSync) -> RunState:
    return RunState(
        id=row.id,
        source_instance=row.source_instance,
        status=row.status,
        window=GeneralWindow(months=row.months, lower=row.window_from, anchor=row.anchor_at),
        handover_at=row.handover_at,
        started_at=row.started_at,
        finished_at=row.finished_at,
    )


def _table_state(row: ServiceNowGeneralSyncTable) -> TableState:
    cursor: SyncCursor | None = None
    if row.continuation and row.continuation.get("updated_at"):
        moment = _moment(row.continuation["updated_at"])
        if moment is not None:
            cursor = SyncCursor(updated_at=moment, sys_id=row.continuation.get("sys_id"))
    return TableState(
        run_id=row.run_id,
        source_table=row.source_table,
        family=row.family,
        status=row.status,
        date_field=row.date_field,
        window_from=row.window_from,
        scope=row.scope,
        continuation=cursor,
        expected_rows=row.expected_rows,
        requests=row.requests,
        rows_received=row.rows_received,
        rows_written=row.rows_written,
        rows_failed=row.rows_failed,
        error=row.error,
        detail=dict(row.detail or {}),
    )


class GeneralSyncStore:
    """Every read and write of the general sync's own state."""

    def __init__(self, session_factory: sessionmaker[Session]) -> None:
        self._session_factory = session_factory

    # -- runs ----------------------------------------------------------------------------------

    def latest(self, instance: str) -> RunState | None:
        with self._session_factory() as session:
            row = session.execute(
                select(ServiceNowGeneralSync)
                .where(ServiceNowGeneralSync.source_instance == instance)
                .order_by(ServiceNowGeneralSync.id.desc())
                .limit(1)
            ).scalar_one_or_none()
            return _run_state(row) if row else None

    def begin(self, instance: str, window: GeneralWindow, *, note: str | None = None) -> RunState:
        """A new run with this window."""
        with self._session_factory() as session, session.begin():
            row = ServiceNowGeneralSync(
                source_instance=instance,
                status=RUN_RUNNING,
                months=window.months,
                window_from=window.lower,
                anchor_at=window.anchor,
                note=note,
            )
            session.add(row)
            session.flush()
            return _run_state(row)

    def reopen(self, run_id: int) -> RunState:
        """A run that did not end goes on: it is running again."""
        with self._session_factory() as session, session.begin():
            row = session.get(ServiceNowGeneralSync, run_id)
            if row is None:
                raise KeyError(run_id)
            row.status = RUN_RUNNING
            row.finished_at = None
            row.updated_at = func.now()
            session.flush()
            return _run_state(row)

    def touch(self, run_id: int) -> None:
        """The run is alive: its last sign of life is now (what the hourly sync waits on)."""
        with self._session_factory() as session, session.begin():
            session.execute(
                ServiceNowGeneralSync.__table__.update()
                .where(ServiceNowGeneralSync.id == run_id)
                .values(updated_at=func.now())
            )

    def set_handover(self, run_id: int, handover_at: datetime) -> None:
        with self._session_factory() as session, session.begin():
            row = session.get(ServiceNowGeneralSync, run_id)
            if row is not None:
                row.handover_at = handover_at
                row.updated_at = func.now()

    def finish(self, run_id: int, status: str, *, note: str | None = None) -> RunState:
        if status not in (RUN_SUCCEEDED, RUN_PARTIAL, RUN_FAILED):
            raise ValueError(f"a run does not end as {status!r}")
        with self._session_factory() as session, session.begin():
            row = session.get(ServiceNowGeneralSync, run_id)
            if row is None:
                raise KeyError(run_id)
            row.status = status
            row.finished_at = datetime.now(UTC)
            row.updated_at = func.now()
            if note:
                row.note = note
            session.flush()
            return _run_state(row)

    # -- tables --------------------------------------------------------------------------------

    def tables(self, run_id: int) -> list[TableState]:
        with self._session_factory() as session:
            rows = session.execute(
                select(ServiceNowGeneralSyncTable)
                .where(ServiceNowGeneralSyncTable.run_id == run_id)
                .order_by(
                    ServiceNowGeneralSyncTable.started_at.asc().nulls_last(),
                    ServiceNowGeneralSyncTable.source_table,
                )
            ).scalars()
            return [_table_state(row) for row in rows]

    def table(self, run_id: int, table: str) -> TableState | None:
        with self._session_factory() as session:
            row = session.get(ServiceNowGeneralSyncTable, (run_id, table))
            return _table_state(row) if row else None

    def ensure_table(
        self,
        run_id: int,
        table: str,
        *,
        family: str,
        date_field: str,
        window_from: datetime | None,
        scope: str | None,
    ) -> TableState:
        """The table's row, created if the run has none yet (a resumed run keeps what it has)."""
        with self._session_factory() as session, session.begin():
            row = session.get(ServiceNowGeneralSyncTable, (run_id, table))
            if row is None:
                row = ServiceNowGeneralSyncTable(
                    run_id=run_id,
                    source_table=table,
                    family=family,
                    status=TABLE_PENDING,
                    date_field=date_field,
                    window_from=window_from,
                    scope=scope,
                    detail={},
                )
                session.add(row)
            else:
                # The scope is the settings' (the SLA definitions' ids): what is asked for now.
                row.scope = scope
            session.flush()
            return _table_state(row)

    def start_table(self, run_id: int, table: str) -> None:
        with self._session_factory() as session, session.begin():
            row = session.get(ServiceNowGeneralSyncTable, (run_id, table))
            if row is None:
                raise KeyError((run_id, table))
            row.status = TABLE_RUNNING
            row.error = None
            # Why the table was not read before is not said of a table that is being read.
            row.detail = {k: v for k, v in (row.detail or {}).items() if k != "reason"}
            row.started_at = row.started_at or datetime.now(UTC)
            row.finished_at = None
            row.updated_at = func.now()

    def record_page(
        self,
        run_id: int,
        table: str,
        *,
        received: int,
        written: int,
        failed: int,
        position: SyncCursor | None,
        expected_rows: int | None,
    ) -> None:
        """A page was written: its counters, and where the next one continues."""
        with self._session_factory() as session, session.begin():
            row = session.get(ServiceNowGeneralSyncTable, (run_id, table))
            if row is None:
                raise KeyError((run_id, table))
            row.requests += 1
            row.rows_received += received
            row.rows_written += written
            row.rows_failed += failed
            if row.expected_rows is None and expected_rows is not None and row.requests == 1:
                row.expected_rows = expected_rows
            if position is not None:
                row.continuation = {
                    "updated_at": position.updated_at.isoformat(),
                    "sys_id": position.sys_id,
                }
            row.updated_at = func.now()
            session.execute(
                ServiceNowGeneralSync.__table__.update()
                .where(ServiceNowGeneralSync.id == run_id)
                .values(updated_at=func.now())
            )

    def note_request(self, run_id: int, table: str, *, expected_rows: int | None) -> None:
        """A request that returned no rows (an empty window): it is still a request."""
        self.record_page(
            run_id,
            table,
            received=0,
            written=0,
            failed=0,
            position=None,
            expected_rows=expected_rows,
        )

    def add_failures(
        self, run_id: int, table: str, failures: Sequence[str], *, keep: int = 10
    ) -> None:
        """Why some rows could not be written: the first ``keep`` reasons of the table, over all
        its pages (the rows themselves are never kept)."""
        with self._session_factory() as session, session.begin():
            row = session.get(ServiceNowGeneralSyncTable, (run_id, table))
            if row is not None:
                known = list((row.detail or {}).get("failures", []))
                row.detail = {**(row.detail or {}), "failures": [*known, *failures][:keep]}
                row.updated_at = func.now()

    def set_detail(self, run_id: int, table: str, **detail: Any) -> None:
        with self._session_factory() as session, session.begin():
            row = session.get(ServiceNowGeneralSyncTable, (run_id, table))
            if row is not None:
                row.detail = {**(row.detail or {}), **detail}
                row.updated_at = func.now()

    def mark(
        self,
        run_id: int,
        table: str,
        status: str,
        *,
        error: str | None = None,
        detail: Mapping[str, Any] | None = None,
    ) -> None:
        """The table is ``loaded``, ``handed_over``, ``failed`` or ``skipped``."""
        now = datetime.now(UTC)
        with self._session_factory() as session, session.begin():
            row = session.get(ServiceNowGeneralSyncTable, (run_id, table))
            if row is None:
                raise KeyError((run_id, table))
            row.status = status
            row.error = error
            kept = {**(row.detail or {}), **dict(detail or {})}
            if status not in (TABLE_PENDING, TABLE_SKIPPED):
                # One that waited or was skipped says why; one that was read, or failed, does not.
                kept.pop("reason", None)
            row.detail = kept
            if status in (TABLE_LOADED, TABLE_FAILED, TABLE_SKIPPED):
                row.finished_at = now
            if status == TABLE_HANDED_OVER:
                row.handed_over_at = now
                row.finished_at = row.finished_at or now
            row.updated_at = func.now()


__all__ = ["GeneralSyncStore", "RunState", "TableState"]
