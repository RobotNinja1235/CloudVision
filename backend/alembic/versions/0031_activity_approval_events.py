"""Remember what the coordination meeting approved.

One new table. Nothing existing is dropped, narrowed or rewritten.

**What it enables.** The coordination board gains an "approved" action: during
the meeting an activity can be stamped as agreed, and the stamp survives a
refresh, a restart and the next ServiceNow synchronisation. ServiceNow has no
place to put that - it is read-only here, and a column on the Change mirror
would be overwritten by the sync - so the decision gets a table of its own.

**Append-only.** A row is one approval or one withdrawal; none is ever updated
or deleted, and "is it approved now" is the latest row for the Change. The
history of an activity that was approved, withdrawn and approved again is
therefore a record, not a state.

**No foreign key to ``change_request``.** The mirror is a copy a full
re-import rebuilds, and an approval is something a person did here: it must not
block that rebuild or be cascaded away by it. The API checks that the Change
exists at the moment an approval is given.

**The plan is stored with the approval.** ``planned_start``/``planned_end`` are
the mirror's planned window when the approval was given, so that a later
reschedule is visible as "approved for a different plan" instead of silently
inheriting the stamp.

**Downgrade drops the table.** That discards the approvals, which are the only
copy - so it is the one step in this migration that is not lossless, and it is
what a downgrade past this revision means.

Revision ID: 0031_activity_approval_events
Revises: 0030_repair_published_projection
Create Date: 2026-10-01

"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0031_activity_approval_events"
down_revision: str | None = "0030_repair_published_projection"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

#: Kept in step with `app.models.activity_coordination.APPROVAL_ACTIONS`.
ACTIONS = ("approved", "revoked")


def upgrade() -> None:
    op.create_table(
        "activity_approval_events",
        sa.Column("id", sa.BigInteger(), autoincrement=True, nullable=False),
        sa.Column("change_sys_id", sa.String(length=32), nullable=False),
        sa.Column("action", sa.String(length=16), nullable=False),
        # `server_default`, as the model's `utc_now_column()`: the model does not
        # send it on insert, it lets the database clock set it and reads it back.
        sa.Column(
            "occurred_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.text("now()"),
        ),
        sa.Column("planned_start", sa.DateTime(timezone=True), nullable=True),
        sa.Column("planned_end", sa.DateTime(timezone=True), nullable=True),
        sa.PrimaryKeyConstraint("id", name="pk_activity_approval_events"),
        # The name the model's naming convention gives the same constraint
        # (`ck_<table>_<name>`), spelled out so the migration and the model
        # describe one object.
        sa.CheckConstraint(
            "action IN ('" + "', '".join(ACTIONS) + "')",
            name=op.f("ck_activity_approval_events_activity_approval_action_allowed"),
        ),
    )
    op.create_index(
        "ix_activity_approval_events_change",
        "activity_approval_events",
        ["change_sys_id", "id"],
    )


def downgrade() -> None:
    op.drop_index("ix_activity_approval_events_change", table_name="activity_approval_events")
    op.drop_table("activity_approval_events")
