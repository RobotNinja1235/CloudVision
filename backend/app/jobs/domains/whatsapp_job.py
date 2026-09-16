"""The WhatsApp domain job.

Owns the part of the WhatsApp pipeline that a request must not hold open:
decide from durable state whether any stage is owed, then project and group,
correlate, publish to search, and record how far it got. The manual CLIs remain
operator recovery tools rather than daily steps.

**It does not notice that `input-export/_chat.txt` changed, because nothing
does.** Source arrival is an upload: the Knowledge Sources page validates,
imports, publishes and records what it did, so a cycle with no upload and
nothing owed discovers that from two database rows rather than from the file.
The `(mtime_ns, size)` signature this job once polled, and the hash-every-cycle
rule that briefly replaced it, are both gone. The cost is that a file dropped
into the directory by hand is not picked up on its own; the import CLI is how it
gets imported.

All of that already lives in `WhatsAppExportMonitor`, including the durable
stage state that makes a failed projection resumable on a later cycle. This job
is the scheduling boundary around it, not a second copy of the state machine.

**Not configured is not broken.** A deployment with no export directory has
nothing to work on, and says so as ``disabled``. That is different from having a
directory and no file, which the monitor reports as a truthful ``no_input`` -
the directory may hold an export tomorrow, and something has to be running to
finish what an upload starts.
"""

from __future__ import annotations

import time

from app.core.logging import get_logger
from app.jobs.domains.base import (
    DOMAIN_WHATSAPP,
    STATUS_DISABLED,
    STATUS_FAILED,
    STATUS_OK,
    STATUS_SKIPPED,
    JobOutcome,
)
from app.services.servicenow.sanitizer import sanitize_message
from app.services.whatsapp.monitor import (
    OUTCOME_BUSY,
    OUTCOME_FAILED,
    WhatsAppExportMonitor,
)

logger = get_logger(__name__)


class WhatsAppDomainJob:
    """One watched-export cycle, reported rather than raised."""

    domain = DOMAIN_WHATSAPP

    def __init__(
        self, monitor: WhatsAppExportMonitor | None, *, disabled_reason: str | None = None
    ) -> None:
        self._monitor = monitor
        self._disabled_reason = disabled_reason or "not_configured"

    @property
    def enabled(self) -> bool:
        return self._monitor is not None

    def run_once(self, *, trigger: str) -> JobOutcome:
        if self._monitor is None:
            return JobOutcome(
                domain=self.domain,
                status=STATUS_DISABLED,
                reason=self._disabled_reason,
            )

        started = time.monotonic()
        try:
            outcome = self._monitor.run_cycle()
        except Exception as exc:  # noqa: BLE001 - must never end the schedule
            logger.exception(
                "whatsapp_job_crashed",
                extra={"domain": self.domain, "trigger": trigger, "error": sanitize_message(exc)},
            )
            return JobOutcome(
                domain=self.domain,
                status=STATUS_FAILED,
                reason="exception",
                elapsed_ms=int((time.monotonic() - started) * 1000),
            )

        elapsed_ms = outcome.elapsed_ms or int((time.monotonic() - started) * 1000)

        if outcome.outcome == OUTCOME_BUSY:
            # Another runner holds the monitor's advisory lock - the manual
            # importer, or a second scheduler someone started by hand.
            status = STATUS_SKIPPED
        elif outcome.outcome == OUTCOME_FAILED:
            status = STATUS_FAILED
        else:
            # `no_input`, `unchanged`, `resumed`, `imported`, `deferred` are all
            # the job working correctly. `unchanged` in particular is the
            # success this design exists to produce cheaply.
            status = STATUS_OK

        return JobOutcome(
            domain=self.domain,
            status=status,
            reason=outcome.outcome,
            elapsed_ms=elapsed_ms,
            detail={"stage": outcome.stage},
        )


__all__ = ["WhatsAppDomainJob"]
