"""Conversations, turns, and what each answer was based on.

Three tables, and the separation between them is the point.

A **conversation** groups turns. A **message** is one turn, user or assistant.
A **message source** is one piece of evidence an assistant answer stood on.

What is deliberately *not* here: the records themselves. A source row carries a
reference - table, identity, number, and the Phase 10 document and chunk it came
from - and never a copy of the change or the conversation text. Copying source
content into chat history would create a second, ageing account of the truth,
and the next turn would have to choose which one to believe. It reads the
current one, always; this is a record of what was cited, not of what was true.

Also not here: any hidden reasoning. The stored assistant content is the answer
the user was shown.

Identifiers are ``BigInteger`` autoincrement, matching every other table in this
schema rather than the UUIDs the planning sketch suggested. A conversation is
local, private and sequential; there is nothing to reconcile across systems and
no reason to be the one table that identifies itself differently.
"""

from __future__ import annotations

from datetime import datetime
from typing import Any

from sqlalchemy import (
    BigInteger,
    CheckConstraint,
    Float,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
    UniqueConstraint,
    desc,
)
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base
from app.models.common import TimestampMixin, TimestampTZ, metadata_column, utc_now_column

#: Who produced a message. Two roles only: there is no system-prompt row,
#: because the prompt is constructed per turn and is not conversation content.
ROLE_USER = "user"
ROLE_ASSISTANT = "assistant"
MESSAGE_ROLES: tuple[str, ...] = (ROLE_USER, ROLE_ASSISTANT)


class AiConversation(Base, TimestampMixin):
    """One thread of questions and answers.

    Phase 15.2 made a thread into a *session* a person keeps, reopens and
    tidies up, which needs two facts the thread never had to record.

    ``last_message_at`` is the activity signal the history list sorts on.
    ``updated_at`` cannot serve: it moves when a title is edited, so renaming
    an old conversation would jump it to the top of the list as though it had
    been spoken to. Deriving it from ``MAX(ai_messages.created_at)`` instead
    would mean a join or a subquery per row for every page of history.

    ``deleted_at`` is the whole of delete. Messages and their sources are never
    removed: an assistant answer is a record of what CloudVision said and what
    it stood on, and a row that quietly deletes its own evidence is worse than
    one that stays. Hiding the thread is what the user asked for; destroying
    the trail is not.
    """

    __tablename__ = "ai_conversations"
    __table_args__ = (
        # The history list in one index: live rows only, newest activity
        # first. `id` breaks ties so a page boundary cannot show or skip a
        # row when two conversations share a timestamp.
        Index(
            "ix_ai_conversations_activity",
            "deleted_at",
            desc("last_message_at"),
            desc("id"),
        ),
    )

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    #: A truncation of the first question. Deterministic on purpose - naming a
    #: conversation is not worth a model call, and a generated title is one
    #: more thing that can be wrong.
    title: Mapped[str | None] = mapped_column(String(256), nullable=True)
    #: When this conversation was last spoken to. Null until its first turn.
    last_message_at: Mapped[datetime | None] = mapped_column(TimestampTZ, nullable=True)
    #: When the user hid it. Null means live.
    deleted_at: Mapped[datetime | None] = mapped_column(TimestampTZ, nullable=True)
    extra: Mapped[dict[str, Any]] = metadata_column()


class AiMessage(Base):
    """One turn.

    Assistant turns carry the provenance worth keeping: which route answered,
    which model was reported as answering, how long each stage took, and
    whether the turn ended without usable evidence. That last flag is a fact
    about the answer and not a failure - "CloudVision has nothing on this" is a
    correct outcome, and being able to count how often it happens is how anyone
    notices the index has a hole.
    """

    __tablename__ = "ai_messages"
    __table_args__ = (
        CheckConstraint(
            "role IN ('" + "', '".join(MESSAGE_ROLES) + "')", name="ai_messages_role_allowed"
        ),
        Index("ix_ai_messages_conversation", "conversation_id", "id"),
    )

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    conversation_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("ai_conversations.id", ondelete="CASCADE"), nullable=False
    )
    role: Mapped[str] = mapped_column(String(16), nullable=False)
    content: Mapped[str] = mapped_column(Text, nullable=False)
    created_at: Mapped[datetime] = utc_now_column()
    #: ``structured``, ``semantic``, ``hybrid`` or ``clarification``.
    route: Mapped[str | None] = mapped_column(String(16), nullable=True)
    #: The alias the gateway reported as having answered. Provenance, never a
    #: credential and never an endpoint.
    model: Mapped[str | None] = mapped_column(String(128), nullable=True)
    model_version: Mapped[str | None] = mapped_column(String(64), nullable=True)
    latency_ms: Mapped[int | None] = mapped_column(Integer, nullable=True)
    insufficient_evidence: Mapped[bool | None] = mapped_column(nullable=True)
    #: Per-stage timings and the resolved plan summary. Counters and
    #: identifiers, never source content.
    extra: Mapped[dict[str, Any]] = metadata_column()


class AiMessageSource(Base):
    """One evidence item an assistant answer cited.

    The unique constraint is on ``(message_id, evidence_id)``: an answer refers
    to ``S1`` once, and attaching the same evidence twice would show the reader
    one record as two independent corroborations of the same claim.
    """

    __tablename__ = "ai_message_sources"
    __table_args__ = (
        UniqueConstraint("message_id", "evidence_id", name="uq_ai_message_sources_evidence"),
        Index("ix_ai_message_sources_message", "message_id", "ordinal"),
    )

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    message_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("ai_messages.id", ondelete="CASCADE"), nullable=False
    )
    #: ``S1``, ``Q1`` - the handle the answer text refers to.
    evidence_id: Mapped[str] = mapped_column(String(16), nullable=False)
    #: ``semantic``, ``exact_record`` or ``structured``.
    evidence_type: Mapped[str] = mapped_column(String(24), nullable=False)
    ordinal: Mapped[int] = mapped_column(Integer, nullable=False, server_default="0")

    source_kind: Mapped[str | None] = mapped_column(String(32), nullable=True)
    source_table: Mapped[str | None] = mapped_column(String(128), nullable=True)
    source_identity: Mapped[str | None] = mapped_column(String(128), nullable=True)
    source_reference: Mapped[str | None] = mapped_column(String(128), nullable=True)

    #: Phase 10 provenance, so an answer stays inspectable back to the exact
    #: generation and chunk that produced it.
    search_generation_id: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    search_document_id: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    search_chunk_index: Mapped[int | None] = mapped_column(Integer, nullable=True)
    score: Mapped[float | None] = mapped_column(Float, nullable=True)

    source_timestamp: Mapped[datetime | None] = mapped_column(TimestampTZ, nullable=True)
    extra: Mapped[dict[str, Any]] = metadata_column()


__all__ = [
    "MESSAGE_ROLES",
    "ROLE_ASSISTANT",
    "ROLE_USER",
    "AiConversation",
    "AiMessage",
    "AiMessageSource",
]
