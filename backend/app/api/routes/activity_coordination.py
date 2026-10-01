"""Activity coordination endpoints (Phase 18).

Read-only endpoints and one approval. Thin: validate, delegate, serialise.

``GET /activity-coordination/activities``
    The board for a window of local dates. From the local Change mirror, in one
    query, so moving between views never fans out into ServiceNow calls.
``GET /activity-coordination/activities/{sys_id}``
    One activity's record: the mirror summary, the form fields the owner named
    (read live, and only those), its files and the six related sections.
``GET /activity-coordination/records?ids=a,b,c``
    The same record for up to twenty activities at once. The page asks for a whole
    board's records in the background as soon as a filter is chosen, so that the
    click on an activity finds them already there; twenty records cost about what
    one does, because every ServiceNow request in it asks for all twenty.
``GET /activity-coordination/activities/{sys_id}/related/{section}``
    The next rows of one related section, by key from a fixed catalogue, for a
    section whose first rows the record already carried.
``GET /activity-coordination/attachments/{attachment_id}/file``
    One of a Change's files, served by this server because the browser has no
    ServiceNow credentials. Only a Change's own attachments, and only up to a size
    a person opens in a browser.

``POST /activity-coordination/activities/{sys_id}/approval``
    The meeting approves an activity. CloudVision's own record, in its own
    table - ServiceNow has no such field and is not touched.
``DELETE /activity-coordination/activities/{sys_id}/approval``
    The meeting takes the approval back. Writes a withdrawal and removes nothing.

The browser names a window, a record and a section key. It never names a table,
a field list or a query; those are the server's, and ServiceNow is only ever
read, through the client whose transport refuses every verb but GET. The two
approval routes write to CloudVision's database and nowhere else: the plan an
approval is given for is read from the mirror by the server, never taken from
the request, and the request carries no body at all.

**Not opted into the shared dashboard range.** The page has its own week
presets and calendar controls, and its window is a set of local dates rather
than the `{from,to}` instants the statistics pages share.
"""

from __future__ import annotations

import re
from datetime import date, datetime
from typing import Annotated

from fastapi import APIRouter, HTTPException, Path, Query, Response, status

from app.api.deps import SessionDep, SettingsDep
from app.models.servicenow import CHANGE_U_STATE_LABELS, CHANGE_U_TYPE_LABELS
from app.schemas.activity_coordination import (
    ActivitiesResponse,
    ActivityRecordResponse,
    ActivitySummaryModel,
    ApprovalModel,
    ApprovalResponse,
    AttachmentFileModel,
    AttachmentGroupModel,
    ColumnModel,
    FieldValueModel,
    RecordAttachmentsModel,
    RecordFormModel,
    RecordSectionModel,
    RecordsResponse,
    RelatedRowModel,
    RelatedSectionResponse,
    ScheduleIssueModel,
    SummaryModel,
    WindowModel,
)
from app.services.activity_coordination import approvals as approval_rules
from app.services.activity_coordination import attachments as attachment_rules
from app.services.activity_coordination import detail as detail_rules
from app.services.activity_coordination import record as record_rules
from app.services.activity_coordination import related as related_rules
from app.services.activity_coordination import schedule
from app.services.activity_coordination.values import KIND_BY_TYPE, FieldValue
from app.services.servicenow.exceptions import (
    ServiceNowAuthorizationError,
    ServiceNowConfigurationError,
    ServiceNowError,
    ServiceNowNotFoundError,
)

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


def _approval(approval: approval_rules.Approval | None) -> ApprovalModel | None:
    if approval is None:
        return None
    return ApprovalModel(
        approved_at=approval.approved_at.isoformat(),
        planned_start=_iso(approval.planned_start),
        planned_end=_iso(approval.planned_end),
        plan_changed=approval.plan_changed,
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
    # One statement for the whole window - the latest approval event of each
    # activity on it - compared against the plan the board is drawing.
    approvals = approval_rules.current_approvals(
        session, {item.sys_id: (item.planned_start, item.planned_end) for item in result.items}
    )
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
                approval=_approval(approvals.get(item.sys_id)),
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


def _record_response(
    activity: record_rules.ActivityRecord, approval: approval_rules.Approval | None
) -> ActivityRecordResponse:
    summary = activity.summary
    return ActivityRecordResponse(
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
        approval=_approval(approval),
        form=RecordFormModel(
            state=activity.form.state,  # type: ignore[arg-type]
            fields=[_field(value) for value in activity.form.fields],
            schedule_changed=activity.form.schedule_changed,
            fetched_at=_iso(activity.form.fetched_at),
        ),
        attachments=RecordAttachmentsModel(
            state=activity.attachments.state,  # type: ignore[arg-type]
            groups=[
                AttachmentGroupModel(
                    field=group.field,
                    label=group.label,
                    files=[
                        AttachmentFileModel(
                            sys_id=file.sys_id,
                            file_name=file.file_name,
                            content_type=file.content_type,
                            size_bytes=file.size_bytes,
                            created_at=_iso(file.created_at),
                            created_by=file.created_by,
                            is_image=attachment_rules.is_image_type(file.content_type),
                        )
                        for file in group.files
                    ],
                )
                for group in activity.attachments.groups
            ],
        ),
        sections=[
            RecordSectionModel(
                key=section.spec.key,
                table=section.spec.table,
                label=section.spec.label,
                technical_label=section.spec.technical_label,
                layout=section.spec.layout,  # type: ignore[arg-type]
                state=section.state,  # type: ignore[arg-type]
                reason=section.reason,
                columns=[
                    ColumnModel(
                        name=column.name,
                        label=column.label,
                        kind=KIND_BY_TYPE.get(column.internal_type, "text"),
                    )
                    for column in section.columns
                ],
                rows=[
                    RelatedRowModel(sys_id=row.sys_id, cells=[_field(cell) for cell in row.cells])
                    for row in section.rows
                ],
                total=section.total,
                has_more=section.has_more,
            )
            for section in activity.sections
        ],
    )


@router.get(
    "/activities/{sys_id}",
    response_model=ActivityRecordResponse,
    status_code=status.HTTP_200_OK,
    summary="One activity's record: the mirror summary, the named form fields, files and tables",
)
def read_activity(
    session: SessionDep, settings: SettingsDep, sys_id: SysIdParam
) -> ActivityRecordResponse:
    summary = detail_rules.read_summary(session, _known_record(sys_id))
    if summary is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Activity not found")
    approval = approval_rules.current_approvals(
        session, {sys_id: (summary.planned_start, summary.planned_end)}
    ).get(sys_id)
    # The summary and the approval are all this request needs from PostgreSQL.
    # End the read transaction before the live ServiceNow calls, so a slow
    # instance never holds a database connection open.
    session.rollback()

    records = record_rules.read_records(settings, {sys_id: summary})
    return _record_response(records[sys_id], approval)


@router.get(
    "/records",
    response_model=RecordsResponse,
    status_code=status.HTTP_200_OK,
    summary="The records of several activities at once, for loading a board in the background",
)
def read_records(
    session: SessionDep,
    settings: SettingsDep,
    ids: Annotated[
        str,
        Query(
            max_length=record_rules.MAX_RECORDS_PER_REQUEST * 33,
            description="Comma-separated Change sys_ids, at most twenty",
        ),
    ],
) -> RecordsResponse:
    """Up to twenty records for about the price of one.

    Every ServiceNow request inside asks for all the activities at once, so the
    cost of a call does not grow with how many it carries. An identity the mirror
    does not know is reported in `unknown` rather than failing the others, and a
    malformed one is a 422: this is called by the page, with identities the board
    gave it, and a wrong one is a bug in the caller.
    """
    wanted = [part.strip() for part in ids.split(",") if part.strip()]
    wanted = list(dict.fromkeys(wanted))
    if not wanted or len(wanted) > record_rules.MAX_RECORDS_PER_REQUEST:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail=f"ids must hold between 1 and {record_rules.MAX_RECORDS_PER_REQUEST} identities",
        )
    if any(not _SYS_ID.match(sys_id) for sys_id in wanted):
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail="every id must be 32 lowercase hexadecimal characters",
        )

    summaries = detail_rules.read_summaries(session, wanted)
    approvals = approval_rules.current_approvals(
        session,
        {
            sys_id: (summary.planned_start, summary.planned_end)
            for sys_id, summary in summaries.items()
        },
    )
    session.rollback()

    records = record_rules.read_records(settings, summaries)
    return RecordsResponse(
        records=[
            _record_response(records[sys_id], approvals.get(sys_id))
            for sys_id in wanted
            if sys_id in records
        ],
        unknown=[sys_id for sys_id in wanted if sys_id not in summaries],
    )


@router.get(
    "/attachments/{attachment_id}/file",
    summary="One of a Change's files, served by this server",
    responses={
        200: {"content": {"application/octet-stream": {}}, "description": "The file's bytes"},
        404: {"description": "Not a file of a known Change"},
        413: {"description": "Larger than the page opens"},
    },
)
def read_attachment_file(
    session: SessionDep,
    settings: SettingsDep,
    attachment_id: Annotated[str, Path(max_length=64)],
    inline: Annotated[
        bool, Query(description="Show a picture in place; anything else is only downloaded")
    ] = False,
) -> Response:
    """A Change's file, with nothing the browser could mistake for a page.

    The identity is checked against `sys_attachment` - it must be a file of the
    Change table - and the Change must be one the mirror knows; anything else is the
    same 404 as a file that does not exist. The size comes from the record before a
    byte is downloaded. Only a short list of picture types may be shown in place;
    everything else is a download, with `nosniff` and a sandboxing policy on top.
    """
    not_found = HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="File not found")
    if not _SYS_ID.match(attachment_id):
        raise not_found

    try:
        client = detail_rules.open_client(settings)
    except ServiceNowConfigurationError as exc:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="ServiceNow is not configured",
        ) from exc

    try:
        with client:
            info = attachment_rules.read_info(client, attachment_id)
            if info is None or not attachment_rules.belongs_to_a_change(info):
                raise not_found
            if detail_rules.read_summary(session, info.table_sys_id) is None:
                raise not_found
            # Nothing more is needed from PostgreSQL; do not hold it through a
            # download that may be slow.
            session.rollback()
            if info.size_bytes is not None and info.size_bytes > attachment_rules.MAX_FILE_BYTES:
                raise HTTPException(
                    status_code=status.HTTP_413_CONTENT_TOO_LARGE,
                    detail="The file is larger than the page opens",
                )
            content, served_type = client.get_attachment_file(attachment_id)
    except ServiceNowNotFoundError as exc:
        raise not_found from exc
    except ServiceNowAuthorizationError as exc:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN, detail="ServiceNow denied access to the file"
        ) from exc
    except ServiceNowError as exc:
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY, detail="ServiceNow could not be read"
        ) from exc

    if len(content) > attachment_rules.MAX_FILE_BYTES:
        raise HTTPException(
            status_code=status.HTTP_413_CONTENT_TOO_LARGE,
            detail="The file is larger than the page opens",
        )
    content_type = attachment_rules.safe_content_type(info.content_type, served_type)
    show_in_place = inline and attachment_rules.is_inline_image(content_type)
    # Only a picture keeps the type it was stored with. Everything else is sent as
    # opaque bytes: a file that says it is a web page, a script or a stylesheet is
    # a download here, whatever it claims.
    served_as = (
        content_type
        if attachment_rules.is_inline_image(content_type)
        else ("application/octet-stream")
    )
    return Response(
        content=content,
        media_type=served_as,
        headers={
            "Content-Disposition": attachment_rules.content_disposition(
                info.file_name, inline=show_in_place
            ),
            # A file is only ever what it says it is, and never a page of ours.
            "X-Content-Type-Options": "nosniff",
            "Content-Security-Policy": "sandbox; default-src 'none'; img-src 'self' data:",
            "Cache-Control": "private, max-age=300",
        },
    )


@router.post(
    "/activities/{sys_id}/approval",
    response_model=ApprovalResponse,
    status_code=status.HTTP_200_OK,
    summary="The coordination meeting approves an activity",
)
def approve_activity(session: SessionDep, sys_id: SysIdParam) -> ApprovalResponse:
    """Stamp an activity as approved, for the plan the mirror holds right now.

    Idempotent for that plan: pressing it twice leaves the first stamp. When the
    plan has changed since an earlier approval it approves again, as a new
    record. Unknown and malformed identities are the same 404, as on the other
    routes. Nothing is sent to ServiceNow, and nothing in the request is
    trusted beyond which activity it names.
    """
    approval = approval_rules.approve(session, _known_record(sys_id))
    if approval is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Activity not found")
    session.commit()
    return ApprovalResponse(approval=_approval(approval))


@router.delete(
    "/activities/{sys_id}/approval",
    response_model=ApprovalResponse,
    status_code=status.HTTP_200_OK,
    summary="The coordination meeting takes an approval back",
)
def revoke_approval(session: SessionDep, sys_id: SysIdParam) -> ApprovalResponse:
    """Withdraw an activity's approval. Safe to repeat.

    Writes a withdrawal and removes nothing, so the history of an activity that
    was approved, withdrawn and approved again is kept. An activity that is not
    approved is left as it is - no event is written for a withdrawal that changed
    nothing. It needs no mirror row: an approval for an activity the mirror has
    since lost can still be taken back.
    """
    approval_rules.revoke(session, _known_record(sys_id))
    session.commit()
    return ApprovalResponse(approval=None)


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
