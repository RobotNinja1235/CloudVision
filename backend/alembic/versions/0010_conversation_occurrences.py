"""Occurrence-based conversation membership and grouping scope

Phase 03 created the conversation tables with the columns a *grouping* needs
in the abstract. Correlating a real export turned up two things they cannot
represent.

**Membership must be occurrence-based.** ``UNIQUE(conversation_group_id,
whatsapp_message_id)`` assumed a canonical message appears at most once in a
group. It does not: WhatsApp exports record minute precision, so two
identical messages seconds apart share one fingerprint and one canonical row
while being two distinct positions in the conversation. The old constraint
would have silently dropped the second, corrupting both the membership count
and the position ordering. Membership therefore points at the occurrence, and
the canonical id stays alongside it as a denormalised convenience.

**A group needs its scope to be reproducible.** A grouping run is defined by
which import it read, which algorithm decided the boundaries, and which
silence threshold that algorithm used. Without those recorded, a rerun cannot
tell "the same grouping again" from "a different grouping that happens to
overlap", and changing the gap would silently reuse rows computed under the
old one. The partial unique index makes the deterministic identity a database
guarantee, and stays partial so a future grouping not scoped to one import is
not forced into this shape.

Both tables ship empty, so nothing is backfilled and no data can be lost.

Revision ID: 0010_conversation_occurrences
Revises: 0009_whatsapp_message_kind
Create Date: 2026-08-20

"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0010_conversation_occurrences"
down_revision: str | None = "0009_whatsapp_message_kind"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

GROUPS = "conversation_groups"
MEMBERS = "conversation_group_messages"


def upgrade() -> None:
    op.add_column(GROUPS, sa.Column("source_import_id", sa.BigInteger(), nullable=True))
    op.add_column(GROUPS, sa.Column("effective_gap_seconds", sa.Integer(), nullable=True))
    op.add_column(GROUPS, sa.Column("start_source_message_index", sa.Integer(), nullable=True))
    op.add_column(GROUPS, sa.Column("end_source_message_index", sa.Integer(), nullable=True))
    op.create_foreign_key(
        op.f("fk_conversation_groups_source_import_id_source_imports"),
        GROUPS,
        "source_imports",
        ["source_import_id"],
        ["id"],
        ondelete="CASCADE",
    )
    op.create_index(
        "ix_conversation_groups_source_import_id", GROUPS, ["source_import_id"], unique=False
    )
    # Deterministic identity of one import-scoped grouping.
    op.create_index(
        "uq_conversation_groups_scope",
        GROUPS,
        [
            "source_import_id",
            "algorithm_version",
            "effective_gap_seconds",
            "start_source_message_index",
        ],
        unique=True,
        postgresql_where=sa.text("source_import_id IS NOT NULL"),
    )

    op.add_column(
        MEMBERS, sa.Column("whatsapp_message_occurrence_id", sa.BigInteger(), nullable=True)
    )
    op.create_foreign_key(
        "fk_conversation_group_messages_occurrence",
        MEMBERS,
        "whatsapp_message_occurrences",
        ["whatsapp_message_occurrence_id"],
        ["id"],
        ondelete="CASCADE",
    )
    op.create_index(
        "ix_conversation_group_messages_occurrence_id",
        MEMBERS,
        ["whatsapp_message_occurrence_id"],
        unique=False,
    )
    # The assumption that broke: one canonical message per group.
    op.drop_constraint("uq_conversation_group_message", MEMBERS, type_="unique")
    op.create_unique_constraint(
        "uq_conversation_group_occurrence",
        MEMBERS,
        ["conversation_group_id", "whatsapp_message_occurrence_id"],
    )


def downgrade() -> None:
    op.drop_constraint("uq_conversation_group_occurrence", MEMBERS, type_="unique")
    op.create_unique_constraint(
        "uq_conversation_group_message",
        MEMBERS,
        ["conversation_group_id", "whatsapp_message_id"],
    )
    op.drop_index("ix_conversation_group_messages_occurrence_id", table_name=MEMBERS)
    op.drop_constraint("fk_conversation_group_messages_occurrence", MEMBERS, type_="foreignkey")
    op.drop_column(MEMBERS, "whatsapp_message_occurrence_id")

    op.drop_index("uq_conversation_groups_scope", table_name=GROUPS)
    op.drop_index("ix_conversation_groups_source_import_id", table_name=GROUPS)
    op.drop_constraint(
        op.f("fk_conversation_groups_source_import_id_source_imports"),
        GROUPS,
        type_="foreignkey",
    )
    op.drop_column(GROUPS, "end_source_message_index")
    op.drop_column(GROUPS, "start_source_message_index")
    op.drop_column(GROUPS, "effective_gap_seconds")
    op.drop_column(GROUPS, "source_import_id")
