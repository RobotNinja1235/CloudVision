"""Synchronisation watermark handoff.

The stored watermark means exactly one thing:

    the greatest source row already committed for this dataset

A *position*, not a moment in CloudVision's day. It is written in the same
transaction as the mirror rows it describes, so a page that did not commit did
not move it, and it never moves backwards.

Phase 15.7 completed it. It used to be a timestamp alone, and
``sys_updated_on`` has one-second resolution and is not unique - a bulk update
stamps many rows with the same second, and a second cannot say which of its
rows were reached. The sync compensated by re-reading a configured overlap
window on every run: correct, and minutes of history re-read to protect a
boundary that is usually a handful of rows.

``watermark_sys_id`` completes it. ``(sys_updated_on, sys_id)`` is a strict
total order over source rows - see :mod:`app.services.sync.cursor` - so the
next run asks for everything after an exact row.

The overlap was dropped for an exact position in that phase, on the argument that
there is no edge left to protect. That held for the rows *between* reads and not
for rows that become visible *late*: a row committed after its own timestamp, at
or before the position, is behind the cursor the moment it appears and the next
query - strictly after the row - never asks for it. The overlap is read again
whatever the cursor is (see :func:`resolve_read_cursor`); the few replayed rows
are what an idempotent upsert is for.
"""

from __future__ import annotations

from datetime import datetime, timedelta

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models.common import SOURCE_SERVICENOW
from app.models.sync import SyncState
from app.services.sync.cursor import SyncCursor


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
    """Return the stored watermark timestamp, or raise if the table has none."""
    watermark = get_watermark(session, source_table=source_table, source_name=source_name)
    if watermark is None:
        raise SyncWatermarkMissingError(source_table)
    return watermark


def require_cursor(
    session: Session,
    *,
    source_table: str,
    source_name: str = SOURCE_SERVICENOW,
) -> SyncCursor:
    """The position this dataset resumes from, or a refusal to guess one.

    Fail-closed, exactly as before: a dataset with no baseline has no safe
    place to start, and both defaults are wrong in opposite directions. The
    historical import is what establishes one.
    """
    state = _state(session, source_table=source_table, source_name=source_name)
    if state is None or state.last_successful_watermark is None:
        raise SyncWatermarkMissingError(source_table)
    return SyncCursor(updated_at=state.last_successful_watermark, sys_id=state.watermark_sys_id)


def set_cursor(
    session: Session,
    *,
    source_table: str,
    cursor: SyncCursor,
    run_id: int | None = None,
    source_name: str = SOURCE_SERVICENOW,
) -> SyncState:
    """Record a position, in the caller's transaction.

    Called from inside the page transaction that committed the rows this
    position describes, so the two land together or not at all.

    Never moves backwards, and the comparison is the compound one: a retried
    page carrying an older row must not drag the cursor back over ground
    already committed, and comparing timestamps alone would let it whenever the
    two positions shared a second.
    """
    # A worker that lost its run lock writes down no position: the check is in this very
    # transaction, so the rows it describes are rolled back with it. (Imported here: this module
    # is a leaf that the lock helpers' importers reach.)
    from app.services.sync import fencing

    fencing.assert_current(session)
    state = _state(session, source_table=source_table, source_name=source_name)
    if state is None:
        state = SyncState(source_name=source_name, source_table=source_table)
        session.add(state)

    stored = (
        SyncCursor(updated_at=state.last_successful_watermark, sys_id=state.watermark_sys_id)
        if state.last_successful_watermark is not None
        else None
    )
    if stored is None:
        advances = True
    elif cursor.sys_id is None:
        # A second cannot be ordered against a row inside it, so this compares
        # what it can. It still refuses to go backwards: a boundary written
        # over an exact position would re-offer rows already committed, and
        # while the upsert makes that harmless it is work nobody asked for.
        advances = cursor.updated_at > stored.updated_at
    else:
        advances = stored.precedes(cursor.updated_at, cursor.sys_id)

    if advances:
        state.last_successful_watermark = cursor.updated_at
        state.watermark_sys_id = cursor.sys_id
    if run_id is not None:
        state.last_successful_run_id = run_id
    session.flush()
    return state


def _state(session: Session, *, source_table: str, source_name: str) -> SyncState | None:
    return session.execute(
        select(SyncState).where(
            SyncState.source_name == source_name,
            SyncState.source_table == source_table,
        )
    ).scalar_one_or_none()


def resolve_sync_query_start(watermark: datetime, overlap_seconds: int) -> datetime:
    """Where the next synchronisation should begin reading.

    Applied at read time, never baked into the stored watermark. Phase 05
    calls this; Phase 04 does not, because the historical import defines the
    boundary rather than resuming from one.
    """
    if overlap_seconds < 0:
        raise ValueError("sync overlap must not be negative")
    return watermark - timedelta(seconds=overlap_seconds)


def resolve_read_cursor(cursor: SyncCursor, overlap_seconds: int) -> SyncCursor:
    """The position a run actually reads from.

    It reaches back by the overlap, whatever the cursor is. An exact cursor says which rows were
    *read*; it says nothing about rows that become visible afterwards at or before it - a
    transaction that commits after the timestamp it stamped on its rows, a row written late into a
    second the sync had already left - and a query for what comes strictly after the row would
    never see them. A timestamp is not sealed because the wall clock has passed it. Reading the
    overlap again costs a few replayed rows, which the upsert absorbs and counts as unchanged; the
    stored position still never moves backwards (:func:`set_cursor`).

    With no overlap configured an exact cursor is read as it stands. A finite overlap cannot
    promise rows that appear arbitrarily late: that is a source limitation to document, not a
    gap to paper over by asking for more.
    """
    if overlap_seconds <= 0 and cursor.is_exact:
        return cursor
    return SyncCursor(
        updated_at=resolve_sync_query_start(cursor.updated_at, overlap_seconds), sys_id=None
    )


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
    "require_cursor",
    "require_watermark",
    "resolve_read_cursor",
    "resolve_sync_query_start",
    "set_cursor",
    "set_watermark",
]
