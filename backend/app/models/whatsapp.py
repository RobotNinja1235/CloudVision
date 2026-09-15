"""WhatsApp canonical messages, import provenance and conversation grouping.

The central design decision is the split between a *message* and its
*occurrences*:

* ``whatsapp_messages`` holds one row per logical message, identified by a
  fingerprint.
* ``whatsapp_message_occurrences`` holds one row per time that message was
  seen inside a specific import.

Exports overlap. Re-importing the same conversation must add occurrence rows
and nothing else, so counting messages never double-counts a real-world
event. The database enforces this: the fingerprint is unique.

The fingerprint algorithm itself belongs to the ingestion phase. Only the
uniqueness guarantee is created here.
"""

from __future__ import annotations

from datetime import datetime
from typing import Any

from sqlalchemy import (
    BigInteger,
    Boolean,
    CheckConstraint,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
    UniqueConstraint,
    text,
)
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base
from app.models.common import TimestampMixin, TimestampTZ, metadata_column, utc_now_column

#: What a timestamped export line is. Mirrors
#: :class:`~app.services.whatsapp.types.WhatsAppMessageKind`; declared here so
#: the database constraint does not depend on the service layer.
WHATSAPP_MESSAGE_KINDS: tuple[str, ...] = ("authored", "system")


class WhatsAppMessage(Base):
    """One canonical logical WhatsApp message.

    Deliberately not tied to any export file: the same message may have
    arrived through several exports. ``fingerprint`` is the logical identity
    and is unique.

    **Not :class:`TimestampMixin`.** It carries ``created_at`` and
    ``updated_at``, and the second one cannot mean anything here:
    ``repository.upsert_messages`` uses ``ON CONFLICT DO NOTHING`` on purpose, so
    a canonical row is never updated after insert and ``updated_at`` could only
    ever repeat ``created_at``. ``created_at`` is declared directly instead - when
    a row was first stored is a real fact. See
    ``docs/architecture/WHATSAPP_COLUMN_REVIEW.md``.
    """

    __tablename__ = "whatsapp_messages"
    __table_args__ = (
        UniqueConstraint("fingerprint", name="uq_whatsapp_messages_fingerprint"),
        CheckConstraint(
            "kind IN ('" + "', '".join(WHATSAPP_MESSAGE_KINDS) + "')",
            name="kind_allowed",
        ),
        Index("ix_whatsapp_messages_message_timestamp", "message_timestamp"),
        Index("ix_whatsapp_messages_sender_normalized", "sender_normalized"),
    )

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    #: Computed by the ingestion phase from normalised content, not raw text.
    fingerprint: Mapped[str] = mapped_column(String(128), nullable=False)
    #: Which algorithm produced the fingerprint. Kept so a future change to
    #: message identity is a visible, versioned event rather than a silent
    #: reinterpretation of everything already stored.
    fingerprint_version: Mapped[str | None] = mapped_column(String(64), nullable=True)
    #: `authored` or `system`. A group-membership notice is not a message
    #: somebody wrote, and storing both as authored would put a phantom
    #: participant into every per-sender count.
    kind: Mapped[str] = mapped_column(String(16), nullable=False, server_default="authored")
    message_timestamp: Mapped[datetime | None] = mapped_column(TimestampTZ, nullable=True)
    sender_raw: Mapped[str | None] = mapped_column(Text, nullable=True)
    sender_normalized: Mapped[str | None] = mapped_column(Text, nullable=True)
    message_text: Mapped[str] = mapped_column(Text, nullable=False)
    normalized_text: Mapped[str | None] = mapped_column(Text, nullable=True)
    #: The export said this message had been edited. A source fact, worth
    #: knowing; nothing is recorded about what it said before, because a
    #: WhatsApp export only carries the current text.
    #:
    #: A real column since Phase 17.1. Both this and `noc_origin` lived in a
    #: JSONB `metadata` payload that held exactly these two booleans, fixed
    #: since the schema was written - unqueryable without a JSON operator,
    #: not usefully indexable, and not flexible in any way that was ever used.
    edited: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default=text("false"))
    #: The body opened with the export's NOC attribution line. Textual, and
    #: deliberately so: sender identity does not establish NOC origin, because
    #: in this deployment one person relays everything.
    noc_origin: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default=text("false"))
    created_at: Mapped[datetime] = utc_now_column()


class WhatsAppMessageOccurrence(Base):
    """Evidence that a canonical message appeared in one specific import.

    This is the provenance half of the duplicate-protection design: it can
    answer "which exports contained this message" without ever duplicating
    the message itself.
    """

    __tablename__ = "whatsapp_message_occurrences"
    __table_args__ = (
        # Position within an import is the occurrence identity. Re-importing
        # the same file therefore cannot create a second occurrence row.
        UniqueConstraint(
            "source_import_id", "source_message_index", name="uq_whatsapp_occurrence_position"
        ),
        Index("ix_whatsapp_message_occurrences_message_id", "whatsapp_message_id"),
    )

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    whatsapp_message_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("whatsapp_messages.id", ondelete="CASCADE"), nullable=False
    )
    source_import_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("source_imports.id", ondelete="CASCADE"), nullable=False
    )
    #: Zero-based position of the message within the export.
    source_message_index: Mapped[int] = mapped_column(Integer, nullable=False)
    source_line_start: Mapped[int | None] = mapped_column(Integer, nullable=True)
    source_line_end: Mapped[int | None] = mapped_column(Integer, nullable=True)
    #: The unparsed header text, kept so a parsing change stays auditable.
    raw_timestamp_text: Mapped[str | None] = mapped_column(Text, nullable=True)
    raw_sender_text: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = utc_now_column()


class ConversationGroup(Base, TimestampMixin):
    """An analytical grouping of messages into one discussion.

    Grouping is an interpretation, not a fact, so it lives beside the
    messages rather than as a column on them. A message may belong to several
    groups produced by different algorithm versions, which is why the join
    table exists instead of a ``conversation_id`` on the message.

    The scope columns make a group *reproducible*. A grouping run is defined
    by which import it read, which algorithm decided the boundaries, and
    which gap that algorithm used; two runs agreeing on all three must
    produce the same groups, and the partial unique index below makes a
    second copy impossible. Changing the gap produces a genuinely different
    grouping rather than silently reusing the old rows.
    """

    __tablename__ = "conversation_groups"
    __table_args__ = (
        # Deterministic identity for an import-scoped grouping. Partial, so
        # a future grouping that is not derived from one import is not forced
        # into this shape.
        Index(
            "uq_conversation_groups_scope",
            "source_import_id",
            "algorithm_version",
            "effective_gap_seconds",
            "start_source_message_index",
            unique=True,
            postgresql_where=text("source_import_id IS NOT NULL"),
        ),
        Index("ix_conversation_groups_started_at", "started_at"),
        Index("ix_conversation_groups_source_import_id", "source_import_id"),
    )

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    group_type: Mapped[str] = mapped_column(String(64), nullable=False)
    title: Mapped[str | None] = mapped_column(Text, nullable=True)
    started_at: Mapped[datetime | None] = mapped_column(TimestampTZ, nullable=True)
    ended_at: Mapped[datetime | None] = mapped_column(TimestampTZ, nullable=True)
    confidence: Mapped[float | None] = mapped_column(nullable=True)
    #: The semantic grouping version, for example ``whatsapp-conversation-v1``.
    algorithm_version: Mapped[str | None] = mapped_column(String(64), nullable=True)
    #: Which import's occurrence order produced this group. Null for a
    #: grouping that is not scoped to a single import.
    source_import_id: Mapped[int | None] = mapped_column(
        BigInteger, ForeignKey("source_imports.id", ondelete="CASCADE"), nullable=True
    )
    #: The silence threshold the run actually used. Part of the identity
    #: because the same algorithm with a different gap is a different result.
    effective_gap_seconds: Mapped[int | None] = mapped_column(Integer, nullable=True)
    #: Occurrence positions the group spans, in the import's own numbering.
    start_source_message_index: Mapped[int | None] = mapped_column(Integer, nullable=True)
    end_source_message_index: Mapped[int | None] = mapped_column(Integer, nullable=True)
    extra: Mapped[dict[str, Any]] = metadata_column()


class ConversationGroupMessage(Base):
    """Membership of one message *occurrence* in a conversation group.

    Occurrence-based, not message-based. The same canonical message can
    legitimately appear twice inside one export - exports record minute
    precision, so two identical messages a few seconds apart share a
    fingerprint - and a membership keyed on the canonical message would
    silently drop the second appearance and corrupt the position ordering.
    """

    __tablename__ = "conversation_group_messages"
    __table_args__ = (
        UniqueConstraint(
            "conversation_group_id",
            "whatsapp_message_occurrence_id",
            name="uq_conversation_group_occurrence",
        ),
        Index("ix_conversation_group_messages_message_id", "whatsapp_message_id"),
        Index("ix_conversation_group_messages_occurrence_id", "whatsapp_message_occurrence_id"),
    )

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    conversation_group_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("conversation_groups.id", ondelete="CASCADE"), nullable=False
    )
    #: Denormalised from the occurrence so that "which conversations mention
    #: this message" needs no extra join. Always the occurrence's own message.
    whatsapp_message_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("whatsapp_messages.id", ondelete="CASCADE"), nullable=False
    )
    #: Nullable only so a future grouping that is not occurrence-based can
    #: reuse this table; every row Phase 09 writes sets it.
    whatsapp_message_occurrence_id: Mapped[int | None] = mapped_column(
        BigInteger,
        # Named explicitly: the convention would generate 90 characters and
        # PostgreSQL truncates identifiers at 63.
        ForeignKey(
            "whatsapp_message_occurrences.id",
            ondelete="CASCADE",
            name="fk_conversation_group_messages_occurrence",
        ),
        nullable=True,
    )
    #: Zero-based position within the group, in occurrence order.
    position: Mapped[int | None] = mapped_column(Integer, nullable=True)
    created_at: Mapped[datetime] = utc_now_column()


#: The stages one monitored export passes through, in order.
#:
#: Separate rather than one "done" flag, because they fail independently and
#: recover independently. An import can succeed and its projection fail; a
#: projection can publish and the search refresh be owed for hours. Collapsing
#: them would make "the file is unchanged" mean "there is no work to do", which
#: is exactly the shortcut that leaves a half-published projection in place.
MONITOR_STAGE_IMPORTED = "imported"
MONITOR_STAGE_PROJECTED = "projected"
MONITOR_STAGE_INDEXED = "indexed"

MONITOR_STAGES: tuple[str, ...] = (
    MONITOR_STAGE_IMPORTED,
    MONITOR_STAGE_PROJECTED,
    MONITOR_STAGE_INDEXED,
)


class WhatsAppMonitorState(Base, TimestampMixin):
    """What the scheduler knows about one watched export path.

    One row per monitored path, so the answer to "has this file changed since we
    last looked" survives a restart rather than being rediscovered by hashing
    every cycle.

    **The signature is a cheap candidate, never proof.** ``mtime_ns`` and
    ``size`` together are what a filesystem can answer without reading the file,
    and a changed signature is a reason to hash. An *unchanged* signature is not
    proof the bytes are unchanged: a replacement that preserves the timestamp and
    happens to be the same length looks identical, and some copy tools preserve
    timestamps deliberately. ``verified_at`` is what bounds that - past a
    configured age the file is rehashed regardless of its signature, and a
    restart always rehashes.

    **``semantics`` is part of the identity.** It carries the parser, fingerprint
    and grouping versions that were current when this state was recorded. Bumping
    any of them means the same bytes would now be read differently, so a
    semantics change must defeat the no-op even though the filesystem signature
    has not moved.

    **The stages are durable and separate.** ``stage`` records how far this
    content actually got. A cycle that finds unchanged bytes still checks the
    stage, so a projection that failed after a successful import is retried
    without inventing a new import.
    """

    __tablename__ = "whatsapp_monitor_state"
    __table_args__ = (
        UniqueConstraint("monitored_path", name="uq_whatsapp_monitor_path"),
        CheckConstraint(
            "stage IN ('" + "', '".join(MONITOR_STAGES) + "')",
            name="monitor_stage_allowed",
        ),
    )

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    #: The absolute path being watched. The identity of the row.
    monitored_path: Mapped[str] = mapped_column(Text, nullable=False)
    #: The cheap candidate signature. Nullable because a path can be known and
    #: currently absent, which is a truthful no-input state rather than an error.
    signature_mtime_ns: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    signature_size: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    #: The proof. SHA-256 of the bytes that produced the recorded stage.
    content_hash: Mapped[str | None] = mapped_column(String(64), nullable=True)
    #: Parser + fingerprint + grouping versions, as one comparable string.
    semantics: Mapped[str | None] = mapped_column(String(200), nullable=True)
    #: The import this state describes, so a stage can be resumed against the
    #: right row rather than against whatever import is newest.
    source_import_id: Mapped[int | None] = mapped_column(
        BigInteger, ForeignKey("source_imports.id", ondelete="SET NULL"), nullable=True
    )
    stage: Mapped[str] = mapped_column(String(32), nullable=False, default=MONITOR_STAGE_IMPORTED)
    #: When the content hash was last actually computed, bounding how long an
    #: unchanged signature is trusted.
    verified_at: Mapped[datetime | None] = mapped_column(TimestampTZ, nullable=True)
    #: Why the last cycle did what it did. Operator-facing, never message content.
    last_outcome: Mapped[str | None] = mapped_column(String(64), nullable=True)


__all__ = [
    "MONITOR_STAGES",
    "MONITOR_STAGE_IMPORTED",
    "MONITOR_STAGE_INDEXED",
    "MONITOR_STAGE_PROJECTED",
    "WHATSAPP_MESSAGE_KINDS",
    "ConversationGroup",
    "ConversationGroupMessage",
    "WhatsAppMessage",
    "WhatsAppMessageOccurrence",
    "WhatsAppMonitorState",
]
