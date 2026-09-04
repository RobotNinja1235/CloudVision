"""Dedicated ServiceNow synchronisation scheduler.

    python -m app.jobs.servicenow_sync_scheduler

A separate long-running process, deliberately **not** started from the FastAPI
application. Three reasons:

* Uvicorn with more than one worker would start one scheduler per worker, and
  each would think it was the only one.
* A reload during development would restart the scheduler mid-cycle.
* An API process must be able to restart - for a deploy, a crash, a config
  change - without that being a synchronisation event.

Overlap is prevented at two levels: APScheduler's ``max_instances=1`` stops
this process from starting a second cycle, and the PostgreSQL advisory lock
inside the service stops a *second process* from doing so.

``coalesce=True`` matters after downtime: APScheduler would otherwise fire
once for every interval that elapsed while the process was down. Those runs
would all read from the same watermark and do identical work. One catch-up
cycle covers the whole gap, because the window is watermark-driven rather
than ``now - 30 minutes``.

Read-only toward ServiceNow: every request is a GET, enforced by the Phase 02
transport guard.
"""

from __future__ import annotations

import signal
import sys
from types import FrameType

from apscheduler.schedulers.blocking import BlockingScheduler
from apscheduler.triggers.interval import IntervalTrigger

from app.core.config import Settings, get_settings
from app.core.logging import configure_logging, get_logger
from app.db.session import get_engine, get_session_factory
from app.services.change_classification.factory import build_classification_service
from app.services.search.exceptions import EmbeddingBackendError
from app.services.search.factory import build_embedding_backend
from app.services.search.service import SearchIndexService
from app.services.servicenow.client import ServiceNowClient
from app.services.servicenow.config import ServiceNowConfig
from app.services.servicenow.exceptions import ServiceNowConfigurationError
from app.services.servicenow.sanitizer import sanitize_message
from app.services.servicenow.source_schema import load_resolved_schema
from app.services.sync.results import STATUS_ALREADY_RUNNING
from app.services.sync.servicenow_sync import ServiceNowSyncService

logger = get_logger(__name__)

JOB_ID = "servicenow_incremental_sync"

EXIT_OK = 0
EXIT_PREFLIGHT_FAILED = 4

#: What this process is. See the matching constant in ``app.main``.
#:
#: This is the *only* process that synchronises ServiceNow. The API server does
#: not, deliberately: a scheduler inside an ASGI app runs once per worker, so
#: two workers would mean two cycles racing for the same watermark.
SCHEDULER_ROLE = "background ServiceNow GET sync worker"


def build_trigger(settings: Settings) -> IntervalTrigger:
    """The recurring cadence: every ten minutes, from the end of the last run.

    An *interval* trigger, not a cron one. The distinction matters: the gap is
    measured from when the previous cycle finished, so a slow cycle delays the
    next one instead of stacking a second cycle on top of it. Fixed wall-clock
    slots would do the opposite, and two cycles reading the same watermark at
    once is exactly what the global lock exists to prevent.
    """
    return IntervalTrigger(minutes=settings.servicenow_sync_interval_minutes)


def build_scheduler(
    service: ServiceNowSyncService,
    settings: Settings,
    *,
    scheduler: BlockingScheduler | None = None,
) -> BlockingScheduler:
    """Register the sync job on a scheduler without starting it.

    Separated from :func:`main` so the cadence and the overlap policy can be
    asserted in tests without running anything or contacting ServiceNow.
    """
    instance = scheduler or BlockingScheduler(timezone="UTC")
    instance.add_job(
        lambda: run_cycle(service),
        trigger=build_trigger(settings),
        id=JOB_ID,
        name="ServiceNow incremental synchronisation",
        # A cycle that overruns its interval must not be joined by the next.
        max_instances=1,
        # After downtime, fire once rather than once per missed interval.
        coalesce=True,
        # Tolerate a late start: the machine may have been busy, and the
        # window is watermark-driven so a late run loses nothing.
        misfire_grace_time=None,
    )
    return instance


def run_cycle(service: ServiceNowSyncService) -> None:
    """One scheduled cycle.

    Never propagates: an exception escaping into APScheduler would be logged
    by the library but could also remove the job from the schedule, silently
    ending synchronisation. Failures are already recorded in ``sync_runs``,
    and the next cycle re-reads the same window.
    """
    try:
        result = service.run_cycle()
    except Exception as exc:  # noqa: BLE001 - the scheduler must survive anything
        logger.exception(
            "servicenow_sync_cycle_crashed",
            extra={"component": "servicenow_sync_scheduler", "error": sanitize_message(exc)},
        )
        return

    if result.status == STATUS_ALREADY_RUNNING:
        logger.info(
            "servicenow_sync_cycle_skipped",
            extra={"component": "servicenow_sync_scheduler", "reason": "lock_held"},
        )
        return

    logger.info(
        "servicenow_sync_cycle_completed",
        extra={
            "component": "servicenow_sync_scheduler",
            "run_id": result.run_id,
            "status": result.status,
            "records_seen": result.counts.seen,
            "records_inserted": result.counts.inserted,
            "records_updated": result.counts.updated,
            "transitions": result.transitions_recorded,
        },
    )


def build_search_index_service(settings: Settings) -> SearchIndexService | None:
    """The post-commit index refresh, or None when search is switched off.

    None on any configuration problem, deliberately. This hook exists to make
    records searchable sooner; synchronisation is correct without it, and a
    misconfigured embedding backend must not stop the mirror from being
    updated.
    """
    try:
        backend = build_embedding_backend(settings)
    except EmbeddingBackendError:
        logger.warning(
            "search_index_hook_unavailable",
            extra={"component": "servicenow_sync", "reason": "backend_not_configured"},
        )
        return None
    if backend is None:
        return None
    return SearchIndexService(get_session_factory(), backend, engine=get_engine())


def main(argv: list[str] | None = None) -> int:
    del argv  # No options: cadence and behaviour come from configuration.
    settings = get_settings()
    configure_logging(settings)

    try:
        servicenow_config = ServiceNowConfig.from_settings(settings)
        schema = load_resolved_schema()
    except ServiceNowConfigurationError as exc:
        print(sanitize_message(exc), file=sys.stderr)
        return EXIT_PREFLIGHT_FAILED

    with ServiceNowClient(servicenow_config) as client:
        service = ServiceNowSyncService(
            client,
            get_session_factory(),
            schema,
            engine=get_engine(),
            # None when local AI is disabled, which is the default. The sync
            # is fully correct without it.
            classification_service=build_classification_service(settings),
            # Likewise None by default. Reconciliation is what makes
            # indexing correct; this only makes it prompt.
            search_service=build_search_index_service(settings),
            page_size=settings.servicenow_import_page_size,
            overlap_seconds=settings.servicenow_sync_overlap_seconds,
        )
        scheduler = build_scheduler(service, settings)

        def request_shutdown(signum: int, frame: FrameType | None) -> None:
            del frame
            logger.info(
                "servicenow_sync_scheduler_stopping",
                extra={"component": "servicenow_sync_scheduler", "signal": signum},
            )
            # wait=True lets an in-flight cycle finish its current page and
            # release the advisory lock, instead of leaving a run stuck in
            # `running` until the lock's session is reaped.
            scheduler.shutdown(wait=True)

        for received in (signal.SIGINT, signal.SIGTERM):
            signal.signal(received, request_shutdown)

        logger.info(
            "servicenow_sync_scheduler_started",
            extra={
                "component": "servicenow_sync_scheduler",
                "sn_host": servicenow_config.host,
                "interval_minutes": settings.servicenow_sync_interval_minutes,
                "overlap_seconds": settings.servicenow_sync_overlap_seconds,
                "run_on_start": settings.servicenow_sync_run_on_start,
            },
        )

        if settings.servicenow_sync_run_on_start:
            # Catch up immediately rather than carrying the downtime gap for a
            # whole interval. Safe because the window is watermark-driven.
            run_cycle(service)

        logger.info(
            "servicenow_sync_scheduler_started",
            extra={
                "component": "servicenow_sync_scheduler",
                "role": SCHEDULER_ROLE,
                "environment": settings.app_env,
                "deployment_profile": settings.deployment_profile.value,
                "interval_minutes": settings.servicenow_sync_interval_minutes,
                "run_on_start": settings.servicenow_sync_run_on_start,
                "overlap_seconds": settings.servicenow_sync_overlap_seconds,
                "servicenow_configured": settings.servicenow_is_configured,
                "database_configured": bool(settings.database_url),
            },
        )

        try:
            scheduler.start()
        except (KeyboardInterrupt, SystemExit):
            scheduler.shutdown(wait=True)

    logger.info(
        "servicenow_sync_scheduler_stopped",
        extra={"component": "servicenow_sync_scheduler"},
    )
    return EXIT_OK


if __name__ == "__main__":
    raise SystemExit(main())
