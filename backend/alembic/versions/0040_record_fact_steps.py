"""How each record-facts step last ended, so a card can say why it cannot be computed.

``record_fact_steps`` holds one row per step: ``ok``, ``failed`` with a short reason
(``servicenow_unavailable``, ``servicenow_forbidden``) or ``disabled``, and when. The False Urgent
card reads it to tell "the instance could not be reached" and "the integration user may not read
the SLA tables" from "the definition is not there".

Revision ID: 0040_record_fact_steps
Revises: 0039_sla_group_parent_cpu_gb
Create Date: 2026-10-14

"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0040_record_fact_steps"
down_revision: str | None = "0039_sla_group_parent_cpu_gb"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "record_fact_steps",
        sa.Column("step", sa.String(length=32), nullable=False),
        sa.Column("status", sa.String(length=16), nullable=False),
        sa.Column("reason", sa.String(length=64), nullable=True),
        sa.Column("finished_at", sa.DateTime(timezone=True), nullable=False),
        sa.PrimaryKeyConstraint("step", name=op.f("pk_record_fact_steps")),
    )


def downgrade() -> None:
    op.drop_table("record_fact_steps")
