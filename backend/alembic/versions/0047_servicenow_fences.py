"""A fencing token per run lock: a worker that lost its lock cannot dispatch or commit.

The cycles are serialised by a PostgreSQL advisory lock held on one dedicated connection. An advisory
lock is released when its session ends, which is what makes it crash-safe - and also what lets a
worker whose connection dropped (a database restart, a network blip, a killed backend) go on
believing it holds a lock another process now holds. Nothing in the lock itself tells the old worker
so.

``servicenow_fences`` gives each lock a counter. Whoever takes the lock increments it and carries the
value (its *fencing token*) through the run; a dispatch and every position written down checks, in
the transaction that does the work, that its token is still the current one. A worker that lost the
lock finds a larger number and stops: it sends nothing more, and what it had read is not committed.

One row per lock name, written only by the holder of that lock. The downgrade drops the table.

Revision ID: 0047_servicenow_fences
Revises: 0046_dispatch_gate
Create Date: 2026-10-19

"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0047_servicenow_fences"
down_revision: str | None = "0046_dispatch_gate"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "servicenow_fences",
        sa.Column("name", sa.String(length=80), nullable=False),
        sa.Column("token", sa.BigInteger(), server_default="0", nullable=False),
        sa.Column("holder", sa.String(length=64), nullable=True),
        sa.Column(
            "acquired_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
        sa.PrimaryKeyConstraint("name", name=op.f("pk_servicenow_fences")),
    )


def downgrade() -> None:
    op.drop_table("servicenow_fences")
