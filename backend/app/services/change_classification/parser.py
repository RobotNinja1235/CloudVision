"""Validating what the model returned.

Nothing here trusts the model. A local model will occasionally wrap its JSON
in a code fence, add a sentence of preamble, return a label that is not in the
taxonomy, or emit a confidence of ``95`` meaning 95%. Each of those is a
different rejection with a different status, because "the model said something
unusable" and "the model is unreachable" need different responses from an
operator.

The one thing that is *not* forgiving is the vocabulary. A label outside the
seven is rejected, never coerced to the nearest match: a closed vocabulary
that guesses is not closed.
"""

from __future__ import annotations

import json
import re
from decimal import Decimal, InvalidOperation
from typing import Any

from app.services.change_classification.exceptions import ClassificationResponseError
from app.services.change_classification.taxonomy import ChangeType
from app.services.change_classification.types import (
    STATUS_INVALID_CONFIDENCE,
    STATUS_INVALID_JSON,
    STATUS_INVALID_LABEL,
)

#: Longest rationale kept. The model is asked for one sentence; this is the
#: enforcement. Truncated rather than rejected - an over-long reason is a
#: cosmetic flaw, not a reason to discard a correct classification.
MAX_REASON_CHARS = 500

#: Confidence is stored as NUMERIC(5, 4), so four decimal places.
CONFIDENCE_QUANTUM = Decimal("0.0001")

_FENCE = re.compile(r"^\s*```(?:json)?\s*(.*?)\s*```\s*$", re.DOTALL)
_OBJECT = re.compile(r"\{.*\}", re.DOTALL)


class ParsedClassification:
    """A structurally valid model answer."""

    __slots__ = ("change_type", "confidence", "reason", "was_reason_truncated")

    def __init__(
        self,
        change_type: ChangeType,
        confidence: Decimal,
        reason: str | None,
        was_reason_truncated: bool = False,
    ) -> None:
        self.change_type = change_type
        self.confidence = confidence
        self.reason = reason
        self.was_reason_truncated = was_reason_truncated


def extract_json_object(content: str) -> dict[str, Any]:
    """Pull the JSON object out of a model response.

    Tolerates a code fence and surrounding prose, because local models add
    both routinely and rejecting a correct classification over a stray "Here
    you go:" would be pedantry. It does not tolerate ambiguity: if no object
    can be found, or it is not an object, that is an ``invalid_json``.
    """
    if not content or not content.strip():
        raise ClassificationResponseError(STATUS_INVALID_JSON)

    candidate = content.strip()
    fenced = _FENCE.match(candidate)
    if fenced:
        candidate = fenced.group(1).strip()

    try:
        payload = json.loads(candidate)
    except (json.JSONDecodeError, ValueError):
        match = _OBJECT.search(candidate)
        if match is None:
            raise ClassificationResponseError(STATUS_INVALID_JSON) from None
        try:
            payload = json.loads(match.group(0))
        except (json.JSONDecodeError, ValueError):
            raise ClassificationResponseError(STATUS_INVALID_JSON) from None

    if not isinstance(payload, dict):
        raise ClassificationResponseError(STATUS_INVALID_JSON)
    return payload


def parse_confidence(value: Any) -> Decimal:
    """Coerce the confidence, or reject it.

    A bare ``95`` is **not** silently read as 95%. The contract says a number
    in [0, 1]; guessing that the model meant percent would turn a
    specification violation into a confident, possibly wrong acceptance.
    """
    if isinstance(value, bool) or value is None:
        raise ClassificationResponseError(STATUS_INVALID_CONFIDENCE)
    try:
        confidence = Decimal(str(value))
    except (InvalidOperation, TypeError, ValueError):
        raise ClassificationResponseError(STATUS_INVALID_CONFIDENCE) from None

    if not confidence.is_finite() or not (Decimal(0) <= confidence <= Decimal(1)):
        raise ClassificationResponseError(STATUS_INVALID_CONFIDENCE)
    return confidence.quantize(CONFIDENCE_QUANTUM)


def parse_reason(value: Any) -> tuple[str | None, bool]:
    if value is None:
        return None, False
    if not isinstance(value, str):
        # A structured "reason" is not a rationale; drop it rather than
        # stringifying a dict into the provenance record.
        return None, False
    cleaned = " ".join(value.split())
    if not cleaned:
        return None, False
    if len(cleaned) > MAX_REASON_CHARS:
        return cleaned[:MAX_REASON_CHARS].rstrip() + "…", True
    return cleaned, False


def parse_classification(content: str) -> ParsedClassification:
    """Validate a raw model response into a usable classification."""
    payload = extract_json_object(content)

    label = payload.get("label")
    if not isinstance(label, str) or not label.strip():
        raise ClassificationResponseError(STATUS_INVALID_LABEL)
    try:
        change_type = ChangeType.from_label(label)
    except ValueError:
        # Includes the injection case: a model persuaded to answer
        # "Decommission everything" is stopped here, before the database.
        raise ClassificationResponseError(STATUS_INVALID_LABEL) from None

    confidence = parse_confidence(payload.get("confidence"))
    reason, truncated = parse_reason(payload.get("reason"))
    return ParsedClassification(change_type, confidence, reason, truncated)


__all__ = [
    "CONFIDENCE_QUANTUM",
    "MAX_REASON_CHARS",
    "ParsedClassification",
    "extract_json_object",
    "parse_classification",
    "parse_confidence",
    "parse_reason",
]
