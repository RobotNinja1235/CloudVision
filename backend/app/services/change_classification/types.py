"""Typed inputs, outputs and statuses of a classification attempt.

Free of SQLAlchemy and of any HTTP client, so the normalisation, prompt and
parsing logic can be exercised as plain values.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
from decimal import Decimal

from app.services.change_classification.taxonomy import ChangeType

# --- attempt status -------------------------------------------------------
#
# Every attempt lands in exactly one of these, and only `accepted` may change
# `db_change_type`. The rest are recorded so an operator can tell "the model
# said something unusable" apart from "the model was unreachable" - two very
# different problems that a single `failed` would merge.

STATUS_ACCEPTED = "accepted"
STATUS_LOW_CONFIDENCE = "low_confidence"
STATUS_INVALID_JSON = "invalid_json"
STATUS_INVALID_LABEL = "invalid_label"
STATUS_INVALID_CONFIDENCE = "invalid_confidence"
STATUS_EMPTY_INPUT = "empty_input"
STATUS_MODEL_UNAVAILABLE = "model_unavailable"
STATUS_TIMEOUT = "timeout"
STATUS_INTERNAL_VALIDATION_ERROR = "internal_validation_error"

CLASSIFICATION_STATUSES: tuple[str, ...] = (
    STATUS_ACCEPTED,
    STATUS_LOW_CONFIDENCE,
    STATUS_INVALID_JSON,
    STATUS_INVALID_LABEL,
    STATUS_INVALID_CONFIDENCE,
    STATUS_EMPTY_INPUT,
    STATUS_MODEL_UNAVAILABLE,
    STATUS_TIMEOUT,
    STATUS_INTERNAL_VALIDATION_ERROR,
)

#: Statuses worth retrying soon. A malformed response or a label outside the
#: taxonomy would come back identical, so those are not in here.
TRANSPORT_STATUSES: frozenset[str] = frozenset({STATUS_MODEL_UNAVAILABLE, STATUS_TIMEOUT})


@dataclass(frozen=True)
class ClassificationInput:
    """The only fields allowed to influence a classification.

    Deliberately narrow, and deliberately missing every timing field. What a
    change is *about* has nothing to do with how long it ran, and including
    ``db_actual_duration`` would make a change silently recategorise itself
    when the lifecycle engine recomputed a metric. A field absent from this
    type cannot reach the prompt or the fingerprint by accident.
    """

    change_sys_id: str
    short_description: str | None = None
    description: str | None = None
    #: The source's own activity type (``u_type``). It is **not** evidence the model reads and
    #: it is not in the fingerprint: it only decides the one rule that needs no model (an
    #: activity raised for a fault is a fault remediation, :func:`.service.fault_reason`).
    u_type: int | None = None

    # There is deliberately nothing else here beyond that.
    #
    # ChangeForge fixes the classifier input at title plus description.
    # `assignment_group` and `business_service` are excluded on principle
    # rather than for economy: including them - even as resolved display names
    # - would tie a team or a service to an activity type, and a dashboard
    # would present that spurious association as a finding. "The network team
    # does migrations" would be a statement about who was on shift, rendered
    # as a statement about what the work was.
    #
    # It also means reassignment cannot move the fingerprint, so handing a
    # change to another group never triggers reclassification of a change
    # whose purpose has not moved.


@dataclass(frozen=True)
class NormalizedInput:
    """Canonical semantic content, ready to fingerprint and to prompt with."""

    change_sys_id: str
    #: Ordered (field, value) pairs. Absent fields are omitted, never rendered
    #: as the string "None".
    fields: tuple[tuple[str, str], ...]
    fingerprint: str
    was_truncated: bool = False

    @property
    def is_empty(self) -> bool:
        """No meaningful text at all, so there is nothing to classify."""
        return not self.fields


@dataclass(frozen=True)
class RawClassificationResponse:
    """Exactly what the model returned, before validation."""

    content: str
    model_id: str | None = None
    latency_ms: float | None = None


@dataclass(frozen=True)
class ClassificationAttempt:
    """One attempt at classifying one change.

    ``accepted`` is the single gate on writing ``db_change_type``. A rejected
    attempt is still recorded: "the model was unreachable three times" is
    exactly the kind of thing that must not be invisible.
    """

    change_sys_id: str
    status: str
    input_fingerprint: str
    change_type: ChangeType | None = None
    confidence: Decimal | None = None
    reason: str | None = None
    failure_reason: str | None = None
    model_id: str | None = None
    classifier_version: str | None = None
    prompt_version: str | None = None
    was_truncated: bool = False
    attempted_at: datetime | None = None

    @property
    def accepted(self) -> bool:
        return self.status == STATUS_ACCEPTED

    @property
    def retryable(self) -> bool:
        return self.status in TRANSPORT_STATUSES


@dataclass
class ClassificationOutcome:
    """Counters for one classification pass.

    Two dimensions again, and they overlap by design:

    * **Selection** - ``scanned``, ``eligible``, ``skipped_current``,
      ``skipped_locked``. ``eligible + skipped_current + skipped_locked ==
      scanned``.
    * **Result** - ``accepted``, ``low_confidence``, ``invalid_response``,
      ``empty_input``, ``failed_transport``. These sum to ``model_called``
      plus ``empty_input``, since an empty input never reaches the model.

    ``unchanged_label`` and ``changed_label`` are a *subset* of ``accepted``:
    an accepted result that confirms the existing label is still a real
    classification, just not a new conclusion.
    """

    scanned: int = 0
    eligible: int = 0
    skipped_current: int = 0
    skipped_locked: int = 0
    empty_input: int = 0
    model_called: int = 0
    accepted: int = 0
    low_confidence: int = 0
    invalid_response: int = 0
    failed_transport: int = 0
    unchanged_label: int = 0
    changed_label: int = 0
    #: Results the ChangeForge acceptance guard refused because the world moved
    #: while the model was thinking: the text was rewritten, the classifier
    #: fingerprint changed, or a newer result landed first. Counted separately
    #: from a rejection, because the model answered perfectly well - the answer
    #: was simply about a version of the record that no longer exists.
    superseded: int = 0
    #: Changes the model was never asked about because they are not
    #: ChangeForge-eligible - a retained baseline row with no current
    #: classification. Counted rather than silently skipped: after cutover this
    #: is the entire historical population, and an operator watching a rebuild
    #: should see that it declined the work rather than failed to find it.
    skipped_ineligible: int = 0
    #: Changes whose type came from the decision memory (the same text, decided before), so the
    #: model was not asked. Part of ``accepted``; never part of ``model_called``.
    from_memory: int = 0
    #: Activities classified by the one rule that needs no model (``u_type`` says a fault).
    from_rule: int = 0
    #: (change_sys_id, status) for anything not accepted. Codes, never text.
    rejections: list[tuple[str, str]] = field(default_factory=list)

    def __add__(self, other: ClassificationOutcome) -> ClassificationOutcome:
        return ClassificationOutcome(
            scanned=self.scanned + other.scanned,
            eligible=self.eligible + other.eligible,
            skipped_current=self.skipped_current + other.skipped_current,
            skipped_locked=self.skipped_locked + other.skipped_locked,
            empty_input=self.empty_input + other.empty_input,
            model_called=self.model_called + other.model_called,
            accepted=self.accepted + other.accepted,
            low_confidence=self.low_confidence + other.low_confidence,
            invalid_response=self.invalid_response + other.invalid_response,
            failed_transport=self.failed_transport + other.failed_transport,
            unchanged_label=self.unchanged_label + other.unchanged_label,
            changed_label=self.changed_label + other.changed_label,
            superseded=self.superseded + other.superseded,
            skipped_ineligible=self.skipped_ineligible + other.skipped_ineligible,
            from_memory=self.from_memory + other.from_memory,
            from_rule=self.from_rule + other.from_rule,
            rejections=self.rejections + other.rejections,
        )

    def record(self, attempt: ClassificationAttempt) -> None:
        """Count one attempt against the result dimension."""
        if attempt.status == STATUS_ACCEPTED:
            self.accepted += 1
            return
        self.rejections.append((attempt.change_sys_id, attempt.status))
        if attempt.status == STATUS_LOW_CONFIDENCE:
            self.low_confidence += 1
        elif attempt.status == STATUS_EMPTY_INPUT:
            self.empty_input += 1
        elif attempt.status in TRANSPORT_STATUSES:
            self.failed_transport += 1
        else:
            self.invalid_response += 1


__all__ = [
    "CLASSIFICATION_STATUSES",
    "STATUS_ACCEPTED",
    "STATUS_EMPTY_INPUT",
    "STATUS_INTERNAL_VALIDATION_ERROR",
    "STATUS_INVALID_CONFIDENCE",
    "STATUS_INVALID_JSON",
    "STATUS_INVALID_LABEL",
    "STATUS_LOW_CONFIDENCE",
    "STATUS_MODEL_UNAVAILABLE",
    "STATUS_TIMEOUT",
    "TRANSPORT_STATUSES",
    "ClassificationAttempt",
    "ClassificationInput",
    "ClassificationOutcome",
    "NormalizedInput",
    "RawClassificationResponse",
]
