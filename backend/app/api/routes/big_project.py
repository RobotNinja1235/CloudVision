"""Big Project endpoints (Phase 17, message model since 17.1).

Two read-only endpoints, one per section of the page. Thin by design: parse,
delegate, serialise. Membership, deduplication, filtering and paging are the
service layer's and PostgreSQL's - the browser receives a bounded page and a
total, never a mirror to qualify for itself.

`/timeline` is gone rather than kept alongside `/messages`. It answered a
different question - conversation groups promoted to synthesised progress
events, each carrying its whole group as evidence - and leaving it in place
would have left a second, heavier way to ask for this data that nothing renders
and nobody would maintain.

**One range, read against each section's own clock.** The page carries the same
range control as the Cloud Statistics dashboards (`usesTimeFilter: true` in the
frontend's route metadata) and sends the same `from`/`to` to both endpoints. Each
endpoint places its own records in it the way that record is naturally dated: a
WhatsApp message by when it was sent, and a Change by its planned start - exactly
how the Activities dashboard's lifecycle strip places one, so one range selects
the same activities on both pages. Either end may be left off (the contract is
the shared, half-open, timezone-aware `app.schemas.time_range.OpenWindow`), and
the page turns the selection into instants in the application timezone.

Cancelled Changes are not part of the page (see `membership`), and the activity
table sorts server-side by any of its columns, because it is paged: a browser
sorting the page it holds would reorder 25 rows of thousands.

The endpoints are separate requests so one can fail without the other. A
WhatsApp projection that has never been imported must not blank the ServiceNow
activity list, and a slow activity query must not hold up the timeline.
"""

from __future__ import annotations

from datetime import datetime
from typing import Annotated, Literal

from fastapi import APIRouter, Query, status

from app.api.deps import SessionDep, SettingsDep
from app.models.servicenow import CHANGE_U_STATE_LABELS
from app.schemas.big_project import (
    ActivitiesResponse,
    ProjectActivityModel,
    ProjectConfiguration,
    ProjectMessageModel,
    ProjectMessagesResponse,
    RelatedChangeRef,
)
from app.schemas.time_range import OpenWindowDep
from app.services.big_project import membership
from app.services.big_project import messages as message_rules
from app.services.big_project import terms as term_rules
from app.services.search.sources import current_whatsapp_boundary

router = APIRouter(prefix="/big-project")

#: A free-text filter is a filter, not an essay. Bounded at the boundary so an
#: unreasonable string never reaches a `LIKE` pattern.
SearchParam = Annotated[
    str | None,
    Query(max_length=200, description="Free text, inside the already-qualified population"),
]

#: Shared by both endpoints. `membership.MAX_PAGE_SIZE` and
#: `message_rules.MAX_PAGE_SIZE` are the same value by convention (100) -
#: one bound for the page, not two that could drift apart.
LimitParam = Annotated[
    int,
    Query(
        ge=1,
        le=membership.MAX_PAGE_SIZE,
        description="How many items to return; bounded so this stays a list, not an export",
    ),
]

OffsetParam = Annotated[int, Query(ge=0, description="How many items to skip")]

#: The activity table's sortable columns. The same words as `membership.SORT_KEYS`,
#: spelled out as a `Literal` so the documented schema lists them and a wild value
#: is a 422 rather than a query.
SortParam = Annotated[
    Literal["number", "name", "team", "service", "planned_start", "planned_end", "state", "nature"]
    | None,
    Query(description="Sort the activity table by this column; newest planned start by default"),
]

DirectionParam = Annotated[
    Literal["asc", "desc"],
    Query(description="Direction of `sort`; descending, as a header click starts"),
]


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


def _configuration(terms: tuple[str, ...]) -> ProjectConfiguration:
    return ProjectConfiguration(terms=list(terms))


@router.get(
    "/messages",
    response_model=ProjectMessagesResponse,
    status_code=status.HTTP_200_OK,
    summary="The WhatsApp messages that name the project, from the current projection",
)
def read_messages(
    session: SessionDep,
    settings: SettingsDep,
    window: OpenWindowDep,
    newest_first: Annotated[
        bool, Query(description="Chronological direction; newest first by default")
    ] = True,
    sender: Annotated[
        str | None,
        Query(
            max_length=200,
            description="Narrow to one participant, as the export wrote their name",
        ),
    ] = None,
    search: SearchParam = None,
    limit: LimitParam = message_rules.DEFAULT_PAGE_SIZE,
    offset: OffsetParam = 0,
) -> ProjectMessagesResponse:
    """One page of direct project messages, server-side paged.

    Every canonical message in the selected projection that names the project,
    once each, in the source's own words. Routine operational messages are
    included and labelled rather than filtered: this is a source record, not a
    curated selection.

    Empty in two different circumstances, and the response distinguishes both:
    no imported export (`projection_available` false), or a projection that
    simply never discussed the project (`projection_available` true, `items`
    empty). There is no third case - the phrase is a product decision with a
    canonical default, so "CloudVision does not know what the project is called"
    is not a state this endpoint can be in.

    `from`/`to` bound the message's own time and `search` matches its text; both
    narrow inside the qualifying population, like `sender`, and none of the three
    changes the sender options.

    Paging, ordering and the total are PostgreSQL's, and bodies are fetched only
    for the page being returned - so `total` always describes the whole
    population regardless of `limit`/`offset`, and the work this endpoint does
    does not grow with how many messages exist.
    """
    terms = term_rules.resolve_terms(settings.big_project_terms)
    projection_available = current_whatsapp_boundary(session) is not None

    project_sys_ids = membership.activity_sys_ids(session, terms)
    items, total = message_rules.list_project_messages(
        session,
        terms,
        project_sys_ids,
        newest_first=newest_first,
        sender=sender,
        search=search,
        window=window,
        limit=limit,
        offset=offset,
    )
    # The whole qualifying population's senders, never just this page's - a
    # filter whose options changed as you paged would be unusable, and one
    # narrowed by the current selection would strand the reader on it.
    senders = message_rules.list_senders(session, terms)
    return ProjectMessagesResponse(
        configuration=_configuration(terms),
        items=[
            ProjectMessageModel(
                message_id=message.message_id,
                occurred_at=_moment(message.occurred_at),
                sender=message.sender,
                text=message.text,
                is_routine=message.is_routine,
                matched_terms=list(message.matched_terms),
                related_change=(
                    RelatedChangeRef(
                        sys_id=message.related_change.sys_id,
                        number=message.related_change.number,
                        short_description=message.related_change.short_description,
                    )
                    if message.related_change
                    else None
                ),
                correlation_count=message.correlation_count,
            )
            for message in items
        ],
        total=total,
        limit=limit,
        offset=offset,
        projection_available=projection_available,
        senders=senders,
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
    window: OpenWindowDep,
    search: SearchParam = None,
    team: Annotated[str | None, Query(max_length=200)] = None,
    service: Annotated[str | None, Query(max_length=200)] = None,
    sort: SortParam = None,
    direction: DirectionParam = "desc",
    limit: LimitParam = membership.DEFAULT_PAGE_SIZE,
    offset: OffsetParam = 0,
) -> ActivitiesResponse:
    """The complete qualifying activity list, paged, filtered and sorted server-side.

    Cancelled activities are not part of it: an activity that was planned and
    then called off is neither under way nor done, and the page does not show one.

    `from`/`to` select the activities whose *planned start* falls inside the
    range, which is how the Activities dashboard places one. A Change with no
    planned start cannot be placed, so it is left out whenever a window is given
    and counted in `undated_count`, which is zero without one.

    `sort` orders the whole filtered list - not only the page returned - by one of
    the table's columns, and `direction` says which way. Without `sort` the order
    is newest planned start first. Blanks sort last in both directions.
    """
    terms = term_rules.resolve_terms(settings.big_project_terms)
    activities, total = membership.list_activities(
        session,
        terms,
        search=search,
        team=team,
        service=service,
        window=window,
        sort=sort,
        descending=direction == "desc",
        limit=limit,
        offset=offset,
    )
    teams, services = membership.list_dimensions(session, terms)
    undated = (
        membership.count_undated_activities(
            session, terms, search=search, team=team, service=service
        )
        if window.active
        else 0
    )
    return ActivitiesResponse(
        configuration=_configuration(terms),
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
        undated_count=undated,
    )


__all__ = ["router"]
