"""Cross-source correlation between WhatsApp messages and source records.

The rule that shapes this table: **one row per (message, record) pair.**

The same pair can be supported by several independent signals - a change
number in the text, a close timestamp, a matching service name, semantic
similarity. Each of those is *evidence for the same link*, not a separate
relationship. Writing one row per signal would inflate every analytic that
counts operational events, which is precisely the double-counting the project
forbids. So evidence accumulates inside one JSONB payload on one row, and the
database refuses a second row for the pair.
"""

from __future__ import annotations

from decimal import Decimal
from typing import Any

from sqlalchemy import (
    BigInteger,
    CheckConstraint,
    ForeignKey,
    Index,
    Numeric,
    String,
    UniqueConstraint,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base
from app.models.common import TimestampMixin

#: A link starts as a candidate; review or a confident rule promotes it.
CORRELATION_STATUSES = ("candidate", "confirmed", "rejected")


class MessageRecordLink(Base, TimestampMixin):
    """A link between one canonical WhatsApp message and one source record."""

    __tablename__ = "message_record_links"
    __table_args__ = (
        # The core anti-double-counting guarantee.
        UniqueConstraint("whatsapp_message_id", "source_record_id", name="uq_message_record_pair"),
        CheckConstraint(
            "confidence IS NULL OR (confidence >= 0 AND confidence <= 1)",
            name="confidence_between_zero_and_one",
        ),
        CheckConstraint(
            "correlation_status IN ('" + "', '".join(CORRELATION_STATUSES) + "')",
            name="correlation_status_allowed",
        ),
        Index("ix_message_record_links_source_record_id", "source_record_id"),
        Index("ix_message_record_links_confidence", "confidence"),
    )

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    whatsapp_message_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("whatsapp_messages.id", ondelete="CASCADE"), nullable=False
    )
    source_record_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("source_records.id", ondelete="CASCADE"), nullable=False
    )
    confidence: Mapped[Decimal | None] = mapped_column(Numeric(5, 4), nullable=True)
    correlation_status: Mapped[str] = mapped_column(
        String(16), nullable=False, server_default="candidate"
    )
    #: Accumulated signals for this pair, for example::
    #:
    #:     {"record_number": {"matched": true, "value": "CHG0012345"},
    #:      "time_proximity": {"seconds": 180},
    #:      "semantic_similarity": {"score": 0.88, "model_version": "..."}}
    #:
    #: Shape is validated in application code, not by PostgreSQL, so the
    #: signal set can grow without a migration.
    evidence: Mapped[dict[str, Any]] = mapped_column(
        JSONB, nullable=False, server_default="{}", default=dict
    )


__all__ = ["CORRELATION_STATUSES", "MessageRecordLink"]
