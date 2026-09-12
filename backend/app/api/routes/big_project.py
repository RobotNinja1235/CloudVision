"""Big Project endpoints (Phase 17).

Two read-only endpoints, one per section of the page. Thin by design: parse,
delegate, serialise. Membership, deduplication, filtering and paging are the
service layer's and PostgreSQL's - the browser receives a bounded page and a
total, never a mirror to qualify for itself.

Deliberately no time-range parameter. The Big Project route is not opted into
the Phase 12 shared toolbar (`usesTimeFilter: false` in the frontend's route
metadata), and injecting a dashboard date filter here because every other
statistics page has one would invent a second time contract for a page whose
two halves run on different clocks: a WhatsApp discussion happens when it is
written, and a Change is planned for a window that may be months away. The two
sections state their own axis in the UI instead.

The endpoints are separate requests so one can fail without the other. A
WhatsApp projection that has never been imported must not blank the ServiceNow
activity list, and a slow activity query must not hold up the timeline.
"""

from __future__ import annotations

from datetime import datetime
from typing import Annotated

from fastapi import APIRouter, Query, status

from app.api.deps import SessionDep, SettingsDep
from app.models.servicenow import CHANGE_U_STATE_LABELS
from app.schemas.big_project import (
    ActivitiesResponse,
    EvidenceMessageModel,
    ProjectActivityModel,
    ProjectConfiguration,
    RelatedChangeRef,
    TimelineEventModel,
    TimelineResponse,
)
from app.services.big_project import membership
from app.services.big_project import terms as term_rules
from app.services.big_project import timeline as timeline_rules
from app.services.search.sources import current_whatsapp_boundary

router = APIRouter(prefix="/big-project")

#: A free-text filter is a filter, not an essay. Bounded at the boundary so an
#: unreasonable string never reaches a `LIKE` pattern.
SearchParam = Annotated[
    str | None,
    Query(max_length=200, description="Free text, inside the already-qualified population"),
]

LimitParam = Annotated[
    int,
    Query(
        ge=1,
        le=membership.MAX_PAGE_SIZE,
        description="How many activities to return; bounded so this stays a list, not an export",
    ),
]

OffsetParam = Annotated[int, Query(ge=0, description="How many activities to skip")]


def _moment(value: datetime | None) -> str | None:
    return value.isoformat() if value else None


def _state_label(value: int | None) -> str:
    """The lifecycle label, or the raw number when the instance has a new one.

    Never a guess and never a drop: an unrecognised state survives as its own
    number, exactly as the other dashboards render one.
    """
    if value is None:
        return "ללא מצב"
    return CHANGE_U_STATE_LABELS.get(value, f"מצב {value}")


def _configuration(configured: tuple[str, ...]) -> ProjectConfiguration:
    return ProjectConfiguration(configured=bool(configured), terms=list(configured))


@router.get(
    "/timeline",
    response_model=TimelineResponse,
    status_code=status.HTTP_200_OK,
    summary="Project progress events from the current WhatsApp projection",
)
def read_timeline(
    session: SessionDep,
    settings: SettingsDep,
    newest_first: Annotated[
        bool, Query(description="Chronological direction; newest first by default")
    ] = True,
) -> TimelineResponse:
    """The WhatsApp progress timeline.

    Empty in three different circumstances, and the response distinguishes all
    three: no configured term (`configuration.configured` false), no imported
    export (`projection_available` false), or a projection that simply never
    discussed the project (both true, `items` empty).
    """
    configured = term_rules.parse_terms(settings.big_project_terms)
    projection_available = current_whatsapp_boundary(session) is not None

    if not configured:
        return TimelineResponse(
            configuration=_configuration(configured),
            items=[],
            total=0,
            projection_available=projection_available,
        )

    project_sys_ids = membership.activity_sys_ids(session, configured)
    events = timeline_rules.build_timeline(
        session, configured, project_sys_ids, newest_first=newest_first
    )
    return TimelineResponse(
        configuration=_configuration(configured),
        items=[
            TimelineEventModel(
                event_id=event.event_id,
                event_kind=event.event_kind,
                occurred_at=_moment(event.occurred_at),
                started_at=_moment(event.started_at),
                ended_at=_moment(event.ended_at),
                title=event.title,
                digest=event.digest,
                digest_kind=event.digest_kind,
                message_count=event.message_count,
                related_change=(
                    RelatedChangeRef(
                        sys_id=event.related_change.sys_id,
                        number=event.related_change.number,
                        short_description=event.related_change.short_description,
                    )
                    if event.related_change
                    else None
                ),
                evidence=[
                    EvidenceMessageModel(
                        message_id=message.message_id,
                        timestamp=_moment(message.timestamp),
                        text=message.text,
                        is_low_value=message.is_low_value,
                        matched_terms=list(message.matched_terms),
                    )
                    for message in event.evidence
                ],
            )
            for event in events
        ],
        total=len(events),
        projection_available=projection_available,
    )


@router.get(
    "/activities",
    response_model=ActivitiesResponse,
    status_code=status.HTTP_200_OK,
    summary="The ServiceNow Changes that belong to the Big Project",
)
def read_activities(
    session: SessionDep,
    settings: SettingsDep,
    search: SearchParam = None,
    team: Annotated[str | None, Query(max_length=200)] = None,
    service: Annotated[str | None, Query(max_length=200)] = None,
    limit: LimitParam = membership.DEFAULT_PAGE_SIZE,
    offset: OffsetParam = 0,
) -> ActivitiesResponse:
    """The complete qualifying activity list, paged and filtered server-side.

    Cancelled activities are included. This is a history: an activity planned
    under the project and then called off is part of what happened, and the
    completed-only rule the Change dashboard applies to execution-quality
    metrics has no bearing on it.
    """
    configured = term_rules.parse_terms(settings.big_project_terms)
    if not configured:
        return ActivitiesResponse(
            configuration=_configuration(configured),
            items=[],
            total=0,
            limit=limit,
            offset=offset,
            teams=[],
            services=[],
        )

    activities, total = membership.list_activities(
        session,
        configured,
        search=search,
        team=team,
        service=service,
        limit=limit,
        offset=offset,
    )
    teams, services = membership.list_dimensions(session, configured)
    return ActivitiesResponse(
        configuration=_configuration(configured),
        items=[
            ProjectActivityModel(
                sys_id=activity.sys_id,
                number=activity.number,
                short_description=activity.short_description,
                team=activity.team,
                service=activity.service,
                planned_start=_moment(activity.planned_start),
                planned_end=_moment(activity.planned_end),
                u_state=activity.u_state,
                state_label=_state_label(activity.u_state),
                change_type=activity.change_type,
                matched_terms=list(activity.matched_terms),
            )
            for activity in activities
        ],
        total=total,
        limit=limit,
        offset=offset,
        teams=teams,
        services=services,
    )


__all__ = ["router"]
