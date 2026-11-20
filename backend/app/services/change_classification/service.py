"""Classification orchestration.

One service, used by both the incremental sync and the rebuild command, so a
label produced during a sync and a label produced by a backfill cannot come
from different logic.

**The invariant that shapes this file:** a local AI outage must never make the
ServiceNow mirror stale. Classification runs *after* the sync page has
committed, in its own transaction, and every failure is recorded rather than
raised. A model that has been down for a week costs a column of NULLs and a
trail of ``model_unavailable`` rows - never a stalled watermark.

The second rule is that the model is expensive and mostly unnecessary. A
change is only sent for inference when the text that feeds the prompt has
actually changed, or the prompt itself has. A sync that advanced
``sys_updated_on``, moved a planned date or recomputed a Phase 06 metric
produces the same fingerprint and calls nothing.
"""

from __future__ import annotations

import time
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from decimal import Decimal

from sqlalchemy.orm import Session, sessionmaker

from app.core.logging import get_logger
from app.models.servicenow import (
    CHANGE_U_TYPE_EMERGENT,
    CHANGE_U_TYPE_INCIDENT_PROCEDURE,
    CHANGE_U_TYPE_LABELS,
)
from app.services.change_classification import repository
from app.services.change_classification.exceptions import (
    ClassificationModelError,
    ClassificationModelTimeoutError,
    ClassificationResponseError,
)
from app.services.change_classification.model import ClassificationModel
from app.services.change_classification.normalization import normalize_input
from app.services.change_classification.parser import parse_classification
from app.services.change_classification.prompt import (
    CLASSIFIER_VERSION,
    PROMPT_VERSION,
    build_prompt,
    classifier_fingerprint,
    version_key,
)
from app.services.change_classification.taxonomy import ChangeType
from app.services.change_classification.types import (
    STATUS_ACCEPTED,
    STATUS_EMPTY_INPUT,
    STATUS_INTERNAL_VALIDATION_ERROR,
    STATUS_LOW_CONFIDENCE,
    STATUS_MODEL_UNAVAILABLE,
    STATUS_TIMEOUT,
    ClassificationAttempt,
    ClassificationInput,
    ClassificationOutcome,
    NormalizedInput,
)
from app.services.classification_memory import (
    TASK_CHANGE_TYPE,
    ClassificationMemory,
    content_key,
)

logger = get_logger(__name__)

#: Conservative default. A change categorised wrongly is worse than one left
#: uncategorised: the first quietly corrupts every dashboard that groups by
#: type, the second is visibly absent.
DEFAULT_MIN_CONFIDENCE = Decimal("0.70")

#: Transport retries per change, per pass. Bounded deliberately - an
#: unreachable model should cost one extra request, not an unbounded loop
#: inside a synchronisation cycle.
MAX_TRANSPORT_RETRIES = 1


#: The "model" a rule-made answer carries, so a reader of the row sees it was not a model.
FAULT_RULE_MODEL_ID = "rule:u_type"

#: The source's activity types (``u_type``) that exist because there is a fault: "פעילות מתפרצת" and
#: "נוהל תקלה". The owner's rule (2026-11-20): such an activity is a fault remediation, whatever its
#: text says - so it is answered by the rule, with no model and nothing remembered.
FAULT_U_TYPES: frozenset[int] = frozenset(
    {CHANGE_U_TYPE_EMERGENT, CHANGE_U_TYPE_INCIDENT_PROCEDURE}
)


def fault_reason(u_type: int | None) -> str | None:
    """Why the fault rule answers for this activity (its source type, in words), or None."""
    if u_type in FAULT_U_TYPES:
        return f"סוג הפעילות במקור: {CHANGE_U_TYPE_LABELS[u_type]}"  # type: ignore[index]
    return None


@dataclass(frozen=True)
class _ClaimedJob:
    """One unit of inference, and what it was claimed against.

    Carried rather than re-read, because the point of the acceptance guard is
    to compare a recorded claim with the current state. Re-reading here would
    make it compare the world with itself.
    """

    normalized: NormalizedInput
    #: The classification row that made this Change eligible, at claim time.
    eligibility_id: int | None
    #: What the mirror column held, so an unchanged answer can be counted.
    previous_label: str | None
    #: Why the one rule that needs no model applies, or None (see :func:`fault_reason`).
    fault_reason: str | None = None


class ChangeClassificationService:
    """Classifies changes with a local model, and records every attempt."""

    def __init__(
        self,
        model: ClassificationModel,
        *,
        min_confidence: Decimal = DEFAULT_MIN_CONFIDENCE,
        max_transport_retries: int = MAX_TRANSPORT_RETRIES,
        sleep: object = None,
        memory: ClassificationMemory | None = None,
    ) -> None:
        #: The decisions already made (see :mod:`app.services.classification_memory`): the same
        #: text gets the same type whichever model runs, and the model is asked about new text only.
        self._memory = memory
        if not (Decimal(0) <= min_confidence <= Decimal(1)):
            raise ValueError("minimum classification confidence must be within [0, 1]")
        self._model = model
        self._min_confidence = min_confidence
        self._max_transport_retries = max(max_transport_retries, 0)
        self._sleep = sleep if callable(sleep) else time.sleep

    @property
    def min_confidence(self) -> Decimal:
        return self._min_confidence

    @property
    def model_id(self) -> str:
        return getattr(self._model, "model_id", "unknown")

    # -- one change --------------------------------------------------------

    def classify_one(self, source: ClassificationInput) -> ClassificationAttempt:
        """Normalise, prompt, parse and judge. No database access."""
        normalized = normalize_input(source)
        if normalized.is_empty:
            # Nothing to read means nothing to classify. Inventing a category
            # from state, dates or assignment group would be a guess wearing a
            # confidence score.
            return self._attempt(normalized, STATUS_EMPTY_INPUT, failure_reason=STATUS_EMPTY_INPUT)
        return self._call_model(normalized)

    def _call_model(self, normalized: NormalizedInput) -> ClassificationAttempt:
        prompt = build_prompt(normalized)
        attempts = self._max_transport_retries + 1

        for remaining in range(attempts - 1, -1, -1):
            try:
                raw = self._model.classify(prompt)
            except ClassificationModelTimeoutError:
                if remaining:
                    self._sleep(0)
                    continue
                return self._attempt(normalized, STATUS_TIMEOUT, failure_reason=STATUS_TIMEOUT)
            except ClassificationModelError:
                if remaining:
                    self._sleep(0)
                    continue
                return self._attempt(
                    normalized,
                    STATUS_MODEL_UNAVAILABLE,
                    failure_reason=STATUS_MODEL_UNAVAILABLE,
                )

            return self._judge(normalized, raw)

        # Unreachable: the loop always returns. Present so a future edit to
        # the retry policy cannot silently fall through to None.
        return self._attempt(  # pragma: no cover - defensive
            normalized,
            STATUS_INTERNAL_VALIDATION_ERROR,
            failure_reason=STATUS_INTERNAL_VALIDATION_ERROR,
        )

    def _judge(self, normalized: NormalizedInput, raw: object) -> ClassificationAttempt:
        content = getattr(raw, "content", "")
        model_id = getattr(raw, "model_id", None) or self.model_id
        try:
            parsed = parse_classification(content)
        except ClassificationResponseError as exc:
            # The status *is* the message: the parser raises with a stable
            # reason code, never with model text.
            status = str(exc)
            return self._attempt(normalized, status, failure_reason=status, model_id=model_id)

        if parsed.confidence < self._min_confidence:
            # Recorded with its label and confidence, so an operator can see
            # what the model thought - but not accepted, and the previous
            # label stays exactly where it was.
            return self._attempt(
                normalized,
                STATUS_LOW_CONFIDENCE,
                failure_reason=STATUS_LOW_CONFIDENCE,
                change_type=parsed.change_type,
                confidence=parsed.confidence,
                reason=parsed.reason,
                model_id=model_id,
            )

        return self._attempt(
            normalized,
            STATUS_ACCEPTED,
            change_type=parsed.change_type,
            confidence=parsed.confidence,
            reason=parsed.reason,
            model_id=model_id,
        )

    def _attempt(
        self,
        normalized: NormalizedInput,
        status: str,
        *,
        failure_reason: str | None = None,
        change_type: object = None,
        confidence: Decimal | None = None,
        reason: str | None = None,
        model_id: str | None = None,
    ) -> ClassificationAttempt:
        return ClassificationAttempt(
            change_sys_id=normalized.change_sys_id,
            status=status,
            input_fingerprint=normalized.fingerprint,
            change_type=change_type,  # type: ignore[arg-type]
            confidence=confidence,
            reason=reason,
            failure_reason=failure_reason,
            model_id=model_id or self.model_id,
            classifier_version=CLASSIFIER_VERSION,
            prompt_version=PROMPT_VERSION,
            was_truncated=normalized.was_truncated,
            attempted_at=datetime.now(tz=UTC),
        )

    # -- a batch -----------------------------------------------------------

    def classify_batch(
        self,
        session_factory: sessionmaker[Session],
        change_sys_ids: Sequence[str],
        *,
        force: bool = False,
        dry_run: bool = False,
    ) -> ClassificationOutcome:
        """Classify a batch in three phases, holding nothing across the model.

        The phases exist for one reason: a model call is a network call of
        unbounded duration, and anything a database is holding while it runs is
        held for that long. An earlier version claimed rows with
        ``SELECT ... FOR UPDATE`` and then called the model inside the same
        transaction, so a slow local model blocked the next ServiceNow
        synchronisation from writing those Changes - source freshness made
        hostage to inference latency, which is precisely backwards.

        ``A. claim``
            One short transaction. Read the eligible work, capture what each
            job must still be true of, commit.
        ``B. infer``
            No transaction, no lock, no session.
        ``C. accept``
            One short transaction per result, re-verifying under a row lock.

        ``force`` re-runs even when the stored fingerprint and versions still
        match - the operator's escape hatch after a model swap, which the
        version key alone does not capture.
        """
        outcome = ClassificationOutcome()
        if not change_sys_ids:
            return outcome

        jobs, outcome = self._claim(session_factory, change_sys_ids, force=force)
        decided = self._decided(jobs)

        for job in jobs:
            key = self.memory_key(job.normalized)
            decision = decided.get(key)
            if job.fault_reason is not None:
                # The owner's rule (2026-11-20): an activity whose source type is "נוהל תקלה" or
                # "פעילות מתפרצת" exists because there is a fault. No model, nothing remembered.
                attempt = self._attempt(
                    job.normalized,
                    STATUS_ACCEPTED,
                    change_type=ChangeType.INCIDENT_REMEDIATION,
                    confidence=Decimal("1.000"),
                    reason=job.fault_reason,
                    model_id=FAULT_RULE_MODEL_ID,
                )
                outcome.from_rule += 1
            elif decision is not None:
                attempt = self._attempt(
                    job.normalized,
                    STATUS_ACCEPTED,
                    change_type=ChangeType.from_key(decision.label),
                    confidence=decision.confidence or self._min_confidence,
                    reason=decision.reason,
                    model_id=f"memory:{decision.origin}"
                    + (f":{decision.model_name}" if decision.model_name else ""),
                )
                outcome.from_memory += 1
            else:
                if not job.normalized.is_empty:
                    outcome.model_called += 1
                attempt = self._infer(job.normalized)
                if attempt.accepted and not dry_run and self._memory is not None:
                    self._remember(job.normalized, attempt, key)
            outcome.record(attempt)
            if attempt.status != STATUS_ACCEPTED:
                logger.info(
                    "change_classification_rejected",
                    extra={
                        "component": "change_classification",
                        # Stable identifiers only. Never the description.
                        "change_sys_id": attempt.change_sys_id,
                        "status": attempt.status,
                    },
                )

            if dry_run:
                continue

            self._accept(session_factory, job, attempt, outcome)

        return outcome

    @staticmethod
    def memory_key(normalized: NormalizedInput) -> str:
        """The version-free identity of what the classifier reads for this Change."""
        return content_key(TASK_CHANGE_TYPE, normalized.fields)

    def _decided(self, jobs: list[_ClaimedJob]) -> dict[str, object]:
        """The decisions already made for these jobs' text (none when there is no memory)."""
        if self._memory is None:
            return {}
        keys = [self.memory_key(job.normalized) for job in jobs if not job.normalized.is_empty]
        return self._memory.lookup_many(TASK_CHANGE_TYPE, keys, [item.key for item in ChangeType])

    def _remember(
        self, normalized: NormalizedInput, attempt: ClassificationAttempt, key: str
    ) -> None:
        assert self._memory is not None and attempt.change_type is not None
        self._memory.remember(
            TASK_CHANGE_TYPE,
            key,
            attempt.change_type.key,
            confidence=attempt.confidence,
            reason=attempt.reason,
            model_name=attempt.model_id,
            classifier_version=attempt.classifier_version,
            title=(normalized.fields[0][1][:200] if normalized.fields else None),
        )

    # -- phase A -----------------------------------------------------------

    def _claim(
        self,
        session_factory: sessionmaker[Session],
        change_sys_ids: Sequence[str],
        *,
        force: bool,
    ) -> tuple[list[_ClaimedJob], ClassificationOutcome]:
        """Decide what to infer, and capture what each job assumes.

        Everything this reads is released before the model is called, so the
        expectations travel with the job rather than being implied by a held
        lock. That is what makes the acceptance check meaningful: it compares
        a recorded claim against the world as it is at the moment of writing.
        """
        outcome = ClassificationOutcome()
        jobs: list[_ClaimedJob] = []
        versions = version_key()

        with session_factory() as session:
            # Rows another transaction is actively writing are skipped rather
            # than waited on - a sync in flight owns them, and the next pass
            # will pick them up. The claim is released with this transaction.
            claimed = set(repository.claim_changes(session, change_sys_ids))
            sources = repository.load_inputs(session, change_sys_ids)
            current = repository.load_current(session, change_sys_ids)

            for source in sources:
                outcome.scanned += 1
                if source.change_sys_id not in claimed:
                    outcome.skipped_locked += 1
                    continue

                stored = current.get(source.change_sys_id)
                fault = fault_reason(source.u_type)

                # Bootstrap-only Changes never reach the model. Eligibility is
                # "a current classification row exists", and a retained
                # baseline row has none by design. Letting one through and
                # rejecting it at acceptance would spend a model call to
                # rediscover a fact already in the database - and after cutover
                # that is the whole retained population.
                if stored is None or not stored.is_eligible:
                    outcome.skipped_ineligible += 1
                    continue

                normalized = normalize_input(source)
                # An activity raised for a fault is owed the rule's answer whenever its label is
                # not that one, though its text did not move (its type may have been changed).
                owed_by_rule = (
                    fault is not None
                    and stored.db_change_type != ChangeType.INCIDENT_REMEDIATION.key
                )
                if (
                    not force
                    and not owed_by_rule
                    and stored.is_current_for(normalized.fingerprint, versions)
                ):
                    # Same text, same prompt, same classifier. The model could
                    # only repeat itself.
                    outcome.skipped_current += 1
                    continue

                outcome.eligible += 1
                jobs.append(
                    _ClaimedJob(
                        normalized=normalized,
                        eligibility_id=stored.classification_id,
                        previous_label=stored.db_change_type,
                        fault_reason=fault,
                    )
                )
            session.rollback()

        return jobs, outcome

    # -- phase B -----------------------------------------------------------

    def _infer(self, normalized: NormalizedInput) -> ClassificationAttempt:
        """Call the model. No database work happens here, by construction."""
        if normalized.is_empty:
            return self._attempt(normalized, STATUS_EMPTY_INPUT, failure_reason=STATUS_EMPTY_INPUT)
        try:
            return self._call_model(normalized)
        except Exception:  # noqa: BLE001 - see below
            # An unexpected exception is a *bug*, not an AI failure mode. It
            # must not take the batch down with it, and it must not vanish
            # either: the remaining records still get classified, this one is
            # recorded as `internal_validation_error` so it stays visible and
            # retryable, and the traceback is logged at ERROR.
            #
            # Logged with the change identity and nothing else - no
            # description, no close notes.
            logger.exception(
                "change_classification_internal_error",
                extra={
                    "component": "change_classification",
                    "change_sys_id": normalized.change_sys_id,
                    "status": STATUS_INTERNAL_VALIDATION_ERROR,
                },
            )
            return self._attempt(
                normalized,
                STATUS_INTERNAL_VALIDATION_ERROR,
                failure_reason=STATUS_INTERNAL_VALIDATION_ERROR,
            )

    # -- phase C -----------------------------------------------------------

    def _accept(
        self,
        session_factory: sessionmaker[Session],
        job: _ClaimedJob,
        attempt: ClassificationAttempt,
        outcome: ClassificationOutcome,
    ) -> None:
        """Write one result in its own short transaction, or record why not."""
        with session_factory() as session:
            if attempt.accepted:
                written = repository.accept_classification(
                    session,
                    attempt,
                    current_fingerprint=classifier_fingerprint(),
                    eligibility_id=job.eligibility_id,
                )
                if written is None:
                    # The locked guard refused: the text moved, the fingerprint
                    # moved, or a newer result landed while this one was in
                    # flight. Recording the attempt keeps the trail without
                    # letting a stale answer become current.
                    outcome.superseded += 1
                    repository.record_attempt(session, attempt)
                elif job.previous_label == attempt.change_type.key:  # type: ignore[union-attr]
                    outcome.unchanged_label += 1
                else:
                    outcome.changed_label += 1
            else:
                repository.record_attempt(session, attempt)
            session.commit()


__all__ = [
    "DEFAULT_MIN_CONFIDENCE",
    "FAULT_RULE_MODEL_ID",
    "FAULT_U_TYPES",
    "MAX_TRANSPORT_RETRIES",
    "ChangeClassificationService",
    "fault_reason",
]
