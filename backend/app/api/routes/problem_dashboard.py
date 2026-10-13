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

from fastapi import APIRouter, Query, status

from app.api.dashboard_support import applied_range
from app.api.deps import SessionDep, TeamQuery
from app.schemas.dashboards import BoardResponse, DurationResponse, NatureResponse
from app.schemas.time_range import TimeRangeDep
from app.services.dashboards import common, problems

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
