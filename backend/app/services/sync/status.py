"""Read-only view of ServiceNow synchronisation state.

Answers "is the mirror keeping up", which ``/api/health`` deliberately does
not: the API stays healthy while ServiceNow is unreachable, because serving
slightly old data is a very different failure from being down.

Everything here is derived from what is already persisted - ``sync_state`` and
``sync_runs``. Nothing is inferred from the scheduler's in-memory state, which
lives in a different process and would be unavailable to the API anyway.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models.common import SOURCE_SERVICENOW
from app.models.sync import SyncRun, SyncState
from app.services.servicenow.models import LogicalDataset
from app.services.sync.freshness import (
    DELAYED,
    NEVER_SYNCED,
    STALE,
    Freshness,
    FreshnessThresholds,
    classify_freshness,
    lag_seconds,
)
from app.services.sync.servicenow_sync import RUN_TYPE_INCREMENTAL, SYNC_ORDER

#: Overall verdict for the source as a whole.
OVERALL_OK = "ok"
OVERALL_DEGRADED = "degraded"
OVERALL_STALE = "stale"


@dataclass(frozen=True)
class RunSummary:
    """A completed or in-flight run, reduced to what an operator needs."""

    run_id: int
    status: str
    started_at: datetime
    finished_at: datetime | None
    records_seen: int
    records_inserted: int
    records_updated: int
    records_unchanged: int
    error_summary: str | None


@dataclass(frozen=True)
class TableSyncStatus:
    """Synchronisation state for one mirrored table."""

    dataset: LogicalDataset
    source_table: str
    last_successful_watermark: datetime | None
    lag_seconds: float | None
    freshness: Freshness
    last_run: RunSummary | None


@dataclass(frozen=True)
class ServiceNowSyncStatus:
    """Synchronisation state for the whole ServiceNow source."""

    generated_at: datetime
    overall: str
    interval_minutes: int
    overlap_seconds: int
    delayed_after_minutes: int
    stale_after_minutes: int
    last_cycle: RunSummary | None
    tables: list[TableSyncStatus] = field(default_factory=list)


def _summarise(run: SyncRun | None) -> RunSummary | None:
    if run is None:
        return None
    return RunSummary(
        run_id=run.id,
        status=run.status,
        started_at=run.started_at,
        finished_at=run.finished_at,
        records_seen=run.records_seen,
        records_inserted=run.records_inserted,
        records_updated=run.records_updated,
        records_unchanged=run.records_unchanged,
        # The service sanitises every message before it is stored, so this
        # cannot carry a URL with embedded credentials.
        error_summary=run.error_summary,
    )


def _latest_table_runs(session: Session) -> dict[str, SyncRun]:
    """Most recent incremental run per source table, in one query.

    ``DISTINCT ON`` rather than a per-table query: four round trips to render
    one status page is three too many, and the count grows with every source.
    """
    statement = (
        select(SyncRun)
        .where(
            SyncRun.source_name == SOURCE_SERVICENOW,
            SyncRun.run_type == RUN_TYPE_INCREMENTAL,
            SyncRun.source_table.is_not(None),
        )
        .order_by(SyncRun.source_table, SyncRun.started_at.desc(), SyncRun.id.desc())
        .distinct(SyncRun.source_table)
    )
    runs = session.execute(statement).scalars()
    return {run.source_table: run for run in runs if run.source_table}


def _latest_cycle(session: Session) -> SyncRun | None:
    """The most recent parent run - the cycle, not one of its tables."""
    return session.execute(
        select(SyncRun)
        .where(
            SyncRun.source_name == SOURCE_SERVICENOW,
            SyncRun.run_type == RUN_TYPE_INCREMENTAL,
            SyncRun.source_table.is_(None),
        )
        .order_by(SyncRun.started_at.desc(), SyncRun.id.desc())
        .limit(1)
    ).scalar_one_or_none()


def _watermarks(session: Session) -> dict[str, datetime | None]:
    rows = session.execute(
        select(SyncState.source_table, SyncState.last_successful_watermark).where(
            SyncState.source_name == SOURCE_SERVICENOW
        )
    ).all()
    return {source_table: value for source_table, value in rows}


def resolve_overall(tables: list[TableSyncStatus]) -> str:
    """Worst-case roll-up.

    One stale table is enough to make the source stale: a reader looking at
    changes does not care that incidents are current.
    """
    if not tables:
        # No mapped table at all is not "ok": nothing is being kept current.
        return OVERALL_STALE
    freshness = {table.freshness for table in tables}
    if freshness & {STALE, NEVER_SYNCED}:
        return OVERALL_STALE
    if DELAYED in freshness:
        return OVERALL_DEGRADED
    return OVERALL_OK


def build_servicenow_sync_status(
    session: Session,
    *,
    now: datetime,
    source_tables: dict[LogicalDataset, str],
    interval_minutes: int,
    overlap_seconds: int,
    thresholds: FreshnessThresholds,
) -> ServiceNowSyncStatus:
    """Assemble the status payload from persisted state only."""
    watermarks = _watermarks(session)
    last_runs = _latest_table_runs(session)

    tables: list[TableSyncStatus] = []
    for dataset in SYNC_ORDER:
        source_table = source_tables.get(dataset)
        if source_table is None:
            # The dataset is not mapped on this instance. Reporting it as
            # stale would send an operator chasing a sync problem that is
            # really a discovery problem.
            continue
        watermark = watermarks.get(source_table)
        tables.append(
            TableSyncStatus(
                dataset=dataset,
                source_table=source_table,
                last_successful_watermark=watermark,
                lag_seconds=lag_seconds(watermark, now),
                freshness=classify_freshness(watermark, now, thresholds),
                last_run=_summarise(last_runs.get(source_table)),
            )
        )

    return ServiceNowSyncStatus(
        generated_at=now,
        overall=resolve_overall(tables),
        interval_minutes=interval_minutes,
        overlap_seconds=overlap_seconds,
        delayed_after_minutes=thresholds.delayed_after_minutes,
        stale_after_minutes=thresholds.stale_after_minutes,
        last_cycle=_summarise(_latest_cycle(session)),
        tables=tables,
    )


__all__ = [
    "OVERALL_DEGRADED",
    "OVERALL_OK",
    "OVERALL_STALE",
    "RunSummary",
    "ServiceNowSyncStatus",
    "TableSyncStatus",
    "build_servicenow_sync_status",
    "resolve_overall",
]
