"""Response shapes for the Big Project page.

Two endpoints, two shapes, and one state both of them can be in: the project
terms are configuration, and a deployment that has not configured them has no
project population at all. That is neither an error nor an empty result - it
is "nobody has told CloudVision what the project is called" - so it is a
declared field rather than a 500 or a silently empty list.

`configured` is that field. When it is false the lists are empty and the page
says why; when it is true an empty list means the project genuinely has no
activity yet. Those two are opposite facts, and a reader must be able to tell
them apart.
"""

from __future__ import annotations

from pydantic import BaseModel, Field


class ProjectConfiguration(BaseModel):
    """What the deployment has been told the project is called.

    The terms themselves are returned. They are ordinary configuration - a
    project name, not a credential - and the page uses them to explain why a
    record is present. Nothing else from `Settings` is exposed here.
    """

    configured: bool = Field(description="Whether any Big Project term is configured")
    terms: list[str] = Field(
        default_factory=list, description="The configured terms, in configured order"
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
    total: int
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
    matched_terms: list[str] = Field(
        description="Which configured terms put this activity in the project"
    )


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
