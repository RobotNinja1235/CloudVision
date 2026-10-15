"""The Requests dashboard's endpoints.

Two read-only endpoints: the rail, and one resource panel at a time. Four panels, one route -
``/resources/{resource}`` - because they are the same question asked of four columns, and
because each is its own request so a slow or failing one cannot hold up the other three.

Every number is computed by PostgreSQL in :mod:`app.services.dashboards.request_items`.
"""

from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, HTTPException, Query, status

from app.api.dashboard_support import (
    applied_range,
    impacts_dependency,
    requester_dependency,
)
from app.api.deps import SessionDep, TeamQuery
from app.schemas.dashboards import (
    BoardResponse,
    RecordDetail,
    ResourceKey,
    ResourceResponse,
    StatusRecordsResponse,
)
from app.schemas.time_range import TimeRangeDep
from app.services.dashboards import common, details, request_items
from app.services.dashboards.vocabulary import REQUEST_IMPACTS

router = APIRouter(prefix="/analytics/requests")

ImpactsDep = Annotated[tuple[str, ...], impacts_dependency(REQUEST_IMPACTS)]
RequesterDep = Annotated[str, requester_dependency()]


@router.get(
    "/board",
    response_model=BoardResponse,
    status_code=status.HTTP_200_OK,
    summary="The period's requests by status, for the rail",
)
def read_board(
    session: SessionDep,
    window: TimeRangeDep,
    impacts: ImpactsDep,
    requester: RequesterDep,
    team: TeamQuery = None,
) -> BoardResponse:
    return BoardResponse(
        applied_range=applied_range(window),
        impacts=list(impacts),
        requester=requester,
        **request_items.board(session, window, team=team, impacts=impacts, requester=requester),
    )


@router.get(
    "/status-records",
    response_model=StatusRecordsResponse,
    status_code=status.HTTP_200_OK,
    summary="A page of the requests in one stage of the rail",
)
def read_status_records(
    session: SessionDep,
    window: TimeRangeDep,
    impacts: ImpactsDep,
    requester: RequesterDep,
    status_key: Annotated[str, Query(alias="status", description="The stage's stored value")],
    team: TeamQuery = None,
    offset: Annotated[int, Query(ge=0, description="Rows to skip")] = 0,
    limit: Annotated[int, Query(ge=1, le=common.MAX_RECORDS, description="Rows in the page")] = 10,
) -> StatusRecordsResponse:
    try:
        page = request_items.records(
            session,
            window,
            status=status_key,
            team=team,
            impacts=impacts,
            requester=requester,
            offset=offset,
            limit=limit,
        )
    except ValueError as exc:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, detail=str(exc)) from exc
    return StatusRecordsResponse(
        applied_range=applied_range(window), impacts=list(impacts), requester=requester, **page
    )


@router.get(
    "/bar-records",
    response_model=StatusRecordsResponse,
    status_code=status.HTTP_200_OK,
    summary="A page of the requests behind one project's bar of a resource chart",
)
def read_bar_records(
    session: SessionDep,
    window: TimeRangeDep,
    impacts: ImpactsDep,
    requester: RequesterDep,
    resource: ResourceKey,
    team: TeamQuery = None,
    project: Annotated[
        str | None,
        Query(description="A bar: a project's sys_id, or `none`. Absent is every bar."),
    ] = None,
    offset: Annotated[int, Query(ge=0, description="Rows to skip")] = 0,
    limit: Annotated[int, Query(ge=1, le=common.MAX_RECORDS, description="Rows in the page")] = 10,
) -> StatusRecordsResponse:
    page = request_items.bar_records(
        session,
        window,
        kind=resource,
        project=project,
        team=team,
        impacts=impacts,
        requester=requester,
        offset=offset,
        limit=limit,
    )
    return StatusRecordsResponse(
        applied_range=applied_range(window), impacts=list(impacts), requester=requester, **page
    )


@router.get(
    "/record/{sys_id}",
    response_model=RecordDetail,
    status_code=status.HTTP_200_OK,
    summary="One request in full, for the dialog a row opens",
)
def read_record(session: SessionDep, sys_id: str) -> RecordDetail:
    found = details.request_item(session, sys_id)
    if found is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, detail="request not found")
    return RecordDetail(**found)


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
    requester: RequesterDep,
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
        requester=requester,
        resource=resource,
        **request_items.resource(
            session,
            window,
            kind=resource,
            team=team,
            impacts=impacts,
            requester=requester,
            limit=limit,
        ),
    )


__all__ = ["router"]
