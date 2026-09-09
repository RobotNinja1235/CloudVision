"""The searchable index: generations, documents and chunks.

Three tables, and the split between them is the whole design.

**A generation is one compatible vector space.** Embedding model, service
version, dimension and document semantics together decide whether two vectors
mean anything when compared, so they are the generation's identity - and
retrieval binds to exactly one *active* generation. That is what makes a
rebuild safe: the new space fills up as ``building`` while the old one keeps
answering, and activation is a single row update rather than a migration.

**A document is one source record's current searchable form inside one
generation.** It records where it came from, what version of the source it
reflects, and the hash of the text that was embedded. Freshness is a fact
about this row - never a global watermark - which is what catches a record a
failed run dropped, a record imported late, and a record needing rebuild after
a version change, all with the same question.

**A chunk is a retrievable unit.** One document may produce several, and its
replacement has to be all-or-nothing, so chunks carry a deterministic index
within their document and are replaced inside one transaction.

The vector column is declared **without a dimension**. The company embedding
model's width is not known yet and must not be guessed; it is recorded per
generation and enforced there. See ``docs/DATABASE_MODEL.md``.
"""

from __future__ import annotations

from datetime import datetime
from typing import Any

from pgvector.sqlalchemy import Vector
from sqlalchemy import (
    BigInteger,
    CheckConstraint,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
    UniqueConstraint,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base
from app.models.common import TimestampMixin, TimestampTZ, metadata_column, utc_now_column

#: A generation's lifecycle. `building` accepts work and is never retrievable;
#: `complete` has been proven whole against a frozen source boundary; `active`
#: is the one retrieval reads; `superseded` is kept for rollback; `failed` is
#: abandoned without ever having been active.
GENERATION_STATUSES: tuple[str, ...] = (
    "building",
    "complete",
    "active",
    "superseded",
    "failed",
)

#: What a document's index state is. `current` is retrievable; `pending` and
#: `failed` are work still owed and are deliberately visible so reconciliation
#: can find them; `stale` is a representation that has been superseded or has
#: lost eligibility, kept only until it is cleaned up.
DOCUMENT_STATUSES: tuple[str, ...] = ("pending", "current", "failed", "stale")

#: Which producer a document came from. ServiceNow identity is table-scoped;
#: WhatsApp identity is a Phase 09 projection.
#: What kind of knowledge a document carries.
#:
#: Four, and the split that matters is the last two. `company_knowledge` is what
#: this company knows about its own cloud - which team runs a service, which
#: customers depend on it. `general_knowledge` is what is true of a technology
#: anywhere. An assistant answering a question about this deployment must be
#: able to show which of the two it stood on, and a reader must be able to see
#: it; a corpus that could not tell them apart would let a reference page about
#: PostgreSQL answer "who owns PostgreSQL here".
SOURCE_KINDS: tuple[str, ...] = (
    "servicenow",
    "whatsapp",
    "company_knowledge",
    "general_knowledge",
)


class SearchIndexGeneration(Base, TimestampMixin):
    """One compatible embedding space, with a lifecycle."""

    __tablename__ = "search_index_generations"
    __table_args__ = (
        CheckConstraint(
            "status IN ('" + "', '".join(GENERATION_STATUSES) + "')",
            name="status_allowed",
        ),
        CheckConstraint("dimension > 0", name="dimension_positive"),
        # Exactly one generation may be active. A partial unique index on a
        # constant expression is the standard way to say "at most one row
        # where this holds", and it makes a concurrent double activation a
        # database error rather than a race nobody notices.
        Index(
            "uq_search_index_generations_active",
            text("(1)"),
            unique=True,
            postgresql_where=text("status = 'active'"),
        ),
        Index("ix_search_index_generations_status", "status"),
        Index("ix_search_index_generations_compatibility", "compatibility_key"),
    )

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    #: Deterministic identity of the vector space: backend, model, model
    #: version, dimension and document semantics folded into one string. Two
    #: generations sharing it hold comparable vectors; two that do not, do not.
    compatibility_key: Mapped[str] = mapped_column(String(256), nullable=False)
    status: Mapped[str] = mapped_column(String(16), nullable=False, server_default="building")

    embedding_backend: Mapped[str] = mapped_column(String(64), nullable=False)
    embedding_model: Mapped[str] = mapped_column(String(256), nullable=False)
    #: What the backend reported, when it reports one. An alias can resolve to
    #: several concrete builds and provenance should record which answered.
    embedding_model_version: Mapped[str | None] = mapped_column(String(128), nullable=True)
    #: Discovered from the backend, never assumed. The company model's width is
    #: settled in Phase 25.
    dimension: Mapped[int] = mapped_column(Integer, nullable=False)
    #: Bumped when document construction or chunking rules change meaning, so a
    #: semantic change forces a rebuild rather than mixing two conventions.
    document_version: Mapped[str] = mapped_column(String(64), nullable=False)

    #: The immutable boundary this generation was built against. Completeness
    #: is proven relative to it - counting against a database that keeps
    #: committing proves nothing. Per-table committed watermarks for
    #: ServiceNow, the selected import id for WhatsApp.
    source_boundary: Mapped[dict[str, Any]] = mapped_column(
        JSONB, nullable=False, server_default="{}", default=dict
    )

    activated_at: Mapped[datetime | None] = mapped_column(TimestampTZ, nullable=True)
    completed_at: Mapped[datetime | None] = mapped_column(TimestampTZ, nullable=True)
    failure_reason: Mapped[str | None] = mapped_column(String(128), nullable=True)
    extra: Mapped[dict[str, Any]] = metadata_column()


class SearchDocument(Base, TimestampMixin):
    """One source record's searchable form inside one generation."""

    __tablename__ = "search_documents"
    __table_args__ = (
        # One representation per source record per generation. This is what
        # makes a retried refresh converge instead of accumulating duplicates.
        UniqueConstraint(
            "generation_id",
            "source_kind",
            "source_table",
            "source_identity",
            name="uq_search_documents_source",
        ),
        CheckConstraint(
            "status IN ('" + "', '".join(DOCUMENT_STATUSES) + "')",
            name="status_allowed",
        ),
        CheckConstraint(
            "source_kind IN ('" + "', '".join(SOURCE_KINDS) + "')",
            name="source_kind_allowed",
        ),
        Index("ix_search_documents_generation_status", "generation_id", "status"),
        Index("ix_search_documents_hash", "document_hash"),
    )

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    generation_id: Mapped[int] = mapped_column(
        BigInteger,
        ForeignKey("search_index_generations.id", ondelete="CASCADE"),
        nullable=False,
    )

    source_kind: Mapped[str] = mapped_column(String(32), nullable=False)
    #: The mirror table for ServiceNow; the projection kind for WhatsApp. A
    #: `sys_id` is unique within a table, not across the platform, so identity
    #: stays table-scoped here exactly as it is in `source_records`.
    source_table: Mapped[str] = mapped_column(String(128), nullable=False)
    source_identity: Mapped[str] = mapped_column(String(128), nullable=False)
    #: Display provenance - a change number, a conversation key. Never the
    #: identity: two tables can carry the same number.
    source_reference: Mapped[str | None] = mapped_column(String(128), nullable=True)

    #: The source version this representation reflects. Advanced even when a
    #: non-semantic update leaves the hash unchanged, so the same record is not
    #: re-examined every cycle forever.
    source_version: Mapped[datetime | None] = mapped_column(TimestampTZ, nullable=True)
    #: SHA-256 over the versioned normalised text. The sole authority for
    #: whether an embedding call is owed.
    document_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    document_version: Mapped[str] = mapped_column(String(64), nullable=False)

    status: Mapped[str] = mapped_column(String(16), nullable=False, server_default="pending")
    #: A reason code, never a provider body or a traceback.
    failure_reason: Mapped[str | None] = mapped_column(String(64), nullable=True)
    attempts: Mapped[int] = mapped_column(Integer, nullable=False, server_default="0")
    indexed_at: Mapped[datetime | None] = mapped_column(TimestampTZ, nullable=True)

    extra: Mapped[dict[str, Any]] = metadata_column()


class SearchChunk(Base):
    """One retrievable unit of a document, with its vector."""

    __tablename__ = "search_chunks"
    __table_args__ = (
        UniqueConstraint("document_id", "chunk_index", name="uq_search_chunks_position"),
        CheckConstraint("chunk_index >= 0", name="chunk_index_non_negative"),
        Index("ix_search_chunks_document_id", "document_id"),
    )

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    document_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("search_documents.id", ondelete="CASCADE"), nullable=False
    )
    #: Deterministic position within the document, so a replacement overwrites
    #: rather than appends and a retry converges.
    chunk_index: Mapped[int] = mapped_column(Integer, nullable=False)
    content: Mapped[str] = mapped_column(Text, nullable=False)
    #: Declared without a dimension on purpose. The company embedding model's
    #: width is unknown until Phase 25 and must not be guessed; the generation
    #: records it and the application enforces it. A dimension-specific ANN
    #: index becomes possible once that value is real.
    embedding: Mapped[Any] = mapped_column(Vector(), nullable=False)
    created_at: Mapped[datetime] = utc_now_column()


__all__ = [
    "DOCUMENT_STATUSES",
    "GENERATION_STATUSES",
    "SOURCE_KINDS",
    "SearchChunk",
    "SearchDocument",
    "SearchIndexGeneration",
]
