"""What the "ServiceNow queries" window is allowed to show.

Unlike the knowledge-source popup's own models (``knowledge_sources.py``), which publish a status
word and a time and nothing that names the instance, this one publishes **the address of each
request** - host, path and query - because that is the whole point of it: the owner runs the same
GET by hand to see whether the instance answers ``{"result": []}``. That was asked for by name,
and the address is what the instance's own transaction log shows anyway.

What it still cannot carry is a credential. CloudVision authenticates with an ``Authorization``
header that is never part of the address, the configuration refuses a ``user:password@`` in the
instance URL, and the stored address has any such part removed before it is written. There is no
``headers``, ``config`` or free-form field here, so a later change cannot put one in by accident.
"""

from __future__ import annotations

from datetime import datetime

from pydantic import BaseModel, Field


class ServiceNowQueryResponse(BaseModel):
    """One table of the pull, and the request last sent for it."""

    table: str = Field(description="The ServiceNow table the request reads")
    url: str | None = Field(
        default=None,
        description=(
            "The exact address of the last GET, written as the instance's transaction log "
            "writes it; null while none has been stored for the table"
        ),
    )
    requested_at: datetime | None = Field(
        default=None, description="When the request was allowed to leave"
    )
    status_code: int | None = Field(
        default=None, description="The HTTP status, once the request ended with one"
    )
    result_rows: int | None = Field(
        default=None,
        description='How many rows the answer held; 0 is {"result": []}, null is no answer read',
    )
    purpose: str | None = Field(
        default=None, description="Why the request is made (delta_scan, feed_sync, ...)"
    )
    context: str | None = Field(
        default=None, description="The execution that sent it (startup, scheduled, manual)"
    )
    error: str | None = Field(
        default=None,
        description="The class of the error that ended the request without an HTTP status",
    )
    duration_ms: int | None = Field(
        default=None, description="How long the request took, in milliseconds (null: not ended)"
    )
    has_output: bool = Field(
        default=False,
        description="The answer to the request was kept; GET .../{table}/output returns it",
    )
    depends_on: str | None = Field(
        default=None,
        description="The table this table's read hangs on (change_request for a related table)",
    )
    link: str | None = Field(
        default=None,
        description=(
            "Why it hangs on it: files, related_rows, journal, sla, sla_definitions, variables"
        ),
    )
    family: str = Field(
        default="",
        description="The root of the chain; tables of one family are drawn in one colour",
    )
    role: str = Field(
        default="independent",
        description="parent, dependent, reference (a name dictionary) or independent",
    )
    depth: int = Field(
        default=0, description="0 for a parent or independent table, 1 for what hangs on it, ..."
    )
    decision: str | None = Field(
        default=None,
        description=(
            "What the last cycle decided about this read: sent or skipped (null: no decision)"
        ),
    )
    decision_reason: str | None = Field(
        default=None,
        description="The word that says why (quiet, parent_moved, overdue, active, hot ...)",
    )
    cadence: str = Field(
        default="hourly",
        description="hourly (a request every round), periodic (every_hours), derived (none)",
    )
    every_hours: float | None = Field(
        default=None, description="How often a periodic table is read, in hours"
    )
    derived_from: list[str] = Field(
        default_factory=list,
        description="For a derived table, the tables whose records give it its content",
    )
    derived_at: datetime | None = Field(
        default=None, description="For a derived table, when the step that fills it last finished"
    )


class GeneralSyncTableResponse(ServiceNowQueryResponse):
    """One table of the general sync: its last request, and where the table stands."""

    status: str = Field(
        description="pending, running, loaded, handed_over, failed or skipped",
    )
    expected_rows: int | None = Field(
        default=None, description="The instance's own count of the table's window at the first page"
    )
    requests: int = Field(default=0, description="How many requests the table took")
    rows_received: int = 0
    rows_written: int = 0
    rows_failed: int = 0
    started_at: datetime | None = None
    finished_at: datetime | None = None
    handed_over_at: datetime | None = Field(
        default=None, description="When the hourly sync was given the table's position"
    )
    reason: str | None = Field(default=None, description="Why a skipped table was not read")
    failure: str | None = Field(default=None, description="Why a table failed")


class GeneralSyncResponse(BaseModel):
    """The system's first sync: the last twelve months, once, then the hourly sync (2026-11-10)."""

    state: str = Field(
        description="not_run, running, succeeded, partial or failed",
    )
    run_id: int | None = None
    months: int | None = Field(default=None, description="How many months back the window reaches")
    window_from: datetime | None = Field(
        default=None, description="The oldest creation time the pass read"
    )
    anchor_at: datetime | None = Field(
        default=None, description="The moment the pass read up to: the upper bound of every request"
    )
    handover_at: datetime | None = Field(
        default=None,
        description="Where the hourly sync was given its position (the anchor, less the skew)",
    )
    started_at: datetime | None = None
    finished_at: datetime | None = Field(
        default=None, description="When the pass ended (the anchor is when it began reading)"
    )
    note: str | None = None
    waiting: str | None = Field(
        default=None,
        description="Why the hourly rounds wait for the first sync (general_sync_running, "
        "general_sync_not_begun), or null",
    )
    tables: list[GeneralSyncTableResponse] = Field(default_factory=list)


class DatabaseTableResponse(BaseModel):
    name: str
    rows: int | None = Field(default=None, description="null: the table could not be counted")
    approximate: bool = Field(
        default=False, description="The count is the planner's estimate, not an exact count"
    )


class DatabaseTablesResponse(BaseModel):
    """The tables of CloudVision's database with their row counts - names and counts only."""

    generated_at: datetime
    database: str
    total_tables: int
    total_rows: int
    tables: list[DatabaseTableResponse]


class ServiceNowOutputResponse(BaseModel):
    """The answer to a table's last request, as much of it as was kept.

    The one place a record of the instance leaves this API as the instance wrote it. It is the
    answer to a request that was the pull's own, kept so that it can be compared with what the same
    address answers by hand; what is kept is bounded (``SERVICENOW_LAST_ANSWER_BYTES``), and is
    nothing when that is 0.
    """

    table: str
    requested_at: datetime = Field(description="When the request was allowed to leave")
    result_rows: int | None = Field(
        default=None, description="How many rows the whole answer held (0: the answer was empty)"
    )
    output: str | None = Field(
        default=None,
        description="The answer as JSON text - the body, or its first records; null when not kept",
    )
    output_bytes: int | None = Field(default=None, description="The size of `output` in bytes")
    omitted: int = Field(
        default=0, description="How many records of the answer are not in `output`"
    )


class ServiceNowQueryRules(BaseModel):
    """The rule the pull reads its tables by, for the window's short explanation."""

    quiet_enabled: bool = Field(
        description="A table that hangs on another is not asked for while its parent gave no output"
    )


class ServiceNowQueriesResponse(BaseModel):
    """Every table of the regular pull, in the order the window lists them."""

    generated_at: datetime
    interval_minutes: int = Field(description="How often the round runs, in minutes")
    keeps_answers: bool = Field(
        default=True,
        description="SERVICENOW_LAST_ANSWER_BYTES is above 0: the answer of a request is kept",
    )
    next_round_at: datetime | None = Field(
        default=None,
        description="When the next hourly round starts; null before a scheduler has run once",
    )
    query_literal_zone: str = Field(
        default="UTC",
        description=(
            "The zone the time written in an address is in: UTC (plain text) or the account's "
            "zone (a gs.dateGenerate expression), so a window can be read back as an instant"
        ),
    )
    rules: ServiceNowQueryRules | None = Field(
        default=None, description="The rules the tables are read by (the window explains them)"
    )
    tables: list[ServiceNowQueryResponse]
    general: GeneralSyncResponse | None = Field(
        default=None,
        description="The general sync (the system's first sync), as its own category of the window",
    )
