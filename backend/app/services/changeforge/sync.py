"""Applying the ChangeForge lifecycle inside one synchronisation page.

This is the seam between the generic sync engine and the Change-specific
amendment. The sync engine knows about pages, watermarks and publication; it
does not know what Implement means, and it should not have to.

Three things happen here, in this order and for good reasons:

1. **Baseline eligibility** is enforced before anything is written. A Change
   created before the fixed cutoff must not re-enter the population merely
   because someone touched it - the cutoff defines what CloudVision is
   measuring, and a sliding population would silently change every historical
   average.
2. **Derivation** runs inside the page transaction, so a Change's source facts
   and its derived values are never separately visible. Half a Change is worse
   than a stale one.
3. **Classification eligibility** is recorded in the same transaction, but the
   model is not called here at all. Inference belongs after the commit, where
   a slow or unreachable model costs freshness rather than correctness.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any

from sqlalchemy import select, update
from sqlalchemy.orm import Session

from app.core.logging import get_logger
from app.models.servicenow import ChangeRequest
from app.services.changeforge.classification import activate, text_hash
from app.services.changeforge.lifecycle import (
    ChangeDerived,
    ChangeSource,
    derive_change,
)

logger = get_logger(__name__)

#: The source columns the lifecycle engine compares. Read together in one
#: query per page, never one query per record.
LIFECYCLE_SOURCE_COLUMNS: tuple[str, ...] = (
    "sys_updated_on",
    "u_state",
    "start_date",
    "end_date",
    "u_duration",
    "short_description",
    "description",
)

DERIVED_COLUMNS: tuple[str, ...] = (
    "db_duration",
    "db_actual_start_date",
    "db_actual_end_date",
    "db_actual_duration",
    "db_actual_unused_percents",
    "db_actual_percents_exceeded",
    "db_delay_duration",
)


@dataclass
class ChangeForgeOutcome:
    """What one page's Change derivation did, for logging and for tests."""

    derived: int = 0
    entered_implement: int = 0
    entered_closed: int = 0
    left_closed: int = 0
    activated: int = 0
    #: Changes whose classifier input moved, and which therefore need
    #: inference after the commit.
    classification_targets: list[str] = field(default_factory=list)
    #: Changes rejected because they fall before the fixed baseline cutoff.
    out_of_baseline: list[str] = field(default_factory=list)


def _source_of(row: Any) -> ChangeSource:
    """Read a mapping or an ORM row into the engine's source view."""
    get = row.get if hasattr(row, "get") else (lambda key: getattr(row, key, None))
    return ChangeSource(
        sys_updated_on=get("sys_updated_on"),
        u_state=get("u_state"),
        start_date=get("start_date"),
        end_date=get("end_date"),
        u_duration=get("u_duration"),
        short_description=get("short_description"),
        description=get("description"),
    )


def _derived_of(row: Any) -> ChangeDerived:
    return ChangeDerived(
        db_duration=row["db_duration"],
        db_actual_start_date=row["db_actual_start_date"],
        db_actual_end_date=row["db_actual_end_date"],
        db_actual_duration=row["db_actual_duration"],
        db_actual_unused_percents=row["db_actual_unused_percents"],
        db_actual_percents_exceeded=row["db_actual_percents_exceeded"],
        db_delay_duration=row["db_delay_duration"],
    )


def load_change_state(
    session: Session, sys_ids: Sequence[str]
) -> dict[str, tuple[ChangeSource, ChangeDerived]]:
    """Read the persisted OLD source and derived values, in one query.

    The OLD source row is the amendment's comparison authority. It is read
    before the upsert overwrites it, which is the only moment it exists.
    """
    if not sys_ids:
        return {}
    table = ChangeRequest.__table__
    columns = [table.c.sys_id]
    columns += [table.c[name] for name in LIFECYCLE_SOURCE_COLUMNS]
    columns += [table.c[name] for name in DERIVED_COLUMNS]
    rows = session.execute(select(*columns).where(table.c.sys_id.in_(list(sys_ids)))).mappings()
    return {row["sys_id"]: (_source_of(row), _derived_of(row)) for row in rows}


def partition_baseline(
    rows: Sequence[dict[str, Any]],
    known_sys_ids: set[str],
    baseline_cutoff_at: datetime | None,
) -> tuple[list[dict[str, Any]], list[str]]:
    """Split incoming rows into insertable and out-of-baseline.

    Admission requires positive evidence: an unknown Change enters only when
    ``sys_created_on >= baseline_cutoff_at``. A missing creation timestamp is
    therefore a rejection, not a pass. It is tempting to read a NULL as "no
    evidence it is old", but the eligibility rule is a statement about what
    must be *proved* before a record joins a fixed population, and a row that
    cannot be placed on that axis has not been proved to belong.

    Note the deliberate asymmetry with the cutover cleanup, which *keeps* a
    NULL-creation row rather than deleting it. Both refuse to act without
    evidence; they differ because the risky action differs. Admitting an
    unplaceable row lets the population drift; deleting one destroys data over
    a missing field.

    Only *unknown* Changes are filtered. A Change already in the population
    stays there and keeps receiving updates: it was admitted under the fixed
    cutoff, and re-evaluating admission on every sync is how a population
    starts drifting. A Change created after cutover satisfies the cutoff
    naturally, so no special case is needed for it.

    With no persisted cutoff - before ChangeForge has been cut over - nothing
    is filtered, because there is no baseline to be outside of.
    """
    if baseline_cutoff_at is None:
        return list(rows), []

    admitted: list[dict[str, Any]] = []
    rejected: list[str] = []
    for row in rows:
        if row["sys_id"] in known_sys_ids:
            admitted.append(row)
            continue
        created = row.get("sys_created_on")
        if created is None or created < baseline_cutoff_at:
            rejected.append(row["sys_id"])
            continue
        admitted.append(row)
    return admitted, rejected


def apply_derivations(
    session: Session,
    rows: Sequence[dict[str, Any]],
    previous: dict[str, tuple[ChangeSource, ChangeDerived]],
    *,
    fingerprint: str,
) -> ChangeForgeOutcome:
    """Derive and persist ``db_*`` for every accepted Change on this page.

    Called after the source upsert and inside the same transaction, so the
    source facts the derivation read are exactly the ones that will be
    committed alongside its results.
    """
    outcome = ChangeForgeOutcome()
    table = ChangeRequest.__table__

    for row in rows:
        sys_id = row["sys_id"]
        stored = previous.get(sys_id)
        old_source, old_derived = stored if stored else (None, ChangeDerived())
        new_source = _source_of(row)

        result = derive_change(old_source, old_derived, new_source)
        if not result.flags.any_changed:
            continue

        session.execute(
            update(table).where(table.c.sys_id == sys_id).values(**result.derived.as_columns())
        )
        outcome.derived += 1
        outcome.entered_implement += int(result.entered_implement)
        outcome.entered_closed += int(result.entered_closed)
        outcome.left_closed += int(result.left_closed)

        # Eligibility, and only eligibility. A new live Change becomes eligible
        # on insert; a retained baseline Change becomes eligible the first time
        # its classifier input actually moves. Neither a fingerprint change nor
        # a restart may activate a row that was never live.
        if result.flags.is_insert or result.flags.text_changed:
            if activate(
                session,
                sys_id,
                short_description=new_source.short_description,
                description=new_source.description,
                fingerprint=fingerprint,
            ):
                outcome.activated += 1
            outcome.classification_targets.append(sys_id)

    return outcome


def pending_job_inputs(
    session: Session, sys_ids: Sequence[str]
) -> dict[str, tuple[str, str | None, str | None]]:
    """Text hash and classifier input for each Change awaiting inference.

    Read after the commit, so the hash a job carries is the hash of the text
    that is actually stored - which is what the acceptance transaction will
    re-verify it against.
    """
    if not sys_ids:
        return {}
    table = ChangeRequest.__table__
    rows = session.execute(
        select(table.c.sys_id, table.c.short_description, table.c.description).where(
            table.c.sys_id.in_(list(sys_ids))
        )
    ).mappings()
    return {
        row["sys_id"]: (
            text_hash(row["short_description"], row["description"]),
            row["short_description"],
            row["description"],
        )
        for row in rows
    }


__all__ = [
    "DERIVED_COLUMNS",
    "LIFECYCLE_SOURCE_COLUMNS",
    "ChangeForgeOutcome",
    "apply_derivations",
    "load_change_state",
    "partition_baseline",
    "pending_job_inputs",
]
