"""The first answer to a ticket, from the end of its first SLA cycle.

The company has no ``incident.u_first_response_at`` and its journal cannot say who answered (the
first entry may be a bot or the customer). What it has is ``task_sla``: for each priority an SLA
definition whose row starts when a ticket opens (or when the customer answers) and stops when the
support team moves the ticket on (the owner, 2026-11-19).

``incident_sla_responses``
    One row per ticket and nothing else: the key, when the first SLA cycle began, when it ended (the
    first answer) and the newest ``sys_updated_on`` of the rows it is made of. The rows of
    ``task_sla`` are judged in memory (:mod:`app.services.sync.sla_response`); none is kept. No
    foreign key: the SLA read and the ticket read are separate jobs, so a row may arrive first and
    waits for its ticket. Additive; the downgrade drops the table.

Revision ID: 0059_sla_responses
Revises: 0058_general_sync
Create Date: 2026-11-19

"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0059_sla_responses"
down_revision: str | None = "0058_general_sync"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "incident_sla_responses",
        sa.Column("incident_sys_id", sa.String(length=32), nullable=False),
        sa.Column("cycle_started_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("first_response_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("sla_updated_on", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint(
            "first_response_at >= cycle_started_at",
            name=op.f("ck_incident_sla_responses_cycle_ends_after_it_starts"),
        ),
        sa.PrimaryKeyConstraint("incident_sys_id", name=op.f("pk_incident_sla_responses")),
    )


def downgrade() -> None:
    op.drop_table("incident_sla_responses")
