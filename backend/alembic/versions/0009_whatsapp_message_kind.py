"""Message kind and fingerprint version on whatsapp_messages

Phase 03 created the table with the columns a *message* needs. Ingestion
turned up two facts it cannot represent.

``kind``
    An export interleaves things people wrote with things the group did -
    "Alice added Carol", "Messages and calls are end-to-end encrypted". Both
    carry a timestamp, so without this column the only options were to invent
    a sender called ``System`` (a phantom participant in every per-sender
    count) or to drop group events entirely (losing provenance the export
    actually gave us). It is also part of the message fingerprint, so an
    authored message and a system event with identical text remain distinct
    identities.

``fingerprint_version``
    Which algorithm decided a message's identity. Without it, changing the
    fingerprint later would silently reinterpret every row already stored,
    with no way to tell old identities from new ones.

``kind`` is NOT NULL with a server default of ``authored``: the table ships
empty, so the default exists only to satisfy the constraint, not to classify
anything retrospectively.

Revision ID: 0009_whatsapp_message_kind
Revises: 0008_classification_provenance
Create Date: 2026-08-20

"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0009_whatsapp_message_kind"
down_revision: str | None = "0008_classification_provenance"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

TABLE = "whatsapp_messages"
KINDS = ("authored", "system")


def upgrade() -> None:
    op.add_column(
        TABLE,
        sa.Column("kind", sa.String(16), nullable=False, server_default="authored"),
    )
    op.add_column(TABLE, sa.Column("fingerprint_version", sa.String(64), nullable=True))
    op.create_check_constraint(
        "kind_allowed", TABLE, "kind IN ('" + "', '".join(KINDS) + "')"
    )


def downgrade() -> None:
    # Short name: the metadata naming convention adds the `ck_<table>_`
    # prefix, and passing the full identifier doubles it.
    op.drop_constraint("kind_allowed", TABLE, type_="check")
    op.drop_column(TABLE, "fingerprint_version")
    op.drop_column(TABLE, "kind")
