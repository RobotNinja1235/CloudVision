"""Offline knowledge packs, and a search corpus that says which kind of knowledge it holds.

Two changes, both additive.

**Knowledge packs.** ``knowledge_imports`` and ``knowledge_documents`` hold
general technical reference material carried into the closed network on disk.
Documents are versioned: exactly one version per canonical key is current,
enforced by a partial unique index rather than by whichever writer ran last, and
superseded versions keep their rows so an answer given last month stays
inspectable.

**Four source kinds instead of two.** ``search_documents.source_kind`` allowed
``servicenow`` and ``whatsapp``. It now also allows ``company_knowledge`` - what
this company knows about its own cloud - and ``general_knowledge`` - what is
true of a technology anywhere. That distinction is the point of the whole
phase: an assistant answering "who owns PostgreSQL" must be able to show that
its evidence came from the company's own records and not from a reference page,
and a reader has to be able to see which is which. Widening a ``CHECK`` is the
cheapest possible way to make that visible, and leaving it at two would have
forced the new documents to masquerade as one of the old kinds.

No content is seeded. Knowledge arrives through
``python -m app.jobs.knowledge_import``, from a pack somebody prepared and
carried in deliberately.

Revision ID: 0020_offline_knowledge
Revises: 0019_cmdb_service_authority
Create Date: 2026-09-09

"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0020_offline_knowledge"
down_revision: str | None = "0019_cmdb_service_authority"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

SOURCE_KIND_CHECK = "source_kind_allowed"

OLD_SOURCE_KINDS = ("servicenow", "whatsapp")
NEW_SOURCE_KINDS = ("servicenow", "whatsapp", "company_knowledge", "general_knowledge")


def _kinds(values: tuple[str, ...]) -> str:
    return "source_kind IN ('" + "', '".join(values) + "')"


def upgrade() -> None:
    op.create_table(
        "knowledge_imports",
        sa.Column("id", sa.BigInteger(), autoincrement=True, nullable=False),
        sa.Column("pack_id", sa.String(length=128), nullable=False),
        sa.Column("pack_version", sa.String(length=64), nullable=False),
        sa.Column("manifest_hash", sa.String(length=64), nullable=False),
        sa.Column("status", sa.String(length=16), nullable=False),
        sa.Column("prepared_at", sa.Date(), nullable=True),
        sa.Column("imported_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("documents_seen", sa.Integer(), server_default="0", nullable=False),
        sa.Column("documents_added", sa.Integer(), server_default="0", nullable=False),
        sa.Column("documents_superseded", sa.Integer(), server_default="0", nullable=False),
        sa.Column("documents_unchanged", sa.Integer(), server_default="0", nullable=False),
        sa.Column("documents_retired", sa.Integer(), server_default="0", nullable=False),
        sa.Column("error_summary", sa.Text(), nullable=True),
        sa.Column(
            "metadata",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default="{}",
            nullable=False,
        ),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.PrimaryKeyConstraint("id"),
        sa.CheckConstraint(
            "status IN ('running', 'succeeded', 'failed')",
            name="ck_knowledge_imports_status",
        ),
    )
    op.create_index("ix_knowledge_imports_pack", "knowledge_imports", ["pack_id", "pack_version"])
    op.create_index("ix_knowledge_imports_status", "knowledge_imports", ["status"])

    op.create_table(
        "knowledge_documents",
        sa.Column("id", sa.BigInteger(), autoincrement=True, nullable=False),
        sa.Column("canonical_key", sa.String(length=256), nullable=False),
        sa.Column("version", sa.Integer(), server_default="1", nullable=False),
        sa.Column("title", sa.String(length=512), nullable=False),
        sa.Column("topic", sa.String(length=128), nullable=True),
        sa.Column("technology", sa.String(length=128), nullable=True),
        sa.Column("body", sa.Text(), nullable=False),
        sa.Column("content_hash", sa.String(length=64), nullable=False),
        sa.Column(
            "source_type",
            sa.String(length=32),
            server_default="general_knowledge",
            nullable=False,
        ),
        sa.Column("source_title", sa.String(length=512), nullable=True),
        sa.Column("source_reference", sa.Text(), nullable=True),
        sa.Column("author", sa.String(length=256), nullable=True),
        sa.Column("organization", sa.String(length=256), nullable=True),
        sa.Column("license", sa.String(length=128), nullable=True),
        sa.Column("license_note", sa.Text(), nullable=True),
        sa.Column("prepared_at", sa.Date(), nullable=True),
        sa.Column("is_current", sa.Boolean(), server_default="true", nullable=False),
        sa.Column("superseded_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("retired_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("import_id", sa.BigInteger(), nullable=False),
        sa.Column(
            "metadata",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default="{}",
            nullable=False,
        ),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        # RESTRICT: an import row is a document's provenance, and deleting it
        # would leave content nobody can account for.
        sa.ForeignKeyConstraint(["import_id"], ["knowledge_imports.id"], ondelete="RESTRICT"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("canonical_key", "version", name="uq_knowledge_documents_version"),
        sa.CheckConstraint(
            "source_type IN ('general_knowledge')",
            name="ck_knowledge_documents_source_type",
        ),
        sa.CheckConstraint("version >= 1", name="ck_knowledge_documents_version_positive"),
    )
    # One current version per key. Partial, so superseded and retired rows
    # accumulate underneath it rather than colliding with it.
    op.create_index(
        "uq_knowledge_documents_current",
        "knowledge_documents",
        ["canonical_key"],
        unique=True,
        postgresql_where=sa.text("is_current"),
    )
    op.create_index("ix_knowledge_documents_import", "knowledge_documents", ["import_id"])
    op.create_index("ix_knowledge_documents_technology", "knowledge_documents", ["technology"])

    # --- the corpus learns to say which kind of knowledge a document is -----
    op.drop_constraint(SOURCE_KIND_CHECK, "search_documents", type_="check")
    op.create_check_constraint(SOURCE_KIND_CHECK, "search_documents", _kinds(NEW_SOURCE_KINDS))


def downgrade() -> None:
    # Narrowing the check would fail against any company or general document
    # already indexed, which is the correct behaviour: those rows cannot be
    # described by the old vocabulary, and silently deleting them to make a
    # downgrade succeed would destroy a corpus to satisfy a constraint.
    op.drop_constraint(SOURCE_KIND_CHECK, "search_documents", type_="check")
    op.create_check_constraint(SOURCE_KIND_CHECK, "search_documents", _kinds(OLD_SOURCE_KINDS))

    op.drop_index("ix_knowledge_documents_technology", table_name="knowledge_documents")
    op.drop_index("ix_knowledge_documents_import", table_name="knowledge_documents")
    op.drop_index("uq_knowledge_documents_current", table_name="knowledge_documents")
    op.drop_table("knowledge_documents")
    op.drop_index("ix_knowledge_imports_status", table_name="knowledge_imports")
    op.drop_index("ix_knowledge_imports_pack", table_name="knowledge_imports")
    op.drop_table("knowledge_imports")
