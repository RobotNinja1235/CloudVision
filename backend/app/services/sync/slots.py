"""The hourly slot and its durable request budget.

A *slot* is one turn of the schedule, named by its start on a fixed grid: ``anchor + k * interval``,
in UTC. The anchor is written once (the first time a scheduler starts) and never moves, so "which
slot is this" is the same answer for every worker, every restart and every manual command, and the
next slot starts at the next grid point - not when the previous round happened to finish.

A table's request in a slot is **claimed before it is sent**: one row in
``servicenow_request_claims`` per *(instance, table, slot)* - the budget is the physical instance's
table, whoever asks - inserted with ``ON CONFLICT DO NOTHING``, so exactly one caller wins and every
other finds the row. That is what stops

* a second worker that starts after the first has finished,
* a start-up catch-up after a restart inside the same hour,
* a manual command run twice,

from asking ServiceNow for the same table again. A fresh random run id changes nothing: the budget
is the *slot*, not the run. A process that dies after claiming leaves ``attempting`` behind; in
strict mode that table is not asked again until the next slot, and the next round - which starts
from the position the table still holds - takes the whole gap. Whether the request had left is not
knowable after a crash, and guessing "no" would be a second request.

A table whose claim is refused is not an error: its window is covered by the round that holds the
claim (or by the next one). The service says so (``slot_claimed``) and moves on.

**A claim is a reservation, not a send.** The transport is where a request leaves, so the transport
is where the budget is enforced: :mod:`app.services.sync.dispatch_gate` flips the claim from
"claimed" to "dispatched" - atomically, as the request is about to leave - and refuses a request
for which no claim is waiting, or whose claim has already been dispatched. A claim written before
the instance was part of the key (``source_instance`` ``''``) binds its slot for whichever
instance asks.
"""

from __future__ import annotations

import math
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta

from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.orm import Session, sessionmaker
from sqlalchemy.sql.elements import ColumnElement

from app.core.logging import get_logger
from app.models.servicenow_plans import (
    CLAIM_ATTEMPTING,
    CLAIM_COMPLETED,
    CLAIM_FAILED,
    ServiceNowRequestClaim,
)
from app.models.sync import SyncState

logger = get_logger(__name__)

#: Where the grid's anchor is kept: a row of ``sync_state``, so it survives restarts and is shared
#: by every process that reads the same database.
SCHEDULE_SOURCE = "servicenow_schedule"
ANCHOR_TABLE = "anchor"

SLOT_CLAIMED = "slot_claimed"


@dataclass(frozen=True)
class Slot:
    start: datetime
    end: datetime

    def __contains__(self, moment: datetime) -> bool:
        return self.start <= moment < self.end


def slot_of(moment: datetime, anchor: datetime, interval: timedelta) -> Slot:
    """The slot a moment falls in, on the grid ``anchor + k * interval`` (any integer ``k``)."""
    if moment.tzinfo is None or anchor.tzinfo is None:
        raise ValueError("slots are computed on timezone-aware times")
    if interval <= timedelta(0):
        raise ValueError("the interval must be positive")
    steps = math.floor((moment - anchor) / interval)
    start = anchor + steps * interval
    return Slot(start=start, end=start + interval)


def next_slot_start(moment: datetime, anchor: datetime, interval: timedelta) -> datetime:
    """The first grid point strictly after ``moment``."""
    return slot_of(moment, anchor, interval).end


def read_anchor(session: Session) -> datetime | None:
    row = session.execute(
        select(SyncState).where(
            SyncState.source_name == SCHEDULE_SOURCE, SyncState.source_table == ANCHOR_TABLE
        )
    ).scalar_one_or_none()
    return row.last_successful_watermark if row else None


def ensure_anchor(session_factory: sessionmaker[Session], now: datetime) -> datetime:
    """The grid's anchor, written the first time and returned unchanged ever after."""
    with session_factory() as session, session.begin():
        statement = pg_insert(SyncState).values(
            source_name=SCHEDULE_SOURCE,
            source_table=ANCHOR_TABLE,
            last_successful_watermark=now.astimezone(UTC).replace(microsecond=0),
        )
        session.execute(
            statement.on_conflict_do_nothing(constraint="uq_sync_state_source"),
        )
    with session_factory() as session:
        anchor = read_anchor(session)
    assert anchor is not None
    return anchor


@dataclass(frozen=True)
class Claim:
    granted: bool
    slot: Slot
    #: When refused: the state the earlier claim is in (``attempting``, ``completed``, ``failed``).
    existing_state: str | None = None


class SlotBudget:
    """The durable budget of one instance's tables, per slot."""

    def __init__(
        self,
        session_factory: sessionmaker[Session],
        *,
        interval_seconds: int,
        source_name: str = "servicenow",
        source_instance: str = "",
        clock: Callable[[], datetime] = lambda: datetime.now(UTC),
    ) -> None:
        self._session_factory = session_factory
        self._interval = timedelta(seconds=interval_seconds)
        #: Who claims: attribution only. The budget is the instance's table.
        self._source = source_name
        #: The physical instance (its host) the claims are for.
        self._instance = source_instance
        self._clock = clock
        self._anchor: datetime | None = None

    @property
    def interval(self) -> timedelta:
        return self._interval

    @property
    def source_instance(self) -> str:
        return self._instance

    def _key(self, table: str, slot: Slot) -> tuple[ColumnElement[bool], ...]:
        """The row of this instance's claim for ``table`` in ``slot``."""
        c = ServiceNowRequestClaim
        return (
            c.source_instance == self._instance,
            c.source_table == table,
            c.slot_start == slot.start,
        )

    def _earlier_claim(self, session: Session, table: str, slot: Slot) -> str | None:
        """The state of a claim written before the instance was part of the key, if any."""
        if not self._instance:
            return None
        c = ServiceNowRequestClaim
        return session.execute(
            select(c.state).where(
                c.source_instance == "", c.source_table == table, c.slot_start == slot.start
            )
        ).scalar_one_or_none()

    def anchor(self) -> datetime:
        if self._anchor is None:
            self._anchor = ensure_anchor(self._session_factory, self._clock())
        return self._anchor

    def current_slot(self, now: datetime | None = None) -> Slot:
        return slot_of(now or self._clock(), self.anchor(), self._interval)

    def claim(
        self, table: str, *, run_id: int | None = None, source_name: str | None = None
    ) -> Claim:
        """Claim ``table``'s request in the current slot. Exactly one caller is granted it."""
        slot = self.current_slot()
        name = source_name or self._source
        with self._session_factory() as session, session.begin():
            earlier = self._earlier_claim(session, table, slot)
            if earlier is not None:
                existing: str | None = earlier
            else:
                statement = pg_insert(ServiceNowRequestClaim).values(
                    source_instance=self._instance,
                    source_name=name,
                    source_table=table,
                    slot_start=slot.start,
                    run_id=run_id,
                    state=CLAIM_ATTEMPTING,
                )
                inserted = session.execute(
                    statement.on_conflict_do_nothing(
                        index_elements=["source_instance", "source_table", "slot_start"]
                    ).returning(ServiceNowRequestClaim.source_table)
                ).first()
                if inserted is not None:
                    return Claim(granted=True, slot=slot)
                existing = session.execute(
                    select(ServiceNowRequestClaim.state).where(*self._key(table, slot))
                ).scalar_one_or_none()
        logger.info(
            "servicenow_slot_already_claimed",
            extra={
                "component": "servicenow_slots",
                "sn_table": table,
                "slot_start": slot.start.isoformat(),
                "claim_state": existing,
            },
        )
        return Claim(granted=False, slot=slot, existing_state=existing)

    def is_claimed(self, table: str, *, source_name: str | None = None) -> bool:
        """Whether the current slot already holds a claim for ``table`` (nothing is claimed).

        ``source_name`` is accepted for the callers that name their consumer; it changes nothing -
        the claim belongs to the instance's table, whoever made it.
        """
        slot = self.current_slot()
        with self._session_factory() as session:
            if self._earlier_claim(session, table, slot) is not None:
                return True
            return (
                session.execute(
                    select(ServiceNowRequestClaim.state).where(*self._key(table, slot))
                ).first()
                is not None
            )

    def finish(
        self,
        table: str,
        state: str,
        *,
        slot: Slot,
        run_id: int | None = None,
        note: str | None = None,
        source_name: str | None = None,
    ) -> None:
        """Record how the claimed request ended. The claim itself stays: the budget is spent."""
        if state not in (CLAIM_COMPLETED, CLAIM_FAILED):
            raise ValueError(f"a claim ends as completed or failed, not {state!r}")
        with self._session_factory() as session, session.begin():
            row = session.execute(
                select(ServiceNowRequestClaim).where(*self._key(table, slot))
            ).scalar_one_or_none()
            if row is None:
                return
            row.state = state
            row.finished_at = self._clock()
            if run_id is not None:
                row.run_id = run_id
            if note:
                row.note = note[:200]


__all__ = [
    "ANCHOR_TABLE",
    "SCHEDULE_SOURCE",
    "SLOT_CLAIMED",
    "Claim",
    "Slot",
    "SlotBudget",
    "ensure_anchor",
    "next_slot_start",
    "read_anchor",
    "slot_of",
]
