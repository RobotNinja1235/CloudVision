"""The activity children domain jobs.

Two jobs over one service (:mod:`app.services.activity_children.service`):

``ActivityChildrenDomainJob``
    The cycle that keeps the activity record's related data current: once per hourly slot,
    a head start behind the ServiceNow mirror's turn.

``ActivityChildrenReconcileJob``
    The nightly comparison at 03:00 on the clock in Israel. It is **not** an
    interval job: a ``nightly`` job is registered with a cron trigger bound to
    ``Asia/Jerusalem``, so it follows summer and winter time, and it is left out of
    the start-up catch-up - a comparison missed because the system was off is *not*
    run in the middle of the day, it waits for the next night.

Both report an outcome instead of raising, like every domain job, and carry counters
and identifiers only.
"""

from __future__ import annotations

import time
from typing import Any

from app.core.logging import get_logger
from app.jobs.domains.base import (
    DOMAIN_ACTIVITY_CHILDREN,
    DOMAIN_ACTIVITY_CHILDREN_RECONCILE,
    STATUS_FAILED,
    STATUS_OK,
    STATUS_SKIPPED,
    JobOutcome,
)
from app.services.activity_children import service as children
from app.services.servicenow.sanitizer import sanitize_message
from app.services.sync import audit

logger = get_logger(__name__)


def _failed_or_ok(status: str) -> str:
    return STATUS_OK if status == audit.STATUS_SUCCEEDED else STATUS_FAILED


class ActivityChildrenDomainJob:
    domain = DOMAIN_ACTIVITY_CHILDREN
    #: An interval job.
    nightly = False

    def __init__(self, service: children.ActivityChildrenSyncService) -> None:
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
                "activity_children_job_crashed",
                extra={"domain": self.domain, "error": sanitize_message(exc)},
            )
            return JobOutcome(domain=self.domain, status=STATUS_FAILED, reason="exception")
        elapsed = int((time.monotonic() - started) * 1000)
        if result.status in (children.STATUS_ALREADY_RUNNING, children.STATUS_DISABLED):
            return JobOutcome(
                domain=self.domain,
                status=STATUS_SKIPPED,
                reason=result.reason,
                elapsed_ms=elapsed,
            )
        detail: dict[str, Any] = {
            "run_id": result.run_id,
            "sync_status": result.status,
            "activities_refreshed": result.refreshed,
            "activities_failed": result.failed,
            "activities_remaining": result.remaining,
            "rows_seen": result.rows_seen,
            "files_seen": result.files_seen,
            "files": result.attachments.as_dict() if result.attachments else None,
            "streams": [
                {
                    "stream": s.stream,
                    "status": s.status,
                    "pages": s.pages,
                    "rows_seen": s.rows_seen,
                    "activities_marked": s.activities_marked,
                    "rows_applied": s.rows_applied,
                    "activities_touched": s.activities_touched,
                    "decision": s.decision,
                }
                for s in (result.detect.streams if result.detect else [])
            ],
            "files_decision": result.files_decision,
        }
        return JobOutcome(
            domain=self.domain,
            status=_failed_or_ok(result.status),
            reason=None if result.status == audit.STATUS_SUCCEEDED else result.status,
            elapsed_ms=elapsed,
            detail=detail,
        )


class ActivityChildrenReconcileJob:
    domain = DOMAIN_ACTIVITY_CHILDREN_RECONCILE
    #: A cron job at 03:00 Israel time, never an interval and never a catch-up.
    nightly = True

    def __init__(self, service: children.ActivityChildrenSyncService) -> None:
        self._service = service

    @property
    def enabled(self) -> bool:
        return True

    def run_once(self, *, trigger: str) -> JobOutcome:
        started = time.monotonic()
        try:
            result = self._service.run_reconcile(trigger=trigger)
        except Exception as exc:  # noqa: BLE001
            logger.exception(
                "activity_children_reconcile_job_crashed",
                extra={"domain": self.domain, "error": sanitize_message(exc)},
            )
            return JobOutcome(domain=self.domain, status=STATUS_FAILED, reason="exception")
        elapsed = int((time.monotonic() - started) * 1000)
        if result.status in (
            children.STATUS_ALREADY_RUNNING,
            children.STATUS_DISABLED,
            children.STATUS_NOT_DUE,
        ):
            return JobOutcome(
                domain=self.domain,
                status=STATUS_SKIPPED,
                reason=result.reason,
                elapsed_ms=elapsed,
                detail={"local_date": result.local_date},
            )
        return JobOutcome(
            domain=self.domain,
            status=_failed_or_ok(result.status),
            reason=None if result.status == audit.STATUS_SUCCEEDED else result.status,
            elapsed_ms=elapsed,
            detail={
                "run_id": result.run_id,
                "local_date": result.local_date,
                "activities_refreshed": result.refreshed,
                "notes": result.notes,
                "files": result.attachments.as_dict() if result.attachments else None,
                "streams": [
                    {
                        "stream": s.stream,
                        "verdict": s.verdict,
                        "missing": s.missing,
                        "added": s.added,
                        "changed": s.changed,
                        "activities_marked": s.activities_marked,
                    }
                    for s in (result.comparison.streams if result.comparison else [])
                ],
            },
        )


__all__ = ["ActivityChildrenDomainJob", "ActivityChildrenReconcileJob"]
