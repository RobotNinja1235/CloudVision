"""Stop keeping the custom ``u_new_status`` of incident, problem and sc_req_item.

The dashboards read the stage of a ticket, a problem and a request from the native ``state`` (the
owner's decision, 2026-10-20). The custom field is not asked for, not read and not shown any more,
so its mirror column goes. ``state`` already holds the value the stages are read from, so nothing
is lost; the downgrade restores the empty column (the old values are not recoverable, and nothing
reads them).

Revision ID: 0052_drop_u_new_status
Revises: 0051_classification_decisions
Create Date: 2026-10-20

"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0052_drop_u_new_status"
down_revision: str | None = "0051_classification_decisions"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

TABLES = ("incident", "problem", "sc_req_item")


def upgrade() -> None:
    for table in TABLES:
        op.drop_column(table, "u_new_status")


def downgrade() -> None:
    for table in TABLES:
        op.add_column(table, sa.Column("u_new_status", sa.String(length=64), nullable=True))
