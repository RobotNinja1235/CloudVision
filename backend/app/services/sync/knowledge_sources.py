"""What CloudVision actually knows, and how current each source of it is.

Three sources, three genuinely different questions, and the honest answer to
each is read from what the database records rather than from configuration or
intent:

``Whatsapp``
    A file somebody exported and imported. Freshness has *two* dates, and
    conflating them is the mistake this module exists to avoid: the newest
    message the export contained, and the moment CloudVision read it. An export
    taken on Monday and imported on Friday is four days stale no matter how
    recently the import ran, and showing only the import time would present it
    as current.

``ServiceNow``
    A scheduled pull. Freshness is the last run that *succeeded* - a failed or
    partial run afterwards does not make the mirror any newer, and must never
    be allowed to stand in as the latest success.

``Grafana DCI``
    Nothing yet. No job writes ``dci_observations`` and none records a
    ``grafana_sync`` run, so the truthful answer is that it is not connected.

That last one is the reason this module reads data instead of returning a
constant. "Not connected" is a *finding* here, not a hardcoded string: it is
derived from the same tables the other two use, so the day an ingestion path
starts writing DCI observations this reports connected without anyone
remembering to come back and edit it. A literal would have been less code and
would have gone stale silently.

**Nothing here reads a credential, a URL or a host.** ServiceNow's status comes
from ``sync_runs``; whether it is configured at all comes from a boolean the
settings object already computes. The popup this feeds is visible to anyone who
can open CloudVision, and the safest way to keep a secret out of a response is
for the code that builds it never to hold one.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, datetime

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.models.common import SOURCE_SERVICENOW, SOURCE_WHATSAPP
from app.models.dci import DciObservation
from app.models.sync import SourceImport, SyncRun
from app.models.whatsapp import WhatsAppMessage, WhatsAppMessageOccurrence
from app.services.whatsapp.source_key import occurred_at

#: A source that has data and a time to prove it.
STATUS_READY = "ready"

#: Reachable in principle, but nothing has been successfully loaded yet. A
#: WhatsApp export nobody has imported; a ServiceNow that has never completed a
#: run.
STATUS_EMPTY = "empty"

#: The deployment has not been told how to reach it.
STATUS_NOT_CONFIGURED = "not_configured"

#: No ingestion path exists. Not a failure, and not a misconfiguration - the
#: work has not been built.
STATUS_NOT_CONNECTED = "not_connected"

#: The run outcome that counts. ``partial`` is deliberately excluded: a run
#: that half-worked left the mirror in a state nobody should describe as a
#: successful synchronisation.
RUN_SUCCEEDED = "succeeded"

#: How a Grafana/DCI ingestion would announce itself in the audit trail. The
#: value already exists in ``RUN_TYPES``; nothing writes it yet.
RUN_TYPE_GRAFANA = "grafana_sync"


@dataclass(frozen=True)
class WhatsAppSourceStatus:
    """The WhatsApp export, and the two dates that describe it."""

    status: str
    #: Newest message inside the most recent successfully imported export.
    export_contains_through: datetime | None = None
    #: When CloudVision committed that import.
    imported_at: datetime | None = None


@dataclass(frozen=True)
class ServiceNowSourceStatus:
    """The ServiceNow mirror, and when it was last genuinely refreshed."""

    status: str
    last_successful_sync_at: datetime | None = None


@dataclass(frozen=True)
class GrafanaDciSourceStatus:
    """The DCI dashboard, which CloudVision does not yet ingest."""

    status: str
    last_successful_sync_at: datetime | None = None


@dataclass(frozen=True)
class KnowledgeSourcesStatus:
    """Everything the knowledge-source popup needs, and nothing else."""

    generated_at: datetime
    whatsapp: WhatsAppSourceStatus
    servicenow: ServiceNowSourceStatus
    grafana_dci: GrafanaDciSourceStatus


def whatsapp_status(session: Session) -> WhatsAppSourceStatus:
    """The most recent WhatsApp export that was committed, and how far it reached.

    "Most recent" is by ``finished_at``, not by id: imports can be run out of
    order - an older export loaded after a newer one to backfill a gap - and
    the newest row is not always the newest data. A run that is still going, or
    that failed, is not a source of truth about anything.

    ``export_contains_through`` is read through the occurrence table, which is
    what ties a canonical message to the specific import that carried it. A
    message may have arrived in several exports; this asks what *this* one
    contained, which is the only question whose answer describes the file.
    """
    latest = session.execute(
        select(SourceImport)
        .where(
            SourceImport.source_name == SOURCE_WHATSAPP,
            SourceImport.status == RUN_SUCCEEDED,
            SourceImport.finished_at.is_not(None),
        )
        .order_by(SourceImport.finished_at.desc(), SourceImport.id.desc())
        .limit(1)
    ).scalar_one_or_none()

    if latest is None:
        return WhatsAppSourceStatus(status=STATUS_EMPTY)

    # The newest message this import carried. `max(source_key)` is the newest
    # *instant* because the key's high bits are the timestamp, so the ordering
    # that used to need a timestamp column is the same ordering here.
    newest_key = session.execute(
        select(func.max(WhatsAppMessage.source_key))
        .select_from(WhatsAppMessageOccurrence)
        .join(
            WhatsAppMessage,
            WhatsAppMessage.id == WhatsAppMessageOccurrence.whatsapp_message_id,
        )
        .where(WhatsAppMessageOccurrence.source_import_id == latest.id)
    ).scalar_one_or_none()
    contains_through = occurred_at(newest_key) if newest_key is not None else None

    return WhatsAppSourceStatus(
        status=STATUS_READY,
        export_contains_through=contains_through,
        imported_at=latest.finished_at,
    )


def servicenow_status(session: Session, *, configured: bool) -> ServiceNowSourceStatus:
    """When ServiceNow last completed a synchronisation successfully.

    ``configured`` is passed in as a boolean rather than read from settings
    here, so this function never touches the object holding the password. The
    caller answers "can this deployment reach ServiceNow at all"; this answers
    "and when did it last work".
    """
    if not configured:
        return ServiceNowSourceStatus(status=STATUS_NOT_CONFIGURED)

    last_success = _last_successful_run(session, source_name=SOURCE_SERVICENOW)
    if last_success is None:
        return ServiceNowSourceStatus(status=STATUS_EMPTY)
    return ServiceNowSourceStatus(status=STATUS_READY, last_successful_sync_at=last_success)


def grafana_dci_status(session: Session) -> GrafanaDciSourceStatus:
    """Whether CloudVision holds any DCI data of its own.

    Read rather than asserted. Today both halves are empty and the answer is
    "not connected"; the day something ingests DCI, this becomes ready on its
    own. Reporting a dashboard as live because a URL is configured somewhere
    would be describing Grafana's health, not CloudVision's knowledge.
    """
    observed = session.execute(
        select(func.count()).select_from(DciObservation).limit(1)
    ).scalar_one()
    last_success = _last_successful_run(session, run_type=RUN_TYPE_GRAFANA)

    if not observed and last_success is None:
        return GrafanaDciSourceStatus(status=STATUS_NOT_CONNECTED)
    return GrafanaDciSourceStatus(status=STATUS_READY, last_successful_sync_at=last_success)


def _last_successful_run(
    session: Session,
    *,
    source_name: str | None = None,
    run_type: str | None = None,
) -> datetime | None:
    """The finish time of the newest run that actually succeeded.

    The ``status`` filter is the whole point. Taking the newest run of any
    outcome would let this morning's failure present itself as the last
    successful synchronisation, which is the exact inversion of what an
    operator reads this to find out.
    """
    statement = select(func.max(SyncRun.finished_at)).where(
        SyncRun.status == RUN_SUCCEEDED,
        SyncRun.finished_at.is_not(None),
    )
    if source_name is not None:
        statement = statement.where(SyncRun.source_name == source_name)
    if run_type is not None:
        statement = statement.where(SyncRun.run_type == run_type)
    return session.execute(statement).scalar_one_or_none()


def build_status(session: Session, *, servicenow_configured: bool) -> KnowledgeSourcesStatus:
    """All three sources, as they actually are."""
    return KnowledgeSourcesStatus(
        generated_at=datetime.now(tz=UTC),
        whatsapp=whatsapp_status(session),
        servicenow=servicenow_status(session, configured=servicenow_configured),
        grafana_dci=grafana_dci_status(session),
    )


__all__ = [
    "RUN_SUCCEEDED",
    "RUN_TYPE_GRAFANA",
    "STATUS_EMPTY",
    "STATUS_NOT_CONFIGURED",
    "STATUS_NOT_CONNECTED",
    "STATUS_READY",
    "GrafanaDciSourceStatus",
    "KnowledgeSourcesStatus",
    "ServiceNowSourceStatus",
    "WhatsAppSourceStatus",
    "build_status",
    "grafana_dci_status",
    "servicenow_status",
    "whatsapp_status",
]
