"""Response shapes for the Incident / Ticket dashboard.

Mirrors `app/services/analytics/incident_activity.py`. Two things about these
models are deliberate and easy to undo by accident.

**Axis metadata is singular only where it is true.** `/by-team` and
`/by-priority` filter on one timestamp, so an envelope `time_axis` is an honest
description of the whole response. `/summary` and `/trend` combine two
timestamps, so a single envelope axis on either would be a false claim about
half the numbers in it. Those two carry the axis per metric and per series
instead, and the absence of an envelope field is checkable by reading the model.

**Snapshot responses carry no applied range.** They are not filtered by one.
Echoing the selected range onto them would invite exactly the reading the
two-section split exists to prevent: that "currently open" somehow describes
the chosen period.
"""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, Field

from app.schemas.analytics import AppliedRange, BucketSize, MappingStatus

#: Which business timestamp decided membership.
#:
#: `resolved_current_mirror` is spelled out rather than shortened to
#: `resolved`, because the distinction is the point: it is the resolution
#: timestamp the row carries *now*, not a record of every resolution that
#: happened. CloudVision stores no incident transition history.
IncidentTimeAxis = Literal["opened", "resolved_current_mirror"]

IncidentAxisField = Literal["opened_at", "resolved_at"]


class AxisMetadata(BaseModel):
    """The timestamp one figure was filtered on."""

    time_axis: IncidentTimeAxis
    axis_field: IncidentAxisField


OPENED_AXIS_METADATA = AxisMetadata(time_axis="opened", axis_field="opened_at")
RESOLVED_AXIS_METADATA = AxisMetadata(time_axis="resolved_current_mirror", axis_field="resolved_at")


# --------------------------------------------------------------- /summary


class OpenedMetric(BaseModel):
    """How many incidents were opened in the range."""

    count: int
    axis: AxisMetadata = OPENED_AXIS_METADATA


class ResolvedMetric(BaseModel):
    """How many current rows carry a resolution timestamp in the range.

    Not a count of resolution events - see the module docstring.
    """

    count: int
    axis: AxisMetadata = RESOLVED_AXIS_METADATA


class ResolutionDurationMetric(BaseModel):
    """Average resolution duration, with the counts that qualify it.

    `average_seconds` is `null` when nothing contributed, never `0`. The gap
    between `qualifying_count` and `contributing_count` is where invalid
    intervals - equal or inverted - and rows with no opening timestamp become
    visible. There is deliberately no separate invalid-duration field: a third
    number would invite the question of which of those three reasons it covers.
    """

    average_seconds: float | None = Field(
        default=None, description="Null when nothing contributed. Never coerced to zero."
    )
    qualifying_count: int = Field(description="Rows in the resolved population")
    contributing_count: int = Field(
        description="Rows that yielded a duration, i.e. resolved_at > opened_at"
    )
    axis: AxisMetadata = RESOLVED_AXIS_METADATA


class IncidentSummaryResponse(BaseModel):
    """Three figures on two axes.

    There is no envelope `time_axis` or `axis_field` here, and there must not
    be: two of these numbers come from a different population than the third.
    """

    applied_range: AppliedRange
    opened: OpenedMetric
    resolved: ResolvedMetric
    resolution_duration: ResolutionDurationMetric


# ----------------------------------------------- /by-team and /by-priority


class IncidentTeamBucket(BaseModel):
    """One assignment group's share of the incidents opened in the range.

    `team_id` is the ServiceNow assignment-group sys_id and is the grouping
    identity. `mapping_status` says how much the name can be trusted, in four
    states rather than one boolean - "no local team" and "two teams claim it"
    call for different fixes.
    """

    team_id: str | None = Field(description="assignment_group sys_id; null when unassigned")
    team_name: str | None = Field(default=None, description="Local display name when mapped")
    mapping_status: MappingStatus
    count: int


class PriorityBucket(BaseModel):
    """One priority value's share of the incidents opened in the range.

    `priority` is the raw mirrored integer and is the grouping identity.
    `label` shows that number and nothing more: discovery captured no choice
    metadata for this field, so CloudVision has no evidence of what the values
    mean and asserts no severity. `sort_order` exists to make the output
    deterministic - it is not a ranking.
    """

    priority: int | None = Field(description="Raw ServiceNow priority integer; null when unset")
    label: str = Field(description="The stored number as text, or the no-priority bucket")
    sort_order: int = Field(description="Deterministic display order only; carries no severity")
    count: int


class IncidentTeamResponse(BaseModel):
    """Single-axis, so envelope axis metadata is correct here."""

    applied_range: AppliedRange
    time_axis: IncidentTimeAxis = "opened"
    axis_field: IncidentAxisField = "opened_at"
    teams: list[IncidentTeamBucket]
    total: int


class IncidentPriorityResponse(BaseModel):
    """Single-axis, so envelope axis metadata is correct here."""

    applied_range: AppliedRange
    time_axis: IncidentTimeAxis = "opened"
    axis_field: IncidentAxisField = "opened_at"
    priorities: list[PriorityBucket]
    total: int


# ----------------------------------------------------------------- /trend


class TrendPoint(BaseModel):
    """One bucket of the arrival-versus-completion trend.

    Zero-count buckets are present, so a quiet week is a visible zero rather
    than a gap the chart interpolates through.
    """

    bucket_start: str = Field(description="Inclusive ISO-8601 start of the bucket")
    opened: int
    resolved: int


class TrendSeries(BaseModel):
    """One series, and the axis it was counted on."""

    key: Literal["opened", "resolved"]
    label: str
    axis: AxisMetadata
    total: int


class IncidentTrendResponse(BaseModel):
    """Two series on two axes.

    `applied_range`, `timezone` and `bucket` genuinely are shared, so they sit
    on the envelope. The business axis does not, and must not: each series
    carries its own.
    """

    applied_range: AppliedRange
    timezone: str
    bucket: BucketSize
    points: list[TrendPoint]
    series: list[TrendSeries] = Field(description="Exactly two: opened and resolved")


class StateBucket(BaseModel):
    """One lifecycle state, and how many incidents carry it.

    Used by two responses with two populations: the open snapshot counts the
    incidents open right now, and the lifecycle strip counts the period's
    arrivals by the state each ended up in. The bucket is the same; the
    envelope around it says which population it came from.

    `state` is the raw integer identity. `display_value` is the English label
    Phase 02 discovery verified from the instance's own choice metadata, and is
    null for a value that metadata does not cover - in which case `label`
    shows the raw number rather than dropping the records.
    """

    state: int | None
    label: str = Field(description="Hebrew display, or the raw number for an unknown state")
    display_value: str | None = Field(
        default=None, description="Verified English display value, when discovery covered it"
    )
    count: int


# ------------------------------------------------------------- /lifecycle


class IncidentLifecycleResponse(BaseModel):
    """The incidents opened in the range, by the state each carries now.

    Single-axis, on the arrival timestamp, so the envelope axis is honest. Every
    state is present - closed ones too - because the question is where the
    period's arrivals ended up, not what is open.
    """

    applied_range: AppliedRange
    time_axis: IncidentTimeAxis = "opened"
    axis_field: IncidentAxisField = "opened_at"
    states: list[StateBucket]
    total: int


# ------------------------------------------------------- /resolved/longest


class ResolvedIncident(BaseModel):
    """One resolved incident, with how long its handling took."""

    sys_id: str
    number: str | None
    short_description: str | None
    team_id: str | None
    team_name: str | None
    mapping_status: MappingStatus
    opened_at: str
    resolved_at: str
    resolution_seconds: float = Field(
        description="resolved_at - opened_at, computed in PostgreSQL. Strictly positive."
    )


class LongestResolvedResponse(BaseModel):
    """A bounded, deterministically ordered list on the resolution axis.

    The population is the one the resolved count and the average resolution use,
    so it is a different population from the arrival panels - and the envelope
    says so. `excluded_count` keeps source data quality visible: rows in that
    population with no usable duration are counted, not measured against a
    substitute timestamp.
    """

    applied_range: AppliedRange
    time_axis: IncidentTimeAxis = "resolved_current_mirror"
    axis_field: IncidentAxisField = "resolved_at"
    incidents: list[ResolvedIncident]
    excluded_count: int = Field(
        description="Resolved-in-range incidents with no strictly positive duration"
    )


# ------------------------------------------------- /open and /open/oldest


class OpenIncidentsResponse(BaseModel):
    """A current-state snapshot. Deliberately carries no applied range."""

    captured_at: str = Field(
        description="When this endpoint's snapshot statement was evaluated, from the database"
    )
    states: list[StateBucket]
    total_open: int = Field(description="Incidents where active IS TRUE")
    unknown_active_count: int = Field(
        description="Incidents where active IS NULL: neither open nor closed"
    )


class OldestOpenIncident(BaseModel):
    """One currently open incident, with its age at capture time."""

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


class OldestOpenResponse(BaseModel):
    """A bounded, deterministically ordered snapshot list.

    The two exclusion counts keep source data-quality visible. A future
    `opened_at` is excluded rather than clamped to zero age: clamping would
    present a data fault as a brand-new incident.
    """

    captured_at: str
    incidents: list[OldestOpenIncident]
    missing_opened_at_count: int = Field(
        description="Open incidents with no opening timestamp, excluded from the ranking"
    )
    invalid_future_opened_at_count: int = Field(
        description="Open incidents opened after capture time, excluded from the ranking"
    )


__all__ = [
    "OPENED_AXIS_METADATA",
    "RESOLVED_AXIS_METADATA",
    "AxisMetadata",
    "IncidentAxisField",
    "IncidentLifecycleResponse",
    "IncidentPriorityResponse",
    "IncidentSummaryResponse",
    "IncidentTeamBucket",
    "IncidentTeamResponse",
    "IncidentTimeAxis",
    "IncidentTrendResponse",
    "LongestResolvedResponse",
    "OldestOpenIncident",
    "OldestOpenResponse",
    "OpenIncidentsResponse",
    "OpenedMetric",
    "PriorityBucket",
    "ResolutionDurationMetric",
    "ResolvedIncident",
    "ResolvedMetric",
    "StateBucket",
    "TrendPoint",
    "TrendSeries",
]
