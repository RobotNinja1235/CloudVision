"""WhatsApp conversation grouping and ServiceNow correlation.

Deterministic and entirely local. It reads one successful WhatsApp import and
the ServiceNow mirrors, and writes conversation groups and correlation links.
It calls nothing: no ServiceNow, no Grafana, no model, no network.
"""

from __future__ import annotations

from app.services.whatsapp_correlation.service import (
    CorrelationOutcome,
    WhatsAppCorrelationService,
)
from app.services.whatsapp_correlation.types import (
    CORRELATION_VERSION,
    EVIDENCE_SCHEMA_VERSION,
    GROUPING_VERSION,
    CorrelationCounters,
    GroupingConfig,
)

__all__ = [
    "CORRELATION_VERSION",
    "EVIDENCE_SCHEMA_VERSION",
    "GROUPING_VERSION",
    "CorrelationCounters",
    "CorrelationOutcome",
    "GroupingConfig",
    "WhatsAppCorrelationService",
]
