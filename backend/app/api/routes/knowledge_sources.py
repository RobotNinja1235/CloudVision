"""What CloudVision knows, and how current each source of it is.

One read-only route, feeding the knowledge-source popup on the AI page.

It contacts nothing. Every answer comes from what the database already
recorded - imports, synchronisation runs, observations - so a ServiceNow outage
does not also take down the endpoint that would tell somebody the mirror has
stopped moving. That is the same reasoning the sync status route was built on,
and it matters more here: this is the surface a person opens *because*
something looks wrong.

Testing connectivity is deliberately not attempted, and not only for latency. A
liveness probe against ServiceNow from an unauthenticated endpoint would let
anyone who can reach CloudVision drive traffic at the instance, and CloudVision
is strictly GET-only against ServiceNow - a rule that is easiest to keep when no
code path here reaches out at all.
"""

from __future__ import annotations

from fastapi import APIRouter, status

from app.api.deps import SessionDep, SettingsDep
from app.schemas.knowledge_sources import (
    GrafanaDciSourceResponse,
    KnowledgeSourcesResponse,
    ServiceNowSourceResponse,
    WhatsAppSourceResponse,
)
from app.services.sync import knowledge_sources

router = APIRouter(prefix="/knowledge")


@router.get(
    "/sources",
    response_model=KnowledgeSourcesResponse,
    status_code=status.HTTP_200_OK,
    summary="Freshness of the sources CloudVision answers from",
)
def read_knowledge_sources(
    session: SessionDep,
    settings: SettingsDep,
) -> KnowledgeSourcesResponse:
    """The three knowledge sources, as they actually are.

    Always ``200``. "Nothing has been imported" and "this is not connected" are
    answers, not faults, and returning an error status for them would make a
    correctly configured deployment that simply has no WhatsApp export look
    broken to anything watching this path.

    Only ``servicenow_is_configured`` crosses from settings into this handler -
    a boolean, computed by the settings object from values this module never
    sees. The URL, the username and the password stay where they are.
    """
    report = knowledge_sources.build_status(
        session,
        servicenow_configured=settings.servicenow_is_configured,
    )
    return KnowledgeSourcesResponse(
        generated_at=report.generated_at,
        whatsapp=WhatsAppSourceResponse(
            status=report.whatsapp.status,  # type: ignore[arg-type]
            export_contains_through=report.whatsapp.export_contains_through,
            imported_at=report.whatsapp.imported_at,
        ),
        servicenow=ServiceNowSourceResponse(
            status=report.servicenow.status,  # type: ignore[arg-type]
            last_successful_sync_at=report.servicenow.last_successful_sync_at,
        ),
        grafana_dci=GrafanaDciSourceResponse(
            status=report.grafana_dci.status,  # type: ignore[arg-type]
            last_successful_sync_at=report.grafana_dci.last_successful_sync_at,
        ),
    )


__all__ = ["router"]
