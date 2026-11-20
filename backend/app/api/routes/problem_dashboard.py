"""The Problems dashboard's endpoints.

Four read-only endpoints, one per panel: the rail, time to resolution, age in investigation, and
the nature of the problems by team. Each is its own request so the page loads panel by panel.
They take the shared time range and an optional ``team``; there is no Impact, because nothing on a
problem says one.

Every number is computed by PostgreSQL in :mod:`app.services.dashboards.problems`. The route
module is included **before** the older problem routes in :mod:`app.api.router`, because those end
in a ``/{sys_id}`` catch-all that would otherwise answer ``/board`` as a record that does not
exist.
"""

from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, HTTPException, Query, status

from app.api.dashboard_support import (
    SearchLimit,
    SearchOffset,
    SearchSpecDep,
    SearchText,
    applied_range,
    search_error,
)
from app.api.deps import SessionDep, TeamQuery
from app.schemas.dashboards import (
    BoardResponse,
    DurationResponse,
    NatureResponse,
    RecordDetail,
    SearchField,
    SearchFieldsResponse,
    SearchRecordsResponse,
    StatusRecordsResponse,
)
from app.schemas.time_range import TimeRangeDep
from app.services.dashboards import common, details, problems
from app.services.dashboards.search_filters import FilterError, describe

router = APIRouter(prefix="/analytics/problems")

LimitQuery = Annotated[
    int,
    Query(
        ge=1,
        le=common.MAX_RECORDS,
        description="How many records to return; bounded so this stays a list, not an export",
    ),
]


@router.get(
    "/board",
    response_model=BoardResponse,
    status_code=status.HTTP_200_OK,
    summary="The period's problems by status, for the rail",
)
def read_board(session: SessionDep, window: TimeRangeDep, team: TeamQuery = None) -> BoardResponse:
    return BoardResponse(
        applied_range=applied_range(window),
        **problems.board(session, window, team=team),
    )


@router.get(
    "/status-records",
    response_model=StatusRecordsResponse,
    status_code=status.HTTP_200_OK,
    summary="A page of the problems in one stage of the rail",
)
def read_status_records(
    session: SessionDep,
    window: TimeRangeDep,
    status_key: Annotated[str, Query(alias="status", description="The stage's stored value")],
    team: TeamQuery = None,
    offset: Annotated[int, Query(ge=0, description="Rows to skip")] = 0,
    limit: Annotated[int, Query(ge=1, le=common.MAX_RECORDS, description="Rows in the page")] = 10,
) -> StatusRecordsResponse:
    try:
        page = problems.records(
            session, window, status=status_key, team=team, offset=offset, limit=limit
        )
    except ValueError as exc:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, detail=str(exc)) from exc
    return StatusRecordsResponse(applied_range=applied_range(window), **page)


@router.get(
    "/bar-records",
    response_model=StatusRecordsResponse,
    status_code=status.HTTP_200_OK,
    summary="A page of the problems behind one team's bar (or one nature segment) of a chart",
)
def read_bar_records(
    session: SessionDep,
    window: TimeRangeDep,
    panel: Annotated[str, Query(description="`resolution`, `investigation` or `nature`")],
    team: TeamQuery = None,
    group: Annotated[
        str | None,
        Query(description="A bar: an assignment group's sys_id, or `none`. Absent is every bar."),
    ] = None,
    nature: Annotated[
        str | None, Query(description="A nature segment's key; only for `nature`")
    ] = None,
    offset: Annotated[int, Query(ge=0, description="Rows to skip")] = 0,
    limit: Annotated[int, Query(ge=1, le=common.MAX_RECORDS, description="Rows in the page")] = 10,
) -> StatusRecordsResponse:
    try:
        page = problems.bar_records(
            session,
            window,
            panel=panel,
            group=group,
            nature_key=nature,
            team=team,
            offset=offset,
            limit=limit,
        )
    except ValueError as exc:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, detail=str(exc)) from exc
    return StatusRecordsResponse(applied_range=applied_range(window), **page)


@router.get(
    "/search-records",
    response_model=SearchRecordsResponse,
    status_code=status.HTTP_200_OK,
    summary="A page of every problem, narrowed by the words typed in the page's search",
)
def read_search_records(
    session: SessionDep,
    spec: SearchSpecDep,
    q: SearchText = "",
    offset: SearchOffset = 0,
    limit: SearchLimit = 10,
) -> SearchRecordsResponse:
    try:
        page = problems.search(
            session,
            q,
            offset=offset,
            limit=limit,
            conditions=spec.conditions,
            match=spec.match,
            sort=spec.sort,
        )
    except FilterError as exc:
        raise search_error(exc) from exc
    return SearchRecordsResponse(query=q, **page)


@router.get(
    "/search-fields",
    response_model=SearchFieldsResponse,
    status_code=status.HTTP_200_OK,
    summary="The fields the problems list can be filtered and ordered by, with their choices",
)
def read_search_fields(session: SessionDep) -> SearchFieldsResponse:
    return SearchFieldsResponse(
        fields=[
            SearchField.model_validate(item) for item in describe(problems.search_fields(), session)
        ]
    )


@router.get(
    "/record/{sys_id}",
    response_model=RecordDetail,
    status_code=status.HTTP_200_OK,
    summary="One problem in full, for the dialog a row opens",
)
def read_record(session: SessionDep, sys_id: str) -> RecordDetail:
    found = details.problem(session, sys_id)
    if found is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, detail="problem not found")
    return RecordDetail(**found)


@router.get(
    "/resolution-duration",
    response_model=DurationResponse,
    status_code=status.HTTP_200_OK,
    summary="Average time to resolution, by team, and the slowest problems",
)
def read_resolution_duration(
    session: SessionDep,
    window: TimeRangeDep,
    team: TeamQuery = None,
    limit: LimitQuery = common.DEFAULT_RECORDS,
) -> DurationResponse:
    return DurationResponse(
        applied_range=applied_range(window),
        **problems.resolution_duration(session, window, team=team, limit=limit),
    )


@router.get(
    "/investigation-duration",
    response_model=DurationResponse,
    status_code=status.HTTP_200_OK,
    summary="How long the problems still under investigation have been open, by team",
)
def read_investigation_duration(
    session: SessionDep,
    window: TimeRangeDep,
    team: TeamQuery = None,
    limit: LimitQuery = common.DEFAULT_RECORDS,
) -> DurationResponse:
    return DurationResponse(
        applied_range=applied_range(window),
        **problems.investigation_age(session, window, team=team, limit=limit),
    )


@router.get(
    "/nature",
    response_model=NatureResponse,
    status_code=status.HTTP_200_OK,
    summary="The nature of the period's problems, by team",
)
def read_nature(
    session: SessionDep, window: TimeRangeDep, team: TeamQuery = None
) -> NatureResponse:
    return NatureResponse(
        applied_range=applied_range(window),
        **problems.nature(session, window, team=team),
    )


__all__ = ["router"]
