"""Response shapes for the activity coordination page (Phase 18).

Three shapes for three requests, each small enough to explain itself:

* the **board** - compact summaries for a window of dates, with the window it
  answered for, whether that answer is complete, and when the mirror was last
  synchronised;
* one **activity** - the mirror summary, the instance's own form read live, and
  the catalogue of related sections the modal will ask for;
* one **related section** - its state first, then its rows.

Every instant is ISO 8601 with an offset. Formatting it into a local date is
the browser's job, in the application zone.
"""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, Field

Coverage = Literal["complete", "partial"]
FormState = Literal["loaded", "not_configured", "forbidden", "not_found", "error"]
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


class FormSectionModel(BaseModel):
    caption: str
    fields: list[FieldValueModel]


class ExcludedFieldModel(BaseModel):
    name: str
    reason: str


class LiveFormModel(BaseModel):
    state: FormState
    sections: list[FormSectionModel] = Field(default_factory=list)
    narrative: list[FieldValueModel] = Field(default_factory=list)
    risk: FieldValueModel | None = None
    impact: FieldValueModel | None = None
    assigned_to: FieldValueModel | None = None
    actual_start: FieldValueModel | None = None
    actual_end: FieldValueModel | None = None
    excluded: list[ExcludedFieldModel] = Field(default_factory=list)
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


class SectionDescriptorModel(BaseModel):
    key: str
    table: str
    label: str
    technical_label: str
    layout: Literal["full", "narrow", "wide"]


class ActivityDetailResponse(BaseModel):
    summary: SummaryModel
    form: LiveFormModel
    related_sections: list[SectionDescriptorModel]


class ColumnModel(BaseModel):
    name: str
    label: str
    kind: str


class RelatedRowModel(BaseModel):
    sys_id: str
    cells: list[FieldValueModel]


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
    "ActivityDetailResponse",
    "ActivitySummaryModel",
    "ColumnModel",
    "ExcludedFieldModel",
    "FieldValueModel",
    "FormSectionModel",
    "LiveFormModel",
    "RelatedRowModel",
    "RelatedSectionResponse",
    "ScheduleIssueModel",
    "SectionDescriptorModel",
    "SummaryModel",
    "WindowModel",
]
