"""Compatibility entry point. The scheduler now lives in `cloudvision_scheduler`.

    python -m app.jobs.servicenow_sync_scheduler   # still works
    python -m app.jobs.cloudvision_scheduler       # what it runs

This module used to *be* the scheduler, and it scheduled one job that did
ServiceNow work and then, inside the same cycle, the WhatsApp export monitor.
CloudVision now has three sources rather than one and a half, so scheduling
moved to `app.jobs.cloudvision_scheduler`, which owns one job per domain.

**This is a wrapper, not a second scheduler.** It delegates to exactly the same
`main`, so there is no second loop, no second set of jobs and no second
advertised cadence. Two scheduler loops performing the same work is precisely
the failure this refactor exists to prevent, and leaving a real implementation
here "just in case" would be how it happened.

It stays because the command name appears in runbooks and operator muscle
memory. The names re-exported below are the ones other modules and tests
imported from here; each now resolves to the canonical definition rather than a
copy, so a change to the cadence or the monitored filename cannot apply to one
entry point and not the other.

New work should use `app.jobs.cloudvision_scheduler` directly.
"""

from __future__ import annotations

from app.core.logging import get_logger
from app.jobs.cloudvision_scheduler import (
    EXIT_ALREADY_RUNNING,
    EXIT_OK,
    EXIT_PREFLIGHT_FAILED,
    MONITORED_EXPORT_NAME,
    SCHEDULER_ROLE,
    TRIGGER_INTERVAL,
    TRIGGER_STARTUP,
    build_export_monitor,
    build_search_index_service,
)
from app.jobs.cloudvision_scheduler import main as _scheduler_main

logger = get_logger(__name__)

#: The ServiceNow job's id, unchanged, so an operator inspecting the schedule
#: sees the name they already know.
JOB_ID = "servicenow_incremental_sync"

DEPRECATION_NOTE = (
    "app.jobs.servicenow_sync_scheduler is a compatibility wrapper; "
    "the scheduler is app.jobs.cloudvision_scheduler"
)


def main(argv: list[str] | None = None) -> int:
    """Start the CloudVision scheduler, under the old command's name."""
    logger.info(
        "scheduler_entrypoint_delegated",
        extra={
            "component": "servicenow_sync_scheduler",
            "delegates_to": "cloudvision_scheduler",
        },
    )
    return _scheduler_main(argv)


__all__ = [
    "DEPRECATION_NOTE",
    "EXIT_ALREADY_RUNNING",
    "EXIT_OK",
    "EXIT_PREFLIGHT_FAILED",
    "JOB_ID",
    "MONITORED_EXPORT_NAME",
    "SCHEDULER_ROLE",
    "TRIGGER_INTERVAL",
    "TRIGGER_STARTUP",
    "build_export_monitor",
    "build_search_index_service",
    "main",
]


if __name__ == "__main__":
    raise SystemExit(main())
