"""The destructive halves of the cutover: population cleanup and reset.

Everything here removes or nulls data, so everything here runs only inside the
maintenance window, in its own short transaction, and records its stage so a
resume knows what it must not repeat.

Two rules that look like details and are not:

**Nothing here talks to ServiceNow.** The population cleanup deletes local
``change_request`` rows that fall outside the fixed baseline. ServiceNow keeps
every one of them; CloudVision simply stops mirroring history it has decided
not to measure. There is no DELETE against the source, in this module or
anywhere else.

**A canonical WhatsApp message is never deleted.** A message correlated with a
removed Change loses its *link*, not its existence. The message is a primary
record of something a person actually wrote; the correlation is an inference
about it, and deleting the evidence because an inference expired would be the
worst trade in the system.

**The bootstrap window is bounded on both sides.** The authoritative import
fetches ``baseline_cutoff_at <= sys_created_on <= cutover_at``, and the cleanup
below removes anything local that falls outside the same window. An earlier
version enforced only the lower bound, so Changes created *after* the frozen
``cutover_at`` - already local before the cutover began - survived cleanup and
reached the search generation built from that population. The bootstrap is
supposed to be exactly the authoritative window, and "exactly" has two ends.

This upper bound belongs to the bootstrap and to nothing else. After the
cutover completes, a genuinely new Change created after ``cutover_at`` is
ordinary and is admitted normally; see
:func:`app.services.changeforge.sync.partition_baseline`, which has no upper
bound and must not grow one.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from typing import Any

import sqlalchemy as sa
from sqlalchemy import delete, func, select, update
from sqlalchemy.orm import Session

from app.core.logging import get_logger
from app.models.change_analysis import (
    CLASSIFICATION_TYPE_CHANGE_TYPE,
    LEGACY_CHANGE_TYPE_KEYS,
    ChangeClassification,
    ChangeStateHistory,
)
from app.models.common import SOURCE_SERVICENOW
from app.models.correlation import MessageRecordLink
from app.models.servicenow import CHANGE_TABLE, ChangeRequest
from app.models.sync import SourceRecord
from app.services.changeforge.cutover import CutoverWindow
from app.services.changeforge.sync import DERIVED_COLUMNS

logger = get_logger(__name__)

#: Rows removed per statement. The cleanup can touch a large slice of the
#: table, and one unbounded DELETE would hold locks and WAL for the whole of
#: it - inside a maintenance window that also has schema work to do.
DELETE_BATCH = 1_000


@dataclass(frozen=True)
class CleanupCounts:
    """What the population cleanup actually removed."""

    changes: int = 0
    classifications: int = 0
    state_history: int = 0
    source_records: int = 0
    message_links: int = 0


def outside_bootstrap_window(window: CutoverWindow) -> Any:
    """The one predicate for "this Change does not belong to the bootstrap".

    Written once and used by both the cleanup that removes these rows and the
    invariant that refuses to complete while any remain. Two expressions of the
    same rule is how the upper bound came to exist in the import and not in the
    cleanup, and a test asserting a rule the production path does not use would
    not have caught it.

    Both boundaries are inclusive, matching the authoritative import exactly:
    a Change created at ``baseline_cutoff_at`` or at ``cutover_at`` is inside.

    A NULL ``sys_created_on`` is outside. The bootstrap population is defined by
    a position on the creation axis, and a row that cannot be placed on that
    axis has not been shown to belong to it. This is the same reasoning
    :func:`app.services.changeforge.sync.partition_baseline` applies when
    refusing to admit one, and the two now agree - they did not before, and the
    asymmetry was documented as deliberate on the grounds that deleting for a
    missing field destroys data. That argument loses its force here: the
    authoritative import has just refetched the window from ServiceNow, so a
    local row with no creation time is one the source did not return.
    """
    created = ChangeRequest.sys_created_on
    return sa.or_(
        created.is_(None),
        created < window.baseline_cutoff_at,
        created > window.cutover_at,
    )


def out_of_baseline_ids(
    session: Session, window: CutoverWindow, *, limit: int = DELETE_BATCH
) -> list[str]:
    """Changes outside the frozen bootstrap window, in batches.

    Selected by ``sys_created_on``, never ``sys_updated_on``. The baseline is a
    year of Change *history*; a Change created three years ago does not belong
    in it because someone touched it last week.
    """
    return list(
        session.execute(
            select(ChangeRequest.sys_id)
            .where(outside_bootstrap_window(window))
            .order_by(ChangeRequest.sys_id)
            .limit(limit)
        ).scalars()
    )


def remove_out_of_baseline(
    session: Session, window: CutoverWindow, *, limit: int = DELETE_BATCH
) -> CleanupCounts:
    """Remove one batch of out-of-window Changes and their dependents.

    Dependents are removed by the real foreign-key graph, named one at a time
    rather than by a blanket delete. Two of them have ``ON DELETE CASCADE`` and
    would go anyway; they are still listed and counted, because a reader
    checking whether this is safe should be able to see the whole set in one
    place rather than inferring it from four model definitions.

    ``message_record_links`` is the one that matters: the link row goes, the
    ``whatsapp_messages`` row does not. Nothing in this module deletes a
    message, and a test asserts it - a correlated message surviving the removal
    of its Change is the single invariant most likely to be lost to a
    convenient cascade.
    """
    ids = out_of_baseline_ids(session, window, limit=limit)
    if not ids:
        return CleanupCounts()

    # The correlation link points at `source_records.id`, not at a sys_id, so
    # the identities have to be resolved before anything referring to them can
    # be removed. Following the real graph rather than assuming a shape is the
    # difference between removing five link rows and removing none.
    identity_ids = list(
        session.execute(
            select(SourceRecord.id).where(
                SourceRecord.source_name == SOURCE_SERVICENOW,
                SourceRecord.source_table == CHANGE_TABLE,
                SourceRecord.source_record_id.in_(ids),
            )
        ).scalars()
    )

    links = (
        session.execute(
            delete(MessageRecordLink)
            .where(MessageRecordLink.source_record_id.in_(identity_ids))
            .returning(MessageRecordLink.id)
        ).all()
        if identity_ids
        else []
    )

    classifications = session.execute(
        delete(ChangeClassification)
        .where(ChangeClassification.change_sys_id.in_(ids))
        .returning(ChangeClassification.id)
    ).all()

    history = session.execute(
        delete(ChangeStateHistory)
        .where(ChangeStateHistory.change_sys_id.in_(ids))
        .returning(ChangeStateHistory.id)
    ).all()

    identities = (
        session.execute(
            delete(SourceRecord).where(SourceRecord.id.in_(identity_ids)).returning(SourceRecord.id)
        ).all()
        if identity_ids
        else []
    )

    changes = session.execute(
        delete(ChangeRequest).where(ChangeRequest.sys_id.in_(ids)).returning(ChangeRequest.sys_id)
    ).all()

    return CleanupCounts(
        changes=len(changes),
        classifications=len(classifications),
        state_history=len(history),
        source_records=len(identities),
        message_links=len(links),
    )


def remove_all_out_of_baseline(
    session: Session, window: CutoverWindow, *, batch: int = DELETE_BATCH
) -> CleanupCounts:
    """Run the batched cleanup to completion, committing each batch.

    Each batch is its own transaction. An interrupted cleanup therefore leaves
    a partially cleaned population, which is exactly what the resume path
    expects: the same query simply finds fewer rows next time, and running it
    again is safe because it is defined by a fixed cutoff rather than by
    progress.
    """
    total = CleanupCounts()
    while True:
        counts = remove_out_of_baseline(session, window, limit=batch)
        session.commit()
        if not counts.changes:
            break
        total = CleanupCounts(
            changes=total.changes + counts.changes,
            classifications=total.classifications + counts.classifications,
            state_history=total.state_history + counts.state_history,
            source_records=total.source_records + counts.source_records,
            message_links=total.message_links + counts.message_links,
        )
        logger.info(
            "changeforge_population_cleanup_batch",
            extra={"component": "changeforge_cutover", **counts.__dict__},
        )
    return total


def reset_baseline_derived(session: Session) -> int:
    """NULL every ``db_*`` on the retained baseline. Exactly once, ever.

    CloudVision must not present derived values it produced under a different
    contract as though this one had produced them - Phase 06 timing came from
    observed transitions, and Phase 07 classifications came from a different
    taxonomy. Neither is a ChangeForge answer.

    The caller is responsible for running this only when the ``baseline_reset``
    stage has not already completed. That guard lives in the cutover
    orchestration rather than here, because "have I already done this" is a
    question about persisted progress, and this function's job is to be the
    thing that gets done.
    """
    result = session.execute(
        update(ChangeRequest.__table__).values(dict.fromkeys(DERIVED_COLUMNS, None))
    )
    return int(result.rowcount or 0)


def retire_legacy_classifications(session: Session) -> int:
    """Demote every current classification so none survives the cutover.

    Setting ``db_change_type = NULL`` is not enough on its own: the
    classification rows carry ``is_current``, so an old accepted English
    classification would remain *current* and could reactivate a baseline row
    on the next fingerprint sweep. Eligibility under ChangeForge is exactly
    "a current row exists", and this is what makes its absence durable.

    The rows are demoted, never deleted or translated. Deleting them would
    throw away an audit trail; translating an English label into a Hebrew one
    would assert a ChangeForge classification that never happened.
    """
    result = session.execute(
        update(ChangeClassification.__table__)
        .where(ChangeClassification.__table__.c.is_current.is_(True))
        .values(is_current=False)
    )
    return int(result.rowcount or 0)


def bootstrap_window_invariants(session: Session, window: CutoverWindow) -> dict[str, int]:
    """What must be zero before the bootstrap cutover may claim ``COMPLETED``.

    Deliberately separate from :func:`baseline_invariants`, and deliberately
    **not** part of it. This one asks whether the population equals the frozen
    authoritative window, which is a question with a correct answer only while
    the cutover owns the database. :func:`baseline_invariants` is the check
    that stays true forever, so it must never learn the upper bound - a Change
    created after ``cutover_at`` is wrong during bootstrap and completely
    ordinary a day later, and an invariant that cannot tell those apart is one
    operators are taught to ignore.
    """
    counted = session.execute(
        select(func.count())
        .select_from(ChangeRequest.__table__)
        .where(outside_bootstrap_window(window))
    ).scalar_one()

    created = ChangeRequest.__table__.c.sys_created_on
    before = session.execute(
        select(func.count())
        .select_from(ChangeRequest.__table__)
        .where(created.isnot(None), created < window.baseline_cutoff_at)
    ).scalar_one()
    after = session.execute(
        select(func.count())
        .select_from(ChangeRequest.__table__)
        .where(created.isnot(None), created > window.cutover_at)
    ).scalar_one()
    undated = session.execute(
        select(func.count()).select_from(ChangeRequest.__table__).where(created.is_(None))
    ).scalar_one()

    return {
        "changes_outside_the_bootstrap_window": int(counted),
        "changes_created_before_baseline_cutoff": int(before),
        "changes_created_after_cutover_at": int(after),
        "changes_without_a_creation_time": int(undated),
    }


def baseline_invariants(session: Session, baseline_cutoff_at: datetime) -> dict[str, int]:
    """The numbers a completion check has to see before ``COMPLETED``.

    All three must be zero, and all three are written to stay true *after*
    cutover rather than only in the instant the stages finish. That distinction
    matters because a resumed cutover re-runs this check, possibly after live
    synchronisation has already produced legitimate classifications - and a
    check that fails on correct data teaches operators to ignore it.

    So this deliberately does **not** ask "is any change classified" or "is any
    classification current". Both are true of a healthy post-cutover system.
    It asks the two questions that stay answerable forever:

    ``out_of_baseline_changes``
        A change older than the fixed cutoff is in the population. Either the
        cleanup did not finish, or something re-admitted it.
    ``classifications_without_a_current_row``
        A change carries ``db_change_type`` with no current classification row
        to explain it - the column and its metadata disagree, which is exactly
        what the retirement stage exists to prevent.
    ``current_legacy_classifications``
        A retired English value is still current. Those rows are kept for
        history and must never be the answer to "what type is this change".
    """
    table = ChangeRequest.__table__
    classification = ChangeClassification.__table__

    out_of_baseline = session.execute(
        select(func.count())
        .select_from(table)
        .where(table.c.sys_created_on.isnot(None), table.c.sys_created_on < baseline_cutoff_at)
    ).scalar_one()

    current_for_change = (
        select(classification.c.change_sys_id)
        .where(
            classification.c.change_sys_id == table.c.sys_id,
            classification.c.classification_type == CLASSIFICATION_TYPE_CHANGE_TYPE,
            classification.c.is_current.is_(True),
        )
        .exists()
    )
    orphaned = session.execute(
        select(func.count())
        .select_from(table)
        .where(table.c.db_change_type.isnot(None), ~current_for_change)
    ).scalar_one()

    legacy_current = session.execute(
        select(func.count())
        .select_from(classification)
        .where(
            classification.c.is_current.is_(True),
            classification.c.classification_value.in_(LEGACY_CHANGE_TYPE_KEYS),
        )
    ).scalar_one()

    return {
        "out_of_baseline_changes": int(out_of_baseline),
        "classifications_without_a_current_row": int(orphaned),
        "current_legacy_classifications": int(legacy_current),
    }


__all__ = [
    "DELETE_BATCH",
    "CleanupCounts",
    "baseline_invariants",
    "bootstrap_window_invariants",
    "out_of_baseline_ids",
    "outside_bootstrap_window",
    "remove_all_out_of_baseline",
    "remove_out_of_baseline",
    "reset_baseline_derived",
    "retire_legacy_classifications",
]
