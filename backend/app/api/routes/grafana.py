"""What Grafana returned, as the "Grafana" category of the sources window shows it.

Two reads, from the database. They contact nothing: what was asked of Grafana and what it answered
was kept as it happened (:mod:`app.services.dci.captures`), so they answer when Grafana does not -
which is the moment someone opens the window to ask what, exactly, Grafana said."""

from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, HTTPException, Path, status

from app.api.deps import SessionDep, SettingsDep
from app.schemas.grafana import GrafanaOutputResponse, GrafanaOverviewResponse
from app.services.dci import overview

router = APIRouter(prefix="/grafana")


@router.get(
    "/overview",
    response_model=GrafanaOverviewResponse,
    status_code=status.HTTP_200_OK,
    summary="What CloudVision is told about Grafana, what it asked, and what Grafana answered",
)
def read_grafana_overview(session: SessionDep, settings: SettingsDep) -> GrafanaOverviewResponse:
    """The configuration (names, never a credential), the DCI sync's last run, and every request.

    Each request carries a summary of its answer - a dashboard's panels and variables, a query's
    frames with their fields, types and a few rows. The answer itself is a separate read
    (``/requests/{phase}/{purpose}/output``): it can be large.
    """
    return GrafanaOverviewResponse.model_validate(overview.build(session, settings))


@router.get(
    "/requests/{phase}/{purpose}/output",
    response_model=GrafanaOutputResponse,
    status_code=status.HTTP_200_OK,
    summary="The answer Grafana gave to one request, as much of it as was kept",
)
def read_grafana_output(
    phase: Annotated[str, Path(pattern="^(sync|inspection)$")],
    purpose: Annotated[str, Path(pattern=r"^[a-z]{1,16}(:[0-9]{1,9})?$")],
    session: SessionDep,
    settings: SettingsDep,
) -> GrafanaOutputResponse:
    found = overview.read_output(session, settings, phase=phase, purpose=purpose)
    if found is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "no such request of Grafana is kept")
    return GrafanaOutputResponse.model_validate(found)
