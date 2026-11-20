"""Response shapes for the activity coordination page (Phase 18).

Four shapes for four requests, each small enough to explain itself - and one
for the meeting's approval, which is the only thing here that is written:

* the **board** - compact summaries for a window of dates, with the window it
  answered for, whether that answer is complete, and when the mirror was last
  synchronised;
* one **record** - everything the modal shows for an activity: the mirror summary,
  the form fields the owner named read live, the activity's nature and where it
  came from, whether there were similar activities lately (and which), the files,
  and the six related sections with their first rows. Several at once, for the page
  that loads a whole board's records in the background;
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
#: `not_synced` - read from PostgreSQL, and this activity's related data has not been
#: published yet. Not "empty": nothing is known.
AttachmentState = Literal["loaded", "not_configured", "forbidden", "error", "not_synced"]
#: `changed` - the instance's table no longer matches the mapping that was verified,
#: and the section's publication is on hold until an operator accepts the new one.
SectionState = Literal[
    "loaded",
    "unavailable",
    "unmapped",
    "forbidden",
    "not_configured",
    "error",
    "not_synced",
    "changed",
]
FieldKind = Literal[
    "text", "datetime", "date", "duration", "boolean", "reference", "number", "choice"
]
NatureSource = Literal["ai", "default", "unknown"]
SimilarState = Literal["found", "none", "unknown"]
SimilarReason = Literal["no_service", "no_planned_start"]


class WindowModel(BaseModel):
    start_date: str = Field(description="First included local date, YYYY-MM-DD")
    end_date_exclusive: str = Field(description="First excluded local date, YYYY-MM-DD")
    timezone: str
    start: str = Field(description="The window's first instant")
    end: str = Field(description="The window's exclusive end instant")


class ApprovalModel(BaseModel):
    """An activity the coordination meeting has approved.

    The meeting's own record, kept in CloudVision - ServiceNow has no such field.
    An approval stays an approval: rescheduling the activity afterwards does not
    change it, only a withdrawal does.
    """

    approved_at: str = Field(description="When the approval was given")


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


class SearchMatchModel(BaseModel):
    """Where one hit matched: the field or section, and the words around the match."""

    field: str
    label: str
    snippet: str


class SearchHitModel(BaseModel):
    sys_id: str
    number: str | None
    title: str | None
    team: str | None
    planned_start: str | None
    planned_end: str | None
    state_label: str | None
    type_label: str | None
    matches: list[SearchMatchModel]


class SearchResponse(BaseModel):
    query: str = Field(description="The query as searched: whitespace collapsed")
    terms: list[str]
    total: int = Field(description="How many activities matched, whatever the page carries")
    items: list[SearchHitModel]
    truncated: bool = Field(description="True when total is more than the items returned")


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
    actual_duration_seconds: int | None = None
    delay_seconds: int | None = None
    percents_exceeded: float | None = None
    state_since: str | None = Field(
        default=None,
        description=(
            "When the activity entered its current status, as CloudVision observed it; "
            "null when that moment was never seen"
        ),
    )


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
    content_state: Literal["available", "outdated", "pending", "failed", "too_large"] = Field(
        default="available",
        description=(
            "What is stored locally: `available` (the current version), `outdated` (an "
            "earlier version; a newer one is known), `pending` / `failed` (nothing stored "
            "yet), `too_large` (above the supported limit; never stored)"
        ),
    )
    update_state: Literal["pending", "failed", "too_large"] | None = Field(
        default=None, description="For an `outdated` file: what became of the newer version"
    )
    version: str | None = Field(
        default=None,
        description="Opaque token of the stored bytes' version; the URL changes with it",
    )
    source_updated_at: str | None = Field(
        default=None, description="The newest source version observed (`sys_updated_on`)"
    )
    stored_updated_at: str | None = Field(
        default=None, description="The source version the stored bytes belong to"
    )
    stored_published_at: str | None = Field(
        default=None, description="When the stored bytes were published to PostgreSQL"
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


FilesWindowState = Literal["ok", "failed", "never", "disabled"]


class FilesWindowModel(BaseModel):
    """The dates whose files are kept up to date, and how the last refresh of them went.

    The refresh is the scheduled synchronisation's - one list request per cycle - never the
    page's. Nothing here is technical detail.
    """

    state: FilesWindowState = Field(
        description=(
            "`ok` - the last attempt completed; `failed` - it did not, and `refreshed_at` is "
            "the last one that did; `never` - none yet; `disabled` - switched off"
        )
    )
    start_date: str = Field(description="First local date whose files are kept up to date")
    end_date_exclusive: str = Field(description="First local date after them")
    timezone: str
    refreshed_at: str | None = Field(
        default=None, description="When the last complete list of the window was received"
    )
    attempted_at: str | None = Field(default=None, description="When the latest attempt was made")
    activities: int | None = Field(default=None, description="Activities in that last list")
    files: int | None = Field(default=None, description="Files in that last list")


class ColumnModel(BaseModel):
    name: str
    label: str
    kind: str


class RelatedRowModel(BaseModel):
    sys_id: str
    cells: list[FieldValueModel]


class NatureModel(BaseModel):
    """An activity's nature (מהות הפעילות) and who decided it.

    Not a ServiceNow field: CloudVision's own classification, which a model makes.
    `value` is the effective category, as every other surface shows it - one of the
    seven, the default for an activity nobody has classified. `source` says whether a
    model really decided it - `ai` only when the current classification was accepted
    and carries this value; `default` when the activity is waiting for a model (or
    predates the classifier) and holds the default.
    """

    value: str
    source: NatureSource
    confidence: float | None = Field(description="How sure the model said it was, 0 to 1")
    classified_at: str | None = Field(description="When the model decided")
    model: str | None = Field(description="Which model decided")


class SimilarActivityModel(BaseModel):
    sys_id: str
    number: str | None
    title: str | None
    team: str | None
    planned_start: str | None
    planned_end: str | None
    u_state: int | None
    state_label: str | None


class SimilarModel(BaseModel):
    """Were there similar activities lately: same service, same nature, two months.

    Computed when asked and never stored. `unknown` means it could not be answered
    for lack of a service or a planned start - not that the answer is no.
    """

    state: SimilarState
    reason: SimilarReason | None = Field(description="Why it cannot be answered, when `unknown`")
    window_start: str | None = Field(description="The searched window's first instant")
    window_end: str | None = Field(description="The searched window's exclusive end")
    total: int = Field(description="How many similar activities there are in all")
    items: list[SimilarActivityModel] = Field(
        description="The newest first; may be fewer than `total`"
    )


class RecordSectionModel(BaseModel):
    """One related section of a record: which it is, its state, and its first rows."""

    key: str
    table: str
    label: str
    technical_label: str
    layout: Literal["full", "attached"]
    state: SectionState
    reason: str | None
    columns: list[ColumnModel]
    rows: list[RelatedRowModel]
    total: int | None = Field(description="The rows the activity has, when this read saw them all")
    has_more: bool = Field(description="More rows exist than are here, or may")


class FreshnessModel(BaseModel):
    """How current a record is: every record is read from PostgreSQL, never from the source.

    The moments are kept apart because they mean different things: when *this
    activity's* related data was published, when the last cycle completed (the copy
    was compared with the source then), and when the nightly comparison - the only
    thing that notices a row ServiceNow deleted - last completed.
    """

    source: Literal["db"]
    state: Literal["fresh", "stale", "unknown"]
    published_at: str | None = Field(description="When this activity's related data was published")
    mirror_checked_at: str | None = Field(description="Last complete Change cycle")
    children_checked_at: str | None = Field(description="Last complete related-data cycle")
    reconciled_at: str | None = Field(description="Last complete nightly comparison")
    stale_after_minutes: int
    last_error: str | None = Field(description="The last run that failed since the last success")
    failed_streams: list[str] = Field(
        default_factory=list,
        description="Streams that failed in the latest cycle; their data may be behind",
    )
    waiting: bool = Field(
        default=False, description="A change was reported that this record has not caught up with"
    )
    refresh_failed: bool = Field(
        default=False, description="The last attempt to refresh this record failed"
    )
    removal_pending: bool = Field(
        default=False,
        description=(
            "Something the source stopped listing is still shown: its removal waits for a "
            "later complete read to confirm it"
        ),
    )


class ActivityRecordResponse(BaseModel):
    summary: SummaryModel
    approval: ApprovalModel | None = Field(
        default=None, description="Set when the coordination meeting has approved it"
    )
    form: RecordFormModel
    nature: NatureModel
    similar: SimilarModel
    attachments: RecordAttachmentsModel
    sections: list[RecordSectionModel]
    freshness: FreshnessModel | None = Field(
        default=None, description="How current the record is; present on every record"
    )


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
    "FilesWindowModel",
    "FreshnessModel",
    "NatureModel",
    "RecordAttachmentsModel",
    "RecordFormModel",
    "RecordSectionModel",
    "RecordsResponse",
    "RelatedRowModel",
    "RelatedSectionResponse",
    "ScheduleIssueModel",
    "SimilarActivityModel",
    "SimilarModel",
    "SummaryModel",
    "WindowModel",
]
