"""The shape of the "Grafana" category of the sources window.

What the deployment is told about Grafana, what the DCI sync last did, what CloudVision kept of it,
and what Grafana *returned* - the requests it was asked and, for each, a summary of the answer (a
dashboard's panels and variables, a query's frames with their fields, types and a few rows) and, on
request, the answer itself. No credential is here: the token never leaves the settings, and the
texts that are kept were scrubbed of it before they were kept."""

from __future__ import annotations

from datetime import datetime
from typing import Any, Literal

from pydantic import BaseModel, Field

#: ``not_configured``: no address or no token. ``inspect_only``: both, but not the dashboard and the
#: panels the DCI source reads - enough to look at Grafana, not to ingest from it. ``configured``:
#: all.
GrafanaState = Literal["not_configured", "inspect_only", "configured"]


class GrafanaConfigResponse(BaseModel):
    state: GrafanaState
    #: The settings still missing for the DCI source (names only).
    missing: list[str]
    #: A setting written wrongly: the message names it, never its value.
    invalid: str | None = None
    host: str | None = None
    url: str | None = Field(default=None, description="The base address, without any credential")
    dashboard_uid: str | None = None
    dashboard_url: str | None = None
    panel_ids: list[int]
    site_variable: str | None = None
    fields: dict[str, str] = Field(
        description="Which returned field carries which fact (role: field)"
    )
    sync_interval_minutes: int
    inspection_interval_hours: int
    keeps_answers: bool = Field(description="GRAFANA_LAST_ANSWER_BYTES is above 0")
    answer_bytes: int


class GrafanaRunResponse(BaseModel):
    status: str
    started_at: datetime
    finished_at: datetime | None = None
    records_seen: int = 0
    error_kind: str | None = None
    error: str | None = Field(default=None, description="Redacted; may be long, so it is bounded")
    trigger: str | None = None


class GrafanaSyncResponse(BaseModel):
    last_run: GrafanaRunResponse | None = None
    last_success_at: datetime | None = None


class GrafanaInventoryResponse(BaseModel):
    """What CloudVision kept of what Grafana returned (the DCI inventory), not the answers."""

    sites: int
    links: int
    last_observation_at: datetime | None = None


class GrafanaCaptureResponse(BaseModel):
    """One request that left for Grafana, how it ended and a summary of what came back."""

    phase: Literal["sync", "inspection"]
    purpose: str
    method: str
    path: str
    requested_at: datetime
    elapsed_ms: int
    attempts: int
    status_code: int | None = None
    error_kind: str | None = None
    error_message: str | None = None
    response_bytes: int | None = None
    content_type: str | None = None
    request_json: str | None = None
    has_output: bool
    output_bytes: int | None = None
    output_truncated: bool
    summary: dict[str, Any]


class GrafanaContractRow(BaseModel):
    """One fact the DCI source needs, the field it reads it from, and whether Grafana has it."""

    role: str
    field: str
    required: bool
    found: bool
    seen_in: list[str]


class GrafanaFieldSeen(BaseModel):
    name: str
    type: str | None = None
    seen_in: list[str]


class GrafanaPanelCheck(BaseModel):
    id: int
    found: bool | None = Field(
        default=None, description="On the dashboard? null when the dashboard was not read"
    )
    title: str | None = None


class GrafanaInspectionResponse(BaseModel):
    last_at: datetime | None = None
    next_at: datetime | None = None
    panels_asked: int
    panels_not_asked: int


class GrafanaOverviewResponse(BaseModel):
    generated_at: datetime
    config: GrafanaConfigResponse
    sync: GrafanaSyncResponse
    inventory: GrafanaInventoryResponse
    inspection: GrafanaInspectionResponse
    captures: list[GrafanaCaptureResponse]
    configured_panels: list[GrafanaPanelCheck]
    contract: list[GrafanaContractRow]
    fields_seen: list[GrafanaFieldSeen]


class GrafanaOutputResponse(BaseModel):
    """The answer to one request, as much of it as was kept."""

    phase: Literal["sync", "inspection"]
    purpose: str
    requested_at: datetime
    output: str | None = Field(default=None, description="The answer as Grafana wrote it, as text")
    output_bytes: int | None = None
    response_bytes: int | None = Field(
        default=None, description="How many bytes Grafana answered with (more than were kept?)"
    )
    truncated: bool = False
