"""Who may read a ServiceNow instance for this database, and from which slot on (brief #2, 32.4).

The hourly budget is per *physical instance*: one request per table per slot, however many
databases or schedulers want it. A new database starts with an empty ledger, and an empty ledger is
not evidence that the slot's request was not already spent by the reader of another database on the
same instance. Two independent schedulers that each think they are within "one GET per hour" are two
GETs per hour.

So a database that **requires a handoff** (``SERVICENOW_HANDOFF_REQUIRED=true``, set for a new
installation) reads nothing - not at start-up, not by hand - until an operator has declared, once:

* **who the previous reader was** and **when it stopped** (a statement, kept with the row);
* **from which slot boundary** this database's readers are the only ones (``not_before``, which must
  be a boundary of the hourly grid, at or after the moment the previous reader stopped);
* **the grid** (``anchor`` and interval) the boundary was checked on, so this database's slots are
  the very slots the previous reader used and a slot cannot be used twice.

The coverage state is not copied: the new database loads its own baselines and has its own cursors.
Only *admission* (may we ask now) is handed over, and it is handed over by a recorded act.

:func:`verdict` is what the dispatch gate asks for every request.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, datetime, timedelta

from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.orm import Session, sessionmaker

from app.models.servicenow_handoff import ServiceNowHandoff
from app.models.sync import SyncState
from app.services.sync.slots import ANCHOR_TABLE, SCHEDULE_SOURCE, read_anchor

STATE_MISSING = "missing"
STATE_PENDING = "pending"
STATE_OPEN = "open"


class HandoffError(ValueError):
    """The declaration is not one that makes a slot safe."""


@dataclass(frozen=True)
class Verdict:
    state: str
    not_before: datetime | None = None
    previous_reader: str | None = None


def _utc(moment: datetime) -> datetime:
    if moment.tzinfo is None:
        raise HandoffError("a handoff time needs a timezone")
    return moment.astimezone(UTC)


def verdict(session_factory: sessionmaker[Session], instance: str, now: datetime) -> Verdict:
    """Whether this database's readers may ask ``instance`` at ``now``."""
    with session_factory() as session:
        row = session.execute(
            select(ServiceNowHandoff).where(ServiceNowHandoff.source_instance == instance)
        ).scalar_one_or_none()
    if row is None:
        return Verdict(STATE_MISSING)
    if now < row.not_before:
        return Verdict(STATE_PENDING, row.not_before, row.previous_reader)
    return Verdict(STATE_OPEN, row.not_before, row.previous_reader)


def declare(
    session_factory: sessionmaker[Session],
    *,
    instance: str,
    not_before: datetime,
    previous_reader: str,
    previous_reader_stopped_at: datetime,
    interval: timedelta,
    grid_anchor: datetime | None = None,
    note: str | None = None,
    now: datetime | None = None,
) -> ServiceNowHandoff:
    """Record the handoff. Refused unless it makes the slot safe; never changes an earlier one.

    ``grid_anchor`` is the shared grid's anchor: written as this database's anchor when it has none
    (so its slots are the previous reader's slots), and required to equal the one it already has.
    """
    now = _utc(now or datetime.now(UTC))
    not_before = _utc(not_before)
    stopped = _utc(previous_reader_stopped_at)
    if not instance:
        raise HandoffError("no ServiceNow instance is configured")
    if not previous_reader.strip():
        raise HandoffError("say who the previous reader was")
    if stopped > now:
        raise HandoffError("the previous reader cannot have stopped in the future")
    if stopped > not_before:
        raise HandoffError(
            "the boundary must be at or after the moment the previous reader stopped"
        )
    with session_factory() as session, session.begin():
        existing = session.execute(
            select(ServiceNowHandoff).where(ServiceNowHandoff.source_instance == instance)
        ).scalar_one_or_none()
        if existing is not None:
            raise HandoffError(
                f"a handoff for {instance} is already declared (from "
                f"{existing.not_before.isoformat()}); it is never edited"
            )
        anchor = read_anchor(session)
        if anchor is None:
            if grid_anchor is None:
                raise HandoffError(
                    "this database has no slot grid yet: pass the previous reader's grid anchor"
                )
            anchor = _utc(grid_anchor).replace(microsecond=0)
            session.execute(
                pg_insert(SyncState)
                .values(
                    source_name=SCHEDULE_SOURCE,
                    source_table=ANCHOR_TABLE,
                    last_successful_watermark=anchor,
                )
                .on_conflict_do_nothing(constraint="uq_sync_state_source")
            )
        elif grid_anchor is not None and _utc(grid_anchor).replace(microsecond=0) != anchor:
            raise HandoffError("this database already has a different slot grid anchor")
        if (not_before - anchor) % interval != timedelta(0):
            raise HandoffError(
                f"{not_before.isoformat()} is not a boundary of the hourly grid "
                f"(anchor {anchor.isoformat()}, every {int(interval.total_seconds())} s)"
            )
        row = ServiceNowHandoff(
            source_instance=instance,
            not_before=not_before,
            grid_anchor=anchor,
            interval_seconds=int(interval.total_seconds()),
            previous_reader=previous_reader.strip(),
            previous_reader_stopped_at=stopped,
            note=note,
        )
        session.add(row)
        session.flush()
        session.expunge(row)
    return row


def next_boundary(anchor: datetime, interval: timedelta, after: datetime) -> datetime:
    """The first grid boundary strictly after ``after``."""
    steps = (_utc(after) - _utc(anchor)) // interval + 1
    return _utc(anchor) + steps * interval
