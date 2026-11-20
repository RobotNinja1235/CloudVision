"""A decision a classification made, kept apart from the model that made it.

See :mod:`app.services.classification_memory`: one row per (task, content), the label chosen for it,
and who chose it. The same content gets the same label whichever model runs.
"""

from __future__ import annotations

from datetime import datetime
from decimal import Decimal

from sqlalchemy import CheckConstraint, Numeric, String, Text
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base
from app.models.common import utc_now_column

ORIGIN_MODEL = "model"
ORIGIN_IMPORTED = "imported"
ORIGIN_HUMAN = "human"
ORIGINS = (ORIGIN_MODEL, ORIGIN_IMPORTED, ORIGIN_HUMAN)


class ClassificationDecision(Base):
    __tablename__ = "classification_decisions"
    __table_args__ = (
        CheckConstraint(
            "origin IN ('model', 'imported', 'human')",
            name="ck_classification_decisions_origin_allowed",
        ),
    )

    task: Mapped[str] = mapped_column(String(32), primary_key=True)
    content_key: Mapped[str] = mapped_column(String(64), primary_key=True)
    label: Mapped[str] = mapped_column(String(64), nullable=False)
    confidence: Mapped[Decimal | None] = mapped_column(Numeric(4, 3), nullable=True)
    reason: Mapped[str | None] = mapped_column(Text, nullable=True)
    origin: Mapped[str] = mapped_column(String(16), nullable=False)
    model_name: Mapped[str | None] = mapped_column(Text, nullable=True)
    classifier_version: Mapped[str | None] = mapped_column(String(64), nullable=True)
    source_note: Mapped[str | None] = mapped_column(Text, nullable=True)
    title: Mapped[str | None] = mapped_column(Text, nullable=True)
    recorded_at: Mapped[datetime] = utc_now_column()
