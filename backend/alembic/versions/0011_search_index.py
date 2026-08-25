"""Search index: generations, documents and chunks

The persistence Phase 10 needs to keep a derived index correct against a
database that never stops changing.

**Why three tables.** A *generation* is one compatible vector space - model,
version, dimension and document semantics decide whether two vectors mean
anything when compared, so they are its identity. A *document* is one source
record's current searchable form inside one generation, carrying the source
version and the hash of the text that was embedded. A *chunk* is a retrievable
unit; one document may produce several, and replacing them has to be
all-or-nothing.

**Two constraints carry most of the correctness.**

`uq_search_index_generations_active` is a partial unique index on a constant,
which is how PostgreSQL says "at most one row where this holds". Two workers
racing to activate is then a database error rather than two live spaces
answering different questions.

`uq_search_documents_source` makes one representation per source record per
generation, which is what lets a retried refresh converge instead of
accumulating duplicates.

**The vector column has no declared dimension.** The company embedding model's
width is not known until Phase 25 and guessing it would bake a wrong number
into the schema. pgvector accepts an unmodified `vector` column; the width is
recorded on the generation and enforced by the application, and a
dimension-specific ANN index becomes possible once the real value exists. At
CloudVision's data volumes an exact scan within one generation is fine, and an
exact scan is also what makes the first correctness tests unambiguous.

Nothing is backfilled: the tables ship empty and the first index build is an
explicit command.

Revision ID: 0011_search_index
Revises: 0010_conversation_occurrences
Create Date: 2026-08-21

"""

from __future__ import annotations

from collections.abc import Sequence

import pgvector.sqlalchemy
import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0011_search_index"
down_revision: str | None = "0010_conversation_occurrences"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table('search_index_generations',
    sa.Column('id', sa.BigInteger(), autoincrement=True, nullable=False),
    sa.Column('compatibility_key', sa.String(length=256), nullable=False),
    sa.Column('status', sa.String(length=16), server_default='building', nullable=False),
    sa.Column('embedding_backend', sa.String(length=64), nullable=False),
    sa.Column('embedding_model', sa.String(length=256), nullable=False),
    sa.Column('embedding_model_version', sa.String(length=128), nullable=True),
    sa.Column('dimension', sa.Integer(), nullable=False),
    sa.Column('document_version', sa.String(length=64), nullable=False),
    sa.Column('source_boundary', postgresql.JSONB(astext_type=sa.Text()), server_default='{}', nullable=False),
    sa.Column('activated_at', sa.DateTime(timezone=True), nullable=True),
    sa.Column('completed_at', sa.DateTime(timezone=True), nullable=True),
    sa.Column('failure_reason', sa.String(length=128), nullable=True),
    sa.Column('metadata', postgresql.JSONB(astext_type=sa.Text()), server_default='{}', nullable=False),
    sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.Column('updated_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.CheckConstraint("status IN ('building', 'complete', 'active', 'superseded', 'failed')", name=op.f('ck_search_index_generations_status_allowed')),
    sa.CheckConstraint('dimension > 0', name=op.f('ck_search_index_generations_dimension_positive')),
    sa.PrimaryKeyConstraint('id', name=op.f('pk_search_index_generations'))
    )
    op.create_index('ix_search_index_generations_compatibility', 'search_index_generations', ['compatibility_key'], unique=False)
    op.create_index('ix_search_index_generations_status', 'search_index_generations', ['status'], unique=False)
    op.create_index('uq_search_index_generations_active', 'search_index_generations', [sa.literal_column('(1)')], unique=True, postgresql_where=sa.text("status = 'active'"))
    op.create_table('search_documents',
    sa.Column('id', sa.BigInteger(), autoincrement=True, nullable=False),
    sa.Column('generation_id', sa.BigInteger(), nullable=False),
    sa.Column('source_kind', sa.String(length=32), nullable=False),
    sa.Column('source_table', sa.String(length=128), nullable=False),
    sa.Column('source_identity', sa.String(length=128), nullable=False),
    sa.Column('source_reference', sa.String(length=128), nullable=True),
    sa.Column('source_version', sa.DateTime(timezone=True), nullable=True),
    sa.Column('document_hash', sa.String(length=64), nullable=False),
    sa.Column('document_version', sa.String(length=64), nullable=False),
    sa.Column('status', sa.String(length=16), server_default='pending', nullable=False),
    sa.Column('failure_reason', sa.String(length=64), nullable=True),
    sa.Column('attempts', sa.Integer(), server_default='0', nullable=False),
    sa.Column('indexed_at', sa.DateTime(timezone=True), nullable=True),
    sa.Column('metadata', postgresql.JSONB(astext_type=sa.Text()), server_default='{}', nullable=False),
    sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.Column('updated_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.CheckConstraint("source_kind IN ('servicenow', 'whatsapp')", name=op.f('ck_search_documents_source_kind_allowed')),
    sa.CheckConstraint("status IN ('pending', 'current', 'failed', 'stale')", name=op.f('ck_search_documents_status_allowed')),
    sa.ForeignKeyConstraint(['generation_id'], ['search_index_generations.id'], name=op.f('fk_search_documents_generation_id_search_index_generations'), ondelete='CASCADE'),
    sa.PrimaryKeyConstraint('id', name=op.f('pk_search_documents')),
    sa.UniqueConstraint('generation_id', 'source_kind', 'source_table', 'source_identity', name='uq_search_documents_source')
    )
    op.create_index('ix_search_documents_generation_status', 'search_documents', ['generation_id', 'status'], unique=False)
    op.create_index('ix_search_documents_hash', 'search_documents', ['document_hash'], unique=False)
    op.create_table('search_chunks',
    sa.Column('id', sa.BigInteger(), autoincrement=True, nullable=False),
    sa.Column('document_id', sa.BigInteger(), nullable=False),
    sa.Column('chunk_index', sa.Integer(), nullable=False),
    sa.Column('content', sa.Text(), nullable=False),
    sa.Column('embedding', pgvector.sqlalchemy.vector.VECTOR(), nullable=False),
    sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.CheckConstraint('chunk_index >= 0', name=op.f('ck_search_chunks_chunk_index_non_negative')),
    sa.ForeignKeyConstraint(['document_id'], ['search_documents.id'], name=op.f('fk_search_chunks_document_id_search_documents'), ondelete='CASCADE'),
    sa.PrimaryKeyConstraint('id', name=op.f('pk_search_chunks')),
    sa.UniqueConstraint('document_id', 'chunk_index', name='uq_search_chunks_position')
    )
    op.create_index('ix_search_chunks_document_id', 'search_chunks', ['document_id'], unique=False)
    # ### end Alembic commands ###


def downgrade() -> None:
    # ### commands auto generated by Alembic - please adjust! ###
    op.drop_index('ix_search_chunks_document_id', table_name='search_chunks')
    op.drop_table('search_chunks')
    op.drop_index('ix_search_documents_hash', table_name='search_documents')
    op.drop_index('ix_search_documents_generation_status', table_name='search_documents')
    op.drop_table('search_documents')
    op.drop_index('uq_search_index_generations_active', table_name='search_index_generations', postgresql_where=sa.text("status = 'active'"))
    op.drop_index('ix_search_index_generations_status', table_name='search_index_generations')
    op.drop_index('ix_search_index_generations_compatibility', table_name='search_index_generations')
    op.drop_table('search_index_generations')
    # ### end Alembic commands ###
