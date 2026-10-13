"""The Tickets dashboard's endpoints.

Three read-only endpoints, one per panel, so the page loads panel by panel: a slow query cannot
hold up the rest and one failure cannot blank the page. Thin by design - parse, delegate,
serialise - and every number is computed by PostgreSQL in :mod:`app.services.dashboards.tickets`.

All three take the one shared time range, an optional ``team`` (one assignment group, by
``sys_id``) and an optional, repeatable ``impact``. They share a population - the tickets opened
in the range - so the panels can be compared with each other.

There is no false-urgent endpoint. The instance holds no rule for which urgent tickets were not
urgent, and CloudVision does not invent one; the page says the panel is unavailable until it does.
"""

from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Query, status

from app.api.dashboard_support import applied_range, impacts_dependency
from app.api.deps import SessionDep, TeamQuery
from app.schemas.dashboards import BoardResponse, DurationResponse
from app.schemas.time_range import TimeRangeDep
from app.services.dashboards import common, tickets
from app.services.dashboards.vocabulary import TICKET_IMPACTS

router = APIRouter(prefix="/analytics/incidents")

ImpactsDep = Annotated[tuple[str, ...], impacts_dependency(TICKET_IMPACTS)]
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
    summary="The period's tickets by status, for the rail",
)
def read_board(
    session: SessionDep, window: TimeRangeDep, impacts: ImpactsDep, team: TeamQuery = None
) -> BoardResponse:
    """New, waiting for the caller, in progress and closed - the tickets opened in the range,
    by the stage ``u_new_status`` says each is in now. A ticket with no status, or one this page
    does not know, is counted apart and never dropped."""
    return BoardResponse(
        applied_range=applied_range(window),
        impacts=list(impacts),
        **tickets.board(session, window, team=team, impacts=impacts),
    )


@router.get(
    "/first-response",
    response_model=DurationResponse,
    status_code=status.HTTP_200_OK,
    summary="Average time to the first response, by team, and the slowest tickets",
)
def read_first_response(
    session: SessionDep,
    window: TimeRangeDep,
    impacts: ImpactsDep,
    team: TeamQuery = None,
    limit: LimitQuery = common.DEFAULT_RECORDS,
) -> DurationResponse:
    return DurationResponse(
        applied_range=applied_range(window),
        impacts=list(impacts),
        **tickets.first_response(session, window, team=team, impacts=impacts, limit=limit),
    )


@router.get(
    "/handling-duration",
    response_model=DurationResponse,
    status_code=status.HTTP_200_OK,
    summary="Average total handling time, by team, and the longest tickets",
)
def read_handling_duration(
    session: SessionDep,
    window: TimeRangeDep,
    impacts: ImpactsDep,
    team: TeamQuery = None,
    limit: LimitQuery = common.DEFAULT_RECORDS,
) -> DurationResponse:
    return DurationResponse(
        applied_range=applied_range(window),
        impacts=list(impacts),
        **tickets.handling_duration(session, window, team=team, impacts=impacts, limit=limit),
    )


__all__ = ["router"]
