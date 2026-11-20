"""The ServiceNow domain job.

A thin wrapper over the Phase 15.7 incremental synchronisation service, and
deliberately nothing more. Every rule that makes the sync correct - the durable
per-table watermark, the ``(sys_updated_on, sys_id)`` keyset ordering, the
configured overlap replay, same-second boundary handling, per-page transaction
atomicity, per-table failure isolation and the GET-only transport - lives in the
service and is not restated, re-derived or "simplified" here.

That restraint is the design. A scheduler refactor is exactly the kind of change
that quietly turns a watermark-driven window into ``now - interval``, and the
difference only shows up as rows that were never fetched. So this module moves
no logic: it calls ``run_cycle`` and reports what came back.

What it *adds* is observability. The incremental behaviour has to be checkable
from a log rather than taken on faith, so each table's watermark before and
after, the query floor the overlap actually produced, the page count and the
seen/inserted/updated/unchanged split are all surfaced per cycle.
"""

from __future__ import annotations

import time
from typing import Any

from app.core.logging import get_logger
from app.jobs.domains.base import (
    DOMAIN_SERVICENOW,
    STATUS_FAILED,
    STATUS_OK,
    STATUS_SKIPPED,
    JobOutcome,
)
from app.services.servicenow.sanitizer import sanitize_message
from app.services.sync.results import STATUS_ALREADY_RUNNING, STATUS_SLOT_CLAIMED, SyncResult
from app.services.sync.servicenow_sync import ServiceNowSyncService

logger = get_logger(__name__)


def _table_fields(result: SyncResult) -> list[dict[str, Any]]:
    """Per-table incremental evidence, as counters and timestamps only.

    `watermark_before` and `watermark_after` are the durable position; the gap
    between `watermark_before` and `query_from` is the configured overlap, shown
    rather than assumed so a reviewer can see the replay window is present
    without reading the service.
    """
    return [
        {
            "source_table": table.source_table,
            "status": table.status,
            "watermark_before": table.watermark_from.isoformat() if table.watermark_from else None,
            "query_from": table.query_from.isoformat() if table.query_from else None,
            "watermark_after": table.watermark_advanced_to.isoformat()
            if table.watermark_advanced_to
            else None,
            "pages": table.pages,
            "records_seen": table.counts.seen,
            "records_inserted": table.counts.inserted,
            "records_updated": table.counts.updated,
            "records_unchanged": table.counts.unchanged,
        }
        for table in result.tables
    ]


class ServiceNowDomainJob:
    """One ServiceNow incremental cycle, reported rather than raised."""

    domain = DOMAIN_SERVICENOW

    def __init__(self, service: ServiceNowSyncService) -> None:
        self._service = service

    @property
    def enabled(self) -> bool:
        return True

    def run_once(self, *, trigger: str) -> JobOutcome:
        started = time.monotonic()
        try:
            result = self._service.run_cycle(trigger=trigger)
        except Exception as exc:  # noqa: BLE001 - the scheduler must survive anything
            logger.exception(
                "servicenow_job_crashed",
                extra={"domain": self.domain, "trigger": trigger, "error": sanitize_message(exc)},
            )
            return JobOutcome(
                domain=self.domain,
                status=STATUS_FAILED,
                reason="exception",
                elapsed_ms=int((time.monotonic() - started) * 1000),
            )

        elapsed_ms = int((time.monotonic() - started) * 1000)

        if result.status == STATUS_ALREADY_RUNNING:
            # Another process holds the advisory lock. Normal, and emphatically
            # not a failure: the holder is doing the same work this cycle would.
            return JobOutcome(
                domain=self.domain,
                status=STATUS_SKIPPED,
                reason="lock_held",
                elapsed_ms=elapsed_ms,
            )

        if result.status == STATUS_SLOT_CLAIMED:
            # Every table was already requested in this hourly slot (a start-up right after a
            # round, a second worker). Nothing was asked and nothing is wrong.
            return JobOutcome(
                domain=self.domain,
                status=STATUS_SKIPPED,
                reason="slot_claimed",
                elapsed_ms=elapsed_ms,
            )

        failed = result.failed_tables
        return JobOutcome(
            domain=self.domain,
            # Per-table isolation is the service's; the cycle is only "ok" when
            # no table failed, so a partial cycle cannot read as a clean one.
            status=STATUS_FAILED if failed else STATUS_OK,
            reason=f"{len(failed)}_tables_failed" if failed else None,
            elapsed_ms=elapsed_ms,
            detail={
                "run_id": result.run_id,
                "sync_status": result.status,
                "records_seen": result.counts.seen,
                "records_inserted": result.counts.inserted,
                "records_updated": result.counts.updated,
                "records_unchanged": result.counts.unchanged,
                "transitions": result.transitions_recorded,
                "tables": _table_fields(result),
            },
        )


__all__ = ["ServiceNowDomainJob"]
