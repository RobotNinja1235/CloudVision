"""What a domain job is, and what it is allowed to say about itself.

A domain job runs one source's pipeline once. The scheduler decides *when*; the
job decides *what*, and reports an outcome rather than raising - because an
exception escaping into APScheduler is logged by the library but can also drop
the job from the schedule, which ends synchronisation silently and looks exactly
like a quiet system.

The four statuses are deliberately distinct, because conflating them is how an
operator comes to trust a pipeline that is not running:

``ok``        the job did its work, including doing nothing when nothing was owed
``skipped``   another runner holds the lock; this is normal, not a failure
``failed``    the job tried and could not finish; the next cycle retries
``disabled``  the job is not configured, and is *not* claiming to have synced

``disabled`` exists so a Grafana integration that has no source contract yet can
be scheduled honestly. Reporting it as ``ok`` would put a green line in the log
for a pipeline that fetched nothing from a system nobody configured.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Protocol, runtime_checkable

#: Domain identifiers, used as job ids, log fields and status keys.
DOMAIN_SERVICENOW = "servicenow"
DOMAIN_WHATSAPP = "whatsapp"
DOMAIN_GRAFANA = "grafana"
#: The activity record's related data, synchronised into PostgreSQL: a cycle every
#: few minutes, and a nightly comparison at 03:00 Israel time.
DOMAIN_ACTIVITY_CHILDREN = "activity_children"
DOMAIN_ACTIVITY_CHILDREN_RECONCILE = "activity_children_reconcile"
#: The facts the Tickets, Requests and Problems dashboards draw that ServiceNow does not hold:
#: first responses, request forms, and the nature of a problem.
DOMAIN_RECORD_FACTS = "record_facts"

STATUS_OK = "ok"
STATUS_SKIPPED = "skipped"
STATUS_FAILED = "failed"
STATUS_DISABLED = "disabled"


@dataclass(frozen=True)
class JobOutcome:
    """One run of one domain job.

    ``detail`` carries counters and identifiers only. No message body, no record
    content and no credential ever reaches it: these values are logged, and a
    log is the easiest place in the system to leak something.
    """

    domain: str
    status: str
    #: Why, in a few machine-readable words - ``unchanged``, ``lock_held``,
    #: ``not_configured``. Present even on success, because "did nothing because
    #: nothing changed" and "did nothing" are different facts.
    reason: str | None = None
    detail: dict[str, Any] = field(default_factory=dict)
    elapsed_ms: int | None = None

    @property
    def ran(self) -> bool:
        """Whether this job actually attempted its pipeline."""
        return self.status in {STATUS_OK, STATUS_FAILED}

    def as_log_fields(self) -> dict[str, Any]:
        fields: dict[str, Any] = {
            "domain": self.domain,
            "status": self.status,
        }
        if self.reason is not None:
            fields["reason"] = self.reason
        if self.elapsed_ms is not None:
            fields["elapsed_ms"] = self.elapsed_ms
        fields.update(self.detail)
        return fields


class DisabledDomainJob:
    """A domain that cannot run, reported truthfully rather than fatally.

    Exists so one source's configuration problem cannot take the others down
    with it. A ServiceNow instance that is unreachable or misconfigured used to
    abort the whole scheduler before any job was built, which meant a typo in a
    ServiceNow URL silently stopped WhatsApp ingestion too - two unrelated
    sources, one failure.

    It reports `disabled`, never `ok`: a domain that did nothing because it
    could not start has not synchronised anything.
    """

    def __init__(self, domain: str, reason: str, detail: dict[str, Any] | None = None) -> None:
        self._domain = domain
        self._reason = reason
        self._detail = detail or {}

    @property
    def domain(self) -> str:
        return self._domain

    @property
    def enabled(self) -> bool:
        return False

    def run_once(self, *, trigger: str) -> JobOutcome:
        del trigger
        return JobOutcome(
            domain=self._domain,
            status=STATUS_DISABLED,
            reason=self._reason,
            detail=dict(self._detail),
        )


@runtime_checkable
class DomainJob(Protocol):
    """One source's pipeline, runnable once.

    Implementations must not raise. The scheduler wraps them defensively anyway,
    but a job that reports its own failure can say something useful about it,
    and a job that raises can only offer a traceback.
    """

    @property
    def domain(self) -> str: ...

    @property
    def enabled(self) -> bool: ...

    def run_once(self, *, trigger: str) -> JobOutcome: ...


__all__ = [
    "DOMAIN_ACTIVITY_CHILDREN",
    "DOMAIN_ACTIVITY_CHILDREN_RECONCILE",
    "DOMAIN_GRAFANA",
    "DOMAIN_RECORD_FACTS",
    "DOMAIN_SERVICENOW",
    "DOMAIN_WHATSAPP",
    "STATUS_DISABLED",
    "STATUS_FAILED",
    "STATUS_OK",
    "STATUS_SKIPPED",
    "DisabledDomainJob",
    "DomainJob",
    "JobOutcome",
]
