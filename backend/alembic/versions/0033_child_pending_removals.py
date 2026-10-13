"""Remember removals the synchronisation held back.

One new column. Nothing existing is dropped, narrowed or rewritten.

``activity_child_state.pending_removals`` holds, per activity, the removals a complete
read reported that were *not* applied because they look like a read problem rather than
a deletion - a section that was populated and now reads empty, or a large share of a
batch's rows vanishing at once. Each entry is ``{section key or "files": when it was
first seen}``; a later complete read, at least the configured time after the first, that
still reports the removal applies it, and a read that sees the rows again clears it.

Without it the nightly comparison could only *mark* an activity for a refresh, and the
refresh retired whatever the source did not return - including everything, when the
source answered with an empty page because an ACL had changed.

Revision ID: 0033_child_pending_removals
Revises: 0032_activity_children
Create Date: 2026-10-06

"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0033_child_pending_removals"
down_revision: str | None = "0032_activity_children"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column(
        "activity_child_state",
        sa.Column(
            "pending_removals",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default="{}",
            nullable=False,
        ),
    )


def downgrade() -> None:
    op.drop_column("activity_child_state", "pending_removals")
