"""Activity coordination endpoints (Phase 18).

Three read-only endpoints. Thin: validate, delegate, serialise.

``GET /activity-coordination/activities``
    The board for a window of local dates. From the local Change mirror, in one
    query, so moving between views never fans out into ServiceNow calls.
``GET /activity-coordination/activities/{sys_id}``
    One activity: the mirror summary plus the instance's own form, read live.
``GET /activity-coordination/activities/{sys_id}/related/{section}``
    One of the six related sections, by key from a fixed catalogue. Separate
    requests on purpose - one table failing must not blank the other five.

The browser names a window, a record and a section key. It never names a table,
a field list or a query; those are the server's, and ServiceNow is only ever
read, through the client whose transport refuses every verb but GET.

**Not opted into the shared dashboard range.** The page has its own week
presets and calendar controls, and its window is a set of local dates rather
than the `{from,to}` instants the statistics pages share.
"""

from __future__ import annotations

import re
from datetime import date, datetime
from typing import Annotated

from fastapi import APIRouter, HTTPException, Path, Query, status

from app.api.deps import SessionDep, SettingsDep
from app.models.servicenow import CHANGE_U_STATE_LABELS, CHANGE_U_TYPE_LABELS
from app.schemas.activity_coordination import (
    ActivitiesResponse,
    ActivityDetailResponse,
    ActivitySummaryModel,
    ColumnModel,
    ExcludedFieldModel,
    FieldValueModel,
    FormSectionModel,
    LiveFormModel,
    RelatedRowModel,
    RelatedSectionResponse,
    ScheduleIssueModel,
    SectionDescriptorModel,
    SummaryModel,
    WindowModel,
)
from app.services.activity_coordination import detail as detail_rules
from app.services.activity_coordination import related as related_rules
from app.services.activity_coordination import schedule
from app.services.activity_coordination.values import KIND_BY_TYPE, FieldValue

router = APIRouter(prefix="/activity-coordination")

_SYS_ID = re.compile(r"^[0-9a-f]{32}$")

#: Shape-checked in the handler rather than by the path validator, so a malformed
#: identity gets the same 404 as an unknown one instead of a 422 that tells a
#: probe it guessed the wrong length.
SysIdParam = Annotated[str, Path(max_length=64, description="Change sys_id")]


def _iso(value: datetime | None) -> str | None:
    return value.isoformat() if value else None


def _label(labels: dict[int, str], value: int | None, prefix: str) -> str | None:
    if value is None:
        return None
    return labels.get(value, f"{prefix} {value}")


def _field(value: FieldValue) -> FieldValueModel:
    return FieldValueModel(
        name=value.name,
        label=value.label,
        kind=value.kind,
        value=value.value,
        display=value.display,
    )


def _known_record(sys_id: str) -> str:
    # Same answer for malformed and unknown: a probe learns nothing either way.
    if not _SYS_ID.match(sys_id):
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Activity not found")
    return sys_id


@router.get(
    "/activities",
    response_model=ActivitiesResponse,
    status_code=status.HTTP_200_OK,
    summary="Every activity whose planned window overlaps the requested dates",
)
def read_activities(
    session: SessionDep,
    settings: SettingsDep,
    start_date: Annotated[date, Query(description="First included local date")],
    end_date_exclusive: Annotated[date, Query(description="First excluded local date")],
    timezone: Annotated[str, Query(max_length=64, description="IANA zone of the dates")],
) -> ActivitiesResponse:
    try:
        window = schedule.resolve_window(start_date, end_date_exclusive, timezone)
    except schedule.RangeError as exc:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT, detail=str(exc)
        ) from exc

    excluded = settings.activity_coordination_excluded_u_states
    result = schedule.list_window(session, window, excluded_states=excluded)
    return ActivitiesResponse(
        window=WindowModel(
            start_date=window.start_date.isoformat(),
            end_date_exclusive=window.end_date_exclusive.isoformat(),
            timezone=window.timezone,
            start=window.start.isoformat(),
            end=window.end.isoformat(),
        ),
        items=[
            ActivitySummaryModel(
                sys_id=item.sys_id,
                number=item.number,
                title=item.title,
                team=item.team,
                service=item.service,
                planned_start=item.planned_start.isoformat(),
                planned_end=item.planned_end.isoformat(),
                u_state=item.u_state,
                state_label=_label(CHANGE_U_STATE_LABELS, item.u_state, "מצב"),
                u_type=item.u_type,
                type_label=_label(CHANGE_U_TYPE_LABELS, item.u_type, "סוג"),
                change_type=item.change_type,
                updated_at=_iso(item.updated_at),
            )
            for item in result.items
        ],
        total=result.total,
        coverage=result.coverage,  # type: ignore[arg-type]
        excluded_states=sorted(excluded),
        schedule_issues=[
            ScheduleIssueModel(
                sys_id=issue.sys_id,
                number=issue.number,
                title=issue.title,
                team=issue.team,
                problem=issue.problem,  # type: ignore[arg-type]
                planned_start=_iso(issue.planned_start),
                planned_end=_iso(issue.planned_end),
            )
            for issue in result.issues
        ],
        schedule_issue_count=result.issue_count,
        as_of=_iso(result.as_of),
    )


@router.get(
    "/activities/{sys_id}",
    response_model=ActivityDetailResponse,
    status_code=status.HTTP_200_OK,
    summary="One activity: mirror summary plus the live ServiceNow form",
)
def read_activity(
    session: SessionDep, settings: SettingsDep, sys_id: SysIdParam
) -> ActivityDetailResponse:
    summary = detail_rules.read_summary(session, _known_record(sys_id))
    if summary is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Activity not found")
    # The summary is all this request needs from PostgreSQL. End the read
    # transaction before the live ServiceNow call, so a slow instance never
    # holds a database connection open.
    session.rollback()

    form = detail_rules.read_detail_form(settings, sys_id, summary)
    extras = form.extras
    return ActivityDetailResponse(
        summary=SummaryModel(
            sys_id=summary.sys_id,
            number=summary.number,
            title=summary.title,
            team=summary.team,
            service=summary.service,
            planned_start=_iso(summary.planned_start),
            planned_end=_iso(summary.planned_end),
            u_state=summary.u_state,
            state_label=summary.state_label,
            u_type=summary.u_type,
            type_label=summary.type_label,
            planned_duration_seconds=summary.planned_duration_seconds,
            actual_start=_iso(summary.actual_start),
            actual_end=_iso(summary.actual_end),
            change_type=summary.change_type,
        ),
        form=LiveFormModel(
            state=form.state,  # type: ignore[arg-type]
            sections=[
                FormSectionModel(
                    caption=section.caption, fields=[_field(f) for f in section.fields]
                )
                for section in form.sections
            ],
            narrative=[_field(f) for f in form.narrative],
            risk=_field(extras["risk"]) if "risk" in extras else None,
            impact=_field(extras["impact"]) if "impact" in extras else None,
            assigned_to=_field(extras["assigned_to"]) if "assigned_to" in extras else None,
            actual_start=_field(extras["work_start"]) if "work_start" in extras else None,
            actual_end=_field(extras["work_end"]) if "work_end" in extras else None,
            excluded=[
                ExcludedFieldModel(name=name, reason=reason) for name, reason in form.excluded
            ],
            schedule_changed=form.schedule_changed,
            fetched_at=_iso(form.fetched_at),
        ),
        related_sections=[
            SectionDescriptorModel(
                key=spec.key,
                table=spec.table,
                label=spec.label,
                technical_label=spec.technical_label,
                layout=spec.layout,  # type: ignore[arg-type]
            )
            for spec in related_rules.SECTIONS
        ],
    )


@router.get(
    "/activities/{sys_id}/related/{section}",
    response_model=RelatedSectionResponse,
    status_code=status.HTTP_200_OK,
    summary="One related section of an activity, read live from ServiceNow",
)
def read_related_section(
    session: SessionDep,
    settings: SettingsDep,
    sys_id: SysIdParam,
    section: Annotated[str, Path(max_length=40)],
    offset: Annotated[int, Query(ge=0)] = 0,
    limit: Annotated[
        int, Query(ge=1, le=related_rules.MAX_PAGE_SIZE)
    ] = related_rules.DEFAULT_PAGE_SIZE,
) -> RelatedSectionResponse:
    spec = related_rules.SECTIONS_BY_KEY.get(section)
    if spec is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Unknown section")
    if detail_rules.read_summary(session, _known_record(sys_id)) is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Activity not found")
    session.rollback()

    result = related_rules.read_related(settings, spec, sys_id, offset=offset, limit=limit)
    return RelatedSectionResponse(
        key=spec.key,
        table=spec.table,
        state=result.state,  # type: ignore[arg-type]
        reason=result.reason,
        parent_field=result.parent_field,
        relationship_source=result.relationship_source,
        columns=[
            ColumnModel(name=c.name, label=c.label, kind=KIND_BY_TYPE.get(c.internal_type, "text"))
            for c in result.columns
        ],
        rows=[
            RelatedRowModel(sys_id=row.sys_id, cells=[_field(cell) for cell in row.cells])
            for row in result.rows
        ],
        total=result.total,
        offset=result.offset,
        limit=result.limit,
    )


__all__ = ["router"]
