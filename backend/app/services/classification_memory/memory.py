"""The decisions a classification has made, kept apart from the model that made them.

A classifier is a model and a prompt. Neither is stable: a model is replaced, retrained, quantised
differently or sampled differently, and the same text can come back with another label. The same
model, asked twice about the same problem, disagreed with itself on 7 of 57 problems in the
2026-10-19 comparison. A label that moves for no reason in the source is not a classification
anyone can chart, so the *decision* is kept on its own:

* the key is the **content** the classifier reads (the closed set of fields it is given,
  normalised),
  not the classifier's version, the model or the prompt;
* before a model is asked, the memory is asked. A hit is used as it stands - the same content gets
  the same label whichever model runs, and a replaced model cannot flip a label that was already
  decided. Only content the memory has not seen goes to the model, and the model's accepted
  answer is
  remembered, so it is asked once;
* a decision is **used only while its label is still in the closed vocabulary** the caller passes;
  a label the taxonomy no longer has is ignored, never coerced;
* precedence: ``human`` over ``imported`` over ``model``. A model never overwrites an earlier
  decision, whatever its origin;
* content that changes is new content: it has no decision, so the model is asked.

``imported`` is how a classification made in another database (the previous installation) is carried
over: :mod:`app.services.classification_memory.exporter` writes it as a file of keys and labels, and
:meth:`ClassificationMemory.import_rows` reads it. No business text travels except a short title
kept
for a reviewer.
"""

from __future__ import annotations

import hashlib
from collections.abc import Collection, Iterable, Mapping
from dataclasses import dataclass
from decimal import Decimal
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session, sessionmaker

from app.models.classification_memory import (
    ORIGIN_HUMAN,
    ORIGIN_IMPORTED,
    ORIGIN_MODEL,
    ORIGINS,
    ClassificationDecision,
)

TASK_CHANGE_TYPE = "change_type"
TASK_PROBLEM_NATURE = "problem_nature"

#: A higher number wins. A model's answer never replaces any earlier decision.
PRECEDENCE = {ORIGIN_MODEL: 0, ORIGIN_IMPORTED: 1, ORIGIN_HUMAN: 2}

STORED = "stored"
KEPT = "kept"
REPLACED = "replaced"


def content_key(task: str, parts: Iterable[tuple[str, str]]) -> str:
    """The identity of what a classifier reads: SHA-256 over the task and the named parts.

    Deliberately free of any version: a new prompt, a new model or a new classifier version is not a
    reason for the same text to get another label. Names are part of the key, so moving text from
    one field to another is a different question.
    """
    material = "\x1f".join([task, *(f"{name}\x1e{value}" for name, value in parts)])
    return hashlib.sha256(material.encode("utf-8")).hexdigest()


@dataclass(frozen=True)
class Decision:
    label: str
    confidence: Decimal | None
    reason: str | None
    origin: str
    model_name: str | None
    classifier_version: str | None


class ClassificationMemory:
    """Reads and writes the decisions. Every call is its own short transaction."""

    def __init__(self, session_factory: sessionmaker[Session]) -> None:
        self._session_factory = session_factory

    def lookup_many(
        self, task: str, keys: Collection[str], valid_labels: Collection[str]
    ) -> dict[str, Decision]:
        """The usable decision for each key that has one. A label outside ``valid_labels`` is not
        usable and is left out."""
        if not keys:
            return {}
        valid = set(valid_labels)
        found: dict[str, Decision] = {}
        with self._session_factory() as session:
            for begin in range(0, len(keys), 500):
                chunk = list(keys)[begin : begin + 500]
                rows = session.execute(
                    select(ClassificationDecision).where(
                        ClassificationDecision.task == task,
                        ClassificationDecision.content_key.in_(chunk),
                    )
                ).scalars()
                for row in rows:
                    if row.label in valid:
                        found[row.content_key] = Decision(
                            label=row.label,
                            confidence=row.confidence,
                            reason=row.reason,
                            origin=row.origin,
                            model_name=row.model_name,
                            classifier_version=row.classifier_version,
                        )
        return found

    def remember(
        self,
        task: str,
        key: str,
        label: str,
        *,
        origin: str = ORIGIN_MODEL,
        confidence: Decimal | None = None,
        reason: str | None = None,
        model_name: str | None = None,
        classifier_version: str | None = None,
        source_note: str | None = None,
        title: str | None = None,
    ) -> str:
        """Record one decision. Returns ``stored``, ``kept`` (an equal or stronger one exists) or
        ``replaced`` (a weaker one was replaced)."""
        if origin not in ORIGINS:
            raise ValueError(f"origin must be one of {ORIGINS}")
        with self._session_factory() as session, session.begin():
            return self._write(
                session,
                task,
                key,
                label,
                origin,
                confidence,
                reason,
                model_name,
                classifier_version,
                source_note,
                title,
            )

    @staticmethod
    def _write(
        session: Session,
        task: str,
        key: str,
        label: str,
        origin: str,
        confidence: Decimal | None,
        reason: str | None,
        model_name: str | None,
        classifier_version: str | None,
        source_note: str | None,
        title: str | None,
    ) -> str:
        existing = session.get(ClassificationDecision, (task, key))
        values: dict[str, Any] = {
            "label": label,
            "confidence": None
            if confidence is None
            else Decimal(str(confidence)).quantize(Decimal("0.001")),
            "reason": reason,
            "origin": origin,
            "model_name": model_name,
            "classifier_version": classifier_version,
            "source_note": source_note,
            "title": title,
        }
        if existing is None:
            session.add(ClassificationDecision(task=task, content_key=key, **values))
            return STORED
        if PRECEDENCE[origin] > PRECEDENCE[existing.origin]:
            for name, value in values.items():
                setattr(existing, name, value)
            return REPLACED
        return KEPT

    def import_rows(self, rows: Iterable[Mapping[str, Any]], *, source_note: str) -> dict[str, int]:
        """Import decisions made elsewhere (``origin = imported``). Counts per outcome."""
        counts = {STORED: 0, KEPT: 0, REPLACED: 0, "rejected": 0}
        with self._session_factory() as session, session.begin():
            for row in rows:
                task, key, label = row.get("task"), row.get("content_key"), row.get("label")
                if not (task and key and label):
                    counts["rejected"] += 1
                    continue
                confidence = row.get("confidence")
                outcome = self._write(
                    session,
                    str(task),
                    str(key),
                    str(label),
                    ORIGIN_IMPORTED,
                    None if confidence is None else Decimal(str(confidence)),
                    row.get("reason"),
                    row.get("model_name"),
                    row.get("classifier_version"),
                    source_note,
                    row.get("title"),
                )
                counts[outcome] += 1
        return counts

    def counts(self) -> dict[str, dict[str, int]]:
        """``{task: {origin: n}}``."""
        from sqlalchemy import func

        with self._session_factory() as session:
            rows = session.execute(
                select(
                    ClassificationDecision.task,
                    ClassificationDecision.origin,
                    func.count(),
                ).group_by(ClassificationDecision.task, ClassificationDecision.origin)
            ).all()
        out: dict[str, dict[str, int]] = {}
        for task, origin, number in rows:
            out.setdefault(task, {})[origin] = number
        return out


__all__ = [
    "KEPT",
    "ORIGIN_HUMAN",
    "ORIGIN_IMPORTED",
    "ORIGIN_MODEL",
    "REPLACED",
    "STORED",
    "TASK_CHANGE_TYPE",
    "TASK_PROBLEM_NATURE",
    "ClassificationMemory",
    "Decision",
    "content_key",
]
