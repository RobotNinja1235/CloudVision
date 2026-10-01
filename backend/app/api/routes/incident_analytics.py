"""Incident / Ticket dashboard endpoints.

Nine read-only endpoints: six range-scoped, two current-state snapshots and the
list of teams the page's selector offers. Thin by design - parse, delegate,
serialise. Every number is computed by PostgreSQL in the service layer.

Every one of the first eight takes an optional `team` - one assignment group, by
its ServiceNow `sys_id` - which narrows the whole response to that group and
changes neither axis. The selector's own list takes no parameter at all.

The split between the two kinds is enforced here rather than described. Range
endpoints take `TimeRangeDep`; snapshot endpoints take no time parameter at
all, so a snapshot cannot be served under a date filter even by mistake. That
is why they are separate handlers instead of one with an optional range.

Each endpoint is its own request, so the page loads panel by panel: one slow
query cannot hold up the rest, and one failure cannot blank the page.
"""

from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Depends, Query, Request, status
from fastapi.exceptions import RequestValidationError

from app.api.deps import SessionDep, TeamQuery
from app.models.servicenow import Incident
from app.schemas.analytics import AppliedRange, TeamOption, TeamOptionsResponse
from app.schemas.incident_analytics import (
    OPENED_AXIS_METADATA,
    RESOLVED_AXIS_METADATA,
    IncidentLifecycleResponse,
    IncidentPriorityResponse,
    IncidentSummaryResponse,
    IncidentTeamBucket,
    IncidentTeamResponse,
    IncidentTrendResponse,
    LongestResolvedResponse,
    OldestOpenIncident,
    OldestOpenResponse,
    OpenedMetric,
    OpenIncidentsResponse,
    PriorityBucket,
    ResolutionDurationMetric,
    ResolvedIncident,
    ResolvedMetric,
    StateBucket,
    TrendPoint,
    TrendSeries,
)
from app.schemas.time_range import TimeRange, TimeRangeDep
from app.services.analytics import incident_activity
from app.services.analytics.common import team_options

router = APIRouter(prefix="/analytics/incidents")


def only_query_params(*allowed: str):  # noqa: ANN201
    """Reject any query parameter this endpoint does not declare.

    FastAPI ignores undeclared query parameters, so omitting `from`/`to`/
    `timezone` from a snapshot handler's signature makes them absent from
    OpenAPI but still accepted on the wire: `/open?from=...` would answer 200
    and quietly return unfiltered data. A caller could reasonably believe the
    range had been applied.

    The snapshot contract says those parameters are *not accepted*, so this
    makes the signature the boundary. Scoped to the two snapshot routes as a
    dependency rather than applied globally: the range endpoints have their own
    contract, and changing framework-wide behaviour for unrelated routes is not
    this phase's business.
    """
    permitted = frozenset(allowed)

    def guard(request: Request) -> None:
        unexpected = sorted(set(request.query_params) - permitted)
        if not unexpected:
            return
        raise RequestValidationError(
            [
                {
                    "type": "unexpected_query_parameter",
                    "loc": ("query", name),
                    "msg": (
                        "this endpoint accepts no time range; it returns current state"
                        if name in {"from", "to", "timezone"}
                        else "unexpected query parameter"
                    ),
                }
                for name in unexpected
            ]
        )

    return Depends(guard)


def _applied(window: TimeRange) -> AppliedRange:
    """Echo the window the server actually used.

    A dashboard that does not state its range invites the reader to assume one.
    """
    return AppliedRange(
        start=window.start.isoformat(),
        end=window.end.isoformat(),
        timezone=window.timezone,
    )


@router.get(
    "/summary",
    response_model=IncidentSummaryResponse,
    status_code=status.HTTP_200_OK,
    summary="Headline incident metrics for the selected range",
)
def read_summary(
    session: SessionDep, window: TimeRangeDep, team: TeamQuery = None
) -> IncidentSummaryResponse:
    """Three figures on two axes, each labelled with its own.

    Opened and resolved are different populations. There is no envelope axis on
    this response, because any single value would be wrong for part of it.
    """
    data = incident_activity.summary(session, window, team=team)
    duration = data["resolution_duration"]
    return IncidentSummaryResponse(
        applied_range=_applied(window),
        opened=OpenedMetric(count=data["opened_count"]),
        resolved=ResolvedMetric(count=data["resolved_count"]),
        resolution_duration=ResolutionDurationMetric(
            average_seconds=duration.average_seconds,
            qualifying_count=duration.qualifying,
            contributing_count=duration.contributing,
        ),
    )


@router.get(
    "/by-team",
    response_model=IncidentTeamResponse,
    status_code=status.HTTP_200_OK,
    summary="Incidents opened in the range, grouped by team",
)
def read_by_team(
    session: SessionDep, window: TimeRangeDep, team: TeamQuery = None
) -> IncidentTeamResponse:
    """Single-axis: filtered on ``opened_at`` alone."""
    teams, total = incident_activity.opened_by_team(session, window, team=team)
    return IncidentTeamResponse(
        applied_range=_applied(window),
        teams=[IncidentTeamBucket(**bucket) for bucket in teams],
        total=total,
    )


@router.get(
    "/by-priority",
    response_model=IncidentPriorityResponse,
    status_code=status.HTTP_200_OK,
    summary="Incidents opened in the range, grouped by raw priority value",
)
def read_by_priority(
    session: SessionDep, window: TimeRangeDep, team: TeamQuery = None
) -> IncidentPriorityResponse:
    """Single-axis: filtered on ``opened_at`` alone."""
    priorities, total = incident_activity.opened_by_priority(session, window, team=team)
    return IncidentPriorityResponse(
        applied_range=_applied(window),
        priorities=[PriorityBucket(**bucket) for bucket in priorities],
        total=total,
    )


@router.get(
    "/trend",
    response_model=IncidentTrendResponse,
    status_code=status.HTTP_200_OK,
    summary="Incidents opened versus resolved over time",
)
def read_trend(
    session: SessionDep, window: TimeRangeDep, team: TeamQuery = None
) -> IncidentTrendResponse:
    """Two series, each counted on its own timestamp.

    The bucket boundaries, timezone and granularity are shared, so they sit on
    the envelope. The business axis is not shared and stays per series.
    """
    data = incident_activity.opened_resolved_trend(session, window, team=team)
    return IncidentTrendResponse(
        applied_range=_applied(window),
        timezone=window.timezone,
        bucket=data["bucket"],
        points=[TrendPoint(**point) for point in data["points"]],
        series=[
            TrendSeries(
                key="opened",
                label="נפתחו",
                axis=OPENED_AXIS_METADATA,
                total=data["opened_total"],
            ),
            TrendSeries(
                key="resolved",
                label="טופלו",
                axis=RESOLVED_AXIS_METADATA,
                total=data["resolved_total"],
            ),
        ],
    )


@router.get(
    "/open",
    dependencies=[only_query_params("team")],
    response_model=OpenIncidentsResponse,
    status_code=status.HTTP_200_OK,
    summary="Currently open incidents by state (not filtered by the time range)",
)
def read_open(session: SessionDep, team: TeamQuery = None) -> OpenIncidentsResponse:
    """A current-state snapshot.

    Takes no time parameter, deliberately. "What is open now" cannot be
    answered for a past instant - CloudVision stores no incident state history
    - so accepting a range here would offer an answer that does not exist.
    """
    data = incident_activity.open_by_state(session, team=team)
    return OpenIncidentsResponse(
        captured_at=data["captured_at"].isoformat(),
        states=[StateBucket(**bucket) for bucket in data["states"]],
        total_open=data["total_open"],
        unknown_active_count=data["unknown_active_count"],
    )


@router.get(
    "/open/oldest",
    dependencies=[only_query_params("limit", "team")],
    response_model=OldestOpenResponse,
    status_code=status.HTTP_200_OK,
    summary="The longest-standing currently open incidents",
)
def read_oldest_open(
    session: SessionDep,
    team: TeamQuery = None,
    limit: Annotated[
        int,
        Query(
            ge=1,
            le=incident_activity.MAX_OLDEST_LIMIT,
            description="How many records to return; bounded so this stays a list, not an export",
        ),
    ] = incident_activity.DEFAULT_OLDEST_LIMIT,
) -> OldestOpenResponse:
    """The only endpoint here that returns records rather than aggregates.

    It exists so a chart has a concrete path back to the tickets behind it, and
    it is capped for the same reason the rest of the page aggregates: the
    browser is not a place to send the mirror table.

    Its ``captured_at`` is its own. This is a separate request from ``/open``
    and the two are not one atomic snapshot; nothing may assume they match.
    """
    data = incident_activity.oldest_open(session, limit=limit, team=team)
    return OldestOpenResponse(
        captured_at=data["captured_at"].isoformat(),
        incidents=[OldestOpenIncident(**record) for record in data["incidents"]],
        missing_opened_at_count=data["missing_opened_at_count"],
        invalid_future_opened_at_count=data["invalid_future_opened_at_count"],
    )


@router.get(
    "/teams",
    dependencies=[only_query_params()],
    response_model=TeamOptionsResponse,
    status_code=status.HTTP_200_OK,
    summary="Every assignment group the incident mirror holds, for the team selector",
)
def read_teams(session: SessionDep) -> TeamOptionsResponse:
    """Not range-scoped: the selector narrows the whole page, so a team with no
    work in the current window must still be selectable."""
    return TeamOptionsResponse(
        teams=[TeamOption(**option) for option in team_options(session, Incident.assignment_group)]
    )


@router.get(
    "/lifecycle",
    response_model=IncidentLifecycleResponse,
    status_code=status.HTTP_200_OK,
    summary="Incidents opened in the range, by the state each carries now",
)
def read_lifecycle(
    session: SessionDep, window: TimeRangeDep, team: TeamQuery = None
) -> IncidentLifecycleResponse:
    """Single-axis: filtered on ``opened_at`` alone, every state included."""
    states, total = incident_activity.lifecycle(session, window, team=team)
    return IncidentLifecycleResponse(
        applied_range=_applied(window),
        states=[StateBucket(**bucket) for bucket in states],
        total=total,
    )


@router.get(
    "/resolved/longest",
    response_model=LongestResolvedResponse,
    status_code=status.HTTP_200_OK,
    summary="The incidents resolved in the range whose handling took longest",
)
def read_longest_resolved(
    session: SessionDep,
    window: TimeRangeDep,
    team: TeamQuery = None,
    limit: Annotated[
        int,
        Query(
            ge=1,
            le=incident_activity.MAX_OLDEST_LIMIT,
            description="How many records to return; bounded so this stays a list, not an export",
        ),
    ] = incident_activity.DEFAULT_OLDEST_LIMIT,
) -> LongestResolvedResponse:
    """The resolution axis: the population the resolved count and the average use.

    A list, not an export: it exists so the average has a path back to the
    tickets behind it.
    """
    data = incident_activity.longest_resolution(session, window, limit=limit, team=team)
    return LongestResolvedResponse(
        applied_range=_applied(window),
        incidents=[ResolvedIncident(**record) for record in data["incidents"]],
        excluded_count=data["excluded_count"],
    )


__all__ = ["router"]
