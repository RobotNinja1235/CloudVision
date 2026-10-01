"""Problem dashboard endpoints.

Nine read-only endpoints: six range-scoped, one current-state snapshot, the list
of teams the page's selector offers, and one record detail. Thin by design -
parse, delegate, serialise. Every number is computed by PostgreSQL in the
service layer.

The measurements take an optional `team` - one assignment group, by its
ServiceNow `sys_id` - which narrows the whole response to that group and changes
no axis. The drill-down list is the exception in spelling only: it already
filters by `team_id`, and a page narrowed to a team passes that same parameter,
so there is one way to say "this team" and not two that could disagree.

The split between range and snapshot is enforced here rather than described.
Range endpoints take `TimeRangeDep`; the snapshot takes no time parameter at
all, so it cannot be served under a date filter even by mistake.

Each endpoint is its own request, so the page loads panel by panel: one slow
query cannot hold up the rest, and one failure cannot blank the page. That is
what keeps the dashboard usable when WhatsApp enrichment is unavailable - it
lives on the detail endpoint alone, and nothing else waits for it.
"""

from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Path, Query, Request, status
from fastapi.exceptions import RequestValidationError

from app.api.deps import SessionDep, TeamQuery
from app.db.source_types import SYS_ID_LENGTH
from app.models.servicenow import Problem
from app.schemas.analytics import AppliedRange, TeamOption, TeamOptionsResponse
from app.schemas.problem_analytics import (
    CorrelatedMessage,
    LongestOpenResponse,
    LongestResolutionResponse,
    ProblemDetailResponse,
    ProblemRecord,
    ProblemRecordsResponse,
    ProblemServiceBucket,
    ProblemServiceResponse,
    ProblemStateResponse,
    ProblemSummaryResponse,
    ProblemTeamBucket,
    ProblemTeamResponse,
    ProblemTrendResponse,
    ResolutionDurationMetric,
    StateBucket,
    TrendPoint,
)
from app.schemas.time_range import TimeRange, TimeRangeDep
from app.services.analytics import problem_activity
from app.services.analytics.common import team_options

router = APIRouter(prefix="/analytics/problems")


def only_query_params(*allowed: str):  # noqa: ANN201
    """Reject any query parameter this endpoint does not declare.

    FastAPI ignores undeclared query parameters, so omitting `from`/`to`/
    `timezone` from the snapshot handler makes them absent from OpenAPI but
    still accepted on the wire: `/open/longest?from=...` would answer 200 and
    quietly return unfiltered data. A caller could reasonably believe the range
    had been applied.

    Scoped to the snapshot route rather than applied globally: the range
    endpoints have their own contract, and changing framework-wide behaviour
    for unrelated routes is not this phase's business.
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


LimitParam = Annotated[
    int,
    Query(
        ge=1,
        le=problem_activity.MAX_RECORD_LIMIT,
        description="How many records to return; bounded so this stays a list, not an export",
    ),
]

#: A ServiceNow identity, constrained at the boundary. A 200-character path
#: segment is not a `sys_id` and there is no reason to take it to the database.
SysIdParam = Annotated[
    str,
    Path(min_length=1, max_length=SYS_ID_LENGTH, description="The problem's ServiceNow sys_id"),
]


@router.get(
    "/summary",
    response_model=ProblemSummaryResponse,
    status_code=status.HTTP_200_OK,
    summary="Headline problem metrics for the selected range",
)
def read_summary(
    session: SessionDep, window: TimeRangeDep, team: TeamQuery = None
) -> ProblemSummaryResponse:
    """One population, split by the state each row carries now.

    The split figures are about the problems *of this period*, not about every
    open problem in the instance. The longest-open snapshot answers that other
    question, and it is deliberately a different endpoint.
    """
    data = problem_activity.summary(session, window, team=team)
    duration = data["resolution_duration"]
    return ProblemSummaryResponse(
        applied_range=_applied(window),
        opened_count=data["opened_count"],
        still_open_count=data["still_open_count"],
        closed_count=data["closed_count"],
        unknown_active_count=data["unknown_active_count"],
        state_disagreement_count=data["state_disagreement_count"],
        resolution_duration=ResolutionDurationMetric(
            average_seconds=duration.average_seconds,
            qualifying_count=duration.qualifying,
            contributing_count=duration.contributing,
        ),
    )


@router.get(
    "/trend",
    response_model=ProblemTrendResponse,
    status_code=status.HTTP_200_OK,
    summary="Problems opened over time",
)
def read_trend(
    session: SessionDep, window: TimeRangeDep, team: TeamQuery = None
) -> ProblemTrendResponse:
    """Granularity is the server's decision, from the span it was given."""
    data = problem_activity.opened_trend(session, window, team=team)
    return ProblemTrendResponse(
        applied_range=_applied(window),
        timezone=window.timezone,
        bucket=data["bucket"],
        points=[TrendPoint(**point) for point in data["points"]],
        opened_total=data["opened_total"],
    )


@router.get(
    "/by-state",
    response_model=ProblemStateResponse,
    status_code=status.HTTP_200_OK,
    summary="Problems opened in the range, by lifecycle state",
)
def read_by_state(
    session: SessionDep, window: TimeRangeDep, team: TeamQuery = None
) -> ProblemStateResponse:
    states, total = problem_activity.opened_by_state(session, window, team=team)
    return ProblemStateResponse(
        applied_range=_applied(window),
        states=[StateBucket(**bucket) for bucket in states],
        total=total,
    )


@router.get(
    "/by-team",
    response_model=ProblemTeamResponse,
    status_code=status.HTTP_200_OK,
    summary="Problems opened in the range, by owning team",
)
def read_by_team(
    session: SessionDep, window: TimeRangeDep, team: TeamQuery = None
) -> ProblemTeamResponse:
    teams, total = problem_activity.opened_by_team(session, window, team=team)
    return ProblemTeamResponse(
        applied_range=_applied(window),
        teams=[ProblemTeamBucket(**bucket) for bucket in teams],
        total=total,
    )


@router.get(
    "/by-service",
    response_model=ProblemServiceResponse,
    status_code=status.HTTP_200_OK,
    summary="Problems opened in the range, by affected cloud service",
)
def read_by_service(
    session: SessionDep, window: TimeRangeDep, team: TeamQuery = None
) -> ProblemServiceResponse:
    """Names come from ``cmdb_ci_service``, which CloudVision reads and never writes."""
    services, total = problem_activity.opened_by_service(session, window, team=team)
    return ProblemServiceResponse(
        applied_range=_applied(window),
        services=[ProblemServiceBucket(**bucket) for bucket in services],
        total=total,
    )


@router.get(
    "/resolution/longest",
    response_model=LongestResolutionResponse,
    status_code=status.HTTP_200_OK,
    summary="The slowest resolutions among problems opened in the range",
)
def read_longest_resolution(
    session: SessionDep,
    window: TimeRangeDep,
    team: TeamQuery = None,
    limit: LimitParam = problem_activity.DEFAULT_RECORD_LIMIT,
) -> LongestResolutionResponse:
    """Ranked on the two real endpoints, or excluded and counted."""
    data = problem_activity.longest_resolution(session, window, limit=limit, team=team)
    return LongestResolutionResponse(
        applied_range=_applied(window),
        problems=[ProblemRecord(**record) for record in data["problems"]],
        excluded_count=data["excluded_count"],
    )


def _narrowing(name: str, value: object | None, is_null: bool) -> problem_activity.Narrowing:
    """One dimension's filter, from its two query parameters.

    Asking for a value *and* for the unset rows is a contradiction with no
    correct answer, so it is refused rather than resolved. Silently preferring
    one would hand back a list that does not match either request.
    """
    if is_null and value is not None:
        raise RequestValidationError(
            [
                {
                    "type": "contradictory_filter",
                    "loc": ("query", f"{name}_null"),
                    "msg": f"{name} and {name}_null cannot both be given",
                }
            ]
        )
    if is_null:
        return problem_activity.NULL_BUCKET
    if value is None:
        return problem_activity.ANY_VALUE
    return problem_activity.only(value)


@router.get(
    "/records",
    response_model=ProblemRecordsResponse,
    status_code=status.HTTP_200_OK,
    summary="The problem records behind one chart value",
)
def read_records(
    session: SessionDep,
    window: TimeRangeDep,
    state: Annotated[int | None, Query(description="Restrict to one lifecycle state")] = None,
    state_null: Annotated[
        bool, Query(description="Restrict to problems whose state is unset")
    ] = False,
    team_id: Annotated[
        str | None,
        Query(
            max_length=SYS_ID_LENGTH,
            description="Restrict to one assignment group, by ServiceNow sys_id",
        ),
    ] = None,
    team_null: Annotated[
        bool, Query(description="Restrict to problems with no assignment group")
    ] = False,
    service_id: Annotated[
        str | None,
        Query(
            max_length=SYS_ID_LENGTH,
            description="Restrict to one cloud service, by cmdb_ci_service sys_id",
        ),
    ] = None,
    service_null: Annotated[
        bool, Query(description="Restrict to problems with no affected service")
    ] = False,
    limit: LimitParam = problem_activity.DEFAULT_RECORD_LIMIT,
) -> ProblemRecordsResponse:
    """The drill-down seam, filtered by identity rather than by label.

    Every filter names a dimension one of the charts groups by, applied over
    the same population with the same predicates - so the list opened from a
    bar holds exactly the rows that bar counted.

    Each dimension takes **two** parameters, and that is the fix rather than an
    awkwardness. One optional value cannot express three states: a bar for
    "problems with no team" is a real bucket the chart counts, and asking for
    it by omitting the team parameter asks for everything instead. The `_null`
    flag says "the rows whose value is unset" in a way that omission cannot be
    mistaken for.

    A page narrowed to one team passes that team as `team_id` here too. It is
    the same filter on the same identity, so the list stays equal to what the
    page's bars counted without a second spelling that could disagree.
    """
    data = problem_activity.records(
        session,
        window,
        state=_narrowing("state", state, state_null),
        team=_narrowing("team_id", team_id, team_null),
        service=_narrowing("service_id", service_id, service_null),
        limit=limit,
    )
    return ProblemRecordsResponse(
        applied_range=_applied(window),
        problems=[ProblemRecord(**record) for record in data["problems"]],
        total=data["total"],
    )


@router.get(
    "/open/longest",
    dependencies=[only_query_params("limit", "team")],
    response_model=LongestOpenResponse,
    status_code=status.HTTP_200_OK,
    summary="The longest-standing currently open problems (not filtered by the time range)",
)
def read_longest_open(
    session: SessionDep,
    team: TeamQuery = None,
    limit: LimitParam = problem_activity.DEFAULT_RECORD_LIMIT,
) -> LongestOpenResponse:
    """A current-state snapshot.

    Takes no time parameter, deliberately. "What is still open now" cannot be
    answered for a past instant - CloudVision stores no problem state history -
    so accepting a range here would offer an answer that does not exist. A `team`
    narrows who is counted and ranked, never when.
    """
    data = problem_activity.longest_open(session, limit=limit, team=team)
    return LongestOpenResponse(
        captured_at=data["captured_at"].isoformat(),
        problems=[ProblemRecord(**record) for record in data["problems"]],
        missing_opened_at_count=data["missing_opened_at_count"],
        invalid_future_opened_at_count=data["invalid_future_opened_at_count"],
    )


@router.get(
    "/teams",
    dependencies=[only_query_params()],
    response_model=TeamOptionsResponse,
    status_code=status.HTTP_200_OK,
    summary="Every assignment group the problem mirror holds, for the team selector",
)
def read_teams(session: SessionDep) -> TeamOptionsResponse:
    """Not range-scoped: the selector narrows the whole page, so a team with no
    work in the current window must still be selectable.

    Declared before the catch-all ``/{sys_id}``, or "teams" would be read as a
    problem's identity.
    """
    return TeamOptionsResponse(
        teams=[TeamOption(**option) for option in team_options(session, Problem.assignment_group)]
    )


@router.get(
    "/{sys_id}",
    response_model=ProblemDetailResponse,
    status_code=status.HTTP_200_OK,
    summary="One problem in full, with its correlated WhatsApp messages",
)
def read_detail(session: SessionDep, sys_id: SysIdParam) -> ProblemDetailResponse:
    """The explainability endpoint: one record, and the evidence around it.

    Declared last so the fixed paths above are matched first - otherwise
    ``/summary`` would be read as a sys_id.

    404 when the mirror holds no such problem, rather than an empty record. A
    record with every field null is indistinguishable from a real problem
    nobody filled in.
    """
    record = problem_activity.detail(session, sys_id)
    if record is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="problem not found")
    messages = record.pop("messages")
    return ProblemDetailResponse(
        **record,
        messages=[CorrelatedMessage(**message) for message in messages],
    )


__all__ = ["router"]
