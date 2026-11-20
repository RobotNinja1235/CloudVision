"""The Tickets dashboard's endpoints.

Three read-only endpoints, one per panel, so the page loads panel by panel: a slow query cannot
hold up the rest and one failure cannot blank the page. Thin by design - parse, delegate,
serialise - and every number is computed by PostgreSQL in :mod:`app.services.dashboards.tickets`.

All three take the one shared time range, an optional ``team`` (one assignment group, by
``sys_id``) and an optional, repeatable ``impact``. They share a population - the tickets opened
in the range - so the panels can be compared with each other.

The False Urgent card has its own pair - the count by team and the tickets behind it - and says
for itself, in ``status`` and ``reason``, when it cannot be computed (no date configured, the SLA
definition not read or not found, or SLAs not yet read for every ticket).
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
    impacts_dependency,
    search_error,
)
from app.api.deps import SessionDep, TeamQuery
from app.schemas.dashboards import (
    BoardResponse,
    DurationResponse,
    FalseUrgentResponse,
    RecordDetail,
    SearchField,
    SearchFieldsResponse,
    SearchRecordsResponse,
    StatusRecordsResponse,
)
from app.schemas.time_range import TimeRangeDep
from app.services.dashboards import common, details, false_urgent, tickets
from app.services.dashboards.search_filters import FilterError, describe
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
    by the stage its ``state`` puts each in now. A ticket with no status, or one this page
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


PageOffset = Annotated[int, Query(ge=0, description="Rows to skip, a multiple of the page size")]
PageLimit = Annotated[int, Query(ge=1, le=common.MAX_RECORDS, description="Rows in the page")]


@router.get(
    "/status-records",
    response_model=StatusRecordsResponse,
    status_code=status.HTTP_200_OK,
    summary="A page of the tickets in one stage of the rail",
)
def read_status_records(
    session: SessionDep,
    window: TimeRangeDep,
    impacts: ImpactsDep,
    status_key: Annotated[str, Query(alias="status", description="The stage's stored value")],
    team: TeamQuery = None,
    offset: PageOffset = 0,
    limit: PageLimit = 10,
) -> StatusRecordsResponse:
    try:
        page = tickets.records(
            session,
            window,
            status=status_key,
            team=team,
            impacts=impacts,
            offset=offset,
            limit=limit,
        )
    except ValueError as exc:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, detail=str(exc)) from exc
    return StatusRecordsResponse(applied_range=applied_range(window), impacts=list(impacts), **page)


@router.get(
    "/bar-records",
    response_model=StatusRecordsResponse,
    status_code=status.HTTP_200_OK,
    summary="A page of the tickets behind one team's bar of a duration chart",
)
def read_bar_records(
    session: SessionDep,
    window: TimeRangeDep,
    impacts: ImpactsDep,
    panel: Annotated[str, Query(description="`first_response` or `handling`")],
    team: TeamQuery = None,
    group: Annotated[
        str | None,
        Query(description="A bar: an assignment group's sys_id, or `none`. Absent is every bar."),
    ] = None,
    offset: PageOffset = 0,
    limit: PageLimit = 10,
) -> StatusRecordsResponse:
    try:
        page = tickets.bar_records(
            session,
            window,
            panel=panel,
            group=group,
            team=team,
            impacts=impacts,
            offset=offset,
            limit=limit,
        )
    except ValueError as exc:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, detail=str(exc)) from exc
    return StatusRecordsResponse(applied_range=applied_range(window), impacts=list(impacts), **page)


@router.get(
    "/search-records",
    response_model=SearchRecordsResponse,
    status_code=status.HTTP_200_OK,
    summary="A page of every ticket, narrowed by the words typed in the page's search",
)
def read_search_records(
    session: SessionDep,
    spec: SearchSpecDep,
    q: SearchText = "",
    offset: SearchOffset = 0,
    limit: SearchLimit = 10,
) -> SearchRecordsResponse:
    try:
        page = tickets.search(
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
    summary="The fields the tickets list can be filtered and ordered by, with their choices",
)
def read_search_fields(session: SessionDep) -> SearchFieldsResponse:
    return SearchFieldsResponse(
        fields=[
            SearchField.model_validate(item) for item in describe(tickets.search_fields(), session)
        ]
    )


@router.get(
    "/record/{sys_id}",
    response_model=RecordDetail,
    status_code=status.HTTP_200_OK,
    summary="One ticket in full, for the dialog a row opens",
)
def read_record(session: SessionDep, sys_id: str) -> RecordDetail:
    found = details.incident(session, sys_id)
    if found is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, detail="ticket not found")
    return RecordDetail(**found)


@router.get(
    "/false-urgent",
    response_model=FalseUrgentResponse,
    status_code=status.HTTP_200_OK,
    summary="Tickets with the configured SLA whose Impact is not Urgent, by team",
)
def read_false_urgent(
    session: SessionDep, window: TimeRangeDep, impacts: ImpactsDep, team: TeamQuery = None
) -> FalseUrgentResponse:
    return FalseUrgentResponse(
        applied_range=applied_range(window),
        impacts=list(impacts),
        **false_urgent.summary(session, window, team=team, impacts=impacts),
    )


@router.get(
    "/false-urgent/records",
    response_model=StatusRecordsResponse,
    status_code=status.HTTP_200_OK,
    summary="A page of the tickets behind the False Urgent card, or behind one team's bar",
)
def read_false_urgent_records(
    session: SessionDep,
    window: TimeRangeDep,
    impacts: ImpactsDep,
    team: TeamQuery = None,
    group: Annotated[
        str | None,
        Query(
            description=(
                "One bar: an assignment group's sys_id, or `none` for tickets with no group. "
                "Absent means every bar."
            )
        ),
    ] = None,
    offset: PageOffset = 0,
    limit: PageLimit = 10,
) -> StatusRecordsResponse:
    page = false_urgent.records(
        session,
        window,
        team=team,
        impacts=impacts,
        group=group,
        offset=offset,
        limit=limit,
    )
    return StatusRecordsResponse(
        applied_range=applied_range(window), impacts=list(impacts), date_kind="created", **page
    )


__all__ = ["router"]
