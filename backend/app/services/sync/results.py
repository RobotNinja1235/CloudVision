"""Typed results of a synchronisation cycle.

One shape feeds the CLI, the status API, the audit rows, the logs and the
tests, so those four can never disagree about what happened.

Every counter is something the implementation can actually establish. Nothing
here is estimated to make a field look populated.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime

from app.services.servicenow.models import LogicalDataset
from app.services.sync.cursor import SyncCursor

STATUS_SUCCEEDED = "succeeded"
STATUS_FAILED = "failed"
STATUS_PARTIAL = "partial"
STATUS_SKIPPED = "skipped"

#: A cycle that could not take the lock is not a source failure - another run
#: is already covering the same ground.
STATUS_ALREADY_RUNNING = "already_running"

#: Every table of the cycle was already requested in this hourly slot (a start-up right after a
#: round, a second worker): nothing was asked, and nothing is wrong - the claim holder covers it.
STATUS_SLOT_CLAIMED = "slot_claimed"

#: A table whose single answer may have been cut off. It is not written, its position stays, and
#: the next round asks again; what the operator must change is the page limit (or the window).
BLOCKED_CAPACITY = "blocked_capacity"

#: A table whose single answer does not prove it is the whole window - no count of matching rows,
#: a count that contradicts the rows, a next page nobody may read. Nothing is written and the
#: position stays, as for ``blocked_capacity``; what the operator must look at is the instance (it
#: does not send counts, or a proxy strips them), not the page limit.
INCOMPLETE_RESPONSE = "incomplete_response"

#: The blockages that mean "the one answer cannot be taken for the whole window".
ANSWER_BLOCKAGES = frozenset({BLOCKED_CAPACITY, INCOMPLETE_RESPONSE})


@dataclass
class RecordCounts:
    """How a page's records were classified against the mirror."""

    seen: int = 0
    inserted: int = 0
    updated: int = 0
    unchanged: int = 0
    #: Incoming version older than the stored one; never overwritten.
    stale: int = 0

    def __add__(self, other: RecordCounts) -> RecordCounts:
        return RecordCounts(
            seen=self.seen + other.seen,
            inserted=self.inserted + other.inserted,
            updated=self.updated + other.updated,
            unchanged=self.unchanged + other.unchanged,
            stale=self.stale + other.stale,
        )


@dataclass
class TableSyncResult:
    """Outcome for one source table within a cycle."""

    dataset: LogicalDataset
    source_table: str
    #: The stored watermark this table resumed from.
    watermark_from: datetime | None = None
    #: watermark_from minus the configured overlap - what was actually queried.
    query_from: datetime | None = None
    #: The cycle's fixed upper boundary.
    sync_to: datetime | None = None
    query: str | None = None
    status: str = STATUS_SUCCEEDED
    counts: RecordCounts = field(default_factory=RecordCounts)
    pages: int = 0
    transitions_recorded: int = 0
    run_id: int | None = None
    #: The timestamp of the last row committed. Advanced per page, so a table
    #: that failed part way still reports how far it actually got.
    watermark_advanced_to: datetime | None = None
    #: The same position with its tie-breaker, which is what was persisted.
    #: Kept beside the timestamp because a second is not a position - see
    #: :mod:`app.services.sync.cursor`.
    cursor_advanced_to: SyncCursor | None = None
    error_summary: str | None = None
    #: Why a table was not synchronised when that is not a failure of the source: the one answer
    #: it was allowed may have been cut off (``blocked_capacity``). The table's position did not
    #: move and nothing of the window was written; ``status`` is ``failed`` so every consumer
    #: that counts failures counts this.
    blockage: str | None = None
    #: HTTP attempts this table cost in the cycle (a failed one counts), as the transport saw it.
    requests: int = 0

    @property
    def succeeded(self) -> bool:
        return self.status == STATUS_SUCCEEDED


@dataclass
class SyncResult:
    """Outcome of one full synchronisation cycle."""

    started_at: datetime
    sync_to: datetime | None = None
    finished_at: datetime | None = None
    status: str = STATUS_SUCCEEDED
    run_id: int | None = None
    dry_run: bool = False
    tables: list[TableSyncResult] = field(default_factory=list)
    error_summary: str | None = None

    @classmethod
    def already_running(cls, started_at: datetime) -> SyncResult:
        """Another cycle holds the lock; this one did nothing and is not a failure."""
        return cls(
            started_at=started_at,
            finished_at=started_at,
            status=STATUS_ALREADY_RUNNING,
        )

    @classmethod
    def slot_claimed(cls, started_at: datetime) -> SyncResult:
        """Every table was already requested in this slot; this cycle asked for nothing."""
        return cls(started_at=started_at, finished_at=started_at, status=STATUS_SLOT_CLAIMED)

    @property
    def succeeded(self) -> bool:
        return self.status in (STATUS_SUCCEEDED, STATUS_ALREADY_RUNNING, STATUS_SLOT_CLAIMED)

    @property
    def counts(self) -> RecordCounts:
        total = RecordCounts()
        for table in self.tables:
            total = total + table.counts
        return total

    @property
    def transitions_recorded(self) -> int:
        return sum(table.transitions_recorded for table in self.tables)

    @property
    def failed_tables(self) -> list[TableSyncResult]:
        return [table for table in self.tables if table.status == STATUS_FAILED]

    def resolve_status(self) -> str:
        """Derive the cycle status from its tables."""
        if not self.tables:
            return STATUS_SUCCEEDED
        statuses = {table.status for table in self.tables}
        if statuses == {STATUS_SUCCEEDED}:
            return STATUS_SUCCEEDED
        # A skipped table counts against the cycle: its window was not
        # covered, so reporting "succeeded" would overstate what happened.
        if STATUS_SUCCEEDED in statuses:
            return STATUS_PARTIAL
        return STATUS_FAILED


__all__ = [
    "ANSWER_BLOCKAGES",
    "BLOCKED_CAPACITY",
    "INCOMPLETE_RESPONSE",
    "STATUS_ALREADY_RUNNING",
    "STATUS_SLOT_CLAIMED",
    "STATUS_FAILED",
    "STATUS_PARTIAL",
    "STATUS_SKIPPED",
    "STATUS_SUCCEEDED",
    "RecordCounts",
    "SyncResult",
    "TableSyncResult",
]
