"""Batched database access for the timing projection.

Two queries per batch, never one per change. A 500-record sync page hitting
the database once per row would turn a fast page into a thousand round trips,
and the rebuild command would be unusable on a full table.
"""

from __future__ import annotations

from collections.abc import Iterable, Sequence
from typing import Any

from sqlalchemy import bindparam, select, update
from sqlalchemy.orm import Session

from app.models.change_analysis import ChangeStateHistory
from app.models.servicenow import ChangeRequest
from app.services.change_timing.types import (
    TIMING_COLUMNS,
    ChangeTimingInput,
    ChangeTimingResult,
    ObservedTransition,
)


def load_transitions(
    session: Session, change_sys_ids: Sequence[str]
) -> dict[str, list[ObservedTransition]]:
    """Ordered transition history for a batch of changes, in one query.

    Ordered in SQL by the same key the calculator uses, so the two cannot
    disagree about replay order.
    """
    if not change_sys_ids:
        return {}

    history = ChangeStateHistory.__table__
    rows = session.execute(
        select(
            history.c.change_sys_id,
            history.c.new_state,
            history.c.source_sys_updated_on,
            history.c.id,
        )
        .where(history.c.change_sys_id.in_(list(change_sys_ids)))
        .order_by(history.c.source_sys_updated_on.asc(), history.c.id.asc())
    ).all()

    grouped: dict[str, list[ObservedTransition]] = {}
    for change_sys_id, new_state, source_sys_updated_on, row_id in rows:
        grouped.setdefault(change_sys_id, []).append(
            ObservedTransition(
                new_state=new_state,
                source_sys_updated_on=source_sys_updated_on,
                row_id=row_id,
            )
        )
    return grouped


def load_inputs(
    session: Session, change_sys_ids: Sequence[str]
) -> tuple[list[ChangeTimingInput], dict[str, dict[str, Any]]]:
    """Load planned windows plus the currently stored derived values.

    The stored values come back in the same query because the caller needs
    them to decide whether an UPDATE is warranted at all.
    """
    if not change_sys_ids:
        return [], {}

    change = ChangeRequest.__table__
    columns = [change.c.sys_id, change.c.start_date, change.c.end_date] + [
        change.c[name] for name in TIMING_COLUMNS
    ]
    rows = (
        session.execute(select(*columns).where(change.c.sys_id.in_(list(change_sys_ids))))
        .mappings()
        .all()
    )
    if not rows:
        return [], {}

    transitions = load_transitions(session, [row["sys_id"] for row in rows])

    inputs = [
        ChangeTimingInput(
            change_sys_id=row["sys_id"],
            planned_start=row["start_date"],
            planned_end=row["end_date"],
            transitions=tuple(transitions.get(row["sys_id"], ())),
        )
        for row in rows
    ]
    stored = {row["sys_id"]: {name: row[name] for name in TIMING_COLUMNS} for row in rows}
    return inputs, stored


def differs(stored: dict[str, Any], result: ChangeTimingResult) -> bool:
    """Whether persisting this result would actually change anything.

    Comparing before writing is what makes the rebuild counters honest and
    keeps a re-run from rewriting every row it looked at.
    """
    computed = result.as_columns()
    return any(stored.get(name) != computed[name] for name in TIMING_COLUMNS)


def apply_timing(session: Session, updates: Iterable[tuple[str, ChangeTimingResult]]) -> int:
    """Write the derived columns for the given changes.

    Only the six timing columns are in the SET clause. Source columns and
    ``change_type_db`` are untouched, so a projection can never overwrite a
    ServiceNow fact or a Phase 07 classification.
    """
    payload = [
        {"b_sys_id": change_sys_id, **result.as_columns()} for change_sys_id, result in updates
    ]
    if not payload:
        return 0

    change = ChangeRequest.__table__
    statement = (
        update(change)
        .where(change.c.sys_id == bindparam("b_sys_id"))
        .values({name: bindparam(name) for name in TIMING_COLUMNS})
    )
    session.execute(statement, payload)
    return len(payload)


def iter_change_batches(
    session: Session, *, batch_size: int, after: str | None = None
) -> list[str]:
    """One keyset page of change ``sys_id`` values, ordered for stability.

    Keyset rather than OFFSET: a rebuild that runs while the sync is writing
    would otherwise skip or repeat rows as the offset shifted underneath it.
    """
    change = ChangeRequest.__table__
    statement = select(change.c.sys_id).order_by(change.c.sys_id.asc()).limit(batch_size)
    if after is not None:
        statement = statement.where(change.c.sys_id > after)
    return list(session.execute(statement).scalars().all())


__all__ = [
    "apply_timing",
    "differs",
    "iter_change_batches",
    "load_inputs",
    "load_transitions",
]
