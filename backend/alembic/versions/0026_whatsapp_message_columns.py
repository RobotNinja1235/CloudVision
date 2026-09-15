"""Simplify `whatsapp_messages`: three of the eight requested columns.

The analysis behind every one of the eight is in
`docs/architecture/WHATSAPP_COLUMN_REVIEW.md`. Three can go; five carry a
guarantee and stay. This migration does the three.

**`metadata` -> `edited` + `noc_origin`.** The JSONB held exactly two booleans,
fixed since the schema was written, written in one place and read nowhere. It is
not flexible in practice - it is an unqueryable, unindexable pair. Both facts are
real and varied on live data (nine of twenty-five rows are NOC-origin, six are
edited), so they are **backfilled into typed columns** rather than dropped. The
new columns are `NOT NULL` with a `false` default, and the backfill uses
`->>` with a `false` fallback so a row whose payload somehow lacked a key
becomes an explicit false rather than failing the migration.

**`updated_at` dropped.** `upsert_messages` uses `ON CONFLICT DO NOTHING`, so a
canonical row is never updated after insert; the column is structurally
incapable of differing from `created_at`. `created_at` stays - when a row was
first stored is a real fact.

**`reply_to_message_id` dropped.** Nothing writes it, nothing reads it, and no
row has ever used it: WhatsApp text exports do not carry reply threading, so the
information it would hold is not in the source format. Its self-referential
foreign key goes with it.

**Nothing here touches identity.** `fingerprint`, `fingerprint_version`, `kind`,
`sender_normalized` and `normalized_text` are untouched, so every canonical
message keeps the identity it already had. This migration cannot change which
messages exist, only how two provenance facts are stored.

**The downgrade is lossless.** It restores the JSONB from the two booleans, and
re-adds the other two columns. The restored `updated_at` is backfilled from
`created_at`, which is the only value it could ever have held anyway.

Revision ID: 0026_whatsapp_message_columns
Revises: 0025_whatsapp_monitor_state
Create Date: 2026-09-14

"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0026_whatsapp_message_columns"
down_revision: str | None = "0025_whatsapp_monitor_state"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

TABLE = "whatsapp_messages"


def upgrade() -> None:
    # Add, backfill, then enforce. Adding a NOT NULL column with a default in
    # one step would be fine here, but doing it in three keeps the backfill
    # visible as its own statement - which is what a reviewer needs to see.
    op.add_column(TABLE, sa.Column("edited", sa.Boolean(), nullable=True))
    op.add_column(TABLE, sa.Column("noc_origin", sa.Boolean(), nullable=True))

    op.execute(
        sa.text(
            f"UPDATE {TABLE} SET "  # noqa: S608 - fixed identifier
            "edited = COALESCE((metadata ->> 'edited')::boolean, false), "
            "noc_origin = COALESCE((metadata ->> 'noc_origin')::boolean, false)"
        )
    )

    op.alter_column(TABLE, "edited", nullable=False, server_default=sa.text("false"))
    op.alter_column(TABLE, "noc_origin", nullable=False, server_default=sa.text("false"))

    op.drop_column(TABLE, "metadata")
    op.drop_column(TABLE, "updated_at")
    op.drop_column(TABLE, "reply_to_message_id")


def downgrade() -> None:
    op.add_column(
        TABLE,
        sa.Column(
            "reply_to_message_id",
            sa.BigInteger(),
            nullable=True,
        ),
    )
    op.create_foreign_key(
        "fk_whatsapp_messages_reply_to",
        TABLE,
        TABLE,
        ["reply_to_message_id"],
        ["id"],
        ondelete="SET NULL",
    )

    op.add_column(
        TABLE,
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.text("now()"),
        ),
    )
    # The only value it could ever have held: the row has never been updated.
    op.execute(sa.text(f"UPDATE {TABLE} SET updated_at = created_at"))  # noqa: S608

    op.add_column(
        TABLE,
        sa.Column(
            "metadata",
            sa.dialects.postgresql.JSONB(),
            nullable=False,
            server_default=sa.text("'{}'::jsonb"),
        ),
    )
    op.execute(
        sa.text(
            f"UPDATE {TABLE} SET metadata = "  # noqa: S608 - fixed identifier
            "jsonb_build_object('edited', edited, 'noc_origin', noc_origin)"
        )
    )

    op.drop_column(TABLE, "noc_origin")
    op.drop_column(TABLE, "edited")
