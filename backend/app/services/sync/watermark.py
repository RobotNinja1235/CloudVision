"""Synchronisation watermark handoff.

The watermark is the single fact that decides what the next incremental sync
reads. Two rules protect it:

* It is written **only after** a table's import has fully committed. A failed
  table leaves its previous watermark untouched, so the next run re-reads
  that window rather than skipping it.
* It is set to ``import_to - safety_overlap``, not to the time the command
  happened to finish. Records updated *during* the import would otherwise
  fall into the gap between the frozen query boundary and completion time,
  and be missed forever.

The overlap makes the next sync re-read a few minutes it has already seen.
That is harmless: every write is an idempotent upsert keyed on ``sys_id``.
"""

from __future__ import annotations

from datetime import datetime, timedelta

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models.common import SOURCE_SERVICENOW
from app.models.sync import SyncState


def resolve_handoff_watermark(import_to: datetime, safety_overlap_seconds: int) -> datetime:
    """Watermark to hand to the incremental sync.

    Deliberately earlier than ``import_to``: re-reading a small overlap is
    cheap and idempotent, while a gap is silent and permanent.
    """
    if safety_overlap_seconds < 0:
        raise ValueError("safety overlap must not be negative")
    return import_to - timedelta(seconds=safety_overlap_seconds)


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


__all__ = ["get_watermark", "resolve_handoff_watermark", "set_watermark"]
