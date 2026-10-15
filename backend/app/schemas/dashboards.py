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
    #: The type-of-requester narrowing in force (Requests only): ``all``, ``customers`` or
    #: ``supporters``. Absent on the pages that have none.
    requester: str | None = None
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
    #: ``ok`` / ``warn`` / ``late``: the first answer against what the ticket's SLA allows
    #: (``services/dashboards/first_response_sla.py``). Only the first-response table sets it.
    sla_state: str | None = None
    #: The business service (its name) and the project (its display text), where the page has
    #: them; ``project_id`` is the identity the project is grouped by.
    service: str | None = None
    project: str | None = None
    project_id: str | None = None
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
ResourceUnit = Literal["TB", "GB"]


class ProjectTotal(BaseModel):
    project_id: str | None = Field(
        default=None, description="The project's identity; null when the request names none"
    )
    project: str | None = Field(description="Its display text; null when it has none")
    total: float
    request_count: int


class ResourceRequest(TeamRef):
    sys_id: str
    number: str | None
    short_description: str | None
    project_id: str | None = None
    project: str | None
    #: The request's SLA: Urgent, or Normal for everything else.
    impact: str | None = None
    impact_label: str | None = None
    quantity: float
    #: When the request was opened - the page has no planned date, ServiceNow holds none.
    opened_at: str | None
    status_key: str | None
    status_label: str | None
    #: The stored ``u_new_status``, so a value the page does not know can be traced.
    status_value: str | None


class ResourceResponse(BaseModel):
    applied_range: AppliedRange
    impacts: list[str]
    requester: str = "all"
    resource: ResourceKey
    unit: ResourceUnit
    projects: list[ProjectTotal]
    requests: list[ResourceRequest]
    measured_count: int = Field(description="Requests that asked for this resource")
    population_count: int = Field(description="Requests the page's filters select")


# ---------------------------------------------------------- records behind a status


class StatusRecord(TeamRef):
    """One record in a stage of a rail (or one bar of the False Urgent card), for a dialog."""

    sys_id: str
    number: str | None
    short_description: str | None
    impact: str | None = None
    impact_label: str | None = None
    #: When it was opened - or, on the Activities dashboard, when it is planned to start; the
    #: page-level ``date_kind`` says which.
    date: str | None = None
    #: The business service and the project, on the pages whose records have them.
    service: str | None = None
    project: str | None = None
    project_id: str | None = None
    #: What the bar being opened measured for this record, when it measured something: the seconds
    #: of a duration, or the quantity of a resource in ``unit``.
    duration_seconds: float | None = None
    quantity: float | None = None
    unit: str | None = None
    #: The nature a model chose for a problem, when the bar is a nature.
    nature_label: str | None = None


class StatusRecordsResponse(BaseModel):
    """A page of the records behind one number on a page.

    ``total`` is the whole stage and equals the count on the shape that was clicked; ``records``
    are ``limit`` of them from ``offset``. ``status`` and ``reason`` are only set by the cards
    that can be unavailable, which return no records then.
    """

    applied_range: AppliedRange
    impacts: list[str] = Field(default_factory=list)
    requester: str | None = None
    status_key: str
    status_label: str
    total: int
    offset: int
    limit: int
    date_kind: Literal["opened", "planned_start", "created", "completed"] = "opened"
    records: list[StatusRecord]
    status: str | None = None
    reason: str | None = None


# ------------------------------------------------------------ one record, in full


class ResourceValue(BaseModel):
    key: ResourceKey
    unit: ResourceUnit
    #: None is "not asked for"; zero is zero.
    value: float | None


class RecordDetail(TeamRef):
    """Everything the mirror holds about one ticket, request or problem, for its dialog.

    One shape for the three kinds; a field a kind does not have is absent. Times are the stored
    UTC instants - the browser moves them to the viewer's zone once.
    """

    kind: Literal["incident", "request", "problem"]
    sys_id: str
    number: str | None
    short_description: str | None
    description: str | None
    status_key: str | None
    status_label: str | None
    #: The stored ``u_new_status``, so a value the page does not know can be traced.
    status_value: str | None
    impact: str | None = None
    impact_label: str | None = None
    #: Requests only. ``None`` is unknown (missing or unreadable) and is not the same as false.
    urgent: bool | None = None
    service: str | None = None
    project: str | None = None
    project_id: str | None = None
    opened_at: str | None = None
    resolved_at: str | None = None
    closed_at: str | None = None
    first_response_at: str | None = None
    first_response_minutes: float | None = None
    #: ``ok`` / ``warn`` / ``late``, as on the first-response table.
    first_response_state: str | None = None
    #: A problem's nature, chosen by a model (``nature_label``); None until it has been classified.
    nature_label: str | None = None
    resources: list[ResourceValue] = Field(default_factory=list)
    created_at: str | None = None
    updated_at: str | None = None


# ------------------------------------------------------------- false urgent


class FalseUrgentTeam(TeamRef):
    count: int


class SimilarSla(BaseModel):
    """A definition whose name resembles the wanted one: shown for diagnosis, never chosen."""

    sys_id: str
    name: str | None


class FalseUrgentResponse(BaseModel):
    """The False Urgent card: tickets with the configured SLA whose Impact is not Urgent (no date).

    ``status`` is ``available`` when every ticket in the population had its SLAs read,
    ``partial`` when some had not (the figure covers the ones that had, and ``checked_count`` of
    ``population_count`` says how many), and ``unavailable`` - with a ``reason`` - when it cannot
    be computed at all. Zero is only ever a computed zero.
    """

    applied_range: AppliedRange
    impacts: list[str] = Field(default_factory=list)
    status: Literal["available", "partial", "unavailable"]
    reason: str | None = None
    sla_name: str
    #: The exact id the card was told to use, when it was.
    sla_sys_id: str | None = None
    definition_count: int
    similar_definitions: list[SimilarSla] = Field(default_factory=list)
    teams: list[FalseUrgentTeam]
    total: int
    population_count: int
    checked_count: int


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
    "FalseUrgentResponse",
    "FalseUrgentTeam",
    "SimilarSla",
    "NatureResponse",
    "NatureTeam",
    "NatureValue",
    "ProjectTotal",
    "ResourceKey",
    "ResourceRequest",
    "ResourceResponse",
    "ResourceUnit",
    "StageCount",
    "StatusRecord",
    "StatusRecordsResponse",
    "TeamDuration",
    "TeamRef",
]
