"""General technical knowledge, carried into a network with no way out.

Production runs disconnected. That is the constraint everything here is shaped
by: an assistant that can explain what a write-ahead log is, or why a broker
rebalances, cannot look any of it up at the moment it is asked. The explanation
has to already be inside the network, put there deliberately by somebody who
prepared it somewhere else.

So a *pack* is a directory of Markdown or plain text with a manifest, prepared
on a connected machine, carried in, and imported from local files. Nothing here
fetches anything. There is no crawler, no scraper and no URL to resolve at
import time - the only network-shaped thing a pack contains is a citation
recording where its content came from, which is metadata about provenance
rather than an instruction to go and get it.

**This is not company truth.** Every row here is `general_knowledge`: it
describes a technology, not this company's cloud. What PostgreSQL is belongs
here; which team runs it, which customers depend on it and how it is configured
in this deployment are Phase 15.3's, and they win wherever the two disagree. The
separation is a column rather than a convention because the whole value of the
distinction is that a reader can see it.

**A document has versions, and exactly one of them is current.** Re-importing an
unchanged pack changes nothing; re-importing a changed one supersedes rather
than overwrites, so what the assistant answered from last month is still
inspectable. Retirement is explicit: a document disappears from a pack for many
reasons, and "the person preparing this pack forgot it" is one of them.
"""

from __future__ import annotations

from datetime import date, datetime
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
)
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base
from app.models.common import TimestampMixin, TimestampTZ, metadata_column

#: How an import ended.
#:
#: There is no ``partial``. A pack is validated whole and written in one
#: transaction, so it either landed or it did not - a half-imported pack would
#: leave the assistant citing a reference nobody finished checking.
KNOWLEDGE_IMPORT_RUNNING = "running"
KNOWLEDGE_IMPORT_SUCCEEDED = "succeeded"
KNOWLEDGE_IMPORT_FAILED = "failed"
KNOWLEDGE_IMPORT_STATUSES: tuple[str, ...] = (
    KNOWLEDGE_IMPORT_RUNNING,
    KNOWLEDGE_IMPORT_SUCCEEDED,
    KNOWLEDGE_IMPORT_FAILED,
)

#: What kind of knowledge a document carries.
#:
#: One value today, and it is a column rather than an assumption for the same
#: reason the Phase 15.3 profile carries its own scope: the moment company and
#: general knowledge are stored in one place without a marker, nothing
#: downstream can tell a reader which one it is reading.
KNOWLEDGE_SOURCE_GENERAL = "general_knowledge"
KNOWLEDGE_SOURCE_TYPES: tuple[str, ...] = (KNOWLEDGE_SOURCE_GENERAL,)


class KnowledgeImport(Base, TimestampMixin):
    """One attempt to import one pack.

    Kept whether it succeeded or not. A failed import is the record that
    explains why a document an operator expected is missing, and deleting it
    would leave them with only the absence.

    ``manifest_hash`` is what makes a re-import recognisable. Identical bytes
    mean the same pack, and the import becomes a no-op rather than a second
    version of every document in it.
    """

    __tablename__ = "knowledge_imports"
    __table_args__ = (
        CheckConstraint(
            "status IN ('" + "', '".join(KNOWLEDGE_IMPORT_STATUSES) + "')",
            name="ck_knowledge_imports_status",
        ),
        Index("ix_knowledge_imports_pack", "pack_id", "pack_version"),
        Index("ix_knowledge_imports_status", "status"),
    )

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    #: Names the collection - "cloud-technologies". Stable across versions.
    pack_id: Mapped[str] = mapped_column(String(128), nullable=False)
    #: The edition of it - "2026.09". Advanced by whoever prepares the pack.
    pack_version: Mapped[str] = mapped_column(String(64), nullable=False)
    #: SHA-256 over the manifest and every document body, so the same pack
    #: imported twice is recognisably the same pack.
    manifest_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    status: Mapped[str] = mapped_column(String(16), nullable=False)
    #: The pack's own statement of when it was assembled - a date, because that
    #: is the granularity a human preparing one works at. Distinct from
    #: ``imported_at``: a pack prepared in March and carried in in September is
    #: six months old however fresh the import is.
    prepared_at: Mapped[date | None] = mapped_column(nullable=True)
    imported_at: Mapped[datetime | None] = mapped_column(TimestampTZ, nullable=True)
    documents_seen: Mapped[int] = mapped_column(Integer, nullable=False, server_default="0")
    documents_added: Mapped[int] = mapped_column(Integer, nullable=False, server_default="0")
    documents_superseded: Mapped[int] = mapped_column(Integer, nullable=False, server_default="0")
    documents_unchanged: Mapped[int] = mapped_column(Integer, nullable=False, server_default="0")
    documents_retired: Mapped[int] = mapped_column(Integer, nullable=False, server_default="0")
    #: Why it failed, when it did. Never a path or a credential.
    error_summary: Mapped[str | None] = mapped_column(Text, nullable=True)
    extra: Mapped[dict[str, Any]] = metadata_column()


class KnowledgeDocument(Base, TimestampMixin):
    """One version of one piece of general technical knowledge.

    ``canonical_key`` is the document's identity across editions - a pack that
    revises its PostgreSQL page writes a new row with the same key, and the
    previous row stops being current. Versions are kept rather than overwritten:
    an answer the assistant gave last month cited *something*, and being able to
    read what it actually said is the difference between provenance and a claim
    about provenance.

    Exactly one row per key is current, enforced by a partial unique index
    rather than by whichever writer ran last.

    The licence fields are not decoration. A pack is for material somebody has
    the right to carry - internal notes, openly licensed references, curated
    summaries - and the difference between those and a copied website is
    recorded here or nowhere.
    """

    __tablename__ = "knowledge_documents"
    __table_args__ = (
        UniqueConstraint("canonical_key", "version", name="uq_knowledge_documents_version"),
        CheckConstraint(
            "source_type IN ('" + "', '".join(KNOWLEDGE_SOURCE_TYPES) + "')",
            name="ck_knowledge_documents_source_type",
        ),
        CheckConstraint("version >= 1", name="ck_knowledge_documents_version_positive"),
        Index("ix_knowledge_documents_import", "import_id"),
        Index("ix_knowledge_documents_technology", "technology"),
    )

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    #: Stable across editions. Usually a path-like handle: "postgresql/backups".
    canonical_key: Mapped[str] = mapped_column(String(256), nullable=False)
    #: Increments per key. The first import of a key writes 1.
    version: Mapped[int] = mapped_column(Integer, nullable=False, server_default="1")
    title: Mapped[str] = mapped_column(String(512), nullable=False)
    #: What the document is about, for retrieval and for a reader scanning a
    #: list. Both optional: a pack of loose notes may have neither.
    topic: Mapped[str | None] = mapped_column(String(128), nullable=True)
    #: The technology it explains - "PostgreSQL", "Kafka". Indexed, because
    #: "what does CloudVision know about Redis" is the question people ask.
    technology: Mapped[str | None] = mapped_column(String(128), nullable=True)
    body: Mapped[str] = mapped_column(Text, nullable=False)
    #: SHA-256 of the normalised body. What decides whether a re-import is a
    #: new version or the same document arriving again.
    content_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    source_type: Mapped[str] = mapped_column(
        String(32), nullable=False, server_default=KNOWLEDGE_SOURCE_GENERAL
    )
    #: Where the content came from, as the pack declared it.
    source_title: Mapped[str | None] = mapped_column(String(512), nullable=True)
    #: A citation, not a fetch instruction. Nothing resolves it at runtime.
    source_reference: Mapped[str | None] = mapped_column(Text, nullable=True)
    author: Mapped[str | None] = mapped_column(String(256), nullable=True)
    organization: Mapped[str | None] = mapped_column(String(256), nullable=True)
    #: The licence the material is carried under, and any condition attached.
    license: Mapped[str | None] = mapped_column(String(128), nullable=True)
    license_note: Mapped[str | None] = mapped_column(Text, nullable=True)
    prepared_at: Mapped[date | None] = mapped_column(nullable=True)

    #: Whether this is the version in use. Exactly one per key, or none once
    #: the key is retired.
    is_current: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default="true")
    #: Set when a later version replaced this one.
    superseded_at: Mapped[datetime | None] = mapped_column(TimestampTZ, nullable=True)
    #: Set when the key was withdrawn deliberately. A retired key has no
    #: current version at all - it is not the same as being superseded.
    retired_at: Mapped[datetime | None] = mapped_column(TimestampTZ, nullable=True)

    #: The import that wrote this version. Its provenance.
    import_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("knowledge_imports.id", ondelete="RESTRICT"), nullable=False
    )
    extra: Mapped[dict[str, Any]] = metadata_column()


#: One current version per key, and no more.
#:
#: Partial rather than a plain unique constraint: superseded and retired rows
#: keep the same `canonical_key` and must accumulate freely underneath the one
#: in use. Declared after the class because the predicate is a column, and a
#: database index is a better place for this rule than whichever writer
#: happened to run last.
Index(
    "uq_knowledge_documents_current",
    KnowledgeDocument.__table__.c.canonical_key,
    unique=True,
    postgresql_where=KnowledgeDocument.__table__.c.is_current,
)


__all__ = [
    "KNOWLEDGE_IMPORT_FAILED",
    "KNOWLEDGE_IMPORT_RUNNING",
    "KNOWLEDGE_IMPORT_STATUSES",
    "KNOWLEDGE_IMPORT_SUCCEEDED",
    "KNOWLEDGE_SOURCE_GENERAL",
    "KNOWLEDGE_SOURCE_TYPES",
    "KnowledgeDocument",
    "KnowledgeImport",
]
