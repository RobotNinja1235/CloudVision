"""Synchronisation status endpoint.

Read-only by design. There is deliberately **no** ``POST /api/sync/...``
trigger: the API has no authentication yet, so an unauthenticated trigger
would let anyone who can reach CloudVision drive request traffic at the
ServiceNow instance. Synchronisation is started by the scheduler process, or
by hand with ``python -m app.jobs.servicenow_sync --once``.
"""

from __future__ import annotations

from datetime import UTC, datetime

from fastapi import APIRouter, status

from app.api.deps import SessionDep, SettingsDep
from app.schemas.sync import (
    ServiceNowSyncStatusResponse,
    SyncRunSummary,
    TableSyncStatusResponse,
)
from app.services.servicenow.exceptions import ServiceNowConfigurationError
from app.services.servicenow.source_schema import load_resolved_schema
from app.services.sync.freshness import FreshnessThresholds
from app.services.sync.status import RunSummary, build_servicenow_sync_status

router = APIRouter(prefix="/sync")


def _run_response(summary: RunSummary | None) -> SyncRunSummary | None:
    if summary is None:
        return None
    return SyncRunSummary(
        run_id=summary.run_id,
        status=summary.status,
        started_at=summary.started_at,
        finished_at=summary.finished_at,
        records_seen=summary.records_seen,
        records_inserted=summary.records_inserted,
        records_updated=summary.records_updated,
        records_unchanged=summary.records_unchanged,
        error_summary=summary.error_summary,
    )


@router.get(
    "/servicenow/status",
    response_model=ServiceNowSyncStatusResponse,
    summary="ServiceNow synchronisation freshness and last-run outcome",
    responses={
        status.HTTP_200_OK: {"description": "Current synchronisation state"},
    },
)
def read_servicenow_sync_status(
    session: SessionDep,
    settings: SettingsDep,
) -> ServiceNowSyncStatusResponse:
    """Report how current the ServiceNow mirror is, per table.

    Never contacts ServiceNow. Everything comes from ``sync_state`` and
    ``sync_runs``, so a source outage does not also make this endpoint
    unavailable - which is exactly when it is most useful.
    """
    try:
        source_tables = {
            dataset: table.internal_name for dataset, table in load_resolved_schema().tables.items()
        }
    except ServiceNowConfigurationError:
        # Discovery has not run on this deployment. An empty mapping renders
        # as "stale with no tables", which is the truth, rather than a 500.
        source_tables = {}

    report = build_servicenow_sync_status(
        session,
        now=datetime.now(tz=UTC),
        source_tables=source_tables,
        interval_minutes=settings.servicenow_sync_interval_minutes,
        overlap_seconds=settings.servicenow_sync_overlap_seconds,
        thresholds=FreshnessThresholds(
            delayed_after_minutes=settings.servicenow_sync_delayed_after_minutes,
            stale_after_minutes=settings.servicenow_sync_stale_after_minutes,
        ),
    )

    return ServiceNowSyncStatusResponse(
        generated_at=report.generated_at,
        overall=report.overall,
        interval_minutes=report.interval_minutes,
        overlap_seconds=report.overlap_seconds,
        delayed_after_minutes=report.delayed_after_minutes,
        stale_after_minutes=report.stale_after_minutes,
        last_cycle=_run_response(report.last_cycle),
        tables=[
            TableSyncStatusResponse(
                dataset=table.dataset.value,
                source_table=table.source_table,
                last_successful_watermark=table.last_successful_watermark,
                last_successful_sync_at=table.last_successful_sync_at,
                lag_seconds=table.lag_seconds,
                freshness=table.freshness,
                last_run=_run_response(table.last_run),
            )
            for table in report.tables
        ],
    )


__all__ = ["router"]
