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
from app.models.servicenow_general_sync import (
    TABLE_HANDED_OVER,
    ServiceNowGeneralSync,
    ServiceNowGeneralSyncTable,
)
from app.models.sync import SyncRun, SyncState
from app.services.servicenow import registry
from app.services.servicenow.models import LogicalDataset
from app.services.sync.audit import STATUS_SUCCEEDED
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
    #: The greatest source row committed for this table - a position in
    #: ServiceNow, not a moment in CloudVision's day.
    last_successful_watermark: datetime | None
    #: When a run for this table last finished successfully. This is what
    #: freshness is measured from: a quiet dataset is not a stale one.
    last_successful_sync_at: datetime | None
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


def _last_successful_sync(session: Session) -> dict[str, datetime]:
    """When each table last completed a run, in one query.

    Freshness is measured from this and not from the watermark, and Phase 15.7
    is why. The watermark used to be the cycle's clock reading, so "how new is
    the watermark" and "how recently did we look" were the same number by
    accident. It is now a *source position* - the last row actually committed -
    and those two questions have come apart: a dataset nobody has changed for a
    week has a week-old position and may have synchronised a minute ago.

    Reading freshness from the position would report that quiet dataset as
    stale and send an operator looking for a sync failure that is not there.
    """
    statement = (
        select(SyncRun)
        .where(
            SyncRun.source_name == SOURCE_SERVICENOW,
            SyncRun.run_type == RUN_TYPE_INCREMENTAL,
            SyncRun.source_table.is_not(None),
            SyncRun.status == STATUS_SUCCEEDED,
            SyncRun.finished_at.is_not(None),
        )
        .order_by(SyncRun.source_table, SyncRun.finished_at.desc(), SyncRun.id.desc())
        .distinct(SyncRun.source_table)
    )
    runs = session.execute(statement).scalars()
    return {
        run.source_table: run.finished_at for run in runs if run.source_table and run.finished_at
    }


def _handed_over(session: Session) -> dict[str, datetime]:
    """When the general sync gave each table to the hourly sync (the newest such run of a table).

    A table the first sync loaded and handed over *has* been looked at: what it holds is current
    up to that position. Without this the page called the whole system "never synchronised" from
    the end of the first sync until the first hourly round after it - up to an hour of a red
    notice about a first sync that was done (found by rebuilding the demonstration database,
    2026-11-19).
    """
    statement = (
        select(ServiceNowGeneralSyncTable.source_table, ServiceNowGeneralSync.handover_at)
        .join(ServiceNowGeneralSync, ServiceNowGeneralSync.id == ServiceNowGeneralSyncTable.run_id)
        .where(
            ServiceNowGeneralSyncTable.status == TABLE_HANDED_OVER,
            ServiceNowGeneralSync.handover_at.is_not(None),
        )
        .order_by(ServiceNowGeneralSyncTable.source_table, ServiceNowGeneralSync.id.desc())
        .distinct(ServiceNowGeneralSyncTable.source_table)
    )
    return {table: moment for table, moment in session.execute(statement) if moment is not None}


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
    last_successes = _last_successful_sync(session)
    handed_over = _handed_over(session)

    tables: list[TableSyncStatus] = []
    for dataset in SYNC_ORDER:
        source_table = source_tables.get(dataset)
        if source_table is None:
            # The dataset is not mapped on this instance. Reporting it as
            # stale would send an operator chasing a sync problem that is
            # really a discovery problem.
            continue
        if not registry.table_enabled(source_table):
            # The registry does not read it (the group names, since 2026-11-07: they come with the
            # records). A table nobody asks for is not behind.
            continue
        # A table read less often than every round (the service catalogue, weekly) is behind only
        # when it is late for *its* rhythm, with the same allowance every table gets.
        every = registry.refresh_every_hours(source_table)
        limits = thresholds
        if every is not None:
            limits = FreshnessThresholds(
                delayed_after_minutes=int(every * 60) + thresholds.delayed_after_minutes,
                stale_after_minutes=int(every * 60) + thresholds.stale_after_minutes,
            )
        watermark = watermarks.get(source_table)
        # A table that has never synchronised has no successful run and no
        # watermark, and both readings agree it is `never_synced`.
        # The newer of the last hourly success and the first sync's hand-over.
        looked_at = max(
            (
                moment
                for moment in (last_successes.get(source_table), handed_over.get(source_table))
                if moment is not None
            ),
            default=None,
        )
        tables.append(
            TableSyncStatus(
                dataset=dataset,
                source_table=source_table,
                last_successful_watermark=watermark,
                last_successful_sync_at=looked_at,
                lag_seconds=lag_seconds(looked_at, now),
                freshness=classify_freshness(looked_at, now, limits),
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
