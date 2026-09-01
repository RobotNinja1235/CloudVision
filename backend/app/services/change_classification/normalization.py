"""Canonical semantic input, and the fingerprint derived from it.

The fingerprint is what stops the local model being called every thirty
minutes. A sync that only advanced ``sys_updated_on``, moved a planned date or
recomputed a Phase 06 metric produces the *same* fingerprint, so nothing is
reclassified. An edited description produces a different one, so it is.

Two properties matter:

* **Deterministic.** Fixed field order, fixed separators, UTF-8, no clock and
  no request id. The same record must fingerprint identically in the sync
  process and in the rebuild command.
* **Semantic.** Exactly the content handed to the model is what gets hashed.
  Fingerprinting more than the prompt sees would cause pointless
  reclassification; fingerprinting less would miss a real change.
"""

from __future__ import annotations

import hashlib
import unicodedata

from app.services.change_classification.types import (
    ClassificationInput,
    NormalizedInput,
)

#: Field order, highest signal first. Also the truncation priority: if the
#: budget runs out, it runs out on the least informative field.
#:
#: **Two fields, and deliberately no more.** ChangeForge fixes the classifier
#: input at ``short_description + description``. ``assignment_group`` and
#: ``business_service`` are excluded on principle rather than for economy: they
#: would tie a team or a service to an activity type, and a dashboard would
#: then present that spurious association as a finding. ``implementation_plan``
#: is gone because the amendment stopped mirroring it at all.
FIELD_ORDER: tuple[str, ...] = (
    "short_description",
    "description",
)

#: Total budget for the semantic payload, in characters. Bounded so one
#: pathological 200 kB description cannot exhaust a local model's context or
#: stall a sync cycle.
MAX_INPUT_CHARS = 6_000

#: Per-field ceiling, applied before the total budget.
MAX_FIELD_CHARS = 4_000

#: Marker left in place of removed text, so a reader of the prompt can see
#: that something was cut rather than wondering why a plan ends mid-sentence.
TRUNCATION_MARKER = " […truncated]"

#: Version of this canonicalisation. Bump it when the normalisation rules
#: change meaningfully, so existing fingerprints are correctly invalidated.
#:
#: ``norm-v2`` under ChangeForge: the field set changed, so every pre-amendment
#: fingerprint is correctly invalidated rather than silently reused against a
#: different payload.
NORMALIZATION_VERSION = "norm-v2"


def normalize_text(value: str | None) -> str | None:
    """Collapse whitespace without destroying structure.

    Paragraph boundaries survive because a blank line between two steps of a
    described procedure carries meaning. Hebrew and mixed Hebrew/English text
    passes through unchanged apart from NFC composition, which makes two
    visually identical strings hash identically.
    """
    if value is None:
        return None

    text = unicodedata.normalize("NFC", value).replace("\r\n", "\n").replace("\r", "\n")
    paragraphs: list[str] = []
    for block in text.split("\n\n"):
        lines = [" ".join(line.split()) for line in block.split("\n")]
        joined = "\n".join(line for line in lines if line)
        if joined:
            paragraphs.append(joined)

    collapsed = "\n\n".join(paragraphs).strip()
    return collapsed or None


def _truncate(value: str, limit: int) -> tuple[str, bool]:
    if len(value) <= limit:
        return value, False
    keep = max(limit - len(TRUNCATION_MARKER), 0)
    return value[:keep] + TRUNCATION_MARKER, True


def normalize_input(source: ClassificationInput) -> NormalizedInput:
    """Build the canonical field list and its fingerprint.

    A NULL or blank source field is *omitted*, never rendered as ``"None"``
    or ``"null"``: those are three characters of noise that the model would
    reasonably read as content.
    """
    truncated = False
    fields: list[tuple[str, str]] = []
    remaining = MAX_INPUT_CHARS

    for name in FIELD_ORDER:
        cleaned = normalize_text(getattr(source, name, None))
        if not cleaned:
            continue

        cleaned, field_cut = _truncate(cleaned, MAX_FIELD_CHARS)
        truncated = truncated or field_cut

        if remaining <= 0:
            # Budget exhausted by higher-priority fields. Dropping the rest is
            # deterministic, which is what keeps the fingerprint stable.
            truncated = True
            break
        if len(cleaned) > remaining:
            cleaned, _ = _truncate(cleaned, remaining)
            truncated = True

        fields.append((name, cleaned))
        remaining -= len(cleaned)

    return NormalizedInput(
        change_sys_id=source.change_sys_id,
        fields=tuple(fields),
        fingerprint=fingerprint_fields(tuple(fields)),
        was_truncated=truncated,
    )


def fingerprint_fields(fields: tuple[tuple[str, str], ...]) -> str:
    """SHA-256 over the canonical payload.

    SHA-256 rather than :func:`hash`, whose value is randomised per process by
    PYTHONHASHSEED - two processes would disagree about whether anything had
    changed, and the model would be called at random.

    The field name is included alongside its value so moving text from
    ``short_description`` into ``description`` counts as a change: it alters
    what the model is told, so it should alter the fingerprint.
    """
    payload = "\n".join(f"{name}\x1f{value}" for name, value in fields)
    material = f"{NORMALIZATION_VERSION}\x1e{payload}"
    return hashlib.sha256(material.encode("utf-8")).hexdigest()


__all__ = [
    "FIELD_ORDER",
    "MAX_FIELD_CHARS",
    "MAX_INPUT_CHARS",
    "NORMALIZATION_VERSION",
    "TRUNCATION_MARKER",
    "fingerprint_fields",
    "normalize_input",
    "normalize_text",
]
