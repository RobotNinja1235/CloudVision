"""The domain jobs the CloudVision scheduler owns.

One module per source. Each knows how to run its own pipeline once and report
what happened; none of them knows about scheduling, and none of them knows about
the others. That separation is the point: a WhatsApp export that fails to parse
must not be able to affect a ServiceNow cycle that already committed, and a
Grafana integration that does not exist yet must not be able to stop either.
"""

from app.jobs.domains.base import (
    DOMAIN_GRAFANA,
    DOMAIN_SERVICENOW,
    DOMAIN_WHATSAPP,
    STATUS_DISABLED,
    STATUS_FAILED,
    STATUS_OK,
    STATUS_SKIPPED,
    DomainJob,
    JobOutcome,
)

__all__ = [
    "DOMAIN_GRAFANA",
    "DOMAIN_SERVICENOW",
    "DOMAIN_WHATSAPP",
    "STATUS_DISABLED",
    "STATUS_FAILED",
    "STATUS_OK",
    "STATUS_SKIPPED",
    "DomainJob",
    "JobOutcome",
]
