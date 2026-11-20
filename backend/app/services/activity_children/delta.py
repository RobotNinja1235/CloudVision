"""Keeping the activities' related rows current from the ONE read each table gets per slot.

**Why this exists.** The refresh (:mod:`.refresh`) answers "what does ServiceNow say about *these
activities* now?" by asking each related table for them again. After the detection has already read
the same table in the same slot, that is a second request to a table the hourly budget has already
spent - measured: an idle slot sends 13 requests, a slot in which 129 child rows changed sent 20
(every ``u_*`` table and ``sys_attachment`` twice). The budget is "one request per table per slot",
so a changed row must be learned from the request the detection already makes.

**How.** In the strict single-request mode the detection streams ask for the *approved columns* of
the rows that changed, not just their identity (:func:`section_fields`), and this module applies
them (:func:`apply_rows`) in the very transaction that moves the stream's cursor: the rows and the
position land together or not at all. Nothing is marked "waiting" and nothing is read again.

What a delta can and cannot say, honestly:

* a row that changed (or is new, or moved to another activity) is current;
* a row the source **deleted** is not noticed - no deletion is synchronised, by the owner's rule;
  the nightly inventory that would find them is off by default;
* the **first look** at an activity - everything it held before the streams started - is not a
  delta: it is the explicit, unbudgeted catch-up (``activity_children_sync --cycle``). An activity
  *created after the streams started* has every child row in the delta (a child is stamped after
  its parent exists), so once every stream has read through the cycle it is published
  (:func:`publish_new_activities`); an older one stays unpublished until that catch-up, and the
  status says how many there are.

Rows are kept for an activity the mirror does not hold yet: ``activity_child_rows`` has no foreign
key to the mirror, so a child that arrives before its parent is not lost.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.orm import Session

from app.models.activity_children import ActivityChildRow, ActivityChildState
from app.models.servicenow import ChangeRequest
from app.models.sync import SyncState
from app.services.activity_children import streams
from app.services.activity_children.mapping import SOURCE_NAME, SectionMapping
from app.services.activity_coordination import related

#: ``sync_state.source_table`` of the row that says when the detection streams started running.
STREAMS_STARTED = "__streams_started__"


def section_fields(mapping: SectionMapping) -> list[str]:
    """What a strict detection asks of a related table: identity, clocks, parent, approved columns.

    The same list the refresh reads (:func:`.streams.read_table_rows`), so a row applied from the
    delta is exactly the row a refresh would have stored.
    """
    parent = mapping.parent_field
    if parent is None:  # pragma: no cover - only readable mappings are asked
        raise ValueError("a table without a parent column is never read")
    return list(
        dict.fromkeys(["sys_id", "sys_created_on", "sys_updated_on", parent, *mapping.column_map()])
    )


@dataclass
class Applied:
    """What applying one page of changed rows did to the copy."""

    rows: int = 0
    inserted: int = 0
    updated: int = 0
    moved: int = 0
    #: Rows older than what the copy already holds (a replay): left as they were.
    stale: int = 0
    #: Rows with no parent value: they belong to no activity.
    orphans: int = 0
    activities: set[str] = field(default_factory=set)


def apply_rows(
    session: Session,
    mapping: SectionMapping,
    section_key: str,
    rows: Sequence[Mapping[str, Any]],
    *,
    now: datetime,
) -> Applied:
    """Store the rows of one related table that the source says changed. Nothing is committed.

    A row is keyed by ``(table, sys_id)``: new ones are added, known ones are updated in place -
    including one that moved to another activity, which the old activity simply stops having - and
    a row older than the stored one is ignored. ``missing_at`` is cleared: a row the source returns
    is not missing.
    """
    parent_field = mapping.parent_field or ""
    names = list(mapping.column_map())
    applied = Applied()
    incoming: dict[str, tuple[str, Mapping[str, Any]]] = {}
    for row in rows:
        identity = related.identity(row.get("sys_id"))
        activity = related.identity(row.get(parent_field))
        if not identity:
            continue
        if not activity:
            applied.orphans += 1
            continue
        incoming[identity] = (activity, row)
    if not incoming:
        return applied

    stored = {
        prior.sys_id: prior
        for prior in session.execute(
            select(ActivityChildRow).where(
                ActivityChildRow.source_table == mapping.table,
                ActivityChildRow.sys_id.in_(list(incoming)),
            )
        )
        .scalars()
        .all()
    }
    for identity, (activity, row) in incoming.items():
        updated_at = streams.instant(related.identity(row.get("sys_updated_on")))
        created_at = streams.instant(related.identity(row.get("sys_created_on")))
        values = {name: row.get(name) for name in names}
        prior = stored.get(identity)
        applied.rows += 1
        applied.activities.add(activity)
        if prior is None:
            session.add(
                ActivityChildRow(
                    source_table=mapping.table,
                    sys_id=identity,
                    section_key=section_key,
                    activity_sys_id=activity,
                    values=values,
                    source_created_at=created_at,
                    source_updated_at=updated_at,
                    collected_at=now,
                    mapping_version=mapping.mapping_version,
                )
            )
            applied.inserted += 1
            continue
        if (
            prior.source_updated_at is not None
            and updated_at is not None
            and updated_at < prior.source_updated_at
        ):
            applied.stale += 1
            continue
        if prior.activity_sys_id != activity:
            applied.moved += 1
            applied.activities.add(prior.activity_sys_id)
        prior.section_key = section_key
        prior.activity_sys_id = activity
        prior.values = values
        prior.source_created_at = created_at
        prior.source_updated_at = updated_at
        prior.collected_at = now
        prior.mapping_version = mapping.mapping_version
        prior.missing_at = None
        applied.updated += 1
    return applied


# --- when the streams started, and which activities are therefore complete by construction -------


def streams_started_at(session: Session) -> datetime | None:
    """When the detection streams began to run, or None if nothing has said so yet."""
    return session.execute(
        select(SyncState.last_successful_watermark).where(
            SyncState.source_name == SOURCE_NAME, SyncState.source_table == STREAMS_STARTED
        )
    ).scalar_one_or_none()


def remember_streams_started(
    session: Session, moment: datetime, *, only_if_absent: bool = False
) -> None:
    """Say that every stream has been running since ``moment``.

    A stream that starts later than the others - a section added after the first cycle - moves the
    moment forward: the rule "an activity created after the streams started has its children in the
    delta" holds only from when the *last* of them began. ``only_if_absent`` writes the moment only
    when nothing has been said (the conservative way to start from streams that already exist).
    """
    statement = pg_insert(SyncState).values(
        source_name=SOURCE_NAME, source_table=STREAMS_STARTED, last_successful_watermark=moment
    )
    if only_if_absent:
        session.execute(statement.on_conflict_do_nothing(constraint="uq_sync_state_source"))
        return
    session.execute(
        statement.on_conflict_do_update(
            constraint="uq_sync_state_source",
            set_={
                "last_successful_watermark": func.greatest(
                    SyncState.last_successful_watermark,
                    statement.excluded.last_successful_watermark,
                )
            },
        )
    )


def publish_new_activities(
    session: Session, *, started_at: datetime, now: datetime, mapping_version: int
) -> int:
    """Publish the activities that were created after the streams started and are not yet.

    Every child row of such an activity was stamped after the activity existed, hence after the
    streams were already walking, hence it is in the delta that has been applied. Called only when
    every readable stream has read through this cycle. Returns how many were published.
    """
    waiting = (
        select(ChangeRequest.sys_id)
        .outerjoin(ActivityChildState, ActivityChildState.activity_sys_id == ChangeRequest.sys_id)
        .where(
            ChangeRequest.sys_created_on >= started_at,
            (ActivityChildState.activity_sys_id.is_(None))
            | (ActivityChildState.synced_at.is_(None)),
        )
    )
    ids = [str(value) for value in session.execute(waiting).scalars()]
    if not ids:
        return 0
    statement = pg_insert(ActivityChildState).values(
        [
            {
                "activity_sys_id": sys_id,
                "synced_at": now,
                "attempted_at": now,
                "mapping_version": mapping_version,
                "failure_count": 0,
                "dirty_since": None,
            }
            for sys_id in ids
        ]
    )
    session.execute(
        statement.on_conflict_do_update(
            index_elements=[ActivityChildState.activity_sys_id],
            set_={
                "synced_at": statement.excluded.synced_at,
                "attempted_at": statement.excluded.attempted_at,
                "mapping_version": statement.excluded.mapping_version,
                "failure_count": 0,
                "dirty_since": None,
            },
        )
    )
    return len(ids)


def activities_of(applied: Iterable[Applied]) -> set[str]:
    """Every activity any of these applications touched (a moved row touches both)."""
    touched: set[str] = set()
    for item in applied:
        touched |= item.activities
    return touched


__all__ = [
    "STREAMS_STARTED",
    "Applied",
    "activities_of",
    "apply_rows",
    "publish_new_activities",
    "remember_streams_started",
    "section_fields",
    "streams_started_at",
]
