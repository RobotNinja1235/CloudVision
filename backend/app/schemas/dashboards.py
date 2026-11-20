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

from typing import Any, Literal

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
    #: The cluster narrowing in force (Requests only); None is every cluster.
    cluster: str | None = None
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


class FirstResponseBasis(BaseModel):
    """Where the first-response figures come from, and how many tickets have none.

    ``instance_recorded`` rests on the instance's own ``u_first_response_at``; ``sla_recorded`` on
    the end of the ticket's first SLA cycle (the company's source, every priority);
    ``journal_urgent`` on the one journal read the hourly round makes for **Urgent tickets still
    without an answer** (the demonstration's source).
    ``awaiting_urgent`` are Urgent tickets whose journal was read *whole* under the current rule and
    holds no answer yet (NULL - never zero); a read that cannot be vouched for is not "awaiting" but
    ``unverified_journal``. ``not_measured`` have no recorded answer and are not in the journal
    cohort.
    ``negative_interval`` is a fault in the source (answered before opened) and is in no average.
    ``unverified_journal`` are tickets that hold a journal result which cannot be counted - it
    carries no evidence level, or was made under another rule, or from a read that did not see the
    whole journal; they are part of ``not_measured`` and the hourly round reads them again.

    ``history`` says what the stored facts can claim about each ticket's first answer, in four
    statements that are not interchangeable: ``known_first_response``;
    ``no_response_with_complete_coverage`` (the whole journal was read and nobody answered);
    ``earliest_observed_only`` (an answer was seen, but an earlier one may exist);
    ``unknown_history`` (nothing is known). They add up to the population, and a ticket with an
    unknown history is never counted as "unanswered".
    """

    instance_recorded: int
    sla_recorded: int = 0
    journal_urgent: int
    awaiting_urgent: int
    not_measured: int
    negative_interval: int = 0
    unverified_journal: int = 0
    history: dict[str, int] = Field(default_factory=dict)
    journal_cohort: str | None = None
    rule_version: str | None = None


class DurationResponse(BaseModel):
    """A duration by team, and the longest records it is made of."""

    applied_range: AppliedRange
    impacts: list[str] = Field(default_factory=list)
    teams: list[TeamDuration]
    records: list[DurationRecord]
    measured_count: int = Field(description="Records that yielded a duration")
    population_count: int = Field(description="Records the panel considers")
    #: Only the first-response panel sets it.
    basis: FirstResponseBasis | None = None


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
    #: The service the request is for, by name; None where the instance holds none.
    service: str | None = None
    #: The request's SLA: Urgent, or Normal for everything else.
    impact: str | None = None
    impact_label: str | None = None
    #: The cluster the request is for (its catalogue variable ``cluster``); None if it names none.
    cluster: str | None = None
    quantity: float
    #: When the request was opened - the page has no planned date, ServiceNow holds none.
    opened_at: str | None
    status_key: str | None
    status_label: str | None
    #: The stored ``state``, so a value the page does not know can be traced.
    status_value: str | None


class ResourceResponse(BaseModel):
    applied_range: AppliedRange
    impacts: list[str]
    requester: str = "all"
    cluster: str | None = None
    resource: ResourceKey
    unit: ResourceUnit
    #: The stage every request on this panel is in: only closed ones are drawn, so a figure is what
    #: was actually delivered and not what is still being asked for.
    status_key: str = "closed"
    projects: list[ProjectTotal]
    requests: list[ResourceRequest]
    #: The whole quantity the panel's requests asked for - every request that asked, not only the
    #: projects drawn as bars - in ``unit``.
    total_quantity: float = Field(
        default=0.0, description="Sum of the resource over every request that asked for it"
    )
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
    #: The ticket's environment (``production`` / ``pre_production`` / ``non_production`` /
    #: ``unknown``) and its words, on the cards that state it; None where it is not known.
    environment: str | None = None
    environment_label: str | None = None
    #: The record's status where its list says one: the stage it is drawn at (``state_key``, which
    #: the page colours by) and its words; for an activity ``state_value`` is its ``u_state``, which
    #: the activity pages colour by. None where the list has no status column.
    state_key: str | None = None
    state_label: str | None = None
    state_value: int | None = None
    #: An activity's planned start and end, on the activity lists that show both.
    planned_start: str | None = None
    planned_end: str | None = None
    #: When it was opened - or, on the Activities dashboard, when it is planned to start; the
    #: page-level ``date_kind`` says which.
    date: str | None = None
    #: The business service and the project, on the pages whose records have them.
    service: str | None = None
    project: str | None = None
    project_id: str | None = None
    #: The cluster a request is for (its catalogue variable ``cluster``); only the Requests lists.
    cluster: str | None = None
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
    cluster: str | None = None
    status_key: str
    status_label: str
    total: int
    offset: int
    limit: int
    date_kind: Literal["opened", "planned_start", "created", "completed"] = "opened"
    records: list[StatusRecord]
    status: str | None = None
    reason: str | None = None


class SearchRecordsResponse(BaseModel):
    """A page of every record a page can show, narrowed by the words typed in its search.

    No range and no filter: it is the page's whole list. ``total`` is how many records match the
    words (all of them when none were typed); ``records`` are ``limit`` of them from ``offset``,
    newest first.
    """

    query: str
    total: int
    offset: int
    limit: int
    date_kind: Literal["opened", "planned_start", "created", "completed"] = "opened"
    records: list[StatusRecord]


class SearchFieldOperator(BaseModel):
    """One condition a field can take, in the list's own words, and how many values it needs."""

    key: str
    label: str
    arity: Literal["none", "one", "two", "many"]


class SearchFieldOption(BaseModel):
    """One choice of a field: the value a condition carries and the words it is shown as."""

    value: str
    label: str


class SearchField(BaseModel):
    """One thing a search list can be filtered and ordered by."""

    key: str
    label: str
    kind: Literal["text", "choice", "date"]
    operators: list[SearchFieldOperator]
    sortable: bool
    #: The closed list a ``choice`` field is chosen from; None for the other kinds.
    options: list[SearchFieldOption] | None = None


class SearchFieldsResponse(BaseModel):
    """The fields of one search list, with their conditions and choices: what the screen draws its
    filter from, so it cannot offer what the server would refuse."""

    fields: list[SearchField]


# ------------------------------------------------------------ one record, in full


class ResourceValue(BaseModel):
    key: ResourceKey
    unit: ResourceUnit
    #: None is "not asked for"; zero is zero.
    value: float | None


class DetailValue(BaseModel):
    """One value, said: how to draw it (``kind``) and what it says (``text``).

    ``kind`` is one of ``text``, ``number``, ``boolean``, ``choice``, ``list``, ``datetime``,
    ``date`` or ``reference``. A list also carries its members. A reference carries a name when
    there is one and never its identity as a name. Times are ISO instants in UTC.
    """

    kind: str
    text: str | None = None
    raw: Any = None
    items: list[str] = Field(default_factory=list)


class DetailField(BaseModel):
    """One field of a record that has content, from the registry (never an empty box)."""

    key: str
    label: str
    group: str
    group_label: str
    order: int
    #: How sure the registry is of the field: ``USER_CONFIRMED`` / ``PHOTO_OBSERVED`` /
    #: ``REPO_VERIFIED`` / ``COMPANY_UNVERIFIED`` ...
    evidence: str
    #: The field's technical name in ServiceNow, when the live profile has one.
    source: str | None = None
    value: DetailValue


class DetailVariable(BaseModel):
    """One variable of a request's form that has content (a request shows only its own)."""

    name: str
    label: str
    order: int | None = None
    value: DetailValue


class UnboundField(BaseModel):
    """A field the registry lists but the live profile has no technical name for."""

    key: str
    label: str
    binding: str = ""


class VariablesCoverage(BaseModel):
    """Whether the form a request's dialog shows can be believed as it is.

    ``state`` is ``covered`` (what is shown is what the hourly plan holds: an empty form really
    is empty), ``off``, ``no_baseline``, ``before_baseline``, ``not_read_yet`` or ``blocked``. Any
    other state means the form may be missing fields - or all of them - because it was not read,
    which is not the same thing as having none.
    """

    state: str
    baseline: str | None = None
    read_through: str | None = None
    #: Why the plan's last attempt did not complete, when it did not.
    blockage: str | None = None


class DetailContact(BaseModel):
    """A person the record names: a name and a phone, and how far they can be believed.

    ``state`` is ``resolved`` (the person's own row: name and phone), ``phone_unavailable`` (the
    person is known and has no phone to show), ``pending`` (named by the record, not read yet),
    ``not_found`` (the instance returned nobody for the identity) or ``no_contact`` (the record
    names nobody - no person is guessed). ``name_source`` / ``phone_source`` are ``user`` (the
    person's own row) or ``snapshot`` (what travelled with the record, true when it was read);
    ``as_of`` is when what is shown was last confirmed.
    """

    role: str
    state: str
    name: str | None = None
    phone: str | None = None
    name_source: str | None = None
    phone_source: str | None = None
    as_of: str | None = None


class SimilarProblem(TeamRef):
    """One earlier problem on the same service with the same nature, in a problem's dialog."""

    sys_id: str
    number: str | None = None
    short_description: str | None = None
    #: When it began: its fault's start, else the day it was opened. ISO, in UTC.
    started_at: str | None = None
    #: The stage it is drawn at (``investigating`` / ``resolved``) and its words.
    status_key: str | None = None
    status_label: str | None = None


class SimilarProblems(BaseModel):
    """Were there problems like this one lately: the same service, the same nature.

    ``state`` is ``found``, ``none`` or ``unknown`` - the last when there is nothing to compare by
    (``reason``: ``no_service``, ``no_nature`` or ``no_start``), which is not the same statement
    as "no similar problems". ``total`` is exact; ``items`` are the newest few of them.
    """

    state: Literal["found", "none", "unknown"]
    reason: str | None = None
    window_start: str | None = None
    window_end: str | None = None
    total: int = 0
    items: list[SimilarProblem] = Field(default_factory=list)


class RecordDetail(TeamRef):
    """Everything the mirror holds about one ticket, request or problem, for its dialog.

    One shape for the three kinds; a field a kind does not have is absent. Times are the stored
    UTC instants - the browser moves them to the viewer's zone once.

    ``fields`` are the registry's fields that apply to *this* record and have content, in the
    registry's order; ``variables`` are a request's own form answers; ``unbound`` names the fields
    the live profile cannot read, once, instead of an empty box each.
    """

    kind: Literal["incident", "request", "problem"]
    sys_id: str
    number: str | None
    short_description: str | None
    description: str | None
    status_key: str | None
    status_label: str | None
    #: The stored ``state``, so a value the page does not know can be traced.
    status_value: str | None
    impact: str | None = None
    impact_label: str | None = None
    #: Requests only. ``None`` is unknown (missing or unreadable) and is not the same as false.
    urgent: bool | None = None
    service: str | None = None
    project: str | None = None
    project_id: str | None = None
    #: Requests only: the cluster the request is for (its catalogue variable ``cluster``).
    cluster: str | None = None
    opened_at: str | None = None
    resolved_at: str | None = None
    closed_at: str | None = None
    first_response_at: str | None = None
    first_response_minutes: float | None = None
    #: ``ok`` / ``warn`` / ``late``, as on the first-response table.
    first_response_state: str | None = None
    #: Incidents only: ``known_first_response`` / ``no_response_with_complete_coverage`` /
    #: ``earliest_observed_only`` / ``unknown_history`` - what the stored facts can claim.
    first_response_history: str | None = None
    #: A problem's nature, chosen by a model (``nature_label``); None until it has been classified.
    nature_label: str | None = None
    #: A problem's earlier problems on the same service with the same nature, within two months
    #: before it began. Problems only.
    similar: SimilarProblems | None = None
    resources: list[ResourceValue] = Field(default_factory=list)
    fields: list[DetailField] = Field(default_factory=list)
    #: A ticket's teams: its assignment group, then the groups it is shared with, each once. Empty
    #: for the kinds that have one team.
    team_names: list[str] = Field(default_factory=list)
    #: The ServiceNow name of each field the dialog draws itself (``short_description``,
    #: ``assignment_group``, ``variables.requested_cpu`` ...), for the field-names checkbox.
    names: dict[str, str] = Field(default_factory=dict)
    #: The person the record names (a caller, a requester), or ``no_contact`` when it names nobody.
    contacts: list[DetailContact] = Field(default_factory=list)
    variables: list[DetailVariable] = Field(default_factory=list)
    #: Requests only: whether the form above was read at all for this request.
    variables_coverage: VariablesCoverage | None = None
    unbound: list[UnboundField] = Field(default_factory=list)
    created_at: str | None = None
    updated_at: str | None = None


# --------------------------------------------------------------- clusters


class ClusterOption(BaseModel):
    """One cluster the Requests page can be narrowed to: its name and how many requests carry it."""

    value: str
    label: str
    count: int


class ClustersResponse(BaseModel):
    """The clusters of the requests the page can show, by name: what the filter's list offers."""

    clusters: list[ClusterOption]


# ------------------------------------------------------------- false urgent


class FalseUrgentTeam(TeamRef):
    count: int


class SimilarSla(BaseModel):
    """A definition whose name resembles the wanted one: shown for diagnosis, never chosen."""

    sys_id: str
    name: str | None


class FalseUrgentRule(BaseModel):
    """The card's own rule, so the page states it without restating it."""

    base: str
    and_: str = Field(alias="and")
    unknown_when: str

    model_config = {"populate_by_name": True}


class FalseUrgentResponse(BaseModel):
    """The False Urgent card: tickets with the configured SLA whose Impact is not Urgent (no date)
    AND whose environment is known and is not Production.

    ``status`` is ``available`` when every ticket in the population had its SLAs read and none of
    the matching ones has an unreadable environment, ``partial`` when some had not (the figure
    covers the ones that had, and ``checked_count`` of ``population_count`` says how many) or the
    environment of some is unknown (``environment_unknown_count`` - never counted as false urgent),
    and ``unavailable`` - with a ``reason`` - when it cannot be computed at all. Zero is only ever a
    computed zero.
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
    #: Tickets that carry the SLA and are not Urgent but whose environment is empty or not a
    #: listed code: neither false urgent nor not, so not in ``total``.
    environment_unknown_count: int = 0
    #: Whether those unknown-environment tickets are counted in ``total`` and in the bars (the
    #: demonstration, whose tickets carry no environment) or kept apart (the company's rule).
    unknown_counted: bool = False
    #: Tickets that carry the SLA and are not Urgent but are in Production: not false urgent.
    production_excluded_count: int = 0
    rule: FalseUrgentRule | None = None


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
    "DetailField",
    "DetailValue",
    "DetailVariable",
    "DurationRecord",
    "DurationResponse",
    "FalseUrgentResponse",
    "FirstResponseBasis",
    "FalseUrgentRule",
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
    "UnboundField",
    "TeamDuration",
    "TeamRef",
]
