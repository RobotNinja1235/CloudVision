"""Discovery result models.

These models are the contract between Phase 02 and Phase 03: the canonical
database schema is generated from a resolved mapping, never from the prose
report. ``DISCOVERY_SCHEMA_VERSION`` is bumped whenever the JSON shape
changes so a later phase can refuse an artifact it does not understand.
"""

from __future__ import annotations

from datetime import datetime
from enum import StrEnum
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

#: Bump on any breaking change to the discovery.json structure.
DISCOVERY_SCHEMA_VERSION = 1

TableStatus = Literal["verified", "needs_review", "unresolved"]
FieldStatus = Literal["verified", "candidate", "unresolved"]

#: How a fact was established. Direct metadata outranks structural inference.
EvidenceSource = Literal["dictionary", "sample", "table_api", "choice_metadata", "override"]


class LogicalDataset(StrEnum):
    """CloudVision dataset identifiers.

    Deliberately *not* ServiceNow table names: the rest of the codebase refers
    to ``changes``, while the adapter alone knows which internal table that
    resolves to on a given instance.
    """

    PROBLEMS = "problems"
    CHANGES = "changes"
    INCIDENTS = "incidents"
    REQUEST_ITEMS = "request_items"
    #: The company's cloud service catalogue. Unlike the four above, these are
    #: not events - they are the things events happen *to*, and Phase 15.3's
    #: knowledge graph hangs off their identity.
    SERVICES = "services"
    #: The assignment groups every operational record points at. Reference data,
    #: like SERVICES: not an event, and mirrored for exactly one reason - three
    #: of the four event mirrors store ``assignment_group`` as a ``sys_id``, and
    #: without the authoritative name every team on those dashboards renders as
    #: "unmapped". This is a display-identity source, never organisation
    #: management: CloudVision reads the group's name and nothing about who is
    #: in it.
    USER_GROUPS = "user_groups"


class StateChoice(BaseModel):
    """One raw/display pair for a state-like field."""

    model_config = ConfigDict(extra="forbid")

    raw_value: str
    display_value: str | None = None
    inactive: bool | None = None
    language: str | None = None
    source: EvidenceSource


class DiscoveredField(BaseModel):
    """Mapping from a CloudVision logical field to a ServiceNow internal field."""

    model_config = ConfigDict(extra="forbid")

    logical_name: str
    internal_name: str | None = None
    label: str | None = None
    #: Raw ServiceNow internal type, e.g. "glide_date_time", "integer",
    #: "reference". Phase 03 maps PostgreSQL column types from this, never
    #: from the human label.
    internal_type: str | None = None
    internal_type_label: str | None = None
    #: Raw internal name of the referenced table, e.g. "sys_user_group".
    reference: str | None = None
    reference_label: str | None = None
    max_length: int | None = None
    required: bool = False
    status: FieldStatus = "unresolved"
    candidates: list[str] = Field(default_factory=list)
    evidence: list[str] = Field(default_factory=list)
    notes: list[str] = Field(default_factory=list)
    #: Raw API shape observed for reference fields: "sys_id", "link_object" or
    #: "display_string". Phase 03 must persist stable identity, not a label.
    raw_shape: str | None = None


class DiscoveredTable(BaseModel):
    """Everything discovery established about one logical dataset."""

    model_config = ConfigDict(extra="forbid")

    logical_dataset: LogicalDataset
    internal_name: str | None = None
    status: TableStatus = "unresolved"
    candidates: list[str] = Field(default_factory=list)
    rejected_candidates: dict[str, str] = Field(default_factory=dict)
    fields: dict[str, DiscoveredField] = Field(default_factory=dict)
    state_field: str | None = None
    state_choices: list[StateChoice] = Field(default_factory=list)
    evidence: list[str] = Field(default_factory=list)
    notes: list[str] = Field(default_factory=list)

    @property
    def missing_required_fields(self) -> list[str]:
        """Required logical fields that discovery could not verify."""
        return sorted(
            name
            for name, field in self.fields.items()
            if field.required and field.status != "verified"
        )


class ServiceNowDiscoveryResult(BaseModel):
    """Top-level discovery artifact written to ``docs/servicenow/discovery.json``."""

    model_config = ConfigDict(extra="forbid")

    discovery_schema_version: int = DISCOVERY_SCHEMA_VERSION
    source_mapping_version: int = 1
    generated_at: datetime
    #: Host name only. Never a URL with credentials.
    instance_host: str
    connection_ok: bool = False
    tables: dict[LogicalDataset, DiscoveredTable] = Field(default_factory=dict)
    warnings: list[str] = Field(default_factory=list)

    @property
    def is_ready_for_schema_generation(self) -> bool:
        """Whether Phase 03 could build the mirror schema from this artifact."""
        return bool(self.tables) and all(
            table.status == "verified" and not table.missing_required_fields
            for table in self.tables.values()
        )


__all__ = [
    "DISCOVERY_SCHEMA_VERSION",
    "DiscoveredField",
    "DiscoveredTable",
    "EvidenceSource",
    "FieldStatus",
    "LogicalDataset",
    "ServiceNowDiscoveryResult",
    "StateChoice",
    "TableStatus",
]
