"""Response shapes for the Big Project page.

Two endpoints, two shapes. Both carry the term set they matched on, so a reader
can see *why* a record is present without having to know the server's
configuration.

There is deliberately no `configured` flag. The Big Project phrase is a product
decision with a canonical default, so the term set is never empty and a flag
saying so could only ever be true - and a permanently-true field is worse than
no field, because it invites a reader to write the branch that handles the
false case. An empty `items` list now means one thing: the project genuinely has
no matching activity. The message list keeps `projection_available` for the one
remaining distinction that is real - no WhatsApp export has been imported at
all, which is a different fact from an export that never discussed the project.

Phase 17.1 replaced the timeline shape with the message shape. `total` used to
count conversation *groups* promoted to progress events; it now counts distinct
canonical *messages* naming the project, which is a larger and much more direct
number. That change is intentional and is why the endpoint was renamed rather
than quietly given different contents.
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
    """The Change a message is evidence for."""

    sys_id: str
    number: str | None = None
    short_description: str | None = None


class ProjectMessageModel(BaseModel):
    """One canonical WhatsApp message that names the project.

    `message_id` is the canonical identity, never an import occurrence: the same
    message carried by three exports is one item here.

    `text` is the source text, unchanged. Nothing on this page is summarised,
    excerpted or model-generated - Phase 17 returned a `digest` built from the
    surrounding group, and Phase 17.1 returns what was written.

    `is_routine` labels documented operational boilerplate. It does **not**
    decide whether the message is shown: every message naming the project is
    returned, once, and routineness is a badge on it.

    `correlation_count` is how many distinct positive Phase 09 Change references
    this message holds. `related_change` is populated only when that count is
    exactly one *and* that Change qualifies for the project, so a count above
    one with no `related_change` is the ambiguity being reported rather than
    hidden.
    """

    message_id: int = Field(description="Canonical message identity, not an import occurrence")
    occurred_at: str | None = None
    sender: str | None = None
    text: str = Field(description="The source text, unchanged and never summarised")
    is_routine: bool = Field(
        description="Documented operational boilerplate; a label, never a reason to hide it"
    )
    matched_terms: list[str] = Field(default_factory=list)
    related_change: RelatedChangeRef | None = None
    correlation_count: int = Field(
        default=0,
        description="Distinct positive Change references; above one means ambiguous",
    )


class ProjectMessagesResponse(BaseModel):
    configuration: ProjectConfiguration
    items: list[ProjectMessageModel]
    total: int = Field(
        description="Distinct canonical messages naming the project; may exceed `items`"
    )
    limit: int
    offset: int
    #: Whether a WhatsApp projection exists at all. False means no export has
    #: been imported, which is why the list is empty - a different fact from
    #: "the project was never discussed".
    projection_available: bool
    #: Every sender in the qualifying population, for the sender filter's
    #: options. The whole population rather than this page, so the options do
    #: not change as the reader pages, and unnarrowed by the current selection,
    #: so choosing one does not remove the way back.
    senders: list[str] = Field(default_factory=list)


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
    undated_count: int = Field(
        default=0,
        description=(
            "With a date window, how many of the otherwise-filtered activities have no "
            "planned start and so cannot be placed in it; zero when no window is given"
        ),
    )


__all__ = [
    "ActivitiesResponse",
    "ProjectActivityModel",
    "ProjectConfiguration",
    "ProjectMessageModel",
    "ProjectMessagesResponse",
    "RelatedChangeRef",
]
