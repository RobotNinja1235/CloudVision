"""ChangeForge classification: eligibility, and atomic result acceptance.

Two problems this solves, both of which look solved without actually being so.

**Eligibility.** Setting ``db_change_type = NULL`` does not retire a legacy
Phase 07 classification: ``change_classifications`` carries ``is_current``, so
an old accepted English classification stays *current* and would reactivate a
baseline row on the next fingerprint sweep. Eligibility is therefore defined
positively - *a current classification row exists for this Change under the
ChangeForge taxonomy* - and the cutover's explicit demotion is what makes the
bootstrap-only state durable rather than incidental.

Three states, and they must survive a restart:

======  ==========================  ==================  ==================
state   ``db_change_type``          current row         fingerprint sweep
======  ==========================  ==================  ==================
A       ``NULL``                    none                excluded
B       ``תחזוקה`` (live default)   ``pending_default`` included
C       activated baseline row      created on activation  included
======  ==========================  ==================  ==================

State A is the *absence* of a current row, which is why a `pending_default`
status exists at all: a default row has to be writable before any model has
been called, and without one "eligible but unclassified" is indistinguishable
from "never activated".

**Stale results.** A hash check followed by a separate ``UPDATE`` leaves a race
window - the text can change in between, and a stale result lands on top of
newer text. So acceptance happens inside one short transaction under
``SELECT ... FOR UPDATE``, re-verifying every precondition against the row it
is about to write. That transaction is also the fence against a pre-cutover
classifier job: after demotion such a job fails the eligibility, hash and
fingerprint checks together, so it is rejected deterministically rather than by
being drained in time.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any

from sqlalchemy import ColumnElement, exists, func, select, update
from sqlalchemy.orm import Session

from app.core.logging import get_logger
from app.models.change_analysis import (
    CLASSIFICATION_STATUS_ACCEPTED,
    CLASSIFICATION_STATUS_PENDING_DEFAULT,
    CLASSIFICATION_TYPE_CHANGE_TYPE,
    ChangeClassification,
)
from app.models.servicenow import ChangeRequest
from app.services.change_classification.normalization import normalize_input
from app.services.change_classification.taxonomy import (
    ALLOWED_CHANGE_TYPES,
    DEFAULT_CHANGE_TYPE_VALUE,
)
from app.services.change_classification.types import ClassificationInput
from app.services.changeforge.change_type import effective_change_type
from app.services.changeforge.cutover import writes_permitted

logger = get_logger(__name__)

#: Statuses that make a classification row *current*. `accepted` is a model
#: result; `pending_default` is the eligibility marker written before one.
CURRENT_STATUSES: tuple[str, ...] = (
    CLASSIFICATION_STATUS_ACCEPTED,
    CLASSIFICATION_STATUS_PENDING_DEFAULT,
)


def has_pending_default_classification() -> ColumnElement[bool]:
    """Whether this Change's current classification is the placeholder.

    ``pending_default`` is written the moment a Change becomes eligible,
    before any model is called, and it is *current* - that is what makes
    eligibility durable across a restart. So it is the one status that puts a
    real-looking value in ``db_change_type`` with nothing behind it.

    This is how a fallback ``תחזוקה`` stays distinguishable from one a model
    chose. The product shows the same category for both -
    :func:`effective_change_type` - and the distinction lives here, for
    anything that needs to reason about provenance rather than about what the
    activity was.
    """
    classification = ChangeClassification.__table__
    return exists().where(
        classification.c.change_sys_id == ChangeRequest.__table__.c.sys_id,
        classification.c.classification_type == CLASSIFICATION_TYPE_CHANGE_TYPE,
        classification.c.is_current,
        classification.c.status == CLASSIFICATION_STATUS_PENDING_DEFAULT,
    )


def text_hash(short_description: str | None, description: str | None) -> str:
    """The deterministic hash of the classifier's only two inputs.

    Deliberately *the* hash, not a second one. It delegates to the existing
    Phase 07 canonicalisation, so the value a classification job carries in
    ``input_fingerprint`` and the value this module re-verifies at acceptance
    are produced by the same function. Two hashes over the same text is how a
    staleness guard ends up disagreeing with the thing it guards.

    Canonicalisation matters as much as the digest: NFC composition and
    whitespace collapsing mean two visually identical descriptions hash
    identically, and the field name is folded in, so moving text from the title
    into the description counts as a change - because it is one.

    ``assignment_group`` and ``business_service`` are absent by contract. They
    would tie a team or a service to an activity type, which is a spurious
    association a dashboard would then present as a finding.
    """
    return normalize_input(
        ClassificationInput(
            change_sys_id="",
            short_description=short_description,
            description=description,
        )
    ).fingerprint


@dataclass(frozen=True)
class ClassificationJob:
    """One inference request, carrying everything it must still be true of.

    A job is a claim about the world at the moment it was created. Each field
    below is one half of a comparison the acceptance guard makes against the
    world as it is at the moment of writing - which is the only comparison that
    proves anything.
    """

    change_sys_id: str
    #: Hash of the text the model was actually shown.
    expected_text_hash: str
    #: The classification authority - model, prompt, taxonomy, output schema.
    expected_fingerprint: str
    #: Identity of the classification row that made this Change eligible. If a
    #: newer acceptance has landed since, this no longer matches, and this job
    #: is describing a generation that has been superseded.
    eligibility_id: int | None = None


@dataclass(frozen=True)
class AcceptanceOutcome:
    """Why a result was or was not written. Never a bare bool."""

    accepted: bool
    reason: str | None = None

    @property
    def rejected(self) -> bool:
        return not self.accepted


REASON_MAINTENANCE = "cutover_in_progress"
REASON_MISSING = "change_not_found"
REASON_NOT_ELIGIBLE = "not_changeforge_eligible"
REASON_STALE_TEXT = "stale_text_hash"
REASON_STALE_FINGERPRINT = "stale_fingerprint"
REASON_SUPERSEDED = "superseded_generation"
REASON_INVALID_LABEL = "invalid_label"


def current_row(session: Session, change_sys_id: str) -> ChangeClassification | None:
    """The current ChangeForge classification row for a Change, if any."""
    return session.execute(
        select(ChangeClassification)
        .where(
            ChangeClassification.change_sys_id == change_sys_id,
            ChangeClassification.classification_type == CLASSIFICATION_TYPE_CHANGE_TYPE,
            ChangeClassification.is_current.is_(True),
            ChangeClassification.status.in_(CURRENT_STATUSES),
        )
        .limit(1)
    ).scalar_one_or_none()


def is_eligible(session: Session, change_sys_id: str) -> bool:
    """Whether this Change participates in ChangeForge classification.

    Exactly "a current row exists". Not "``db_change_type`` is not NULL", which
    a failed inference would make false, and not "the row is recent", which a
    restart would make unknowable.
    """
    return current_row(session, change_sys_id) is not None


def activate(
    session: Session,
    change_sys_id: str,
    *,
    short_description: str | None,
    description: str | None,
    fingerprint: str,
    now: datetime | None = None,
) -> bool:
    """Make a Change eligible, defaulting it to the project default type.

    Called for a new live Change, and for a retained baseline Change on its
    first post-cutover ``short_description``/``description`` edit. Never on a
    fingerprint change, a restart or a non-text field change - those must not
    activate a row that was never live. The one other caller is an operator's
    explicit command, ``classify_changes --include-baseline``, which makes the
    whole retained baseline eligible at once (:func:`baseline_batch`).

    Idempotent: a Change that already has a current row keeps whatever value it
    has, so re-activation cannot overwrite a real classification with a
    default. Returns whether it activated anything.
    """
    if current_row(session, change_sys_id) is not None:
        return False

    session.add(
        ChangeClassification(
            change_sys_id=change_sys_id,
            classification_type=CLASSIFICATION_TYPE_CHANGE_TYPE,
            classification_value=DEFAULT_CHANGE_TYPE_VALUE,
            status=CLASSIFICATION_STATUS_PENDING_DEFAULT,
            is_current=True,
            input_fingerprint=text_hash(short_description, description),
            classifier_version=fingerprint,
            classified_at=now or datetime.now(tz=UTC),
            extra={},
        )
    )
    session.execute(
        update(ChangeRequest.__table__)
        .where(ChangeRequest.__table__.c.sys_id == change_sys_id)
        .values(db_change_type=DEFAULT_CHANGE_TYPE_VALUE)
    )
    return True


def _has_current_row() -> ColumnElement[bool]:
    """``current_row`` as an expression: this Change participates in classification."""
    classification = ChangeClassification.__table__
    return exists().where(
        classification.c.change_sys_id == ChangeRequest.__table__.c.sys_id,
        classification.c.classification_type == CLASSIFICATION_TYPE_CHANGE_TYPE,
        classification.c.is_current.is_(True),
        classification.c.status.in_(CURRENT_STATUSES),
    )


def count_baseline(session: Session) -> int:
    """How many Changes are in state A: no current row, so never offered to the model.

    After a cutover that is the whole retained baseline, and it stays so until a live edit of a
    Change's text activates it - or until the operator decides otherwise (:func:`baseline_batch`).
    """
    return session.execute(
        select(func.count()).select_from(ChangeRequest.__table__).where(~_has_current_row())
    ).scalar_one()


def baseline_batch(session: Session, *, after: str | None, limit: int) -> list[Any]:
    """The next page of Changes in state A, locked for the caller's transaction.

    Each row is ``(sys_id, short_description, description)``. ``FOR UPDATE SKIP LOCKED``: a row the
    synchronisation is writing at this moment is left for the next run rather than waited on, and
    a row returned here cannot be written by it until the caller's transaction ends - so an
    activation by the caller and the synchronisation's own cannot both create the current row.
    """
    change = ChangeRequest.__table__
    statement = (
        select(change.c.sys_id, change.c.short_description, change.c.description)
        .where(~_has_current_row())
        .order_by(change.c.sys_id.asc())
        .limit(limit)
        .with_for_update(skip_locked=True, of=change)
    )
    if after is not None:
        statement = statement.where(change.c.sys_id > after)
    return list(session.execute(statement).all())


def verify_acceptable(
    session: Session,
    job: ClassificationJob,
    value: str | None,
    *,
    current_fingerprint: str,
) -> AcceptanceOutcome:
    """Lock the Change and re-verify every precondition, or reject.

    This is the fence. It must run inside the same transaction as the write it
    guards, because a check performed earlier proves the state was acceptable
    *earlier* - which is a different claim, and the one that lets a stale
    result land on top of newer text.

    ``SELECT ... FOR UPDATE`` on the Change row serialises two acceptances for
    the same Change, so the loser sees the winner's effects rather than
    overwriting them.

    It is also what fences a pre-cutover classifier job. After the cutover
    demotes legacy classifications, such a job has no current row, carries a
    hash of text that may have moved, and carries a superseded fingerprint - it
    fails deterministically, rather than because it happened to be slow.
    """
    if not writes_permitted(session):
        return AcceptanceOutcome(False, REASON_MAINTENANCE)

    if value is not None and value not in ALLOWED_CHANGE_TYPES:
        return AcceptanceOutcome(False, REASON_INVALID_LABEL)

    change_table = ChangeRequest.__table__
    locked = session.execute(
        select(
            change_table.c.sys_id,
            change_table.c.short_description,
            change_table.c.description,
        )
        .where(change_table.c.sys_id == job.change_sys_id)
        .with_for_update()
    ).one_or_none()
    if locked is None:
        return AcceptanceOutcome(False, REASON_MISSING)

    existing = current_row(session, job.change_sys_id)
    if existing is None:
        return AcceptanceOutcome(False, REASON_NOT_ELIGIBLE)

    if job.eligibility_id is not None and existing.id != job.eligibility_id:
        return AcceptanceOutcome(False, REASON_SUPERSEDED)

    if job.expected_fingerprint != current_fingerprint:
        return AcceptanceOutcome(False, REASON_STALE_FINGERPRINT)

    if text_hash(locked.short_description, locked.description) != job.expected_text_hash:
        return AcceptanceOutcome(False, REASON_STALE_TEXT)

    return AcceptanceOutcome(True)


def accept_result(
    session: Session,
    job: ClassificationJob,
    value: str,
    *,
    current_fingerprint: str,
    now: datetime | None = None,
) -> AcceptanceOutcome:
    """Verify and write one model result, atomically, or reject it.

    The guard and the write share this transaction. The caller commits; on
    rejection nothing was written, so a rollback and a commit are equally safe
    - but the caller learns which, and why.
    """
    outcome = verify_acceptable(session, job, value, current_fingerprint=current_fingerprint)
    if outcome.rejected:
        return outcome

    existing = current_row(session, job.change_sys_id)
    assert existing is not None  # noqa: S101 - verify_acceptable proved it
    existing.is_current = False
    session.add(existing)
    session.flush()

    session.add(
        ChangeClassification(
            change_sys_id=job.change_sys_id,
            classification_type=CLASSIFICATION_TYPE_CHANGE_TYPE,
            classification_value=value,
            status=CLASSIFICATION_STATUS_ACCEPTED,
            is_current=True,
            input_fingerprint=job.expected_text_hash,
            classifier_version=job.expected_fingerprint,
            classified_at=now or datetime.now(tz=UTC),
            extra={},
        )
    )
    session.execute(
        update(ChangeRequest.__table__)
        .where(ChangeRequest.__table__.c.sys_id == job.change_sys_id)
        .values(db_change_type=value)
    )
    return AcceptanceOutcome(True)


__all__ = [
    # Re-exported so existing callers keep one import site. The rule itself
    # lives in `change_type`, which owns both shapes of it.
    "effective_change_type",
    "has_pending_default_classification",
    "CURRENT_STATUSES",
    "REASON_INVALID_LABEL",
    "REASON_MAINTENANCE",
    "REASON_MISSING",
    "REASON_NOT_ELIGIBLE",
    "REASON_STALE_FINGERPRINT",
    "REASON_STALE_TEXT",
    "REASON_SUPERSEDED",
    "AcceptanceOutcome",
    "ClassificationJob",
    "accept_result",
    "activate",
    "current_row",
    "is_eligible",
    "text_hash",
    "verify_acceptable",
]
