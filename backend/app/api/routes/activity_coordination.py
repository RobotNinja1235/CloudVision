"""Activity coordination endpoints (Phase 18).

Read-only endpoints and one approval. Thin: validate, delegate, serialise.

``GET /activity-coordination/activities``
    The board for a window of local dates. From the local Change mirror, in one
    query, so moving between views never fans out into ServiceNow calls.
``GET /activity-coordination/activities/{sys_id}``
    One activity's record: the mirror summary, the form fields the owner named, its
    files (metadata and the state of their stored bytes) and the six related sections.
``GET /activity-coordination/records?ids=a,b,c``
    The same record for up to twenty activities at once. The page asks for a whole
    board's records in the background as soon as a filter is chosen, so that the
    click on an activity finds them already there. No bytes are in it.
``GET /activity-coordination/activities/{sys_id}/related/{section}``
    The next rows of one related section, by key from a fixed catalogue, for a
    section whose first rows the record already carried.
``GET /activity-coordination/attachments/{attachment_id}/file``
    One of a Change's files, from the bytes stored in PostgreSQL. Only a file the
    mirror holds, of an activity it holds, whose removal has not been confirmed.

``POST /activity-coordination/activities/{sys_id}/approval``
    The meeting approves an activity. CloudVision's own record, in its own
    table - ServiceNow has no such field and is not touched.
``DELETE /activity-coordination/activities/{sys_id}/approval``
    The meeting takes the approval back. Writes a withdrawal and removes nothing.

**Nothing here reads ServiceNow.** Every read is answered from PostgreSQL: the board,
a record, a batch of records, a section's further rows, a file's bytes. The HTTP layer
marks each request it serves, and the ServiceNow client refuses to make a request while
that mark is set (``app.services.servicenow.access``) - so a handler that tried would
fail at once, in a test and in the running application, rather than work until the
instance is slow. ServiceNow is read by the scheduled synchronisation, the nightly
comparison and explicit manual tools; a user's request never causes one of them to run.

The browser names a window, a record and a section key. It never names a table, a field
list or a query; those are the server's. The two approval routes write to CloudVision's
database and nowhere else: the plan an approval is given for is read from the mirror by
the server, never taken from the request, and the request carries no body at all.

**Not opted into the shared dashboard range.** The page has its own week
presets and calendar controls, and its window is a set of local dates rather
than the `{from,to}` instants the statistics pages share.
"""

from __future__ import annotations

import re
from datetime import date, datetime
from typing import Annotated
from zoneinfo import ZoneInfo

from fastapi import APIRouter, HTTPException, Path, Query, Request, Response, status
from sqlalchemy import and_, select
from sqlalchemy.orm import Session

from app.api.deps import SessionDep, SettingsDep
from app.core.config import Settings
from app.models.activity_children import ActivityAttachmentContent, ActivityAttachmentFile
from app.models.servicenow import CHANGE_U_STATE_LABELS, CHANGE_U_TYPE_LABELS, ChangeRequest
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
    FilesWindowModel,
    FreshnessModel,
    NatureModel,
    RecordAttachmentsModel,
    RecordFormModel,
    RecordSectionModel,
    RecordsResponse,
    RelatedRowModel,
    RelatedSectionResponse,
    ScheduleIssueModel,
    SearchHitModel,
    SearchMatchModel,
    SearchResponse,
    SimilarActivityModel,
    SimilarModel,
    SummaryModel,
    WindowModel,
)
from app.services.activity_children import freshness as freshness_rules
from app.services.activity_children import window_files as window_files_rules
from app.services.activity_children.mapping import load_mappings
from app.services.activity_coordination import approvals as approval_rules
from app.services.activity_coordination import attachments as attachment_rules
from app.services.activity_coordination import detail as detail_rules
from app.services.activity_coordination import nature as nature_rules
from app.services.activity_coordination import record as record_rules
from app.services.activity_coordination import record_db as record_db_rules
from app.services.activity_coordination import related as related_rules
from app.services.activity_coordination import schedule
from app.services.activity_coordination import search as search_rules
from app.services.activity_coordination import similar as similar_rules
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


def _approval(approval: approval_rules.Approval | None) -> ApprovalModel | None:
    if approval is None:
        return None
    return ApprovalModel(approved_at=approval.approved_at.isoformat())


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
    # One statement for the whole window: the latest approval event of each activity on it.
    approvals = approval_rules.current_approvals(session, [item.sys_id for item in result.items])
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


@router.get(
    "/search",
    response_model=SearchResponse,
    status_code=status.HTTP_200_OK,
    summary="Activities containing every word of a query, in any of their fields",
)
def search_activities(
    session: SessionDep,
    settings: SettingsDep,
    q: Annotated[
        str,
        Query(
            min_length=search_rules.MIN_QUERY_LENGTH,
            max_length=search_rules.MAX_QUERY_LENGTH,
            description="Words to look for; every one must be found, in any field",
        ),
    ],
) -> SearchResponse:
    """Search the copy - the Change, its six related tables and its file names.

    PostgreSQL only: a search a person types never reaches ServiceNow.
    """
    try:
        result = search_rules.search_activities(
            session,
            q,
            excluded_states=settings.activity_coordination_excluded_u_states,
            mappings=load_mappings(session),
            instance=record_db_rules.served_instance(session, settings),
        )
    except search_rules.QueryError as exc:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT, detail=str(exc)
        ) from exc
    return SearchResponse(
        query=result.query,
        terms=result.terms,
        total=result.total,
        items=[
            SearchHitModel(
                sys_id=hit.sys_id,
                number=hit.number,
                title=hit.title,
                team=hit.team,
                planned_start=_iso(hit.planned_start),
                planned_end=_iso(hit.planned_end),
                state_label=_label(CHANGE_U_STATE_LABELS, hit.u_state, "מצב"),
                type_label=_label(CHANGE_U_TYPE_LABELS, hit.u_type, "סוג"),
                matches=[
                    SearchMatchModel(field=m.field, label=m.label, snippet=m.snippet)
                    for m in hit.matches
                ],
            )
            for hit in result.hits
        ],
        truncated=result.total > len(result.hits),
    )


@router.get(
    "/files/window",
    response_model=FilesWindowModel,
    status_code=status.HTTP_200_OK,
    summary="The window whose files are kept up to date, and when they last were",
)
def files_window(session: SessionDep, settings: SettingsDep) -> FilesWindowModel:
    """PostgreSQL only: which dates the files are refreshed for, and the last complete refresh.

    The refresh itself is the scheduled synchronisation's - one list request per cycle for the
    activities from last week to next month. Nothing the page does asks ServiceNow for anything,
    and this endpoint only reads what that synchronisation recorded.
    """
    current = window_files_rules.status(session, settings)
    return FilesWindowModel(
        state=current.state,  # type: ignore[arg-type]
        start_date=current.window.start_date.isoformat(),
        end_date_exclusive=current.window.end_date_exclusive.isoformat(),
        timezone=current.window.timezone,
        refreshed_at=_iso(current.refreshed_at),
        attempted_at=_iso(current.attempted_at),
        activities=current.activities,
        files=current.files,
    )


def _nature(nature: nature_rules.Nature) -> NatureModel:
    return NatureModel(
        value=nature.value,
        source=nature.source,  # type: ignore[arg-type]
        confidence=nature.confidence,
        classified_at=_iso(nature.classified_at),
        model=nature.model,
    )


def _similar(similar: similar_rules.Similar) -> SimilarModel:
    return SimilarModel(
        state=similar.state,  # type: ignore[arg-type]
        reason=similar.reason,  # type: ignore[arg-type]
        window_start=_iso(similar.window_start),
        window_end=_iso(similar.window_end),
        total=similar.total,
        items=[
            SimilarActivityModel(
                sys_id=item.sys_id,
                number=item.number,
                title=item.title,
                team=item.team,
                planned_start=_iso(item.planned_start),
                planned_end=_iso(item.planned_end),
                u_state=item.u_state,
                state_label=item.state_label,
            )
            for item in similar.items
        ],
    )


def _freshness(
    value: freshness_rules.Freshness, publication: record_db_rules.Publication
) -> FreshnessModel:
    return FreshnessModel(
        source="db",
        state=value.state,  # type: ignore[arg-type]
        published_at=_iso(publication.published_at),
        mirror_checked_at=_iso(value.mirror_checked_at),
        children_checked_at=_iso(value.children_checked_at),
        reconciled_at=_iso(value.reconciled_at),
        stale_after_minutes=value.stale_after_minutes,
        last_error=value.last_error,
        failed_streams=list(value.failed_streams),
        waiting=publication.waiting,
        refresh_failed=publication.refresh_failed,
        removal_pending=publication.removal_pending,
    )


def _record_response(
    activity: record_rules.ActivityRecord,
    approval: approval_rules.Approval | None,
    nature: nature_rules.Nature,
    similar: similar_rules.Similar,
    freshness: FreshnessModel | None = None,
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
            state_since=_iso(summary.state_since),
            change_type=summary.change_type,
            actual_duration_seconds=summary.actual_duration_seconds,
            delay_seconds=summary.delay_seconds,
            percents_exceeded=summary.percents_exceeded,
        ),
        approval=_approval(approval),
        nature=_nature(nature),
        similar=_similar(similar),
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
                            content_state=file.content_state,  # type: ignore[arg-type]
                            update_state=file.update_state,  # type: ignore[arg-type]
                            version=file.version,
                            source_updated_at=_iso(file.source_updated_at),
                            stored_updated_at=_iso(file.stored_updated_at),
                            stored_published_at=_iso(file.stored_published_at),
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
        freshness=freshness,
    )


def _db_records(
    session: Session,
    settings: Settings,
    summaries: dict[str, detail_rules.MirrorSummary],
) -> tuple[dict[str, record_rules.ActivityRecord], dict[str, FreshnessModel]]:
    """The records of these activities from PostgreSQL, and how current each is."""
    current = freshness_rules.read_freshness(session, settings)
    records = record_db_rules.read_records_db(
        session,
        summaries,
        instance=record_db_rules.served_instance(session, settings),
        fetched_at=current.mirror_checked_at,
    )
    published = record_db_rules.publications(session, summaries)
    return records, {sys_id: _freshness(current, published[sys_id]) for sys_id in summaries}


def _derived(
    session: Session,
    settings: Settings,
    summaries: dict[str, detail_rules.MirrorSummary],
) -> tuple[dict[str, nature_rules.Nature], dict[str, similar_rules.Similar]]:
    """What the record says about an activity that the mirror itself can answer.

    Its nature and where that came from, and whether there were similar activities
    lately - each one statement for however many activities are asked about, and
    both from CloudVision's own database. Nothing here reaches ServiceNow.
    """
    return (
        nature_rules.read_natures(session, summaries),
        similar_rules.read_similar(
            session,
            summaries,
            zone=ZoneInfo(settings.app_timezone),
            excluded_states=settings.activity_coordination_excluded_u_states,
        ),
    )


@router.get(
    "/activities/{sys_id}",
    response_model=ActivityRecordResponse,
    status_code=status.HTTP_200_OK,
    summary="One activity's record, from PostgreSQL: fields, files and the six tables",
)
def read_activity(
    session: SessionDep, settings: SettingsDep, sys_id: SysIdParam
) -> ActivityRecordResponse:
    summary = detail_rules.read_summary(session, _known_record(sys_id))
    if summary is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Activity not found")
    approval = approval_rules.current_approvals(session, [sys_id]).get(sys_id)
    natures, similars = _derived(session, settings, {sys_id: summary})
    records, marks = _db_records(session, settings, {sys_id: summary})
    return _record_response(
        records[sys_id], approval, natures[sys_id], similars[sys_id], marks[sys_id]
    )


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
    """Up to twenty records, from PostgreSQL, in a few statements.

    The cost of a call does not grow with how many records it carries. An identity the
    mirror does not know is reported in `unknown` rather than failing the others, and a
    malformed one is a 422: this is called by the page, with identities the board gave
    it, and a wrong one is a bug in the caller. No file bytes are in the answer.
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
    approvals = approval_rules.current_approvals(session, list(summaries))
    natures, similars = _derived(session, settings, summaries)
    records, marks = _db_records(session, settings, summaries)
    return RecordsResponse(
        records=[
            _record_response(
                records[sys_id],
                approvals.get(sys_id),
                natures[sys_id],
                similars[sys_id],
                marks[sys_id],
            )
            for sys_id in wanted
            if sys_id in records
        ],
        unknown=[sys_id for sys_id in wanted if sys_id not in summaries],
    )


@router.get(
    "/attachments/{attachment_id}/file",
    summary="One of a Change's files, from the bytes stored in PostgreSQL",
    responses={
        200: {"content": {"application/octet-stream": {}}, "description": "The file's bytes"},
        304: {"description": "The stored version is the one the browser holds"},
        404: {"description": "Not a file the mirror holds, or one that was removed"},
        409: {"description": "The file is known but its bytes are not stored (yet)"},
    },
)
def read_attachment_file(
    request: Request,
    session: SessionDep,
    settings: SettingsDep,
    attachment_id: Annotated[str, Path(max_length=64)],
    inline: Annotated[
        bool, Query(description="Show a picture in place; anything else is only downloaded")
    ] = False,
    v: Annotated[
        str | None,
        Query(max_length=64, description="The stored version's token; makes the URL change"),
    ] = None,
) -> Response:
    """A Change's file from PostgreSQL, with nothing the browser could mistake for a page.

    **No request is made to ServiceNow, here or as a fallback.** The file must be one the
    mirror holds for the configured instance, of an activity the mirror holds, whose
    removal has not been confirmed; anything else is the same 404 as a file that never
    existed. A file that is known but whose bytes are not stored - pending, failed, or
    above the supported limit - is a deliberate local 409 saying so; it is never fetched
    on the spot.

    The answer carries an `ETag` of the stored version and `Cache-Control: private,
    no-cache`: the browser revalidates every time, the server checks the file is still
    available *before* answering 304, and a replaced or removed file is never served from a
    stale cache. What is sent with the bytes - the ETag, the name, the type - is read **in
    the same statement as the bytes**, so a replacement that commits between this route's
    two reads can never put one version's headers on another version's bytes. Only a short
    list of picture types may be shown in place; everything else is a download, with
    `nosniff` and a sandboxing policy on top.
    """
    not_found = HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="File not found")
    if not _SYS_ID.match(attachment_id):
        raise not_found
    f, c = ActivityAttachmentFile, ActivityAttachmentContent
    row = session.execute(
        select(
            f.activity_sys_id,
            f.file_name,
            f.content_type,
            f.content_status,
            c.sha256,
            c.source_updated_at,
        )
        .outerjoin(c, and_(c.source_instance == f.source_instance, c.sys_id == f.sys_id))
        .where(
            f.source_instance == record_db_rules.served_instance(session, settings),
            f.sys_id == attachment_id,
            f.missing_at.is_(None),
        )
    ).one_or_none()
    if row is None:
        raise not_found
    # The activity must be one the mirror knows: the page only ever asks for files of
    # activities it has shown.
    if (
        session.execute(
            select(ChangeRequest.sys_id).where(ChangeRequest.sys_id == row.activity_sys_id)
        ).scalar_one_or_none()
        is None
    ):
        raise not_found
    if row.sha256 is None or row.source_updated_at is None:
        reason = {
            "oversize": "The file is larger than the supported limit and is not stored",
            "failed": "The file could not be fetched yet; it is retried automatically",
        }.get(row.content_status, "The file has not been synchronised yet")
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=reason)

    def etag_of(updated_at: datetime, sha256: str) -> str:
        return f'"{attachment_id}-{record_db_rules.version_token(updated_at, sha256)}"'

    headers = {
        "Cache-Control": "private, no-cache",
        "X-Content-Type-Options": "nosniff",
    }
    held = {
        part.strip().removeprefix("W/")
        for part in request.headers.get("if-none-match", "").split(",")
    }
    current = etag_of(row.source_updated_at, row.sha256)
    if current in held:
        return Response(
            status_code=status.HTTP_304_NOT_MODIFIED, headers={**headers, "ETag": current}
        )

    # The bytes, and everything said about them, in one statement: the version that is sent
    # is the version whose headers these are, whatever was published since the read above.
    stored = session.execute(
        select(
            c.content,
            c.sha256,
            c.source_updated_at,
            c.file_name.label("stored_name"),
            c.content_type.label("stored_type"),
        ).where(
            c.source_instance == record_db_rules.served_instance(session, settings),
            c.sys_id == attachment_id,
        )
    ).one_or_none()
    if stored is None:  # removed between the two statements
        raise not_found
    content = stored.content
    etag = etag_of(stored.source_updated_at, stored.sha256)
    content_type = attachment_rules.safe_content_type(stored.stored_type or row.content_type)
    show_in_place = inline and attachment_rules.is_inline_image(content_type)
    # Only a picture keeps the type it was stored with. Everything else is sent as
    # opaque bytes: a file that says it is a web page, a script or a stylesheet is a
    # download here, whatever it claims.
    is_picture = attachment_rules.is_inline_image(content_type)
    served_as = content_type if is_picture else "application/octet-stream"
    return Response(
        content=bytes(content),
        media_type=served_as,
        headers={
            **headers,
            "ETag": etag,
            "Content-Disposition": attachment_rules.content_disposition(
                stored.stored_name or row.file_name or "file", inline=show_in_place
            ),
            "Content-Security-Policy": "sandbox; default-src 'none'; img-src 'self' data:",
        },
    )


@router.post(
    "/activities/{sys_id}/approval",
    response_model=ApprovalResponse,
    status_code=status.HTTP_200_OK,
    summary="The coordination meeting approves an activity",
)
def approve_activity(session: SessionDep, sys_id: SysIdParam) -> ApprovalResponse:
    """Stamp an activity as approved.

    Idempotent: pressing it twice leaves the first stamp, and so does an activity
    that was rescheduled after it was approved - the approval does not depend on
    the schedule. Unknown and malformed identities are the same 404, as on the
    other routes. Nothing is sent to ServiceNow, and nothing in the request is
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
    summary="One related section of an activity, from PostgreSQL",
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
    result = record_db_rules.read_section_db(session, spec, sys_id, offset=offset, limit=limit)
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
