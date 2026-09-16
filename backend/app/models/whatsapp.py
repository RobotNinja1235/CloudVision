"""WhatsApp canonical messages, import provenance and conversation grouping.

The central design decision is the split between a *message* and its
*occurrences*:

* ``whatsapp_messages`` holds one row per logical message, identified by its
  ``source_key``.
* ``whatsapp_message_occurrences`` holds one row per time that message was
  seen inside a specific import.

Exports overlap. Re-importing the same conversation must add occurrence rows
and nothing else, so counting messages never double-counts a real-world
event. The database enforces this: ``source_key`` is unique.

That identity was a SHA-256 fingerprint over the message's normalised content
until migration ``0027``. It is ``(epoch_seconds << 20) | ordinal_within_second``
now - structural rather than hashed, which is also what makes it the
chronological order and the ingestion watermark. How it is derived belongs to
the ingestion phase; only the uniqueness guarantee is created here.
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

    Deliberately not tied to any export file: the same message arrives in every
    successor export, and is stored once.

    **``source_key`` is the whole identity.** It is
    ``(epoch_seconds << 20) | ordinal_within_second`` - see
    ``app.services.whatsapp.source_key``. One ``BIGINT`` replaced six columns:

    * ``fingerprint`` and ``fingerprint_version`` - a 64-character SHA-256 hex
      string per message, which at a million rows is ~64 MB of text before its
      index. The key is 8 bytes, ordered, and directly comparable;
    * ``message_timestamp`` - the parser builds
      ``datetime(y, m, d, h, m, s)`` and never constructs a microsecond, so the
      time is the key's high bits and ``source_key.occurred_at`` decodes it
      exactly. Verified against the live corpus: zero rows carried a fractional
      second;
    * ``kind`` - a pure function of ``sender_raw``. The parser defines it as
      ``SYSTEM if sender_raw is None else AUTHORED`` and nothing else ever sets
      it, so the column stored a second copy of a question ``sender_raw``
      already answers. ``is_authored`` below is that same definition, computed
      instead of stored.

      Note what this is *not*: it is not "every row here is authored". Noise
      filtering drops membership notices and encryption banners, but a system
      line the noise policy does not recognise is deliberately kept - see
      `whatsapp.noise.classify`, which returns "keep" for anything it is not
      certain about. Those rows still exist and are still distinguishable,
      because their sender is NULL;
    * ``sender_normalized`` and ``normalized_text`` - duplicates of
      ``sender_raw`` and ``message_text``. Normalisation is computed at
      comparison time instead of stored twice per row;
    * ``edited`` - a boolean that was ``false`` for every row and that nothing
      read.

    Because the key is ordered, it is also the ingestion watermark: "everything
    after ``source_key > :watermark``" is exact even when several messages share
    one second, which a timestamp-only watermark cannot express.

    **Not :class:`TimestampMixin`.** ``created_at`` - when this row was first
    stored - is a real fact; an ``updated_at`` could only ever repeat it,
    because a canonical row is inserted once and never rewritten.
    """

    __tablename__ = "whatsapp_messages"
    __table_args__ = (
        UniqueConstraint("source_key", name="uq_whatsapp_messages_source_key"),
        Index("ix_whatsapp_messages_source_key", "source_key"),
    )

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    #: The message's compact identity, its time and its source order, in one
    #: ordered integer. See the class docstring and `services.whatsapp.source_key`.
    source_key: Mapped[int] = mapped_column(BigInteger, nullable=False)
    sender_raw: Mapped[str | None] = mapped_column(Text, nullable=True)
    message_text: Mapped[str] = mapped_column(Text, nullable=False)
    #: The body opened with the export's NOC attribution line. Textual, and
    #: deliberately so: sender identity does not establish NOC origin, because
    #: in this deployment one person relays everything.
    noc_origin: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default=text("false"))
    #: Which ingestion batch first stored this message. Compact provenance: one
    #: batch row per upload, rather than one occurrence row per message per
    #: upload. Nullable for rows that predate batches.
    ingest_batch_id: Mapped[int | None] = mapped_column(
        BigInteger, ForeignKey("whatsapp_ingest_batches.id", ondelete="SET NULL"), nullable=True
    )
    created_at: Mapped[datetime] = utc_now_column()

    @property
    def occurred_at(self) -> datetime:
        """When the message was sent, decoded from the key. Exact, not derived."""
        from app.services.whatsapp.source_key import occurred_at

        return occurred_at(self.source_key)

    @property
    def is_authored(self) -> bool:
        """Whether the authored-message grammar parsed this line.

        The dropped ``kind`` column's only definition, kept in one place. Not a
        claim about human identity: the parser records which grammar matched,
        and a sender string has not been resolved to a person.
        """
        return self.sender_raw is not None


#: Batch statuses. A batch is `published` only once its database work has
#: committed; search acknowledgement is tracked separately on the sync state,
#: because a committed batch whose indexing failed must leave owed work rather
#: than roll back.
BATCH_STATUS_RUNNING = "running"
BATCH_STATUS_PUBLISHED = "published"
BATCH_STATUS_FAILED = "failed"


class WhatsAppIngestBatch(Base):
    """One ingestion of one export, as compact provenance.

    The architecture this replaces wrote an occurrence row for *every* message
    in *every* export. An upload carrying 1,000,000 unchanged messages and 700
    new ones produced a million redundant rows whose only content was "this
    message was in this file too". This table records that fact once.

    It answers the provenance questions that are actually asked - which batch
    introduced a message, what boundary it moved, when, and whether it still
    owes downstream work - without scaling with the corpus.
    """

    __tablename__ = "whatsapp_ingest_batches"
    __table_args__ = (Index("ix_whatsapp_ingest_batches_status", "status"),)

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    status: Mapped[str] = mapped_column(String(32), nullable=False)
    started_at: Mapped[datetime] = utc_now_column()
    finished_at: Mapped[datetime | None] = mapped_column(TimestampTZ, nullable=True)
    #: The watermark this batch moved, so the boundary is auditable without
    #: re-reading the export.
    watermark_before: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    watermark_after: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    messages_inserted: Mapped[int] = mapped_column(
        Integer, nullable=False, server_default=text("0")
    )
    #: How much of the export was recognised as already-accepted history and
    #: skipped. The counter that makes "this was incremental" checkable.
    messages_skipped_historical: Mapped[int] = mapped_column(
        BigInteger, nullable=False, server_default=text("0")
    )
    source_file_name: Mapped[str | None] = mapped_column(String(255), nullable=True)
    source_file_size: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    source_sha256: Mapped[str | None] = mapped_column(String(64), nullable=True)
    failure_reason: Mapped[str | None] = mapped_column(Text, nullable=True)


#: The one logical monitored export stream.
DEFAULT_STREAM = "default"


class WhatsAppSyncState(Base, TimestampMixin):
    """The WhatsApp ingestion watermark. Pipeline state, not a message column.

    Deliberately shaped like ServiceNow's ``sync_state``, for the same reason:
    what "already ingested" means is a property of the *pipeline*, and storing
    it per message would multiply one fact by the size of the corpus.

    **Three boundaries, not one, and they are the pipeline's stages.** An
    independent review found the system inferring "what is published" from "what
    was most recently imported successfully", which made a successful ingestion
    whose projection then failed take the published conversation to nothing.
    Ingesting and publishing are different claims and are now different numbers:

    ``last_source_key``
        ingested - bytes are stored. Advances only when a batch's database work
        has **committed**.
    ``published_source_key``
        projected - groups exist for this much of the stream and are what
        readers resolve. Advances only when a grouping run succeeds.
    ``search_acked_source_key``
        indexed - the search index has caught up this far. Lags whenever
        indexing failed, which is exactly the state that must leave owed work
        behind rather than roll the database back.

    The invariant is ``acked <= published <= last``, enforced in
    :mod:`app.services.whatsapp.sync_state` rather than trusted. Every stage is
    then derivable from durable numbers: ``published < last`` means a projection
    is owed, ``acked < published`` means an index refresh is owed, and the
    second can never be mistaken for - or run ahead of - the first.
    """

    __tablename__ = "whatsapp_sync_state"
    __table_args__ = (UniqueConstraint("stream_name", name="uq_whatsapp_sync_state_stream"),)

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    stream_name: Mapped[str] = mapped_column(String(64), nullable=False)
    #: The highest key whose database publication has committed.
    last_source_key: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    #: The highest key the **current published projection** covers. Never
    #: greater than ``last_source_key``; readers resolve this, never the
    #: newest import.
    published_source_key: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    #: When that projection was published.
    published_at: Mapped[datetime | None] = mapped_column(TimestampTZ, nullable=True)
    #: The highest key whose search publication has been acknowledged. Never
    #: greater than ``published_source_key``.
    search_acked_source_key: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    last_batch_id: Mapped[int | None] = mapped_column(
        BigInteger, ForeignKey("whatsapp_ingest_batches.id", ondelete="SET NULL"), nullable=True
    )
    #: The interpretation the watermark was produced under. A change means the
    #: stored boundary was computed by different rules.
    semantics: Mapped[str | None] = mapped_column(String(255), nullable=True)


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
        # Deterministic identity, derived from the conversation's own first
        # message rather than from the run that happened to write it. Partial,
        # so a grouping that is not derived from the canonical stream is not
        # forced into this shape.
        Index(
            "uq_conversation_groups_identity",
            "algorithm_version",
            "effective_gap_seconds",
            "start_source_key",
            unique=True,
            postgresql_where=text("start_source_key IS NOT NULL"),
        ),
        Index("ix_conversation_groups_started_at", "started_at"),
        Index("ix_conversation_groups_source_import_id", "source_import_id"),
        Index("ix_conversation_groups_start_source_key", "start_source_key"),
    )

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    group_type: Mapped[str] = mapped_column(String(64), nullable=False)
    title: Mapped[str | None] = mapped_column(Text, nullable=True)
    started_at: Mapped[datetime | None] = mapped_column(TimestampTZ, nullable=True)
    ended_at: Mapped[datetime | None] = mapped_column(TimestampTZ, nullable=True)
    confidence: Mapped[float | None] = mapped_column(nullable=True)
    #: The semantic grouping version, for example ``whatsapp-conversation-v1``.
    algorithm_version: Mapped[str | None] = mapped_column(String(64), nullable=True)
    #: Which run last wrote this group. **Provenance, not authority.** It was
    #: part of the identity and part of every current-projection query, which
    #: made an unchanged conversation look new after every upload; nothing
    #: selects by it now. See ``start_source_key``.
    source_import_id: Mapped[int | None] = mapped_column(
        BigInteger, ForeignKey("source_imports.id", ondelete="CASCADE"), nullable=True
    )
    #: The ``source_key`` of this conversation's first message - its stable
    #: identity. Global, ordered and derived from content, so a conversation
    #: nothing changed keeps the same identity across uploads and one that gains
    #: messages at its end keeps it too.
    start_source_key: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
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
    """What the pipeline has recorded about one export path.

    One row per path. **Nothing polls it.** The scheduler used to: first a
    `(mtime_ns, size)` signature deciding whether to hash, then - when a
    timestamp-preserving replacement of equal length proved invisible to that -
    hashing on every cycle. Both are gone, and the columns that carried the
    signature went with them in migration `0028`. Source arrival is an upload,
    and an upload writes this row, so an idle cycle reads no file at all.

    **``content_hash`` is the proof, and its absence is the one trigger.** It is
    the digest of the bytes that produced the recorded stage. A row with no hash
    is the single condition under which a cycle reads the export - the one-time
    bootstrap of a deployment given a file before anything ran, and the state an
    interrupted `--reinterpret` deliberately leaves behind so that the ordinary
    scheduler finishes what the operator started.

    **``semantics`` is part of the identity.** It carries the parser, message,
    grouping and noise versions and the three interpretation settings that were
    current when this state was recorded. A change to any of them means the same
    bytes would now be read differently, and is reported rather than acted on:
    reinterpreting under a moved watermark would store the new reading beside
    the old one.

    **The stages are durable and separate.** ``stage`` records how far this
    content actually got, so a projection that failed after a successful import
    is retried without inventing a new import. ``last_outcome`` says why the
    last cycle - or the last operator command - did what it did.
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
    # `signature_mtime_ns` and `signature_size` were here: the cheap candidate
    # signature that let a cycle decide "unchanged" without reading the file.
    # Phase 17.1 removed that path - a timestamp-preserving replacement of the
    # same length was indistinguishable from no change - and the hash-every-cycle
    # rule that briefly replaced it went too, once the upload became the arrival.
    # Dropped in 0028.
    #: The proof, and now the only authority. SHA-256 of the bytes that produced
    #: the recorded stage.
    content_hash: Mapped[str | None] = mapped_column(String(64), nullable=True)
    #: Parser + fingerprint + grouping versions, as one comparable string.
    semantics: Mapped[str | None] = mapped_column(String(200), nullable=True)
    #: The import this state describes, so a stage can be resumed against the
    #: right row rather than against whatever import is newest.
    source_import_id: Mapped[int | None] = mapped_column(
        BigInteger, ForeignKey("source_imports.id", ondelete="SET NULL"), nullable=True
    )
    stage: Mapped[str] = mapped_column(String(32), nullable=False, default=MONITOR_STAGE_IMPORTED)
    #: When the content hash was last actually computed. Operator-facing now
    #: rather than load-bearing: it used to bound how long an unchanged
    #: filesystem signature was trusted, and nothing polls the file any more.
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
