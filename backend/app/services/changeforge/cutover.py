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

from sqlalchemy import Engine, inspect, select
from sqlalchemy.orm import Session

from app.core.logging import get_logger
from app.models import CHANGE_DERIVED_COLUMNS
from app.models.change_analysis import CHANGE_TYPE_SEED, ChangeTypeValue
from app.models.changeforge import (
    CUTOVER_COMPLETED,
    CUTOVER_IN_PROGRESS,
    CUTOVER_NOT_STARTED,
    CUTOVER_SINGLETON_ID,
    CUTOVER_STAGES,
    ChangeForgeCutover,
)
from app.models.servicenow import CHANGE_TABLE
from app.services.servicenow.datasets import CHANGE_SOURCE_CONTRACT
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


#: Physical columns the amendment removed from Change. Their continued
#: presence means ``0013``/``0014`` have not been applied, whatever anything
#: else claims.
RETIRED_CHANGE_COLUMNS: frozenset[str] = frozenset(
    {
        "work_start",
        "work_end",
        "active",
        "assigned_to",
        "company",
        "calendar_duration",
        "close_notes",
        "implementation_plan",
        # Retired by the source realignment. Both still exist on the
        # ServiceNow table; neither is an authority for CloudVision, and
        # finding either here means 0015 has not been applied.
        "state",
        "type",
    }
)

#: The derived columns the amended Change carries. Taken from the model layer's
#: existing declaration rather than restated, so the schema check and the
#: mirror cannot disagree about what "derived" means.
CANONICAL_DERIVED_COLUMNS: frozenset[str] = frozenset(CHANGE_DERIVED_COLUMNS)

#: Change columns that must be unbounded text, per migration ``0016``.
#:
#: They hold ServiceNow reference *display values* - "Database San Diego",
#: "SAP Financial Accounting" - and were ``VARCHAR(32)``, the width of the
#: ``sys_id`` they no longer store. A schema that still bounds them is not
#: ready: the cutover's authoritative import would fail on the first team name
#: longer than the bound, in the middle of a maintenance window, holding the
#: global lock.
#:
#: The other three mirrors keep ``VARCHAR(32)`` for their reference columns and
#: are not checked here - for them the bound is correct and is doing real work.
CHANGE_DISPLAY_TEXT_COLUMNS: tuple[str, ...] = ("assignment_group", "business_service")


def schema_problems(session: Session) -> list[str]:
    """Why this database is not ChangeForge-ready, or an empty list.

    Read from the **live database**, through the inspector, rather than from
    the ORM. The mapper is generated from this repository's own code, so
    asking it whether the columns exist only proves the code is self-consistent
    - it would answer yes against a database that had never been migrated. The
    question worth asking is about the thing the destructive stages are about
    to write to.

    Alembic is not run here. Migration is an external prerequisite, and this
    stage says the cutover *checked* that it happened, which is a claim the
    cutover is entitled to make and one every later stage depends on.

    Types as well as names. The check originally asked only whether the columns
    existed, which a database at ``0015`` answers yes to - and that database
    would still reject any team name over 32 characters, halfway through a
    maintenance window with the global lock held. "The column is there" and
    "the column can hold what we are about to write" are different questions.
    """
    problems: list[str] = []
    inspector = inspect(session.get_bind())

    if not inspector.has_table(CHANGE_TABLE):
        return [f"table {CHANGE_TABLE} does not exist; apply the migrations first"]

    columns = {column["name"] for column in inspector.get_columns(CHANGE_TABLE)}

    # `attributes` is the registry's open-ended column (the added form fields), not a source fact.
    source = {name for name in columns if not name.startswith("db_") and name != "attributes"}
    if source != set(CHANGE_SOURCE_CONTRACT):
        unexpected = sorted(source - set(CHANGE_SOURCE_CONTRACT))
        missing = sorted(set(CHANGE_SOURCE_CONTRACT) - source)
        problems.append(
            f"{CHANGE_TABLE} source columns are not the accepted thirteen "
            f"(unexpected={unexpected}, missing={missing})"
        )

    derived_missing = sorted(CANONICAL_DERIVED_COLUMNS - columns)
    if derived_missing:
        problems.append(f"{CHANGE_TABLE} is missing derived columns {derived_missing}")

    still_there = sorted(RETIRED_CHANGE_COLUMNS & columns)
    if still_there:
        problems.append(f"{CHANGE_TABLE} still carries retired columns {still_there}")

    # Presence is not readiness. A database at 0015 has every column this check
    # asked about before, and would still reject a display name of ordinary
    # length - so the *type* is part of what "prepared" means.
    by_name = {column["name"]: column for column in inspector.get_columns(CHANGE_TABLE)}
    for name in CHANGE_DISPLAY_TEXT_COLUMNS:
        column = by_name.get(name)
        if column is None:
            continue  # already reported as a missing source column above
        bound = getattr(column["type"], "length", None)
        if bound is not None:
            problems.append(
                f"{CHANGE_TABLE}.{name} is bounded at {bound} characters and must be "
                "unbounded text: it stores a ServiceNow display name, not a sys_id. "
                "Apply migration 0016."
            )

    expected_types = {key for key, _en, _he, _order in CHANGE_TYPE_SEED}
    active_types = set(
        session.execute(
            select(ChangeTypeValue.key).where(ChangeTypeValue.active.is_(True))
        ).scalars()
    )
    if active_types != expected_types:
        problems.append(
            "the active change_type taxonomy is not the seven ChangeForge values "
            f"(unexpected={sorted(active_types - expected_types)}, "
            f"missing={sorted(expected_types - active_types)})"
        )

    return problems


def missing_required_stages(row: ChangeForgeCutover) -> list[str]:
    """Declared stages this cutover has not durably recorded.

    Reads :data:`CUTOVER_STAGES` directly. A second copy of the list here is
    how a required stage becomes an optional one without anybody deciding to
    make it optional.
    """
    done = completed_stages(row)
    return [stage for stage in CUTOVER_STAGES if stage not in done]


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
    """Mark the cutover complete. Only after every declared stage has landed.

    The stage check lives here rather than in the CLI because ``COMPLETED`` is
    the claim the rest of the system reads: :func:`writes_permitted` unfences
    the scheduler on it and the classifier stops rejecting on it. Enforcing the
    requirement in the caller would make the guarantee true only for callers
    that remembered, and a second entry point that forgot would write a
    ``COMPLETED`` row asserting work that never ran - indistinguishable
    afterwards from one that did.
    """
    row = load_state(session)
    if row.state != CUTOVER_IN_PROGRESS:
        raise CutoverStateError(
            f"Cannot complete a cutover in state {row.state!r}; expected {CUTOVER_IN_PROGRESS}."
        )
    missing = missing_required_stages(row)
    if missing:
        raise CutoverStateError(
            "Cannot complete the ChangeForge cutover: required stage(s) never "
            f"recorded: {', '.join(missing)}. COMPLETED means every declared stage "
            "succeeded, so the cutover stays IN_PROGRESS and can be resumed."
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
    "CANONICAL_DERIVED_COLUMNS",
    "CHANGE_DISPLAY_TEXT_COLUMNS",
    "RETIRED_CHANGE_COLUMNS",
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
    "missing_required_stages",
    "record_stage",
    "schema_problems",
    "stage_done",
    "utc_now",
    "window_of",
    "writes_permitted",
]
