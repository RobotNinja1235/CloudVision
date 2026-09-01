"""Controlled maintenance cutover.

The cutover is destructive, so it is a maintenance operation rather than a job
that happens to run. While it is ``IN_PROGRESS`` no normal ServiceNow
synchronisation and no Change classification write may occur.

Two fences, because one is not enough:

``the global advisory lock``
    ``SERVICENOW_SYNC_LOCK_KEY`` - the same coordination authority normal sync
    uses, never a private lock. It is non-blocking, so contention means *stop
    and retry later*, never break a running cycle.

``the persisted maintenance state``
    The lock dies with the session; the state does not. That asymmetry is the
    whole design: a crashed cutover releases the lock so nothing is blocked
    forever, and leaves ``IN_PROGRESS`` behind so nothing resumes as though it
    had finished.

The trap worth naming: ``app/jobs/classify_changes.py`` takes the same lock
*helper* with a different key, so holding the sync lock does **not** fence the
classifier. Draining it is best-effort and cannot be relied on either. The real
fence is the acceptance transaction in :mod:`app.services.changeforge.
classification`, which rejects any result whose eligibility, text hash or
fingerprint is no longer current - a pre-cutover job fails all three after
demotion, so it is rejected deterministically rather than by timing.

Transaction boundaries are equally deliberate. The lock and the maintenance
state are held at session scope for the whole cutover; each *stage* runs in its
own short transaction. One transaction spanning migration, synchronisation,
inference and embedding would block autovacuum, hold locks across an embedding
run, and lose everything on a single failure.
"""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta

from sqlalchemy import Engine, select
from sqlalchemy.orm import Session

from app.core.logging import get_logger
from app.models.changeforge import (
    CUTOVER_COMPLETED,
    CUTOVER_IN_PROGRESS,
    CUTOVER_NOT_STARTED,
    CUTOVER_SINGLETON_ID,
    ChangeForgeCutover,
)
from app.services.sync.locking import SERVICENOW_SYNC_LOCK_KEY, servicenow_sync_lock

logger = get_logger(__name__)

#: The baseline is exactly one year of Change history, selected by
#: ``sys_created_on``. 365 days rather than a calendar year: the boundary has
#: to be reproducible in a test and identical on both sides of a leap day.
BASELINE_WINDOW = timedelta(days=365)

_STAGES_KEY = "stages"


class CutoverError(RuntimeError):
    """The cutover cannot proceed, and guessing would be worse than stopping."""


class CutoverContentionError(CutoverError):
    """Another ServiceNow cycle owns the coordination lock.

    Not a failure of the cutover - a reason to retry later. Breaking a running
    cycle to take the lock would corrupt exactly the population being cut over.
    """


class CutoverStateError(CutoverError):
    """The persisted maintenance state forbids what was requested."""


def utc_now() -> datetime:
    return datetime.now(tz=UTC)


@dataclass(frozen=True)
class CutoverWindow:
    """The frozen baseline boundary. Fixed at entry, never sliding."""

    cutover_at: datetime
    baseline_cutoff_at: datetime


def load_state(session: Session) -> ChangeForgeCutover:
    """Read the singleton row, creating it as ``NOT_STARTED`` if absent."""
    row = session.get(ChangeForgeCutover, CUTOVER_SINGLETON_ID)
    if row is None:
        row = ChangeForgeCutover(id=CUTOVER_SINGLETON_ID, state=CUTOVER_NOT_STARTED, extra={})
        session.add(row)
        session.flush()
    return row


def current_state(session: Session) -> str:
    """The maintenance state, without creating a row to find out."""
    value = session.execute(
        select(ChangeForgeCutover.state).where(ChangeForgeCutover.id == CUTOVER_SINGLETON_ID)
    ).scalar_one_or_none()
    return value or CUTOVER_NOT_STARTED


def writes_permitted(session: Session) -> bool:
    """Whether normal synchronisation and classification writes may proceed.

    ``NOT_STARTED`` permits them because ChangeForge has not begun and the
    system is still running its pre-amendment contract; ``COMPLETED`` permits
    them because it is over. Only the window between the two is fenced.
    """
    return current_state(session) != CUTOVER_IN_PROGRESS


def completed_stages(row: ChangeForgeCutover) -> dict[str, str]:
    return dict((row.extra or {}).get(_STAGES_KEY) or {})


def stage_done(row: ChangeForgeCutover, stage: str) -> bool:
    return stage in completed_stages(row)


def record_stage(session: Session, stage: str, **counters: object) -> None:
    """Durably mark one stage complete, in its own short transaction.

    The caller commits. Recording a stage inside the same transaction as the
    work it describes is what makes a resume safe: either both landed or
    neither did, so the stage list can never claim work that was rolled back.
    """
    row = load_state(session)
    extra = dict(row.extra or {})
    stages = dict(extra.get(_STAGES_KEY) or {})
    stages[stage] = utc_now().isoformat()
    extra[_STAGES_KEY] = stages
    if counters:
        results = dict(extra.get("results") or {})
        results[stage] = {key: value for key, value in counters.items()}
        extra["results"] = results
    row.extra = extra
    session.add(row)


def window_of(row: ChangeForgeCutover) -> CutoverWindow:
    """The frozen window, or raise if it was never persisted."""
    if row.cutover_at is None or row.baseline_cutoff_at is None:
        raise CutoverStateError(
            "The ChangeForge baseline window is not persisted. A cutover in progress "
            "must have frozen cutover_at and baseline_cutoff_at before any "
            "destructive step; refusing to invent a boundary."
        )
    return CutoverWindow(cutover_at=row.cutover_at, baseline_cutoff_at=row.baseline_cutoff_at)


def begin(session: Session, *, now: datetime | None = None) -> CutoverWindow:
    """Enter maintenance, freezing the window on the first entry only.

    A resume does **not** re-freeze: the window is the definition of the
    baseline, and moving it would let a Change that was legitimately removed
    re-enter, or push a retained one out.
    """
    row = load_state(session)
    if row.state == CUTOVER_COMPLETED:
        raise CutoverStateError(
            "The ChangeForge cutover is already COMPLETED. Re-running it would repeat "
            "one-time destructive stages; use a repair run instead."
        )

    if row.state == CUTOVER_NOT_STARTED:
        moment = now or utc_now()
        row.state = CUTOVER_IN_PROGRESS
        row.started_at = moment
        row.cutover_at = moment
        row.baseline_cutoff_at = moment - BASELINE_WINDOW
        session.add(row)
        session.flush()
        logger.info(
            "changeforge_cutover_started",
            extra={
                "component": "changeforge_cutover",
                "cutover_at": row.cutover_at.isoformat(),
                "baseline_cutoff_at": row.baseline_cutoff_at.isoformat(),
            },
        )
    else:
        logger.info(
            "changeforge_cutover_resumed",
            extra={
                "component": "changeforge_cutover",
                "completed_stages": sorted(completed_stages(row)),
            },
        )
    return window_of(row)


def complete(session: Session, *, now: datetime | None = None) -> None:
    """Mark the cutover complete. Only after every invariant has passed."""
    row = load_state(session)
    if row.state != CUTOVER_IN_PROGRESS:
        raise CutoverStateError(
            f"Cannot complete a cutover in state {row.state!r}; expected {CUTOVER_IN_PROGRESS}."
        )
    moment = now or utc_now()
    row.state = CUTOVER_COMPLETED
    row.completed_at = moment
    row.bootstrap_completed_at = moment
    session.add(row)
    logger.info(
        "changeforge_cutover_completed",
        extra={"component": "changeforge_cutover", "completed_at": moment.isoformat()},
    )


@contextmanager
def maintenance_lock(engine: Engine) -> Iterator[None]:
    """Hold the existing global ServiceNow coordination lock, or stop.

    Deliberately the *same* key normal synchronisation uses. A private lock
    would let a cycle and a cutover both believe they had exclusive access,
    which is the failure this is here to prevent.
    """
    with servicenow_sync_lock(engine, SERVICENOW_SYNC_LOCK_KEY) as acquired:
        if not acquired:
            raise CutoverContentionError(
                "A ServiceNow synchronisation cycle currently holds the global sync "
                "lock. The ChangeForge cutover will not start while another writer "
                "owns the coordination authority, and will not break a running cycle. "
                "Retry once the cycle finishes."
            )
        yield


__all__ = [
    "BASELINE_WINDOW",
    "CutoverContentionError",
    "CutoverError",
    "CutoverStateError",
    "CutoverWindow",
    "begin",
    "complete",
    "completed_stages",
    "current_state",
    "load_state",
    "maintenance_lock",
    "record_stage",
    "stage_done",
    "utc_now",
    "window_of",
    "writes_permitted",
]
