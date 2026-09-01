"""Change Activity dashboard endpoints.

Read-only, deterministic, and deliberately several endpoints rather than one
dashboard payload.

The panels do not share a population: execution-quality metrics are filtered on
when a change *finished*, volume and mix on when one was *planned to start*.
Bundling them into a single response would invite a reader to assume one set of
records, which is the misreading this page most needs to avoid. Separate
endpoints also give the frontend a natural query key per panel, so a superseded
range cancels cleanly, and a slow trend does not hold up the summary cards.

Every endpoint takes the Phase 12 ``TimeRangeDep``. None of them parses a date
itself, and none of them touches the LLM gateway, the embedding backend or
Phase 10 retrieval - these are SQL questions.
"""

from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Query, status

from app.api.deps import SessionDep
from app.schemas.analytics import (
    AppliedRange,
    DelayedActivity,
    LongestDelayedResponse,
    MetricAverage,
    SummaryResponse,
    TeamBucket,
    TeamMetricsResponse,
    TrendPoint,
    TrendResponse,
    TypeBucket,
    TypeCountsResponse,
    VolumeBucket,
    VolumeResponse,
)
from app.schemas.time_range import TimeRange, TimeRangeDep
from app.services.analytics import change_activity

router = APIRouter(prefix="/analytics/changes")


def _applied(range_: TimeRange) -> AppliedRange:
    return AppliedRange(
        start=range_.start.isoformat(),
        end=range_.end.isoformat(),
        timezone=range_.timezone,
    )


def _average(value: change_activity.Average, unit: str) -> MetricAverage:
    return MetricAverage(
        average=value.average,
        unit=unit,  # type: ignore[arg-type]
        qualifying_count=value.qualifying,
        contributing_count=value.contributing,
    )


@router.get(
    "/summary",
    response_model=SummaryResponse,
    status_code=status.HTTP_200_OK,
    summary="Headline change-activity metrics for the selected range",
)
def read_summary(session: SessionDep, window: TimeRangeDep) -> SummaryResponse:
    """Both populations, each labelled.

    The completed and scheduled counts are different sets of records, and the
    response names them separately rather than offering one "total" that would
    be read as covering everything.
    """
    data = change_activity.summary(session, window)
    return SummaryResponse(
        applied_range=_applied(window),
        completed_count=data["completed_count"],
        scheduled_count=data["scheduled_count"],
        unused_percent=_average(data["unused"], "percent"),
        exceeded_percent=_average(data["exceeded"], "percent"),
        delay=_average(data["delay"], "seconds"),
        on_time_rate=_average(data["on_time"], "ratio"),
    )


@router.get(
    "/by-team",
    response_model=TeamMetricsResponse,
    status_code=status.HTTP_200_OK,
    summary="Execution-quality averages grouped by team",
)
def read_by_team(session: SessionDep, window: TimeRangeDep) -> TeamMetricsResponse:
    """Filtered on ``db_actual_end_date`` - executions completed in the range."""
    teams = change_activity.team_metrics(session, window)
    return TeamMetricsResponse(
        applied_range=_applied(window),
        teams=[
            TeamBucket(
                team_id=team.team_id,
                team_name=team.team_name,
                mapping_status=team.mapping_status,
                unused_percent=_average(team.unused, "percent"),
                exceeded_percent=_average(team.exceeded, "percent"),
                delay=_average(team.delay, "seconds"),
                planned_duration=_average(team.planned_duration, "seconds"),
                actual_duration=_average(team.actual_duration, "seconds"),
                on_time_rate=_average(team.on_time, "ratio"),
                record_count=team.record_count,
            )
            for team in teams
        ],
    )


@router.get(
    "/by-type",
    response_model=TypeCountsResponse,
    status_code=status.HTTP_200_OK,
    summary="Scheduled-activity counts grouped by change type",
)
def read_by_type(session: SessionDep, window: TimeRangeDep) -> TypeCountsResponse:
    """Filtered on ``start_date`` - activities planned to start in the range."""
    buckets, total = change_activity.type_counts(session, window)
    return TypeCountsResponse(
        applied_range=_applied(window),
        types=[TypeBucket(**bucket) for bucket in buckets],
        total=total,
    )


@router.get(
    "/volume",
    response_model=VolumeResponse,
    status_code=status.HTTP_200_OK,
    summary="Scheduled-activity volume grouped by team",
)
def read_volume(session: SessionDep, window: TimeRangeDep) -> VolumeResponse:
    buckets, total = change_activity.volume_by_team(session, window)
    return VolumeResponse(
        applied_range=_applied(window),
        teams=[VolumeBucket(**bucket) for bucket in buckets],
        total=total,
    )


@router.get(
    "/trend",
    response_model=TrendResponse,
    status_code=status.HTTP_200_OK,
    summary="Change-type mix over time",
)
def read_trend(session: SessionDep, window: TimeRangeDep) -> TrendResponse:
    """Bucketed in the application timezone, with Sunday-aligned weeks."""
    data = change_activity.type_trend(session, window)
    return TrendResponse(
        applied_range=_applied(window),
        bucket=data["bucket"],
        points=[TrendPoint(**point) for point in data["points"]],
        types=[TypeBucket(**series) for series in data["types"]],
    )


@router.get(
    "/longest-delayed",
    response_model=LongestDelayedResponse,
    status_code=status.HTTP_200_OK,
    summary="The most delayed executions completed in the range",
)
def read_longest_delayed(
    session: SessionDep,
    window: TimeRangeDep,
    limit: Annotated[
        int,
        Query(
            ge=1,
            le=change_activity.MAX_ACTIVITY_LIMIT,
            description="How many records to return; bounded so this stays a list, not an export",
        ),
    ] = change_activity.DEFAULT_ACTIVITY_LIMIT,
) -> LongestDelayedResponse:
    """The only endpoint here that returns records rather than aggregates.

    It exists so a chart has a concrete path back to the changes behind it,
    and it is capped for exactly the reason the rest of this page aggregates:
    the browser is not a place to send the mirror table.
    """
    activities = change_activity.longest_delayed(session, window, limit=limit)
    return LongestDelayedResponse(
        applied_range=_applied(window),
        activities=[DelayedActivity(**activity) for activity in activities],
    )


__all__ = ["router"]
