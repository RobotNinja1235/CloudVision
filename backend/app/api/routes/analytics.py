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

from typing import Annotated, Any

from fastapi import APIRouter, HTTPException, Query, status

from app.api.dashboard_support import (
    SearchLimit,
    SearchOffset,
    SearchSpecDep,
    SearchText,
    search_error,
)
from app.api.deps import SessionDep
from app.schemas.analytics import (
    AppliedRange,
    ChangeTeamsResponse,
    CompletedTeamAverages,
    DelayedActivity,
    LifecycleResponse,
    LifecycleStatus,
    LongestDelayedResponse,
    MetricAverage,
    SummaryResponse,
    TeamBucket,
    TeamMetricsResponse,
    TeamTypeCounts,
    TeamValueBucket,
    TopActivitiesResponse,
    TopActivity,
    TrendPoint,
    TrendResponse,
    TypeBucket,
    TypeCountsResponse,
    TypesByTeamResponse,
    VolumeBucket,
    VolumeResponse,
)
from app.schemas.dashboards import (
    SearchField,
    SearchFieldsResponse,
    SearchRecordsResponse,
    StatusRecordsResponse,
)
from app.schemas.time_range import TimeRange, TimeRangeDep
from app.services.analytics import change_activity, change_dashboard
from app.services.dashboards.search_filters import FilterError, describe

router = APIRouter(prefix="/analytics/changes")


#: The optional team filter every dashboard endpoint accepts.
#:
#: Absent means "כל הצוותים" and applies no restriction. Compared against the
#: stored ``assignment_group`` display value directly - the Change contract
#: keeps names, not identities, so there is no mapping step and no way for a
#: caller to pass a sys_id by mistake and get a plausible-looking empty result.
TeamQuery = Annotated[
    str | None,
    Query(
        description="Filter to one assignment group display name. Omit for all teams.",
        max_length=200,
    ),
]


def _team(value: str | None) -> str | None:
    """Normalise the team parameter. Blank and whitespace mean "all"."""
    if value is None:
        return None
    cleaned = value.strip()
    return cleaned or None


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
    "/teams",
    response_model=ChangeTeamsResponse,
    status_code=status.HTTP_200_OK,
    summary="Distinct Change team names, for the dashboard filter",
)
def read_teams(session: SessionDep) -> ChangeTeamsResponse:
    """Every real team name, alphabetically.

    Not range-scoped: the selector filters the whole page, so a team whose work
    all falls outside the current window must still be selectable - otherwise
    choosing it would be impossible precisely when the user wants to widen the
    range to find it.
    """
    return ChangeTeamsResponse(teams=change_dashboard.distinct_teams(session))


@router.get(
    "/lifecycle",
    response_model=LifecycleResponse,
    status_code=status.HTTP_200_OK,
    summary="Counts for each lifecycle status in the selected range",
)
def read_lifecycle(
    session: SessionDep, window: TimeRangeDep, team: TeamQuery = None
) -> LifecycleResponse:
    """The five lifecycle statuses, each with its count.

    Not completed-only: this is the one part of the dashboard whose purpose is
    to count the *other* statuses. Canceled is absent because it is an exit
    from the path rather than a stage on it.
    """
    selected = _team(team)
    counts = change_dashboard.lifecycle_counts(session, window, selected)
    return LifecycleResponse(
        applied_range=_applied(window),
        team=selected,
        statuses=[
            LifecycleStatus(u_state=item.u_state, label=item.label, count=item.count)
            for item in counts
        ],
    )


@router.get(
    "/search-records",
    response_model=SearchRecordsResponse,
    status_code=status.HTTP_200_OK,
    summary="A page of every activity, narrowed by the words typed in the page's search",
)
def read_search_records(
    session: SessionDep,
    spec: SearchSpecDep,
    q: SearchText = "",
    offset: SearchOffset = 0,
    limit: SearchLimit = 10,
) -> SearchRecordsResponse:
    try:
        page = change_dashboard.search(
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
    return SearchRecordsResponse(query=q, date_kind="planned_start", **page)


@router.get(
    "/search-fields",
    response_model=SearchFieldsResponse,
    status_code=status.HTTP_200_OK,
    summary="The fields the activities list can be filtered and ordered by, with their choices",
)
def read_search_fields(session: SessionDep) -> SearchFieldsResponse:
    return SearchFieldsResponse(
        fields=[
            SearchField.model_validate(item)
            for item in describe(change_dashboard.search_fields(), session)
        ]
    )


@router.get(
    "/lifecycle/records",
    response_model=StatusRecordsResponse,
    status_code=status.HTTP_200_OK,
    summary="A page of the activities in one lifecycle status",
)
def read_lifecycle_records(
    session: SessionDep,
    window: TimeRangeDep,
    u_state: Annotated[int, Query(description="The lifecycle status's stored `u_state` value")],
    team: TeamQuery = None,
    offset: Annotated[int, Query(ge=0, description="Rows to skip")] = 0,
    limit: Annotated[int, Query(ge=1, le=50, description="Rows in the page")] = 10,
) -> StatusRecordsResponse:
    """The rows behind a shape of the lifecycle strip: the same filter that counted it."""
    selected = _team(team)
    try:
        page = change_dashboard.lifecycle_records(
            session, window, selected, u_state=u_state, offset=offset, limit=limit
        )
    except ValueError as exc:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, detail=str(exc)) from exc
    return StatusRecordsResponse(applied_range=_applied(window), date_kind="planned_start", **page)


@router.get(
    "/completed/bar-records",
    response_model=StatusRecordsResponse,
    status_code=status.HTTP_200_OK,
    summary="A page of the completed activities behind one bar of a chart",
)
def read_bar_records(
    session: SessionDep,
    window: TimeRangeDep,
    measure: Annotated[str, Query(description="`delay`, `overrun` or `nature`")],
    team: TeamQuery = None,
    group: Annotated[
        str | None,
        Query(description="A bar: the team's stored name, or `none`. Absent is every bar."),
    ] = None,
    change_type: Annotated[
        str | None, Query(description="A type segment's label; only for `nature`")
    ] = None,
    offset: Annotated[int, Query(ge=0, description="Rows to skip")] = 0,
    limit: Annotated[int, Query(ge=1, le=50, description="Rows in the page")] = 10,
) -> StatusRecordsResponse:
    selected = _team(team)
    try:
        page = change_dashboard.bar_records(
            session,
            window,
            selected,
            measure=measure,
            group=group,
            change_type=change_type,
            offset=offset,
            limit=limit,
        )
    except ValueError as exc:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, detail=str(exc)) from exc
    return StatusRecordsResponse(applied_range=_applied(window), date_kind="completed", **page)


def _averages(
    window: TimeRange, selected: str | None, unit: str, rows: list[Any]
) -> CompletedTeamAverages:
    return CompletedTeamAverages(
        applied_range=_applied(window),
        team=selected,
        unit=unit,  # type: ignore[arg-type]
        teams=[
            TeamValueBucket(team=row.team, value=row.value, contributing_count=row.contributing)
            for row in rows
        ],
    )


@router.get(
    "/completed/delay-by-team",
    response_model=CompletedTeamAverages,
    status_code=status.HTTP_200_OK,
    summary="Average delay per team, over completed activities only",
)
def read_delay_by_team(
    session: SessionDep, window: TimeRangeDep, team: TeamQuery = None
) -> CompletedTeamAverages:
    """How late finished work was, per team.

    Completed-only, in the query rather than in the caller: an activity still
    in progress has no delay yet, and letting one into the denominator moves a
    team's average without meaning anything.
    """
    selected = _team(team)
    rows = change_dashboard.average_delay_by_team(session, window, selected)
    return _averages(window, selected, "seconds", rows)


@router.get(
    "/completed/overrun-by-team",
    response_model=CompletedTeamAverages,
    status_code=status.HTTP_200_OK,
    summary="Average percentage overrun per team, over completed activities only",
)
def read_overrun_by_team(
    session: SessionDep, window: TimeRangeDep, team: TeamQuery = None
) -> CompletedTeamAverages:
    selected = _team(team)
    rows = change_dashboard.average_overrun_by_team(session, window, selected)
    return _averages(window, selected, "percent", rows)


def _top(window: TimeRange, selected: str | None, rows: list[Any]) -> TopActivitiesResponse:
    return TopActivitiesResponse(
        applied_range=_applied(window),
        team=selected,
        activities=[
            TopActivity(
                sys_id=row.sys_id,
                number=row.number,
                short_description=row.short_description,
                team=change_dashboard._team_label(row.assignment_group),
                planned_end=row.end_date.isoformat() if row.end_date else None,
                actual_end=(row.db_actual_end_date.isoformat() if row.db_actual_end_date else None),
                delay_seconds=float(row.delay_seconds) if row.delay_seconds is not None else None,
                planned_duration_seconds=(
                    float(row.planned_seconds) if row.planned_seconds is not None else None
                ),
                actual_duration_seconds=(
                    float(row.actual_seconds) if row.actual_seconds is not None else None
                ),
                percents_exceeded=change_dashboard.as_decimal(row.db_actual_percents_exceeded),
            )
            for row in rows
        ],
    )


@router.get(
    "/completed/top-delay",
    response_model=TopActivitiesResponse,
    status_code=status.HTTP_200_OK,
    summary="The ten most delayed completed activities",
)
def read_top_delay(
    session: SessionDep, window: TimeRangeDep, team: TeamQuery = None
) -> TopActivitiesResponse:
    """The same population as the delay chart above it.

    Sharing the filter is the point: a chart and a table that disagree because
    one counts unfinished work is a contradiction the reader has to resolve.
    """
    selected = _team(team)
    return _top(window, selected, change_dashboard.top_delayed(session, window, selected))


@router.get(
    "/completed/top-overrun",
    response_model=TopActivitiesResponse,
    status_code=status.HTTP_200_OK,
    summary="The ten completed activities that overran their plan by the most",
)
def read_top_overrun(
    session: SessionDep, window: TimeRangeDep, team: TeamQuery = None
) -> TopActivitiesResponse:
    selected = _team(team)
    return _top(window, selected, change_dashboard.top_overrun(session, window, selected))


@router.get(
    "/completed/types-by-team",
    response_model=TypesByTeamResponse,
    status_code=status.HTTP_200_OK,
    summary="AI classification mix per team, over completed activities only",
)
def read_types_by_team(
    session: SessionDep, window: TimeRangeDep, team: TeamQuery = None
) -> TypesByTeamResponse:
    """``db_change_type`` per team.

    An unclassified completed activity is reported as such rather than folded
    into a category: the classifier either produced an answer or it did not.
    """
    selected = _team(team)
    labels, teams = change_dashboard.types_by_team(session, window, selected)
    return TypesByTeamResponse(
        applied_range=_applied(window),
        team=selected,
        labels=labels,
        teams=[
            TeamTypeCounts(team=row["team"], counts=row["counts"], total=row["total"])
            for row in teams
        ],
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
