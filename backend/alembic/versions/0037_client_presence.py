"""Remember whether a browser has CloudVision open.

One new table with one row: the last moment a browser said it was open. The scheduler reads it
before an interval synchronisation of ServiceNow and makes no requests when nobody has been seen
for a while; the nightly comparison does not look at it. Nothing existing is changed.

Revision ID: 0037_client_presence
Revises: 0036_drop_file_snapshots
Create Date: 2026-10-08

"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0037_client_presence"
down_revision: str | None = "0036_drop_file_snapshots"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "client_presence",
        sa.Column("id", sa.SmallInteger(), nullable=False),
        sa.Column("last_seen_at", sa.DateTime(timezone=True), nullable=False),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_client_presence")),
        sa.CheckConstraint("id = 1", name=op.f("ck_client_presence_single_row")),
    )


def downgrade() -> None:
    op.drop_table("client_presence")
