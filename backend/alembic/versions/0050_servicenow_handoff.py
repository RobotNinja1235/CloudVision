"""Who may read a ServiceNow instance for this database, and from which slot on.

``servicenow_handoff`` keeps at most one row per instance: the declared moment (``not_before``, a slot
boundary of the shared hourly grid) from which *this* database's readers are the only ones asking
that instance, who the previous reader was and when it was stopped, and the grid anchor the
boundary was checked against. A database that requires a handoff
(``SERVICENOW_HANDOFF_REQUIRED=true``) sends nothing - not at start-up, not by hand - until the row
exists and the boundary has passed.

It is the answer to "a new database has an empty budget ledger": an empty ledger does not mean the
slot's one request was not already spent by the reader of another database on the same physical
instance. Additive; the downgrade drops the table.

Revision ID: 0050_servicenow_handoff
Revises: 0049_servicenow_bootstrap
Create Date: 2026-10-19

"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0050_servicenow_handoff"
down_revision: str | None = "0049_servicenow_bootstrap"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "servicenow_handoff",
        sa.Column("id", sa.BigInteger(), autoincrement=True, nullable=False),
        sa.Column("source_instance", sa.String(length=255), nullable=False),
        sa.Column("not_before", sa.DateTime(timezone=True), nullable=False),
        sa.Column("grid_anchor", sa.DateTime(timezone=True), nullable=False),
        sa.Column("interval_seconds", sa.Integer(), nullable=False),
        sa.Column("previous_reader", sa.Text(), nullable=False),
        sa.Column("previous_reader_stopped_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column(
            "declared_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
        sa.Column("note", sa.Text(), nullable=True),
        sa.PrimaryKeyConstraint("id", name="pk_servicenow_handoff"),
        sa.UniqueConstraint("source_instance", name="uq_servicenow_handoff_instance"),
        sa.CheckConstraint("interval_seconds > 0", name="ck_servicenow_handoff_interval"),
        sa.CheckConstraint(
            "previous_reader_stopped_at <= not_before", name="ck_servicenow_handoff_order"
        ),
    )


def downgrade() -> None:
    op.drop_table("servicenow_handoff")
