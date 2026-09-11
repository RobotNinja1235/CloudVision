"""Response shapes for the Problem dashboard.

Mirrors `app/services/analytics/problem_activity.py`. Three things about these
models are deliberate and easy to undo by accident.

**One axis for the whole page, stated once.** Every range-scoped response here
counts problems by ``opened_at`` and nothing else, so the axis sits on the
envelope and is the same on all of them. That is the opposite of the Incident
dashboard, whose panels genuinely answer on two timestamps - and the difference
is a property of the questions, not a stylistic one. A future panel that
filtered on ``resolved_at`` would have to carry its own axis rather than borrow
this one.

**Open and closed carry their own count of what is neither.** ``active`` can be
NULL, and a response with two buckets would leave a reader to assume the total
splits between them. It does not, so the unknown count is on the envelope and
the three reconcile.

**A record identity is always returned, resolved or not.** A team that maps to
no local row and a service the catalogue does not hold still come back with
their ServiceNow ``sys_id``, because that is the evidence a reader needs to go
and look. Only the *name* is allowed to be absent.
"""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, Field

from app.schemas.analytics import AppliedRange, BucketSize, MappingStatus

#: Which business timestamp decided membership. One value, because this page
#: has one population - see the module docstring.
ProblemTimeAxis = Literal["opened"]
ProblemAxisField = Literal["opened_at"]


class AxisMetadata(BaseModel):
    """The timestamp a response was filtered on."""

    time_axis: ProblemTimeAxis
    axis_field: ProblemAxisField


OPENED_AXIS_METADATA = AxisMetadata(time_axis="opened", axis_field="opened_at")

#: How a ``business_service`` reference resolved against the catalogue.
#:
#: The same three-plus-one vocabulary as the team mapping beside it, minus
#: ``ambiguous``: ``cmdb_ci_service.sys_id`` is a primary key, so two rows
#: cannot claim one reference and the fourth state cannot occur.
ServiceMappingStatus = Literal["mapped", "unmapped", "none"]


# --------------------------------------------------------------- /summary


class ResolutionDurationMetric(BaseModel):
    """Average resolution duration, with the counts that qualify it.

    ``average_seconds`` is ``None`` when nothing measurable contributed, and
    that is a different fact from zero. ``qualifying_count`` is how many
    problems in the population carry both endpoints; ``contributing_count`` is
    how many of those produced a usable interval. They differ exactly when the
    source holds a resolution that is not after its opening.
    """

    average_seconds: float | None = Field(
        default=None, description="NULL when no problem in the population yielded a valid interval"
    )
    qualifying_count: int = Field(description="Problems carrying both an opening and a resolution")
    contributing_count: int = Field(description="Of those, how many yielded a positive interval")


class ProblemSummaryResponse(BaseModel):
    """The headline figures, all cut from one population.

    ``opened_count`` is the population. ``still_open_count`` and
    ``closed_count`` split it by the ``active`` flag each row carries now;
    ``unknown_active_count`` is the remainder, and the three sum to the first.

    ``state_disagreement_count`` is a data-quality figure, not a category: how
    many problems in the population carry an ``active`` flag and a ``state``
    that say different things. It is reported rather than resolved.
    """

    applied_range: AppliedRange
    axis: AxisMetadata = OPENED_AXIS_METADATA
    opened_count: int
    still_open_count: int
    closed_count: int
    unknown_active_count: int
    state_disagreement_count: int
    resolution_duration: ResolutionDurationMetric


# ----------------------------------------------------------------- /trend


class TrendPoint(BaseModel):
    """One bucket of the volume trend."""

    bucket_start: str = Field(description="ISO-8601 instant the bucket starts at")
    opened: int


class ProblemTrendResponse(BaseModel):
    """Problems opened over time, one series on one axis."""

    applied_range: AppliedRange
    axis: AxisMetadata = OPENED_AXIS_METADATA
    timezone: str = Field(description="The zone bucket boundaries were computed in")
    bucket: BucketSize
    points: list[TrendPoint]
    opened_total: int


# -------------------------------------------------------------- /by-state


class StateBucket(BaseModel):
    """One lifecycle state and how many problems currently carry it.

    ``display_value`` is the instance's own English choice label, present only
    for a state Phase 02 discovery verified. A state added since comes back
    with a raw-number ``label`` and no display value, which is what says
    CloudVision is showing a number it cannot name rather than one it can.
    """

    state: int | None
    label: str
    display_value: str | None = None
    sort_order: int = Field(description="Display position; carries no lifecycle meaning")
    count: int


class ProblemStateResponse(BaseModel):
    applied_range: AppliedRange
    axis: AxisMetadata = OPENED_AXIS_METADATA
    states: list[StateBucket]
    total: int


# --------------------------------------------------------- /by-team, /by-service


class ProblemTeamBucket(BaseModel):
    """One assignment group and how many problems it owns in the range."""

    team_id: str | None = Field(description="The ServiceNow assignment group sys_id")
    team_name: str | None = Field(default=None, description="NULL unless the mapping is trusted")
    mapping_status: MappingStatus
    count: int


class ProblemTeamResponse(BaseModel):
    applied_range: AppliedRange
    axis: AxisMetadata = OPENED_AXIS_METADATA
    teams: list[ProblemTeamBucket]
    total: int


class ProblemServiceBucket(BaseModel):
    """One affected cloud service and how many problems named it."""

    service_id: str | None = Field(description="The cmdb_ci_service sys_id the problem references")
    service_name: str | None = Field(
        default=None, description="From the catalogue; NULL when it holds no such row"
    )
    mapping_status: ServiceMappingStatus
    count: int


class ProblemServiceResponse(BaseModel):
    applied_range: AppliedRange
    axis: AxisMetadata = OPENED_AXIS_METADATA
    services: list[ProblemServiceBucket]
    total: int


# ------------------------------------------------------------- record lists


class ProblemRecord(BaseModel):
    """One problem, as every ranked list and drill-down returns it.

    ``age_seconds`` is present only on the snapshot ranking and
    ``resolution_seconds`` only where a valid interval exists, so a reader
    cannot mistake one measurement for the other.
    """

    sys_id: str
    number: str | None = None
    short_description: str | None = None
    state: int | None = None
    state_label: str
    state_display_value: str | None = None
    team_id: str | None = None
    team_name: str | None = None
    mapping_status: MappingStatus
    service_id: str | None = None
    service_name: str | None = None
    opened_at: str | None = None
    resolved_at: str | None = None
    age_seconds: float | None = None
    resolution_seconds: float | None = None


class LongestOpenResponse(BaseModel):
    """A current-state ranking, so it carries a capture instant and no range.

    The two exclusion counts are part of the answer. Open problems that cannot
    be ranked - no opening timestamp, or one in the future - still exist, and a
    list that simply omitted them would read as "there are none".
    """

    captured_at: str
    problems: list[ProblemRecord]
    missing_opened_at_count: int
    invalid_future_opened_at_count: int


class LongestResolutionResponse(BaseModel):
    """The slowest resolutions in the selected population.

    ``excluded_count`` is how many problems in that population could not be
    measured at all: no resolution recorded, or one that is not after the
    opening. On a corpus where nothing has been resolved this is the entire
    population, and saying so is the difference between "nothing took long" and
    "nothing has been resolved".
    """

    applied_range: AppliedRange
    axis: AxisMetadata = OPENED_AXIS_METADATA
    problems: list[ProblemRecord]
    excluded_count: int


class ProblemRecordsResponse(BaseModel):
    """The problems behind one chart value.

    ``total`` is the size of the filtered population, which can exceed the
    number of records returned. The list is capped on purpose; the total is
    what makes the cap visible instead of misleading.
    """

    applied_range: AppliedRange
    axis: AxisMetadata = OPENED_AXIS_METADATA
    problems: list[ProblemRecord]
    total: int


# ---------------------------------------------------------------- /{sys_id}


class CorrelatedMessage(BaseModel):
    """One WhatsApp message linked to this problem.

    Enrichment, and only that. Nothing here participates in any count, and
    nothing here may contradict the record's own state, timing, team or
    service - those are ServiceNow's to state.
    """

    message_id: int = Field(description="Canonical message identity, not an import occurrence")
    message_timestamp: str | None = None
    sender: str | None = None
    text: str
    correlation_status: str
    confidence: float | None = None


class ProblemDetailResponse(BaseModel):
    """One problem in full, with its correlated messages beneath it.

    ``active`` and ``state`` are both returned, raw. Where they disagree the
    reader sees both rather than a reconciled summary that hides which is which.

    ``assigned_to_id`` is a ``sys_user`` reference. CloudVision mirrors no user
    table, so there is no name to resolve it to and none is invented.
    """

    sys_id: str
    number: str | None = None
    short_description: str | None = None
    description: str | None = None
    cause_notes: str | None = None
    state: int | None = None
    state_label: str
    state_display_value: str | None = None
    active: bool | None = None
    opened_at: str | None = None
    resolved_at: str | None = None
    resolution_seconds: float | None = None
    team_id: str | None = None
    team_name: str | None = None
    mapping_status: MappingStatus
    assigned_to_id: str | None = None
    service_id: str | None = None
    service_name: str | None = None
    messages: list[CorrelatedMessage]


__all__ = [
    "OPENED_AXIS_METADATA",
    "AxisMetadata",
    "CorrelatedMessage",
    "LongestOpenResponse",
    "LongestResolutionResponse",
    "ProblemDetailResponse",
    "ProblemRecord",
    "ProblemRecordsResponse",
    "ProblemServiceBucket",
    "ProblemServiceResponse",
    "ProblemStateResponse",
    "ProblemSummaryResponse",
    "ProblemTeamBucket",
    "ProblemTeamResponse",
    "ProblemTrendResponse",
    "ResolutionDurationMetric",
    "ServiceMappingStatus",
    "StateBucket",
    "TrendPoint",
]
