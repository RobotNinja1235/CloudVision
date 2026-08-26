"""AI assistant conversations, messages and their cited evidence.

Three tables and nothing else. Phase 11 stores the conversation trail and the
references each answer stood on; it stores no copy of the records themselves,
so chat history can never become a second, ageing account of the truth.

Generated from the models rather than written by hand, so the two cannot drift.

Revision ID: 0012_ai_conversations
Revises: 0011_search_index
Create Date: 2026-08-25 21:03:37.397031+00:00

"""

from __future__ import annotations

from collections.abc import Sequence

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

revision: str = '0012_ai_conversations'
down_revision: str | None = '0011_search_index'
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table('ai_conversations',
    sa.Column('id', sa.BigInteger(), autoincrement=True, nullable=False),
    sa.Column('title', sa.String(length=256), nullable=True),
    sa.Column('metadata', postgresql.JSONB(astext_type=sa.Text()), server_default='{}', nullable=False),
    sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.Column('updated_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.PrimaryKeyConstraint('id', name=op.f('pk_ai_conversations'))
    )
    op.create_table('ai_messages',
    sa.Column('id', sa.BigInteger(), autoincrement=True, nullable=False),
    sa.Column('conversation_id', sa.BigInteger(), nullable=False),
    sa.Column('role', sa.String(length=16), nullable=False),
    sa.Column('content', sa.Text(), nullable=False),
    sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.Column('route', sa.String(length=16), nullable=True),
    sa.Column('model', sa.String(length=128), nullable=True),
    sa.Column('model_version', sa.String(length=64), nullable=True),
    sa.Column('latency_ms', sa.Integer(), nullable=True),
    sa.Column('insufficient_evidence', sa.Boolean(), nullable=True),
    sa.Column('metadata', postgresql.JSONB(astext_type=sa.Text()), server_default='{}', nullable=False),
    sa.CheckConstraint("role IN ('user', 'assistant')", name=op.f('ck_ai_messages_ai_messages_role_allowed')),
    sa.ForeignKeyConstraint(['conversation_id'], ['ai_conversations.id'], name=op.f('fk_ai_messages_conversation_id_ai_conversations'), ondelete='CASCADE'),
    sa.PrimaryKeyConstraint('id', name=op.f('pk_ai_messages'))
    )
    op.create_index('ix_ai_messages_conversation', 'ai_messages', ['conversation_id', 'id'], unique=False)
    op.create_table('ai_message_sources',
    sa.Column('id', sa.BigInteger(), autoincrement=True, nullable=False),
    sa.Column('message_id', sa.BigInteger(), nullable=False),
    sa.Column('evidence_id', sa.String(length=16), nullable=False),
    sa.Column('evidence_type', sa.String(length=24), nullable=False),
    sa.Column('ordinal', sa.Integer(), server_default='0', nullable=False),
    sa.Column('source_kind', sa.String(length=32), nullable=True),
    sa.Column('source_table', sa.String(length=128), nullable=True),
    sa.Column('source_identity', sa.String(length=128), nullable=True),
    sa.Column('source_reference', sa.String(length=128), nullable=True),
    sa.Column('search_generation_id', sa.BigInteger(), nullable=True),
    sa.Column('search_document_id', sa.BigInteger(), nullable=True),
    sa.Column('search_chunk_index', sa.Integer(), nullable=True),
    sa.Column('score', sa.Float(), nullable=True),
    sa.Column('source_timestamp', sa.DateTime(timezone=True), nullable=True),
    sa.Column('metadata', postgresql.JSONB(astext_type=sa.Text()), server_default='{}', nullable=False),
    sa.ForeignKeyConstraint(['message_id'], ['ai_messages.id'], name=op.f('fk_ai_message_sources_message_id_ai_messages'), ondelete='CASCADE'),
    sa.PrimaryKeyConstraint('id', name=op.f('pk_ai_message_sources')),
    sa.UniqueConstraint('message_id', 'evidence_id', name='uq_ai_message_sources_evidence')
    )
    op.create_index('ix_ai_message_sources_message', 'ai_message_sources', ['message_id', 'ordinal'], unique=False)


def downgrade() -> None:
    op.drop_index('ix_ai_message_sources_message', table_name='ai_message_sources')
    op.drop_table('ai_message_sources')
    op.drop_index('ix_ai_messages_conversation', table_name='ai_messages')
    op.drop_table('ai_messages')
    op.drop_table('ai_conversations')
