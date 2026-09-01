"""Response shapes for the Change Activity dashboard.

Typed throughout, because a dashboard payload of loose dictionaries is a
contract nobody can check and a chart that silently renders the wrong field.

Three ideas shape every schema here.

**An average carries its own provenance.** ``average`` alone is not enough: an
average resting on two of forty records means something different from one
resting on all forty, and the reader cannot tell them apart without
``qualifying_count`` and ``contributing_count``. A NULL average is ``None``,
never ``0`` - a missing measurement is not a measurement of zero.

**A bucket carries a stable identity, not just a label.** Teams group by
ServiceNow sys_id and change types by their canonical key, so a renamed team or
a re-worded Hebrew label cannot silently merge or split a series.

**Every response states the window and the axis it used.** Two panels on this
page filter on different timestamps by design - see
:mod:`app.services.analytics.change_activity` - and a response that did not say
which would be impossible to reconcile with the one beside it.
"""

from __future__ import annotations

from decimal import Decimal
from typing import Literal

from pydantic import BaseModel, Field, model_validator

from app.services.changeforge.calculations import (
    PERCENT_OUTPUT_QUANTUM as _PERCENT_OUTPUT_QUANTUM,
)
from app.services.changeforge.calculations import (
    PERCENT_ROUNDING as _PERCENT_ROUNDING,
)

#: Which timestamp decided membership in the selected range.
TimeAxis = Literal["execution_end", "planned_start"]

#: What an average is measured in. Durations are always seconds - a chart needs
#: a numeric axis, and "2 days 4 hours" cannot be plotted or compared.
MetricUnit = Literal["percent", "seconds", "records", "ratio"]

#: The canonical percentage precision, shared with the calculation engine so
#: the storage rule and the output rule are written against one constant.
PERCENT_OUTPUT_QUANTUM = _PERCENT_OUTPUT_QUANTUM
PERCENT_ROUNDING = _PERCENT_ROUNDING

#: Trend bucket size, decided from the range span rather than chosen per call.
BucketSize = Literal["day", "week", "month"]

#: How an assignment group resolved against the local team table.
#:
#: Four states rather than a boolean, because they call for four different
#: responses. ``mapped`` is a name that can be trusted. ``unmapped`` means
#: someone should add a team row. ``ambiguous`` means two active teams claim
#: the same ServiceNow group and someone should decide which is right - a
#: different, more urgent job than adding a missing mapping, and one that
#: disappears entirely if it is displayed as merely "unmapped". ``none`` is not
#: a mapping problem at all: ServiceNow never assigned the work.
MappingStatus = Literal["mapped", "unmapped", "ambiguous", "none"]


class AppliedRange(BaseModel):
    """The window the numbers were computed over, echoed back.

    Returned so a reader can confirm what produced a chart without
    reconstructing it from the preset, and so a stale response is recognisable
    as one.
    """

    start: str = Field(description="Inclusive ISO-8601 lower bound")
    end: str = Field(description="Exclusive ISO-8601 upper bound")
    timezone: str = Field(description="IANA zone the boundaries were computed in")


class MetricAverage(BaseModel):
    """One average, with enough context to judge how much it is worth.

    This is the **canonical output boundary** for a percentage, and the only
    place a percentage is rounded. Storage keeps the wide
    ``NUMERIC(12, 3)`` magnitude on purpose - an exceeded percentage is
    uncapped, and a fifteen-minute window that ran two days is 19 100 % - so
    two decimals is a presentation contract, never a storage width.

    Rounding here rather than in the browser is what stops the API and the UI
    disagreeing about the same number. Two independent rounding sites is how
    that disagreement happens, and it is invisible until someone compares a
    tooltip against an export.
    """

    average: float | None = Field(
        default=None,
        description="NULL when nothing in the group carried the metric. Never coerced to 0.",
    )
    unit: MetricUnit
    qualifying_count: int = Field(description="Records in the population")
    contributing_count: int = Field(
        description="Records that carried a non-NULL value for this metric"
    )

    @model_validator(mode="after")
    def _quantize_percent(self) -> MetricAverage:
        """Round a percentage to exactly two decimals, once.

        Only percentages. A duration in seconds keeps its precision, because
        rounding an elapsed time to two decimal places says nothing useful and
        would quietly change a sum.
        """
        if self.unit == "percent" and self.average is not None:
            quantized = Decimal(str(self.average)).quantize(
                PERCENT_OUTPUT_QUANTUM, rounding=PERCENT_ROUNDING
            )
            object.__setattr__(self, "average", float(quantized))
        return self


class TeamBucket(BaseModel):
    """One team's slice of a grouped metric.

    ``team_id`` is the ServiceNow assignment-group sys_id and is the grouping
    identity. ``team_name`` is a local display name and may be absent: an
    assignment group CloudVision holds no mapping for is reported as itself
    rather than dropped or given an invented name.
    """

    team_id: str | None = Field(description="assignment_group sys_id; null when unassigned")
    team_name: str | None = Field(default=None, description="Local display name when mapped")
    mapping_status: MappingStatus = Field(
        description="How this assignment group resolved against the local team table"
    )
    unused_percent: MetricAverage
    exceeded_percent: MetricAverage
    delay: MetricAverage
    planned_duration: MetricAverage
    actual_duration: MetricAverage
    on_time_rate: MetricAverage
    record_count: int = Field(description="Records in this bucket's population")


class TypeBucket(BaseModel):
    """One change type's count.

    ``type_key`` is one of the seven Hebrew values, and is never null. A change
    with no accepted classification does not contribute to a type metric at
    all: a row belongs in a type bucket only when it has that type. How many
    changes are unclassified is a real question, but a different one, and
    answering it on this axis made the chart assert something the data does not
    support.
    """

    type_key: str
    label: str = Field(description="Hebrew display label")
    sort_order: int = Field(description="Stable category order, independent of counts")
    count: int


class VolumeBucket(BaseModel):
    """One team's scheduled-activity volume."""

    team_id: str | None
    team_name: str | None = None
    mapping_status: MappingStatus
    count: int


class TrendPoint(BaseModel):
    """One bucket of the change-type trend.

    ``counts`` is keyed by canonical type key, with ``""`` for unclassified.
    Zero-count buckets are present, so a quiet week is a visible zero rather
    than a gap the chart interpolates through.
    """

    bucket_start: str = Field(description="Inclusive ISO-8601 start of the bucket")
    counts: dict[str, int]
    total: int


class DelayedActivity(BaseModel):
    """One real record behind the delay numbers."""

    sys_id: str
    number: str | None
    short_description: str | None
    team_id: str | None
    team_name: str | None
    mapping_status: MappingStatus
    delay_seconds: float


class TeamMetricsResponse(BaseModel):
    """Execution-quality metrics, grouped by team."""

    applied_range: AppliedRange
    time_axis: TimeAxis = "execution_end"
    axis_field: str = "db_actual_end_date"
    teams: list[TeamBucket] = Field(default_factory=list)


class TypeCountsResponse(BaseModel):
    """Scheduled-activity counts, grouped by change type."""

    applied_range: AppliedRange
    time_axis: TimeAxis = "planned_start"
    axis_field: str = "start_date"
    types: list[TypeBucket] = Field(default_factory=list)
    total: int


class VolumeResponse(BaseModel):
    """Scheduled-activity volume, grouped by team."""

    applied_range: AppliedRange
    time_axis: TimeAxis = "planned_start"
    axis_field: str = "start_date"
    teams: list[VolumeBucket] = Field(default_factory=list)
    total: int


class TrendResponse(BaseModel):
    """Change-type mix over time."""

    applied_range: AppliedRange
    time_axis: TimeAxis = "planned_start"
    axis_field: str = "start_date"
    bucket: BucketSize
    points: list[TrendPoint] = Field(default_factory=list)
    types: list[TypeBucket] = Field(
        default_factory=list, description="Series present, with labels and order"
    )


class SummaryResponse(BaseModel):
    """The headline numbers, across all teams.

    Deliberately carries both populations, each labelled, because the two are
    not the same set of records and presenting them as one would be the first
    step towards a misread page.
    """

    applied_range: AppliedRange
    completed_count: int = Field(description="Executions completed in the range (axis A)")
    scheduled_count: int = Field(description="Activities planned to start in the range (axis B)")
    unused_percent: MetricAverage
    exceeded_percent: MetricAverage
    delay: MetricAverage
    on_time_rate: MetricAverage


class LongestDelayedResponse(BaseModel):
    """A bounded list of the most delayed completed executions."""

    applied_range: AppliedRange
    time_axis: TimeAxis = "execution_end"
    axis_field: str = "db_actual_end_date"
    activities: list[DelayedActivity] = Field(default_factory=list)


__all__ = [
    "AppliedRange",
    "BucketSize",
    "DelayedActivity",
    "LongestDelayedResponse",
    "MetricAverage",
    "MetricUnit",
    "SummaryResponse",
    "TeamBucket",
    "TeamMetricsResponse",
    "TimeAxis",
    "TrendPoint",
    "TrendResponse",
    "TypeBucket",
    "TypeCountsResponse",
    "VolumeBucket",
    "VolumeResponse",
]
