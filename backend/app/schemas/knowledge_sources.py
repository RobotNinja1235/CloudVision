"""What the knowledge-source popup is allowed to know.

Three narrow models and no passthrough. Every field here is one somebody chose
to publish: a status word, and timestamps describing how current the data is.

There is deliberately no ``detail`` dictionary, no ``config`` object and no
``extra`` passthrough - the shapes the rest of this API uses for supplementary
payloads. A free-form field is how a credential eventually reaches a response
that nobody re-reviewed, because the field was added for a hostname in one
phase and filled from a settings dump in the next. The models below cannot
carry a secret, because they have nowhere to put one.

Endpoints, hostnames, usernames, passwords, tokens and authorization headers
are absent for the same reason, and a test asserts on the serialized shape
rather than trusting this docstring.
"""

from __future__ import annotations

from datetime import datetime
from typing import Literal

from pydantic import BaseModel, Field

#: How current a source is.
#:
#: ``ready``           data is present, and the timestamps say how fresh.
#: ``empty``           reachable, but nothing has been successfully loaded.
#: ``not_configured``  this deployment has not been told how to reach it.
#: ``not_connected``   no ingestion path exists yet.
SourceStatus = Literal["ready", "empty", "not_configured", "not_connected"]


class WhatsAppSourceResponse(BaseModel):
    """The WhatsApp export, described by two different dates.

    They answer different questions and the popup shows both. *How current is
    the data* is ``export_contains_through``; *when did CloudVision read it* is
    ``imported_at``. An export taken on Monday and imported on Friday is stale
    data freshly loaded, and one timestamp cannot say that.
    """

    status: SourceStatus
    export_contains_through: datetime | None = Field(
        default=None,
        description="Newest WhatsApp message inside the latest successfully imported export",
    )
    imported_at: datetime | None = Field(
        default=None,
        description="When CloudVision committed that import",
    )


class ServiceNowSourceResponse(BaseModel):
    """The ServiceNow mirror's freshness.

    ``last_successful_sync_at`` is the last run that *succeeded*. A failure
    since then leaves this where it was, because a failed run did not refresh
    anything and reporting it here would describe the mirror as newer than it
    is.
    """

    status: SourceStatus
    last_successful_sync_at: datetime | None = Field(
        default=None,
        description="Finish time of the most recent successful synchronisation",
    )


class GrafanaDciSourceResponse(BaseModel):
    """The DCI dashboard, which CloudVision does not yet ingest."""

    status: SourceStatus
    last_successful_sync_at: datetime | None = Field(
        default=None,
        description="Finish time of the most recent successful ingestion, once one exists",
    )


class KnowledgeSourcesResponse(BaseModel):
    """Everything the popup renders."""

    generated_at: datetime
    whatsapp: WhatsAppSourceResponse
    servicenow: ServiceNowSourceResponse
    grafana_dci: GrafanaDciSourceResponse


__all__ = [
    "GrafanaDciSourceResponse",
    "KnowledgeSourcesResponse",
    "ServiceNowSourceResponse",
    "SourceStatus",
    "WhatsAppSourceResponse",
]
