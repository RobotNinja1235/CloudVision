"""What a database has classified, as decisions: the source of an export and of a comparison.

For every Change with a current accepted type and every problem with an accepted nature, the
content key (the same one the classifiers use), the label, how sure it was and who made it - and
whether that label was made for the text the record holds *now* (``current``). Only a label made
for the present text is exported: a label whose text has since moved is not a decision about this
content.

Read-only: it reads one session and never writes to it.
"""

from __future__ import annotations

from collections.abc import Iterator
from dataclasses import dataclass
from decimal import Decimal
from typing import Any

from sqlalchemy import select, text
from sqlalchemy.orm import Session

from app.models.record_facts import RecordClassification
from app.models.record_taxonomy import TASK_PROBLEM_NATURE as PROBLEM_TASK
from app.models.servicenow import PROBLEM_TABLE, Problem
from app.services.change_classification import repository
from app.services.change_classification.normalization import normalize_input
from app.services.classification_memory.memory import (
    TASK_CHANGE_TYPE,
    TASK_PROBLEM_NATURE,
    content_key,
)
from app.services.record_facts.problem_nature import evidence_of
from app.services.servicenow import presentation
from app.services.servicenow import vocabulary as servicenow_vocabulary


@dataclass(frozen=True)
class Classified:
    task: str
    record_id: str
    content_key: str
    label: str
    confidence: Decimal | None
    reason: str | None
    model_name: str | None
    classifier_version: str | None
    title: str | None
    #: The label was made for the text the record holds now.
    current: bool

    def as_row(self) -> dict[str, Any]:
        return {
            "task": self.task,
            "content_key": self.content_key,
            "label": self.label,
            "confidence": None if self.confidence is None else str(self.confidence),
            "reason": self.reason,
            "model_name": self.model_name,
            "classifier_version": self.classifier_version,
            "title": self.title,
        }


def changes(session: Session) -> Iterator[Classified]:
    """Every Change with a current accepted type."""
    rows = session.execute(
        text(
            "SELECT change_sys_id, classification_value, confidence, reason, model_name, "
            "classifier_version, input_fingerprint FROM change_classifications "
            "WHERE is_current AND status = 'accepted' AND classification_value IS NOT NULL "
            "AND classification_type = 'change_type'"
        )
    ).all()
    by_id = {row[0]: row for row in rows}
    for source in repository.load_inputs(session, list(by_id)):
        normalized = normalize_input(source)
        if normalized.is_empty:
            continue
        _id, label, confidence, reason, model, version, stored_fingerprint = by_id[
            source.change_sys_id
        ]
        yield Classified(
            task=TASK_CHANGE_TYPE,
            record_id=source.change_sys_id,
            content_key=content_key(TASK_CHANGE_TYPE, normalized.fields),
            label=label,
            confidence=confidence,
            reason=reason,
            model_name=model,
            classifier_version=version,
            title=(normalized.fields[0][1][:200] if normalized.fields else None),
            current=stored_fingerprint == normalized.fingerprint,
        )


def problems(session: Session) -> Iterator[Classified]:
    """Every problem with an accepted nature."""
    rows = session.execute(
        select(Problem, RecordClassification)
        .join(
            RecordClassification,
            (RecordClassification.source_table == PROBLEM_TABLE)
            & (RecordClassification.source_sys_id == Problem.sys_id)
            & (RecordClassification.task == PROBLEM_TASK),
        )
        .where(RecordClassification.status == "accepted", RecordClassification.label.is_not(None))
    ).all()
    for problem, classification in rows:
        evidence = evidence_of(
            problem.short_description,
            servicenow_vocabulary.problem_description_of(problem),
            presentation.classification_context(servicenow_vocabulary.PROBLEM, problem),
        )
        if evidence.is_empty:
            continue
        yield Classified(
            task=TASK_PROBLEM_NATURE,
            record_id=problem.sys_id,
            content_key=evidence.memory_key,
            label=str(classification.label),
            confidence=classification.confidence,
            reason=classification.reason,
            model_name=classification.model_name,
            classifier_version=classification.classifier_version,
            title=(evidence.title or "")[:200] or None,
            current=classification.input_fingerprint == evidence.fingerprint,
        )


def everything(session: Session) -> Iterator[Classified]:
    yield from changes(session)
    yield from problems(session)
