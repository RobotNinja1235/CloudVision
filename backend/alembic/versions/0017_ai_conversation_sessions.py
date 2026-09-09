"""A conversation becomes a session: when it was last spoken to, and whether it was hidden.

Phase 15.2 turns the assistant's conversation trail into a history a person
keeps. Two facts the trail never had to record become load-bearing.

``last_message_at`` is what the history list sorts on. ``updated_at`` cannot
serve: it moves when the title is edited, so renaming a conversation from last
month would send it to the top of the list as though somebody had just spoken
to it. Deriving the value from ``MAX(ai_messages.created_at)`` would be correct
but costs a correlated subquery per row on every page of history, on the one
query the sidebar runs constantly.

``deleted_at`` is the whole of delete. Messages and their sources stay:
an assistant answer is a record of what CloudVision said and what it stood on,
and deleting the evidence along with the thread would destroy an audit trail to
satisfy a tidying gesture. Hiding it is what the user asked for.

The backfill matters more than it looks. Every conversation that already exists
has messages and no ``last_message_at``, and NULLs sort last under
``DESC NULLS LAST`` - so without this, the entire existing history would appear
below every new conversation, in an order nobody could explain. ``created_at``
is the fallback for a conversation with no messages at all, which the current
flow cannot produce but an interrupted transaction could leave behind.

Both columns are nullable and additive. Nothing is rewritten and no existing
row loses a value, so a downgrade is a straight drop.

Revision ID: 0017_ai_conversation_sessions
Revises: 0016_change_display_names
Create Date: 2026-09-09

"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0017_ai_conversation_sessions"
down_revision: str | None = "0016_change_display_names"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

TABLE = "ai_conversations"
ACTIVITY_INDEX = "ix_ai_conversations_activity"


def upgrade() -> None:
    op.add_column(TABLE, sa.Column("last_message_at", sa.DateTime(timezone=True), nullable=True))
    op.add_column(TABLE, sa.Column("deleted_at", sa.DateTime(timezone=True), nullable=True))

    # Existing history keeps its place. A conversation's last activity is its
    # newest message; one without messages falls back to when it was created.
    op.execute(
        sa.text(
            """
            UPDATE ai_conversations AS c
            SET last_message_at = COALESCE(
                (SELECT MAX(m.created_at) FROM ai_messages AS m
                 WHERE m.conversation_id = c.id),
                c.created_at
            )
            """
        )
    )

    # The sidebar's query, exactly: live rows, newest activity first, `id`
    # breaking ties so a page boundary cannot duplicate or skip a row.
    op.create_index(
        ACTIVITY_INDEX,
        TABLE,
        ["deleted_at", sa.text("last_message_at DESC"), sa.text("id DESC")],
    )


def downgrade() -> None:
    op.drop_index(ACTIVITY_INDEX, table_name=TABLE)
    op.drop_column(TABLE, "deleted_at")
    op.drop_column(TABLE, "last_message_at")
