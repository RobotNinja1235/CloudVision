"""Run and import audit bookkeeping.

All status transitions go through this module so no importer writes a status
string by hand, and so "succeeded" is only ever written in one place - after
the work has actually committed.
"""

from __future__ import annotations

from collections.abc import Mapping
from datetime import UTC, datetime
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models.common import SOURCE_SERVICENOW
from app.models.sync import SourceImport, SyncRun

#: Marker recorded once an initial historical import has fully succeeded.
INITIAL_IMPORT_IDENTIFIER = "initial_historical_import"

RUN_TYPE_INITIAL_IMPORT = "initial_import"

STATUS_RUNNING = "running"
STATUS_SUCCEEDED = "succeeded"
STATUS_FAILED = "failed"
STATUS_PARTIAL = "partial"


def utcnow() -> datetime:
    return datetime.now(tz=UTC)


def start_run(
    session: Session,
    *,
    source_name: str = SOURCE_SERVICENOW,
    run_type: str = RUN_TYPE_INITIAL_IMPORT,
    source_table: str | None = None,
    parent_run_id: int | None = None,
    watermark_from: datetime | None = None,
    watermark_to: datetime | None = None,
    metadata: Mapping[str, Any] | None = None,
) -> SyncRun:
    """Create a run in ``running`` state and flush it so it has an id."""
    run = SyncRun(
        source_name=source_name,
        source_table=source_table,
        run_type=run_type,
        status=STATUS_RUNNING,
        parent_run_id=parent_run_id,
        started_at=utcnow(),
        watermark_from=watermark_from,
        watermark_to=watermark_to,
        extra=dict(metadata or {}),
    )
    session.add(run)
    session.flush()
    return run


def update_run_counts(
    run: SyncRun,
    *,
    seen: int = 0,
    inserted: int = 0,
    updated: int = 0,
    unchanged: int = 0,
) -> None:
    """Accumulate counters in memory. Flushed with the surrounding page."""
    run.records_seen += seen
    run.records_inserted += inserted
    run.records_updated += updated
    run.records_unchanged += unchanged


def finish_run(
    run: SyncRun,
    status: str,
    *,
    error_summary: str | None = None,
) -> None:
    run.status = status
    run.finished_at = utcnow()
    if error_summary is not None:
        run.error_summary = error_summary


def mark_run_succeeded(run: SyncRun) -> None:
    finish_run(run, STATUS_SUCCEEDED)


def mark_run_failed(run: SyncRun, error_summary: str) -> None:
    finish_run(run, STATUS_FAILED, error_summary=error_summary)


def mark_run_partial(run: SyncRun, error_summary: str) -> None:
    finish_run(run, STATUS_PARTIAL, error_summary=error_summary)


def find_successful_initial_import(session: Session) -> SourceImport | None:
    """Return the marker of a previously completed initial import, if any."""
    return session.execute(
        select(SourceImport).where(
            SourceImport.source_name == SOURCE_SERVICENOW,
            SourceImport.source_identifier == INITIAL_IMPORT_IDENTIFIER,
            SourceImport.status == STATUS_SUCCEEDED,
        )
    ).scalar_one_or_none()


def upsert_initial_import_marker(
    session: Session,
    *,
    status: str,
    sync_run_id: int | None = None,
    metadata: Mapping[str, Any] | None = None,
) -> SourceImport:
    """Create or refresh the initial-import marker row.

    One marker row, not one per attempt: it answers "has the baseline ever
    been established", while ``sync_runs`` keeps the history of attempts.
    """
    marker = session.execute(
        select(SourceImport).where(
            SourceImport.source_name == SOURCE_SERVICENOW,
            SourceImport.source_identifier == INITIAL_IMPORT_IDENTIFIER,
        )
    ).scalar_one_or_none()

    if marker is None:
        marker = SourceImport(
            source_name=SOURCE_SERVICENOW,
            source_identifier=INITIAL_IMPORT_IDENTIFIER,
            status=status,
            started_at=utcnow(),
        )
        session.add(marker)

    marker.status = status
    marker.sync_run_id = sync_run_id
    if status in (STATUS_SUCCEEDED, STATUS_FAILED):
        marker.finished_at = utcnow()
    if metadata is not None:
        marker.extra = dict(metadata)
    session.flush()
    return marker


__all__ = [
    "INITIAL_IMPORT_IDENTIFIER",
    "RUN_TYPE_INITIAL_IMPORT",
    "STATUS_FAILED",
    "STATUS_PARTIAL",
    "STATUS_RUNNING",
    "STATUS_SUCCEEDED",
    "find_successful_initial_import",
    "finish_run",
    "mark_run_failed",
    "mark_run_partial",
    "mark_run_succeeded",
    "start_run",
    "update_run_counts",
    "upsert_initial_import_marker",
    "utcnow",
]
