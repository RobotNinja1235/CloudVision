"""Response schemas for the synchronisation status endpoint.

Deliberately narrow, matching the health endpoint's policy: no instance host,
no credentials, no ServiceNow query strings (which carry record identifiers),
and no connection details. What is exposed is what an operator needs to answer
"is the data I am looking at current".
"""

from __future__ import annotations

from datetime import datetime
from typing import Literal

from pydantic import BaseModel, Field

OverallSyncStatus = Literal["ok", "degraded", "stale"]
TableFreshness = Literal["fresh", "delayed", "stale", "never_synced"]


class SyncRunSummary(BaseModel):
    """The outcome of one recorded run."""

    run_id: int = Field(description="Identifier of the run in sync_runs")
    status: str = Field(description="running, succeeded, failed or partial")
    started_at: datetime = Field(description="When the run began")
    finished_at: datetime | None = Field(
        default=None, description="When the run ended; null while it is still running"
    )
    records_seen: int = Field(description="Records received from the source")
    records_inserted: int = Field(description="Records new to the mirror")
    records_updated: int = Field(description="Records whose source version had advanced")
    records_unchanged: int = Field(description="Records offered but already current")
    error_summary: str | None = Field(
        default=None, description="Sanitised failure summary, if the run did not succeed"
    )


class TableSyncStatusResponse(BaseModel):
    """Synchronisation state for one mirrored table."""

    dataset: str = Field(description="CloudVision logical dataset")
    source_table: str = Field(description="Internal ServiceNow table name")
    last_successful_watermark: datetime | None = Field(
        default=None,
        description="`sys_updated_on` of the last source row committed for this "
        "table - a position in ServiceNow, not a CloudVision clock reading. "
        "Null when the table has never been imported.",
    )
    last_successful_sync_at: datetime | None = Field(
        default=None,
        description="When a run for this table last finished successfully. "
        "Freshness is measured from this: a dataset nobody has changed for a "
        "week has an old watermark and may have synchronised a minute ago.",
    )
    lag_seconds: float | None = Field(
        default=None,
        description="Seconds since the last successful run; null if never synced",
    )
    freshness: TableFreshness = Field(description="Freshness classification for this table")
    last_run: SyncRunSummary | None = Field(
        default=None, description="Most recent incremental run for this table"
    )


class ServiceNowSyncStatusResponse(BaseModel):
    """Synchronisation state for the whole ServiceNow source.

    Read-only. There is no companion endpoint that triggers a sync: an
    unauthenticated trigger would let anyone who can reach the API drive
    traffic at the source instance.
    """

    source: Literal["servicenow"] = Field(
        default="servicenow", description="The source these figures describe"
    )
    generated_at: datetime = Field(description="When this snapshot was computed")
    overall: OverallSyncStatus = Field(description="Worst-case roll-up across every mirrored table")
    interval_minutes: int = Field(description="Configured scheduler cadence")
    overlap_seconds: int = Field(
        description="Seconds subtracted from the watermark when the next window is read"
    )
    delayed_after_minutes: int = Field(description="Lag beyond which a table counts as delayed")
    stale_after_minutes: int = Field(description="Lag beyond which a table counts as stale")
    last_cycle: SyncRunSummary | None = Field(
        default=None, description="Most recent full synchronisation cycle"
    )
    tables: list[TableSyncStatusResponse] = Field(
        default_factory=list, description="Per-table synchronisation state"
    )


__all__ = [
    "OverallSyncStatus",
    "ServiceNowSyncStatusResponse",
    "SyncRunSummary",
    "TableFreshness",
    "TableSyncStatusResponse",
]
