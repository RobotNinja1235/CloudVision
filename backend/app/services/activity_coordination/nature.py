"""Where an activity's *nature* comes from - and whether an AI actually decided it.

The nature of an activity (מהות הפעילות: maintenance, upgrade, backup and restore,
migration, decommissioning, certificate renewal, incident remediation) is not a
ServiceNow field. It is CloudVision's own classification - ChangeForge asks a model
to read the activity's text and choose one of seven values - and it is kept on the
mirror as ``change_request.db_change_type``. It must not be confused with the
activity's *type* (סוג הפעילות: a single coordination activity, an incident
procedure, a burst), which is ServiceNow's ``u_type``.

**The value is the effective one.** Every surface that shows an activity's category
- the Activities dashboard, the Big Project table, the assistant - asks the same
question, and :func:`~app.services.changeforge.change_type.effective_change_type_of`
answers it: one of the seven categories, and the default for anything else, a NULL
included. The record shows that value too, so it never disagrees with the table the
meeting was just looking at, and an activity always has a nature.

Because it is an AI's judgement, the record says so, and says how much to trust
it. ``change_classifications`` holds the trail - which attempt is current, what the
model answered, how sure it was and when - and that trail decides what the page may
claim:

``ai``
    The current classification was **accepted** and carries the value shown. A
    model chose it; the confidence and the time are real.
``default``
    Nobody has classified it: the current row is the eligibility marker
    (``pending_default`` - waiting for a model, or the model could not be reached),
    or the activity was imported before ChangeForge and has no row at all, so the
    value is the default every such activity carries. Calling that "determined by
    AI" would be the quiet kind of wrong, so it is reported as the default it is.
``unknown``
    The mirror holds a category but no current classification vouches for it.

Read for a whole set of activities in one statement, like everything else the
record needs from the mirror. Nothing here is written.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from datetime import datetime

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models.change_analysis import (
    CLASSIFICATION_STATUS_ACCEPTED,
    CLASSIFICATION_STATUS_PENDING_DEFAULT,
    CLASSIFICATION_TYPE_CHANGE_TYPE,
    ChangeClassification,
)
from app.services.activity_coordination.detail import MirrorSummary
from app.services.changeforge.change_type import effective_change_type_of

SOURCE_AI = "ai"
SOURCE_DEFAULT = "default"
SOURCE_UNKNOWN = "unknown"


@dataclass(frozen=True)
class Nature:
    #: The nature to show: one of the seven categories, the default included.
    value: str
    #: ``ai`` / ``default`` / ``unknown`` - see the module docstring.
    source: str
    #: How sure the model said it was, 0 to 1. Only for ``ai``.
    confidence: float | None = None
    #: When the model decided. Only for ``ai``.
    classified_at: datetime | None = None
    #: Which model decided. Only for ``ai``.
    model: str | None = None


def read_natures(session: Session, summaries: Mapping[str, MirrorSummary]) -> dict[str, Nature]:
    """The nature of every activity in `summaries`, with where it came from."""
    if not summaries:
        return {}
    rows = {
        row.change_sys_id: row
        for row in session.execute(
            select(ChangeClassification).where(
                ChangeClassification.change_sys_id.in_(list(summaries)),
                ChangeClassification.classification_type == CLASSIFICATION_TYPE_CHANGE_TYPE,
                ChangeClassification.is_current.is_(True),
            )
        ).scalars()
    }

    natures: dict[str, Nature] = {}
    for sys_id, summary in summaries.items():
        value = effective_change_type_of(summary.change_type)
        row = rows.get(sys_id)
        if (
            row is not None
            and row.status == CLASSIFICATION_STATUS_ACCEPTED
            and row.classification_value == value
        ):
            natures[sys_id] = Nature(
                value=value,
                source=SOURCE_AI,
                confidence=None if row.confidence is None else float(row.confidence),
                classified_at=row.classified_at,
                model=row.model_name,
            )
        elif summary.change_type is None or (
            row is not None and row.status == CLASSIFICATION_STATUS_PENDING_DEFAULT
        ):
            natures[sys_id] = Nature(value=value, source=SOURCE_DEFAULT)
        else:
            natures[sys_id] = Nature(value=value, source=SOURCE_UNKNOWN)
    return natures


__all__ = [
    "SOURCE_AI",
    "SOURCE_DEFAULT",
    "SOURCE_UNKNOWN",
    "Nature",
    "read_natures",
]
