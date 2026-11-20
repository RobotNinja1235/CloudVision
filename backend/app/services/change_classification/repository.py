"""Batched database access for classification.

Two rules shape everything here:

* **Batched.** One query per batch for the source text, one for the current
  accepted classifications. A 500-record sync page must not become 1000 round
  trips.
* **Current value is derived, never guessed.** ``db_change_type`` changes only
  through :func:`accept_classification`, which moves the ``is_current`` flag
  and the mirror column in the same transaction. The partial unique index on
  ``(change_sys_id, classification_type) WHERE is_current`` is what makes two
  concurrent acceptances impossible rather than merely unlikely.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from datetime import UTC, datetime

from sqlalchemy import select, update
from sqlalchemy.orm import Session

from app.core.logging import get_logger
from app.models.change_analysis import (
    CLASSIFICATION_TYPE_CHANGE_TYPE,
    ChangeClassification,
)
from app.models.organization import Team
from app.models.servicenow import ChangeRequest
from app.services.change_classification.taxonomy import ChangeType
from app.services.change_classification.types import (
    ClassificationAttempt,
    ClassificationInput,
)

logger = get_logger(__name__)


@dataclass(frozen=True)
class CurrentClassification:
    """The accepted classification a change currently carries, if any."""

    db_change_type: str | None
    input_fingerprint: str | None
    classifier_version: str | None
    prompt_version: str | None
    #: Identity of the current classification row, or None when there is none.
    #:
    #: Two jobs read this. Eligibility is exactly "a current row exists", so
    #: None marks a bootstrap-only Change that must never reach the model. And
    #: the id is what a classification job carries as the generation it was
    #: claimed against, so acceptance can prove it is writing over the same
    #: state it read rather than one that moved underneath it.
    classification_id: int | None = None

    @property
    def is_eligible(self) -> bool:
        """Whether this Change participates in ChangeForge classification."""
        return self.classification_id is not None

    def is_current_for(self, fingerprint: str, version_key: str) -> bool:
        """Whether re-running the model could only reproduce this result.

        Both halves matter. The same text under a newer prompt may classify
        differently, and new text under the same prompt certainly may.
        """
        stored_version = f"{self.classifier_version}|{self.prompt_version}"
        return (
            self.db_change_type is not None
            and self.input_fingerprint == fingerprint
            and stored_version == version_key
        )


def resolve_group_names(session: Session, group_sys_ids: Sequence[str]) -> dict[str, str]:
    """Map ServiceNow group ``sys_id`` values to local team display names.

    ``teams`` is CloudVision's own table and already carries
    ``servicenow_group_sys_id``, so this is a local join - no ServiceNow
    request, and no new mirror table. Until the organisation model is
    populated it simply returns nothing, and the classifier proceeds without a
    team name rather than falling back to the raw identifier.
    """
    identifiers = [value for value in group_sys_ids if value]
    if not identifiers:
        return {}

    teams = Team.__table__
    rows = session.execute(
        select(teams.c.servicenow_group_sys_id, teams.c.display_name).where(
            teams.c.servicenow_group_sys_id.in_(identifiers)
        )
    ).all()
    return {group_sys_id: name for group_sys_id, name in rows if group_sys_id and name}


def load_inputs(session: Session, change_sys_ids: Sequence[str]) -> list[ClassificationInput]:
    """Read the classification-relevant source text for a batch.

    Only the approved evidence columns are selected. Nothing timing-related is
    fetched at all, so no formula and no prompt can accidentally see it.

    Reference columns get special treatment. The mirror stores them as the raw
    referenced ``sys_id`` - a 32-character hex string - which carries no
    language meaning for a model and, worse, would put reassignment into the
    fingerprint: moving a change to another group would trigger a full
    reclassification of a change whose purpose had not moved. So the raw value
    is never passed through. A group is included only when a *local*
    human-readable name exists for it, and ``business_service`` has no local
    name source at all, so it is always absent.
    """
    if not change_sys_ids:
        return []

    change = ChangeRequest.__table__
    rows = (
        session.execute(
            select(
                change.c.sys_id,
                change.c.short_description,
                change.c.description,
                change.c.u_type,
            ).where(change.c.sys_id.in_(list(change_sys_ids)))
        )
        .mappings()
        .all()
    )

    return [
        ClassificationInput(
            change_sys_id=row["sys_id"],
            short_description=row["short_description"],
            description=row["description"],
            u_type=row["u_type"],
        )
        for row in rows
    ]


def load_current(
    session: Session,
    change_sys_ids: Sequence[str],
    *,
    classification_type: str = CLASSIFICATION_TYPE_CHANGE_TYPE,
) -> dict[str, CurrentClassification]:
    """Current accepted classification per change, in one query.

    Joined against ``change_request`` so the answer reflects the column that
    actually drives dashboards, not only the history row. If the two ever
    disagreed, the mirror column is what a reader sees, and treating the row
    as authoritative would hide the divergence.
    """
    if not change_sys_ids:
        return {}

    change = ChangeRequest.__table__
    classification = ChangeClassification.__table__
    rows = (
        session.execute(
            select(
                change.c.sys_id,
                change.c.db_change_type,
                classification.c.id.label("classification_id"),
                classification.c.input_fingerprint,
                classification.c.classifier_version,
                classification.c.prompt_version,
            )
            .select_from(
                change.outerjoin(
                    classification,
                    (classification.c.change_sys_id == change.c.sys_id)
                    & (classification.c.classification_type == classification_type)
                    & classification.c.is_current,
                )
            )
            .where(change.c.sys_id.in_(list(change_sys_ids)))
        )
        .mappings()
        .all()
    )
    return {
        row["sys_id"]: CurrentClassification(
            classification_id=row["classification_id"],
            db_change_type=row["db_change_type"],
            input_fingerprint=row["input_fingerprint"],
            classifier_version=row["classifier_version"],
            prompt_version=row["prompt_version"],
        )
        for row in rows
    }


def record_attempt(
    session: Session,
    attempt: ClassificationAttempt,
    *,
    classification_type: str = CLASSIFICATION_TYPE_CHANGE_TYPE,
) -> ChangeClassification:
    """Append one attempt to the history, accepted or not.

    A rejected attempt is stored with ``is_current`` false, so it never
    collides with the partial unique index and never claims to be the current
    answer - while still leaving evidence that the model was asked and what
    happened.
    """
    row = ChangeClassification(
        change_sys_id=attempt.change_sys_id,
        classification_type=classification_type,
        classification_value=attempt.change_type.key if attempt.change_type else None,
        confidence=attempt.confidence,
        reason=attempt.reason,
        model_name=attempt.model_id,
        classifier_version=attempt.classifier_version,
        prompt_version=attempt.prompt_version,
        input_fingerprint=attempt.input_fingerprint,
        status=attempt.status,
        failure_reason=attempt.failure_reason,
        classified_at=attempt.attempted_at or datetime.now(tz=UTC),
        is_current=False,
        extra={"was_truncated": attempt.was_truncated} if attempt.was_truncated else {},
    )
    session.add(row)
    session.flush()
    return row


def accept_classification(
    session: Session,
    attempt: ClassificationAttempt,
    *,
    classification_type: str = CLASSIFICATION_TYPE_CHANGE_TYPE,
    current_fingerprint: str | None = None,
    eligibility_id: int | None = None,
) -> ChangeClassification | None:
    """Make this attempt the current classification, if it is still valid.

    Three writes in one transaction: demote the previous current row, insert
    this one as current, and set the mirror column. Splitting them would allow
    a crash to leave ``db_change_type`` disagreeing with the history that is
    supposed to explain it.

    Under ChangeForge those three writes are preceded, in the same
    transaction, by the locked guard in
    :func:`app.services.changeforge.classification.verify_acceptable`. The
    ordering is the point: the guard locks the Change row and re-checks
    eligibility, text hash, fingerprint and generation immediately before the
    write, so no window exists in which the text could move underneath a result
    that was validated earlier.

    ``eligibility_id`` is the classification row the job was claimed against.
    Passing it is what makes the guard's generation check real rather than
    nominal: without it, a job whose text and fingerprint still happen to match
    could be accepted over a classification that was replaced while the model
    was thinking.

    Returns ``None`` when the guard rejected the result. That is not an error -
    a result arriving after its text was rewritten is *supposed* to be
    discarded - so the caller records it as superseded and moves on.
    """
    if attempt.change_type is None:
        raise ValueError("an accepted classification must carry a change type")

    if current_fingerprint is not None:
        # Imported here rather than at module scope, and deliberately.
        # `changeforge.classification` reuses this package's canonicalisation so
        # there is exactly one input hash in the system; importing it back at
        # module scope would close that loop through
        # `change_classification/__init__`. One import at acceptance time is the
        # cheaper price than two hash functions that can disagree.
        from app.services.changeforge.classification import (
            ClassificationJob,
            verify_acceptable,
        )

        job = ClassificationJob(
            change_sys_id=attempt.change_sys_id,
            expected_text_hash=attempt.input_fingerprint or "",
            expected_fingerprint=current_fingerprint,
            eligibility_id=eligibility_id,
        )
        verdict = verify_acceptable(
            session, job, attempt.change_type.key, current_fingerprint=current_fingerprint
        )
        if verdict.rejected:
            logger.info(
                "change_classification_result_superseded",
                extra={
                    "component": "change_classification",
                    "change_sys_id": attempt.change_sys_id,
                    "reason": verdict.reason,
                },
            )
            return None

    classification = ChangeClassification.__table__
    session.execute(
        update(classification)
        .where(
            classification.c.change_sys_id == attempt.change_sys_id,
            classification.c.classification_type == classification_type,
            classification.c.is_current,
        )
        .values(is_current=False)
    )

    row = record_attempt(session, attempt, classification_type=classification_type)
    row.is_current = True

    change = ChangeRequest.__table__
    session.execute(
        update(change)
        .where(change.c.sys_id == attempt.change_sys_id)
        .values(db_change_type=attempt.change_type.key)
    )
    session.flush()
    return row


def claim_changes(session: Session, change_sys_ids: Sequence[str]) -> list[str]:
    """Lock the change rows this pass intends to classify.

    ``SKIP LOCKED`` rather than waiting: if a rebuild already holds a row, the
    sync should move on rather than block a synchronisation cycle behind local
    inference. The skipped row is counted, not silently dropped.
    """
    if not change_sys_ids:
        return []

    change = ChangeRequest.__table__
    return list(
        session.execute(
            select(change.c.sys_id)
            .where(change.c.sys_id.in_(list(change_sys_ids)))
            .with_for_update(skip_locked=True)
        )
        .scalars()
        .all()
    )


def iter_change_batches(
    session: Session, *, batch_size: int, after: str | None = None
) -> list[str]:
    """One keyset page of change ``sys_id`` values.

    Keyset rather than OFFSET, so a rebuild running while the sync writes
    cannot skip or repeat rows as the offset shifts underneath it.
    """
    change = ChangeRequest.__table__
    statement = select(change.c.sys_id).order_by(change.c.sys_id.asc()).limit(batch_size)
    if after is not None:
        statement = statement.where(change.c.sys_id > after)
    return list(session.execute(statement).scalars().all())


def current_label(session: Session, change_sys_id: str) -> ChangeType | None:
    """The change's current accepted label, for tests and diagnostics."""
    stored = session.execute(
        select(ChangeRequest.__table__.c.db_change_type).where(
            ChangeRequest.__table__.c.sys_id == change_sys_id
        )
    ).scalar_one_or_none()
    return ChangeType.from_key(stored) if stored else None


__all__ = [
    "CurrentClassification",
    "accept_classification",
    "claim_changes",
    "current_label",
    "iter_change_batches",
    "load_current",
    "load_inputs",
    "record_attempt",
]
