"""Response shapes for the Big Project page.

Two endpoints, two shapes. Both carry the term set they matched on, so a reader
can see *why* a record is present without having to know the server's
configuration.

There is deliberately no `configured` flag. The Big Project phrase is a product
decision with a canonical default, so the term set is never empty and a flag
saying so could only ever be true - and a permanently-true field is worse than
no field, because it invites a reader to write the branch that handles the
false case. An empty `items` list now means one thing: the project genuinely has
no matching activity. The timeline keeps `projection_available` for the one
remaining distinction that is real - no WhatsApp export has been imported at
all, which is a different fact from an export that never discussed the project.
"""

from __future__ import annotations

from pydantic import BaseModel, Field


class ProjectConfiguration(BaseModel):
    """What this deployment matches on to decide project membership.

    The terms themselves are returned - by default the single canonical phrase,
    or whatever a deployment override replaced it with. They are ordinary
    configuration, a project name rather than a credential, and the page uses
    them to explain why a record is present. Nothing else from `Settings` is
    exposed here.
    """

    terms: list[str] = Field(
        default_factory=list, description="The effective terms, in match order; never empty"
    )


class RelatedChangeRef(BaseModel):
    """The Change a timeline event is evidence for."""

    sys_id: str
    number: str | None = None
    short_description: str | None = None


class EvidenceMessageModel(BaseModel):
    """One canonical WhatsApp message behind an event.

    `message_id` is the canonical identity, never an import occurrence: the
    same message carried by three exports is one evidence item here.
    """

    message_id: int = Field(description="Canonical message identity, not an import occurrence")
    timestamp: str | None = None
    text: str
    is_low_value: bool = Field(
        description="Whether this is documented boilerplate rather than a progress update"
    )
    matched_terms: list[str] = Field(default_factory=list)


class TimelineEventModel(BaseModel):
    """One progress update.

    `event_kind` is the no-double-count contract made visible. A
    `change_backed` event is a Change that WhatsApp discussed; a
    `whatsapp_only` event is a discussion no accepted correlation points at a
    qualifying Change. There is deliberately no third kind: a group correlated
    to two Changes stays `whatsapp_only`, because choosing between them would
    be a resolution Phase 09 declined to make.
    """

    event_id: str
    event_kind: str = Field(description="`change_backed` or `whatsapp_only`")
    occurred_at: str | None = None
    started_at: str | None = None
    ended_at: str | None = None
    title: str
    digest: str
    digest_kind: str = Field(
        description="`deterministic` - a source-backed excerpt, never model-generated"
    )
    message_count: int = Field(description="Distinct canonical messages, not occurrences")
    related_change: RelatedChangeRef | None = None
    evidence: list[EvidenceMessageModel]


class TimelineResponse(BaseModel):
    configuration: ProjectConfiguration
    items: list[TimelineEventModel]
    total: int = Field(description="Size of the qualifying population, which may exceed `items`")
    limit: int
    offset: int
    #: Whether a WhatsApp projection exists at all. False means no export has
    #: been imported, which is why the timeline is empty - a different fact
    #: from "the project was never discussed".
    projection_available: bool


class ProjectActivityModel(BaseModel):
    """One qualifying Change.

    `team` and `service` are the stored display values. Under ChangeForge both
    columns hold the ServiceNow reference's display name rather than its
    `sys_id`, so there is no catalogue lookup to do and no identity to resolve;
    a blank one is reported as unassigned rather than given an invented name.
    """

    sys_id: str
    number: str | None = None
    short_description: str | None = None
    team: str
    service: str
    planned_start: str | None = None
    planned_end: str | None = None
    u_state: int | None = None
    state_label: str
    change_type: str
    matched_terms: list[str] = Field(description="Which terms put this activity in the project")


class ActivitiesResponse(BaseModel):
    configuration: ProjectConfiguration
    items: list[ProjectActivityModel]
    total: int = Field(description="Size of the filtered population, which may exceed `items`")
    limit: int
    offset: int
    teams: list[str] = Field(description="Team values present in the qualified population")
    services: list[str] = Field(description="Service values present in the qualified population")


__all__ = [
    "ActivitiesResponse",
    "EvidenceMessageModel",
    "ProjectActivityModel",
    "ProjectConfiguration",
    "RelatedChangeRef",
    "TimelineEventModel",
    "TimelineResponse",
]
