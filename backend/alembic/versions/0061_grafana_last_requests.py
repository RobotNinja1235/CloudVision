"""The last request that left for Grafana, for each purpose, and what Grafana answered.

``grafana_last_requests`` keeps, one row per (host, phase, purpose), the request as the client sent it
(its path and query, the JSON body of a query), how it ended (the status, or the class of the
failure), how long it took, and what Grafana answered: a summary that is always kept (a dashboard's
panels and variables, a query's frames with their fields, types and a few rows) and, up to
``GRAFANA_LAST_ANSWER_BYTES``, the answer itself as text.

It exists so that what Grafana returns can be seen (the owner, 2026-11-21): the company's Grafana
answers differently from the one the DCI source contract was written against, and the first step to
a mapping is reading the answer. The row is replaced by the next request of the same purpose, so the
table never grows. Additive: no existing table is touched. The downgrade drops it.

Revision ID: 0061_grafana_last_requests
Revises: 0060_problem_natures
Create Date: 2026-11-21

"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0061_grafana_last_requests"
down_revision: str | None = "0060_problem_natures"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "grafana_last_requests",
        sa.Column("source_host", sa.String(length=255), nullable=False),
        sa.Column("phase", sa.String(length=16), nullable=False),
        sa.Column("purpose", sa.String(length=64), nullable=False),
        sa.Column("method", sa.String(length=8), nullable=False),
        sa.Column("request_path", sa.Text(), nullable=False),
        sa.Column("request_json", sa.Text(), nullable=True),
        sa.Column("requested_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("elapsed_ms", sa.Integer(), nullable=False),
        sa.Column("attempts", sa.Integer(), server_default="1", nullable=False),
        sa.Column("status_code", sa.Integer(), nullable=True),
        sa.Column("error_kind", sa.String(length=48), nullable=True),
        sa.Column("error_message", sa.String(length=400), nullable=True),
        sa.Column("response_bytes", sa.Integer(), nullable=True),
        sa.Column("content_type", sa.String(length=96), nullable=True),
        sa.Column("summary_json", sa.Text(), nullable=False),
        sa.Column("output_text", sa.Text(), nullable=True),
        sa.Column("output_bytes", sa.Integer(), nullable=True),
        sa.Column("output_truncated", sa.Boolean(), server_default="false", nullable=False),
        sa.CheckConstraint(
            "phase IN ('sync', 'inspection')",
            name=op.f("ck_grafana_last_requests_phase_allowed"),
        ),
        sa.PrimaryKeyConstraint(
            "source_host", "phase", "purpose", name=op.f("pk_grafana_last_requests")
        ),
    )


def downgrade() -> None:
    op.drop_table("grafana_last_requests")
