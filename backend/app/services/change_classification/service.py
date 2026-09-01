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
from datetime import UTC, datetime
from decimal import Decimal

from sqlalchemy.orm import Session

from app.core.logging import get_logger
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

logger = get_logger(__name__)

#: Conservative default. A change categorised wrongly is worse than one left
#: uncategorised: the first quietly corrupts every dashboard that groups by
#: type, the second is visibly absent.
DEFAULT_MIN_CONFIDENCE = Decimal("0.70")

#: Transport retries per change, per pass. Bounded deliberately - an
#: unreachable model should cost one extra request, not an unbounded loop
#: inside a synchronisation cycle.
MAX_TRANSPORT_RETRIES = 1


class ChangeClassificationService:
    """Classifies changes with a local model, and records every attempt."""

    def __init__(
        self,
        model: ClassificationModel,
        *,
        min_confidence: Decimal = DEFAULT_MIN_CONFIDENCE,
        max_transport_retries: int = MAX_TRANSPORT_RETRIES,
        sleep: object = None,
    ) -> None:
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
        session: Session,
        change_sys_ids: Sequence[str],
        *,
        force: bool = False,
        dry_run: bool = False,
    ) -> ClassificationOutcome:
        """Classify a batch inside the caller's transaction.

        ``force`` re-runs even when the stored fingerprint and versions still
        match - the operator's escape hatch after a model swap, which the
        version key alone does not capture.
        """
        outcome = ClassificationOutcome()
        if not change_sys_ids:
            return outcome

        # Claim first, so a rebuild and a sync cannot both send the same
        # record to the model. Rows another transaction holds are skipped
        # rather than waited on.
        claimed = set(repository.claim_changes(session, change_sys_ids))
        sources = repository.load_inputs(session, change_sys_ids)
        current = repository.load_current(session, change_sys_ids)
        versions = version_key()

        for source in sources:
            outcome.scanned += 1
            if source.change_sys_id not in claimed:
                outcome.skipped_locked += 1
                continue

            normalized = normalize_input(source)
            stored = current.get(source.change_sys_id)
            if (
                not force
                and stored is not None
                and stored.is_current_for(normalized.fingerprint, versions)
            ):
                # Same text, same prompt, same classifier. The model could
                # only repeat itself.
                outcome.skipped_current += 1
                continue

            outcome.eligible += 1
            if normalized.is_empty:
                attempt = self._attempt(
                    normalized, STATUS_EMPTY_INPUT, failure_reason=STATUS_EMPTY_INPUT
                )
            else:
                outcome.model_called += 1
                try:
                    attempt = self._call_model(normalized)
                except Exception:  # noqa: BLE001 - see below
                    # An unexpected exception is a *bug*, not an AI failure
                    # mode. It must not take the batch down with it, and it
                    # must not vanish either: the remaining records still get
                    # classified, this one is recorded as
                    # `internal_validation_error` so it stays visible and
                    # retryable, and the traceback is logged at ERROR.
                    #
                    # Logged with the change identity and nothing else - no
                    # description, no implementation plan, no close notes.
                    logger.exception(
                        "change_classification_internal_error",
                        extra={
                            "component": "change_classification",
                            "change_sys_id": normalized.change_sys_id,
                            "status": STATUS_INTERNAL_VALIDATION_ERROR,
                        },
                    )
                    attempt = self._attempt(
                        normalized,
                        STATUS_INTERNAL_VALIDATION_ERROR,
                        failure_reason=STATUS_INTERNAL_VALIDATION_ERROR,
                    )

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

            if attempt.accepted:
                written = repository.accept_classification(
                    session, attempt, current_fingerprint=classifier_fingerprint()
                )
                if written is None:
                    # The locked guard refused: the text moved, the fingerprint
                    # moved, or a newer result already landed while this one
                    # was in flight. Recording the attempt keeps the trail
                    # without letting a stale answer become current.
                    outcome.superseded += 1
                    repository.record_attempt(session, attempt)
                else:
                    previous = stored.db_change_type if stored else None
                    if attempt.change_type is not None and previous == attempt.change_type.key:
                        outcome.unchanged_label += 1
                    else:
                        outcome.changed_label += 1
            else:
                repository.record_attempt(session, attempt)

        return outcome


__all__ = [
    "DEFAULT_MIN_CONFIDENCE",
    "MAX_TRANSPORT_RETRIES",
    "ChangeClassificationService",
]
