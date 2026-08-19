"""Synchronisation watermark handoff.

``last_successful_watermark`` means exactly one thing:

    the upper boundary of the last successfully completed source window

Nothing else. It is written **only after** a table's work has committed, so a
failed table keeps its previous value and the next run re-reads that window
rather than skipping it. It is never set to the time a command happened to
finish, and it never moves backwards.

The boundary is stored unadjusted. Overlap is applied when *reading*::

    query_from = last_successful_watermark - SERVICENOW_SYNC_OVERLAP_SECONDS

Keeping the two separate is what stops the overlap being applied twice - once
when stored and again when read - which would make each sync reach further
back than the one before it.

The overlap is not there to rescue records updated after the boundary: those
are newer than the stored watermark and are picked up naturally by the next
run. It exists for boundary precision - inclusive/exclusive comparison at the
edge, clock and query-timing tolerance between CloudVision and the source -
and it is safe because every write is an idempotent upsert keyed on
``sys_id``.
"""

from __future__ import annotations

from datetime import datetime, timedelta

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models.common import SOURCE_SERVICENOW
from app.models.sync import SyncState


class SyncWatermarkMissingError(RuntimeError):
    """A table has no watermark, so there is no safe place to resume from.

    Never resolved by defaulting. "Now" would silently skip every record
    since the last real sync; the epoch would re-read the entire instance.
    Both hide the actual problem, which is that the historical import has not
    established a baseline for this table.
    """

    def __init__(self, source_table: str) -> None:
        self.source_table = source_table
        super().__init__(
            f"No synchronisation watermark for {source_table!r}. The one-time "
            "historical import must complete for this table first: "
            "python -m app.jobs.initial_servicenow_import --confirm. "
            "Alternatively an explicit starting watermark must be approved and "
            "written to sync_state deliberately."
        )


def require_watermark(
    session: Session,
    *,
    source_table: str,
    source_name: str = SOURCE_SERVICENOW,
) -> datetime:
    """Return the stored watermark, or raise if the table has none."""
    watermark = get_watermark(session, source_table=source_table, source_name=source_name)
    if watermark is None:
        raise SyncWatermarkMissingError(source_table)
    return watermark


def resolve_sync_query_start(watermark: datetime, overlap_seconds: int) -> datetime:
    """Where the next synchronisation should begin reading.

    Applied at read time, never baked into the stored watermark. Phase 05
    calls this; Phase 04 does not, because the historical import defines the
    boundary rather than resuming from one.
    """
    if overlap_seconds < 0:
        raise ValueError("sync overlap must not be negative")
    return watermark - timedelta(seconds=overlap_seconds)


def set_watermark(
    session: Session,
    *,
    source_table: str,
    watermark: datetime,
    run_id: int | None = None,
    source_name: str = SOURCE_SERVICENOW,
) -> SyncState:
    """Create or advance the watermark for one source table.

    Never moves a watermark backwards: a re-run of an older window must not
    make the next sync re-read ground it has already covered successfully.
    """
    state = session.execute(
        select(SyncState).where(
            SyncState.source_name == source_name,
            SyncState.source_table == source_table,
        )
    ).scalar_one_or_none()

    if state is None:
        state = SyncState(source_name=source_name, source_table=source_table)
        session.add(state)

    current = state.last_successful_watermark
    if current is None or watermark > current:
        state.last_successful_watermark = watermark
    state.last_successful_run_id = run_id
    session.flush()
    return state


def get_watermark(
    session: Session,
    *,
    source_table: str,
    source_name: str = SOURCE_SERVICENOW,
) -> datetime | None:
    state = session.execute(
        select(SyncState).where(
            SyncState.source_name == source_name,
            SyncState.source_table == source_table,
        )
    ).scalar_one_or_none()
    return state.last_successful_watermark if state else None


__all__ = [
    "SyncWatermarkMissingError",
    "get_watermark",
    "require_watermark",
    "resolve_sync_query_start",
    "set_watermark",
]
