"""The updated incident, problem and request-item fields.

All nullable, nothing existing changed or removed; existing rows hold NULL until ServiceNow next
reports them.

``incident``: ``u_project`` (reference) and ``u_project_name`` (its display text, from the same
response), ``u_first_response_at``.
``problem``: ``closed_at``.
``sc_req_item``: ``u_project`` / ``u_project_name``, the four resources ``u_cpu``, ``u_memory``,
``u_object``, ``u_block``, and ``urgent_production_issue_raw`` (the text of the request's
``is_an_urgent_production_issue`` variable as returned).

Revision ID: 0041_updated_ticket_fields
Revises: 0040_record_fact_steps
Create Date: 2026-10-14

"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0041_updated_ticket_fields"
down_revision: str | None = "0040_record_fact_steps"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column("incident", sa.Column("u_project", sa.String(length=32), nullable=True))
    op.add_column("incident", sa.Column("u_project_name", sa.Text(), nullable=True))
    op.add_column(
        "incident", sa.Column("u_first_response_at", sa.DateTime(timezone=True), nullable=True)
    )
    op.add_column("problem", sa.Column("closed_at", sa.DateTime(timezone=True), nullable=True))
    op.add_column("sc_req_item", sa.Column("u_project", sa.String(length=32), nullable=True))
    op.add_column("sc_req_item", sa.Column("u_project_name", sa.Text(), nullable=True))
    for column in ("u_cpu", "u_memory", "u_object", "u_block"):
        op.add_column("sc_req_item", sa.Column(column, sa.Numeric(18, 3), nullable=True))
    op.add_column("sc_req_item", sa.Column("urgent_production_issue_raw", sa.Text(), nullable=True))


def downgrade() -> None:
    op.drop_column("sc_req_item", "urgent_production_issue_raw")
    for column in ("u_block", "u_object", "u_memory", "u_cpu"):
        op.drop_column("sc_req_item", column)
    op.drop_column("sc_req_item", "u_project_name")
    op.drop_column("sc_req_item", "u_project")
    op.drop_column("problem", "closed_at")
    op.drop_column("incident", "u_first_response_at")
    op.drop_column("incident", "u_project_name")
    op.drop_column("incident", "u_project")
