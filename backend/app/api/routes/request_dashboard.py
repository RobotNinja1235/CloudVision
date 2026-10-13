"""The Requests dashboard's endpoints.

Two read-only endpoints: the rail, and one resource panel at a time. Four panels, one route -
``/resources/{resource}`` - because they are the same question asked of four columns, and
because each is its own request so a slow or failing one cannot hold up the other three.

Every number is computed by PostgreSQL in :mod:`app.services.dashboards.request_items`.
"""

from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Query, status

from app.api.dashboard_support import applied_range, impacts_dependency
from app.api.deps import SessionDep, TeamQuery
from app.schemas.dashboards import BoardResponse, ResourceKey, ResourceResponse
from app.schemas.time_range import TimeRangeDep
from app.services.dashboards import common, request_items
from app.services.dashboards.vocabulary import REQUEST_IMPACTS

router = APIRouter(prefix="/analytics/requests")

ImpactsDep = Annotated[tuple[str, ...], impacts_dependency(REQUEST_IMPACTS)]


@router.get(
    "/board",
    response_model=BoardResponse,
    status_code=status.HTTP_200_OK,
    summary="The period's requests by status, for the rail",
)
def read_board(
    session: SessionDep, window: TimeRangeDep, impacts: ImpactsDep, team: TeamQuery = None
) -> BoardResponse:
    return BoardResponse(
        applied_range=applied_range(window),
        impacts=list(impacts),
        **request_items.board(session, window, team=team, impacts=impacts),
    )


@router.get(
    "/resources/{resource}",
    response_model=ResourceResponse,
    status_code=status.HTTP_200_OK,
    summary="The projects and requests that asked for the most of one resource",
)
def read_resource(
    resource: ResourceKey,
    session: SessionDep,
    window: TimeRangeDep,
    impacts: ImpactsDep,
    team: TeamQuery = None,
    limit: Annotated[
        int,
        Query(
            ge=1,
            le=common.MAX_RECORDS,
            description="How many requests to return; bounded so this stays a list",
        ),
    ] = common.DEFAULT_RECORDS,
) -> ResourceResponse:
    return ResourceResponse(
        applied_range=applied_range(window),
        impacts=list(impacts),
        resource=resource,
        **request_items.resource(
            session, window, kind=resource, team=team, impacts=impacts, limit=limit
        ),
    )


__all__ = ["router"]
