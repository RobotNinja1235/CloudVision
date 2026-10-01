"""Response shapes for the Request dashboard.

Mirrors `app/services/analytics/request_activity.py`. Three things about these
models are deliberate and easy to undo by accident.

**The envelope axis is singular because it is true.** Phase 14 carries axis
metadata per metric and per series, because `/summary` and `/trend` there
combine two timestamps and one envelope axis would be a false claim about half
the numbers. `sc_req_item` offers exactly one business timestamp, so an envelope
`time_axis` here is an honest description of the whole response. If a completion
axis is ever mirrored, this must move to per-metric axes rather than widen the
envelope.

**Every bucket carries a raw value and a neutral label, and the label is a
function of the value.** Fixing it in one place is what stops the backend and
the frontend from independently inventing different text for the same number.
The label names the field and the value and asserts nothing else.

**Snapshot responses carry no applied range.** They are not filtered by one.
Echoing the selected range onto them would invite exactly the reading the
two-section split exists to prevent: that "currently open" somehow describes the
chosen period.
"""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, Field

from app.schemas.analytics import AppliedRange, BucketSize, MappingStatus

#: Which business timestamp decided membership. One value, because the mirror
#: offers one: `sc_req_item` has no `closed_at`, `resolved_at` or
#: `completed_at`, so there is no second population to describe.
RequestTimeAxis = Literal["opened"]

RequestAxisField = Literal["opened_at"]


class AxisMetadata(BaseModel):
    """The timestamp a figure was filtered on."""

    time_axis: RequestTimeAxis = "opened"
    axis_field: RequestAxisField = "opened_at"


OPENED_AXIS_METADATA = AxisMetadata()


# --------------------------------------------------------------- /summary


class RequestSummaryResponse(BaseModel):
    """R1 - how many requested items were opened in the range.

    One figure on one axis, so the axis sits on the envelope truthfully.
    """

    applied_range: AppliedRange
    time_axis: RequestTimeAxis = "opened"
    axis_field: RequestAxisField = "opened_at"
    opened_count: int = Field(description="Requested items whose opened_at falls in the range")


# -------------------------------------------------------------- /by-team


class RequestTeamBucket(BaseModel):
    """One assignment group among the requests opened in the range.

    `team_id` is the raw ServiceNow identity and is always the grouping key.
    `team_name` is a local display label and exists only when the mapping is
    unambiguous; `mapping_status` says why it is or is not there.
    """

    team_id: str | None = Field(description="assignment_group sys_id; null when unassigned")
    team_name: str | None = Field(default=None, description="Local display name when mapped")
    mapping_status: MappingStatus
    count: int


class RequestTeamResponse(BaseModel):
    """R2. The buckets are an exhaustive partition of R1.

    A NULL assignment group is its own bucket and mapping is resolved after
    aggregation, so no mapping outcome can drop a row: `sum(teams[].count)`
    equals `total` exactly.
    """

    applied_range: AppliedRange
    time_axis: RequestTimeAxis = "opened"
    axis_field: RequestAxisField = "opened_at"
    teams: list[RequestTeamBucket]
    total: int = Field(description="Equal to the sum of the bucket counts")


# ---------------------------------------------- /by-urgency and /by-priority


class UrgencyBucket(BaseModel):
    """One urgency level among the requests opened in the range."""

    #: The raw nullable source integer - the grouping identity.
    urgency: int | None = Field(description="Raw ServiceNow urgency integer; null when unset")
    #: The neutral display text: f"דחיפות {urgency}", or "ללא דחיפות" when null.
    #: Never a severity name, in any language.
    label: str = Field(description="The stored number as text, or the no-urgency bucket")
    sort_order: int = Field(description="Deterministic display order only; carries no severity")
    count: int


class RequestUrgencyResponse(BaseModel):
    """R3. NULL urgency is an explicit bucket, so the counts sum to `total`."""

    applied_range: AppliedRange
    time_axis: RequestTimeAxis = "opened"
    axis_field: RequestAxisField = "opened_at"
    urgencies: list[UrgencyBucket]
    total: int = Field(description="Equal to the sum of the bucket counts")


class PriorityBucket(BaseModel):
    """One priority level among the requests opened in the range."""

    #: The raw nullable source integer - the grouping identity.
    priority: int | None = Field(description="Raw ServiceNow priority integer; null when unset")
    #: The neutral display text: f"עדיפות {priority}", or "ללא עדיפות" when null.
    label: str = Field(description="The stored number as text, or the no-priority bucket")
    sort_order: int = Field(description="Deterministic display order only; carries no severity")
    count: int


class RequestPriorityResponse(BaseModel):
    """R4. NULL priority is an explicit bucket, so the counts sum to `total`."""

    applied_range: AppliedRange
    time_axis: RequestTimeAxis = "opened"
    axis_field: RequestAxisField = "opened_at"
    priorities: list[PriorityBucket]
    total: int = Field(description="Equal to the sum of the bucket counts")


# ----------------------------------------------------------------- /trend


class TrendPoint(BaseModel):
    """One bucket of the request-volume trend.

    Zero-count buckets are present, so a quiet week is a visible zero rather
    than a gap the chart interpolates through.
    """

    bucket_start: str = Field(description="Inclusive ISO-8601 start of the bucket")
    opened: int


class TrendSeries(BaseModel):
    """The one series, and the axis it was counted on.

    Singular on purpose. There is no completion timestamp on this table, so a
    second series would have nothing truthful to plot.
    """

    key: Literal["opened"]
    label: str
    axis: AxisMetadata = OPENED_AXIS_METADATA
    total: int = Field(description="Equal to the sum of the point counts")


class RequestTrendResponse(BaseModel):
    """R5. One series; `total` equals the sum of the returned points."""

    applied_range: AppliedRange
    time_axis: RequestTimeAxis = "opened"
    axis_field: RequestAxisField = "opened_at"
    timezone: str
    bucket: BucketSize
    points: list[TrendPoint]
    series: list[TrendSeries] = Field(description="Exactly one: opened")


# ------------------------------------------------- /open and /open/oldest


class StateBucket(BaseModel):
    """One state among the currently open requests.

    `state` is the raw integer identity, and `label` is its neutral display
    text. There is deliberately **no** verified display value here, unlike the
    incident equivalent: discovery captured this table's state choices from
    sample records rather than from the instance's choice dictionary, so
    CloudVision holds no authoritative name for any of them. Every value
    survives as its number.
    """

    state: int | None = Field(description="Raw ServiceNow state integer; null when unset")
    label: str = Field(description='f"מצב {state}", or "ללא מצב" when null. Never a source label.')
    count: int


class OpenRequestsResponse(BaseModel):
    """S1 - a current-state snapshot. Deliberately carries no applied range."""

    captured_at: str = Field(
        description="When this endpoint's snapshot statement was evaluated, from the database"
    )
    states: list[StateBucket]
    total_open: int = Field(description="Requests where active IS TRUE; equals the bucket sum")
    unknown_active_count: int = Field(
        description="Requests where active IS NULL: neither open nor closed"
    )


class OldestOpenRequest(BaseModel):
    """One currently open request, with its age at capture time."""

    sys_id: str
    number: str | None
    short_description: str | None
    team_id: str | None
    team_name: str | None
    mapping_status: MappingStatus
    opened_at: str
    age_seconds: float = Field(
        description="captured_at - opened_at, computed in PostgreSQL. Never negative."
    )


class OldestOpenRequestsResponse(BaseModel):
    """S2 - a bounded, deterministically ordered snapshot list.

    The two exclusion counts keep source data-quality visible. A future
    `opened_at` is excluded rather than clamped to zero age: clamping would
    present a data fault as a brand-new request.
    """

    captured_at: str = Field(
        description="When this endpoint's snapshot statement was evaluated, from the database"
    )
    requests: list[OldestOpenRequest]
    missing_opened_at_count: int = Field(
        description="Open requests with no opened_at, so they cannot be ranked"
    )
    invalid_future_opened_at_count: int = Field(
        description="Open requests whose opened_at is after the capture instant"
    )


# ------------------------------------------------------------- /lifecycle


class RequestLifecycleResponse(BaseModel):
    """The requests opened in the range, by the state each carries now.

    Single-axis, on the arrival timestamp, so the envelope axis is honest. Every
    state is present - closed ones too - because the question is where the
    period's arrivals ended up, not what is open. Each state is its raw number
    for the reason `StateBucket` gives.
    """

    applied_range: AppliedRange
    time_axis: RequestTimeAxis = "opened"
    axis_field: RequestAxisField = "opened_at"
    states: list[StateBucket]
    total: int = Field(description="Equal to the opened count for the same range and team")


__all__ = [
    "OPENED_AXIS_METADATA",
    "AxisMetadata",
    "OldestOpenRequest",
    "OldestOpenRequestsResponse",
    "OpenRequestsResponse",
    "PriorityBucket",
    "RequestAxisField",
    "RequestLifecycleResponse",
    "RequestPriorityResponse",
    "RequestSummaryResponse",
    "RequestTeamBucket",
    "RequestTeamResponse",
    "RequestTimeAxis",
    "RequestTrendResponse",
    "RequestUrgencyResponse",
    "StateBucket",
    "TrendPoint",
    "TrendSeries",
    "UrgencyBucket",
]
