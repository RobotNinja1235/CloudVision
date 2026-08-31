"""Request dashboard endpoints.

Seven read-only endpoints: five range-scoped and two current-state snapshots.
Thin by design - parse, delegate, serialise. Every number is computed by
PostgreSQL in the service layer.

The split between the two kinds is enforced here rather than described. Range
endpoints take `TimeRangeDep`; snapshot endpoints take no time parameter at all,
so a snapshot cannot be served under a date filter even by mistake. That is why
they are separate handlers instead of one with an optional range.

Each endpoint is its own request, so the page loads panel by panel: one slow
query cannot hold up the rest, and one failure cannot blank the page.
"""

from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Depends, Query, Request, status
from fastapi.exceptions import RequestValidationError

from app.api.deps import SessionDep
from app.schemas.analytics import AppliedRange
from app.schemas.request_analytics import (
    OldestOpenRequest,
    OldestOpenRequestsResponse,
    OpenRequestsResponse,
    PriorityBucket,
    RequestPriorityResponse,
    RequestSummaryResponse,
    RequestTeamBucket,
    RequestTeamResponse,
    RequestTrendResponse,
    RequestUrgencyResponse,
    StateBucket,
    TrendPoint,
    TrendSeries,
    UrgencyBucket,
)
from app.schemas.time_range import TimeRange, TimeRangeDep
from app.services.analytics import request_activity

router = APIRouter(prefix="/analytics/requests")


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

    Deliberately duplicated from the incident route module rather than shared.
    The behaviour is identical today, but extracting it would put a Phase 14
    route's request handling behind a helper Phase 15 also depends on, for no
    gain beyond removing thirty lines. Preservation of a FINAL phase is worth
    more than that.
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
    response_model=RequestSummaryResponse,
    status_code=status.HTTP_200_OK,
    summary="How many requested items were opened in the selected range",
)
def read_summary(session: SessionDep, window: TimeRangeDep) -> RequestSummaryResponse:
    """R1 - one figure, on the one axis this table offers.

    There is no companion completion figure. `sc_req_item` carries no closure
    timestamp, so a "resolved in this period" count has nothing truthful to
    read, and it is deferred rather than approximated.
    """
    data = request_activity.summary(session, window)
    return RequestSummaryResponse(
        applied_range=_applied(window),
        opened_count=data["opened_count"],
    )


@router.get(
    "/by-team",
    response_model=RequestTeamResponse,
    status_code=status.HTTP_200_OK,
    summary="Requests opened in the range, by assignment group",
)
def read_by_team(session: SessionDep, window: TimeRangeDep) -> RequestTeamResponse:
    """R2 - grouped by the raw ServiceNow identity, named afterwards.

    `total` equals the sum of the bucket counts: a NULL group is its own bucket
    and mapping is resolved after aggregation, so nothing can be dropped.
    """
    buckets, total = request_activity.opened_by_team(session, window)
    return RequestTeamResponse(
        applied_range=_applied(window),
        teams=[RequestTeamBucket(**bucket) for bucket in buckets],
        total=total,
    )


@router.get(
    "/by-urgency",
    response_model=RequestUrgencyResponse,
    status_code=status.HTTP_200_OK,
    summary="Requests opened in the range, by raw urgency value",
)
def read_by_urgency(session: SessionDep, window: TimeRangeDep) -> RequestUrgencyResponse:
    """R3 - how much of the intake was marked at each urgency level.

    A report of how requests were *marked*. It asserts nothing about whether any
    marking was correct: that would need an outcome signal this mirror does not
    carry, and `impact` is not mirrored either, so even ServiceNow's own
    derivation cannot be re-checked.
    """
    buckets, total = request_activity.opened_by_urgency(session, window)
    return RequestUrgencyResponse(
        applied_range=_applied(window),
        urgencies=[UrgencyBucket(**bucket) for bucket in buckets],
        total=total,
    )


@router.get(
    "/by-priority",
    response_model=RequestPriorityResponse,
    status_code=status.HTTP_200_OK,
    summary="Requests opened in the range, by raw priority value",
)
def read_by_priority(session: SessionDep, window: TimeRangeDep) -> RequestPriorityResponse:
    """R4 - the same treatment as R3, on a different source field.

    Kept separate rather than derived from urgency. With `impact` absent there
    is no accepted rule relating the two, so presenting one as a function of the
    other would invent the rule it appeared to verify.
    """
    buckets, total = request_activity.opened_by_priority(session, window)
    return RequestPriorityResponse(
        applied_range=_applied(window),
        priorities=[PriorityBucket(**bucket) for bucket in buckets],
        total=total,
    )


@router.get(
    "/trend",
    response_model=RequestTrendResponse,
    status_code=status.HTTP_200_OK,
    summary="Request volume over time",
)
def read_trend(session: SessionDep, window: TimeRangeDep) -> RequestTrendResponse:
    """R5 - one series, because there is one axis.

    The series total is the sum of the returned points, so a caller deciding
    emptiness from the total is reading the same data the chart draws.
    """
    data = request_activity.opened_trend(session, window)
    return RequestTrendResponse(
        applied_range=_applied(window),
        timezone=window.timezone,
        bucket=data["bucket"],
        points=[TrendPoint(**point) for point in data["points"]],
        series=[
            TrendSeries(key="opened", label="נפתחו", total=data["opened_total"]),
        ],
    )


@router.get(
    "/open",
    dependencies=[only_query_params()],
    response_model=OpenRequestsResponse,
    status_code=status.HTTP_200_OK,
    summary="Currently open requests, by state",
)
def read_open(session: SessionDep) -> OpenRequestsResponse:
    """S1 - current state, deliberately unfilterable by the dashboard range.

    Takes no parameters at all, and rejects any that are sent. "How many are
    open" is a question about now; answering it under a date filter would make
    it look like a range metric, which is the confusion the two-section split
    exists to prevent.
    """
    data = request_activity.open_by_state(session)
    return OpenRequestsResponse(
        captured_at=data["captured_at"].isoformat(),
        states=[StateBucket(**bucket) for bucket in data["states"]],
        total_open=data["total_open"],
        unknown_active_count=data["unknown_active_count"],
    )


@router.get(
    "/open/oldest",
    dependencies=[only_query_params("limit")],
    response_model=OldestOpenRequestsResponse,
    status_code=status.HTTP_200_OK,
    summary="The longest-standing currently open requests",
)
def read_oldest_open(
    session: SessionDep,
    limit: Annotated[
        int,
        Query(
            ge=1,
            le=request_activity.MAX_OLDEST_LIMIT,
            description="How many records to return; bounded so this stays a list, not an export",
        ),
    ] = request_activity.DEFAULT_OLDEST_LIMIT,
) -> OldestOpenRequestsResponse:
    """The only endpoint here that returns records rather than aggregates.

    It exists so a chart has a concrete path back to the requests behind it, and
    it is capped for the same reason the rest of the page aggregates: the
    browser is not a place to send the mirror table.

    Its ``captured_at`` is its own. This is a separate request from ``/open``
    and the two are not one atomic snapshot; nothing may assume they match.
    """
    data = request_activity.oldest_open(session, limit=limit)
    return OldestOpenRequestsResponse(
        captured_at=data["captured_at"].isoformat(),
        requests=[OldestOpenRequest(**record) for record in data["requests"]],
        missing_opened_at_count=data["missing_opened_at_count"],
        invalid_future_opened_at_count=data["invalid_future_opened_at_count"],
    )


__all__ = ["router"]
