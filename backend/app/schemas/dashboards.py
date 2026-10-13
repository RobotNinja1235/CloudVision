"""Response shapes for the Tickets, Requests and Problems dashboards.

One shape per kind of panel, shared by the three pages: a **board** (the status rail), a
**duration** panel (a bar per team and the records behind it), and then each page's own - a
resource's biggest requests, the nature of problems.

Three rules hold for every shape here, and each answers a way a plausible chart goes wrong.

**A figure carries the population it rests on.** ``measured_count`` against
``population_count`` is how a reader tells an average over every ticket from one over three of
forty. A duration that could not be measured is *absent*, never zero.

**A team is its identity first.** ``team_id`` is the ServiceNow assignment-group ``sys_id`` and
the thing a bar is grouped by; the name is resolved afterwards and may be missing, shared or
ambiguous (``mapping_status``), exactly as on every other dashboard.

**Every response says what it was narrowed to.** ``applied_range`` is the window; ``impacts``
is the Impact selection in force, empty meaning every level - so a stale or mismatched
response is recognisable as one.
"""

from __future__ import annotations

from datetime import date
from typing import Literal

from pydantic import BaseModel, Field

from app.schemas.analytics import AppliedRange, MappingStatus


class TeamRef(BaseModel):
    """Which assignment group a bar or a row belongs to."""

    team_id: str | None = Field(description="assignment_group sys_id; null when unassigned")
    team_name: str | None = Field(default=None, description="Display name when one resolves")
    mapping_status: MappingStatus


# ------------------------------------------------------------------ board


class StageCount(BaseModel):
    """One stage of the rail: how many of the period's records are in it."""

    key: str
    label: str
    count: int
    share: float | None = Field(
        default=None,
        description="count / total as a fraction of 1; null when the rail's total is zero",
    )


class BoardResponse(BaseModel):
    """The rail at the top of a page: the period's records, by the stage each is in now.

    A record is in a stage, or it is *unclassified* (the instance gave it no new status) or
    *unsupported* (a value this page does not know). The three always add up to the population,
    and only the first is on the rail.
    """

    applied_range: AppliedRange
    #: The Impact selection in force; empty is every level, and always so on a page with none.
    impacts: list[str] = Field(default_factory=list)
    stages: list[StageCount]
    #: What the shares are fractions of: every record that sits in a stage.
    total: int
    unclassified_count: int
    unsupported_count: int


# --------------------------------------------------------------- duration


class TeamDuration(TeamRef):
    """The average of one duration for one team, and how many records it rests on."""

    average_seconds: float
    count: int


class DurationRecord(TeamRef):
    """One record behind a duration, for the table under the chart."""

    sys_id: str
    number: str | None
    short_description: str | None
    impact: str | None = Field(default=None, description="Impact key; absent on pages without one")
    impact_label: str | None = None
    opened_at: str
    #: The instant the measured interval ends, when it ends at a recorded moment.
    ended_at: str | None = None
    duration_seconds: float


class DurationResponse(BaseModel):
    """A duration by team, and the longest records it is made of."""

    applied_range: AppliedRange
    impacts: list[str] = Field(default_factory=list)
    teams: list[TeamDuration]
    records: list[DurationRecord]
    measured_count: int = Field(description="Records that yielded a duration")
    population_count: int = Field(description="Records the panel considers")


# --------------------------------------------------------------- resources

ResourceKey = Literal["object_storage", "block_storage", "memory", "cpu"]
ResourceUnit = Literal["TB", "GB", "vCPU"]


class ProjectTotal(BaseModel):
    project: str | None = Field(description="Null when the request names no project")
    total: float
    request_count: int


class ResourceRequest(TeamRef):
    sys_id: str
    number: str | None
    short_description: str | None
    project: str | None
    quantity: float
    planned_date: date | None
    status_key: str | None
    status_label: str | None
    #: The stored ``u_new_status``, so a value the page does not know can be traced.
    status_value: str | None


class ResourceResponse(BaseModel):
    applied_range: AppliedRange
    impacts: list[str]
    resource: ResourceKey
    unit: ResourceUnit
    projects: list[ProjectTotal]
    requests: list[ResourceRequest]
    measured_count: int = Field(description="Requests that asked for this resource")
    population_count: int = Field(description="Requests the page's filters select")


# ------------------------------------------------------------------ nature


class NatureValue(BaseModel):
    key: str
    label: str
    count: int


class NatureTeam(TeamRef):
    total: int
    natures: list[NatureValue]


class NatureResponse(BaseModel):
    applied_range: AppliedRange
    #: Every value that appears in the response, in the vocabulary's own order, with its total.
    natures: list[NatureValue]
    teams: list[NatureTeam]
    classified_count: int
    #: Problems in the population with no accepted classification yet.
    unclassified_count: int


__all__ = [
    "BoardResponse",
    "DurationRecord",
    "DurationResponse",
    "NatureResponse",
    "NatureTeam",
    "NatureValue",
    "ProjectTotal",
    "ResourceKey",
    "ResourceRequest",
    "ResourceResponse",
    "ResourceUnit",
    "StageCount",
    "TeamDuration",
    "TeamRef",
]
