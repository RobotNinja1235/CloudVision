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
    configured: bool = Field(
        default=False,
        description="Grafana is set up in this deployment: there is something to look at in the "
        "Grafana category of the sources window, even before the DCI source reads it",
    )


class PostgresSourceResponse(BaseModel):
    """CloudVision's own database, where what it knows is kept."""

    status: SourceStatus
    database: str | None = None
    server_version: str | None = None
    size_bytes: int | None = None
    tables: int | None = None
    rows_estimate: int | None = Field(
        default=None, description="The planner's estimate, summed: the popup is opened often"
    )


class KnowledgeSourcesResponse(BaseModel):
    """Everything the popup renders."""

    generated_at: datetime
    whatsapp: WhatsAppSourceResponse
    servicenow: ServiceNowSourceResponse
    grafana_dci: GrafanaDciSourceResponse
    postgres: PostgresSourceResponse


class WhatsAppValidationResponse(BaseModel):
    """What a staged candidate turned out to be, before anything was changed.

    The first half of the two-step upload. Nothing in the system has moved when
    this is returned: the candidate is on disk under `input-export/.staging/`,
    the canonical export is untouched, and no row has been written. It exists so
    the operator can be told what they are about to do and then say yes.

    Counters and identifiers only. No message text, no sender, no file path.
    """

    #: Echoed back and required by the commit call. It identifies the exact
    #: bytes that were validated, so a confirmation cannot be applied to a
    #: candidate the operator never saw.
    token: str = Field(description="Identity of the staged candidate, to confirm with")
    valid: bool = Field(description="The file is a WhatsApp export this system will accept")
    file_bytes: int = Field(description="Size of the staged upload")
    messages_in_file: int = Field(description="Messages the parser read from the whole file")
    messages_new: int = Field(description="Canonical messages this upload would add")
    already_imported: bool = Field(
        default=False,
        description="These exact bytes have already been imported under these semantics",
    )
    semantics_drift: bool = Field(
        default=False,
        description=(
            "Stored rows were produced under a different interpretation. Importing is "
            "refused until an operator reconciles it."
        ),
    )
    semantics_changed_fields: list[str] = Field(
        default_factory=list, description="Which interpretation settings disagree"
    )


class WhatsAppImportResponse(BaseModel):
    """What one upload actually did.

    Counters and identifiers only. No message text, no sender, no file path: a
    response body is the easiest place for chat content to escape into a browser
    console, a log aggregator or a screenshot, and nothing here needs it.

    The two message counters mean different things and both are shown, because
    together they are the evidence that the upload was cheap:
    `messages_in_file` is the whole conversation the operator uploaded, and
    `messages_new` is the part CloudVision did not already have.
    """

    accepted: bool = Field(description="The file was validated and is now the current export")
    file_bytes: int = Field(description="Size of the accepted upload")
    messages_in_file: int = Field(description="Messages the parser read from the whole file")
    messages_new: int = Field(description="Canonical messages this upload added")
    messages_skipped: int = Field(
        description="Messages recognised as already-held history and skipped before any work"
    )
    already_imported: bool = Field(
        default=False,
        description="These exact bytes had already been imported under these semantics",
    )
    ingest_batch_id: int | None = Field(
        default=None, description="The batch row this ingestion wrote under"
    )
    source_import_id: int | None = Field(default=None, description="The import row it recorded")
    #: Whether the conversation was re-grouped before this response returned.
    #:
    #: False means the export is imported and durable but the projection every
    #: reader resolves is still the previous one; the next scheduler cycle
    #: rebuilds it. It is reported rather than hidden because it is the
    #: difference between "the page is correct now" and "the page will be
    #: correct shortly".
    projected: bool = Field(default=True)
    #: How far this request actually got, as one of `ingested`, `projected`,
    #: `promoted`. Reported truthfully rather than collapsed into a boolean,
    #: because the three have different consequences for the operator and an
    #: independent review found the previous version claiming "the previous file
    #: is unchanged" in cases where the canonical file had already been
    #: replaced.
    stage: str = Field(default="promoted", description="The furthest stage this request reached")
    #: Whether the canonical `_chat.txt` was replaced by this request. False
    #: means the staged candidate is still staged and the previous export is
    #: still the live one.
    canonical_replaced: bool = Field(default=True)


__all__ = [
    "GrafanaDciSourceResponse",
    "KnowledgeSourcesResponse",
    "PostgresSourceResponse",
    "ServiceNowSourceResponse",
    "SourceStatus",
    "WhatsAppImportResponse",
    "WhatsAppSourceResponse",
    "WhatsAppValidationResponse",
]
