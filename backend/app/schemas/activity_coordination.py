"""Response shapes for the activity coordination page (Phase 18).

Four shapes for four requests, each small enough to explain itself - and one
for the meeting's approval, which is the only thing here that is written:

* the **board** - compact summaries for a window of dates, with the window it
  answered for, whether that answer is complete, and when the mirror was last
  synchronised;
* one **record** - everything the modal shows for an activity: the mirror summary,
  the form fields the owner named read live, the files, and the six related
  sections with their first rows. Several at once, for the page that loads a whole
  board's records in the background;
* one **related section** - its state first, then its rows: the next page of a
  section whose first rows the record already carried;
* a **file** - by identity, served by the server (a separate route, not a shape).

Every instant is ISO 8601 with an offset. Formatting it into a local date is
the browser's job, in the application zone.
"""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, Field

Coverage = Literal["complete", "partial"]
FormState = Literal["loaded", "not_configured", "forbidden", "not_found", "error"]
AttachmentState = Literal["loaded", "not_configured", "forbidden", "error"]
SectionState = Literal["loaded", "unavailable", "unmapped", "forbidden", "not_configured", "error"]
FieldKind = Literal[
    "text", "datetime", "date", "duration", "boolean", "reference", "number", "choice"
]


class WindowModel(BaseModel):
    start_date: str = Field(description="First included local date, YYYY-MM-DD")
    end_date_exclusive: str = Field(description="First excluded local date, YYYY-MM-DD")
    timezone: str
    start: str = Field(description="The window's first instant")
    end: str = Field(description="The window's exclusive end instant")


class ApprovalModel(BaseModel):
    """An activity the coordination meeting has approved, and for which plan.

    The meeting's own record, kept in CloudVision - ServiceNow has no such field.
    `plan_changed` is the server's judgement that the activity's planned window
    now differs from the one it was approved for; the page shows it and never
    works it out.
    """

    approved_at: str = Field(description="When the approval was given")
    planned_start: str | None = Field(description="The planned start it was approved for")
    planned_end: str | None = Field(description="The planned end it was approved for")
    plan_changed: bool = Field(
        description="The planned window is no longer the one that was approved"
    )


class ApprovalResponse(BaseModel):
    """The approval state after an approve or a withdraw: `null` means not approved."""

    approval: ApprovalModel | None


class ActivitySummaryModel(BaseModel):
    """One activity on the board. Deliberately no narrative, no related rows."""

    sys_id: str
    number: str | None
    title: str | None
    team: str | None = Field(
        description="Owning team as the mirror stores it; null when unassigned"
    )
    service: str | None
    planned_start: str
    planned_end: str
    u_state: int | None
    state_label: str | None
    u_type: int | None
    type_label: str | None
    change_type: str | None
    updated_at: str | None
    approval: ApprovalModel | None = Field(
        default=None, description="Set when the coordination meeting has approved it"
    )


class ScheduleIssueModel(BaseModel):
    sys_id: str
    number: str | None
    title: str | None
    team: str | None
    problem: Literal["missing", "invalid"]
    planned_start: str | None
    planned_end: str | None


class ActivitiesResponse(BaseModel):
    window: WindowModel
    items: list[ActivitySummaryModel]
    total: int
    coverage: Coverage
    excluded_states: list[int] = Field(description="u_state values the board leaves out")
    schedule_issues: list[ScheduleIssueModel]
    schedule_issue_count: int
    as_of: str | None = Field(description="Last successful Change synchronisation, if any")


class FieldValueModel(BaseModel):
    name: str
    label: str
    kind: str
    value: str | None
    display: str | None


class RecordFormModel(BaseModel):
    """The form fields the record shows, in the order the Change form lays them out.

    Only the fields the owner named, and only those the instance's dictionary has;
    each carries the instance's own label and its technical name.
    """

    state: FormState
    fields: list[FieldValueModel] = Field(default_factory=list)
    schedule_changed: bool = False
    fetched_at: str | None = None


class SummaryModel(BaseModel):
    sys_id: str
    number: str | None
    title: str | None
    team: str | None
    service: str | None
    planned_start: str | None
    planned_end: str | None
    u_state: int | None
    state_label: str | None
    u_type: int | None
    type_label: str | None
    planned_duration_seconds: int | None
    actual_start: str | None
    actual_end: str | None
    change_type: str | None


class AttachmentFileModel(BaseModel):
    sys_id: str
    file_name: str
    content_type: str | None
    size_bytes: int | None
    created_at: str | None
    created_by: str | None
    is_image: bool = Field(
        description="A picture the page may show in place; anything else is only downloaded"
    )


class AttachmentGroupModel(BaseModel):
    field: str | None = Field(
        description="The file column's technical name; null for files added to the record"
    )
    label: str
    files: list[AttachmentFileModel]


class RecordAttachmentsModel(BaseModel):
    state: AttachmentState
    groups: list[AttachmentGroupModel] = Field(default_factory=list)


class ColumnModel(BaseModel):
    name: str
    label: str
    kind: str


class RelatedRowModel(BaseModel):
    sys_id: str
    cells: list[FieldValueModel]


class RecordSectionModel(BaseModel):
    """One related section of a record: which it is, its state, and its first rows."""

    key: str
    table: str
    label: str
    technical_label: str
    layout: Literal["full", "narrow", "wide"]
    state: SectionState
    reason: str | None
    columns: list[ColumnModel]
    rows: list[RelatedRowModel]
    total: int | None = Field(description="The rows the activity has, when this read saw them all")
    has_more: bool = Field(description="More rows exist than are here, or may")


class ActivityRecordResponse(BaseModel):
    summary: SummaryModel
    approval: ApprovalModel | None = Field(
        default=None, description="Set when the coordination meeting has approved it"
    )
    form: RecordFormModel
    attachments: RecordAttachmentsModel
    sections: list[RecordSectionModel]


class RecordsResponse(BaseModel):
    records: list[ActivityRecordResponse]
    unknown: list[str] = Field(description="Requested identities the mirror does not know")


class RelatedSectionResponse(BaseModel):
    key: str
    table: str
    state: SectionState
    reason: str | None
    parent_field: str | None
    relationship_source: str | None
    columns: list[ColumnModel]
    rows: list[RelatedRowModel]
    total: int | None = Field(description="The source's count for the whole relationship, if known")
    offset: int
    limit: int


__all__ = [
    "ActivitiesResponse",
    "ActivityRecordResponse",
    "ActivitySummaryModel",
    "ApprovalModel",
    "ApprovalResponse",
    "AttachmentFileModel",
    "AttachmentGroupModel",
    "ColumnModel",
    "FieldValueModel",
    "RecordAttachmentsModel",
    "RecordFormModel",
    "RecordSectionModel",
    "RecordsResponse",
    "RelatedRowModel",
    "RelatedSectionResponse",
    "ScheduleIssueModel",
    "SummaryModel",
    "WindowModel",
]
