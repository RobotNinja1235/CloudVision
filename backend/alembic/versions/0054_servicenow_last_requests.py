"""The last request that left for each ServiceNow table, with its exact address.

``servicenow_dispatches`` records that a GET left, for which table, in which slot and how it ended
- never *what it asked*. The address is the one thing that tells two requests of a table apart (the
same path carries a different ``sys_updated_on`` window every hour), and it is what an operator
needs to run the same query by hand and see whether the instance answers ``{"result": []}``.

``servicenow_last_requests`` keeps it: one row per (instance, table), replaced by the next request,
so it never grows. It holds the address as the client sent it, when it left, the execution and
purpose that asked, how it ended (status, or the class of the error) and how many rows the answer
held. Additive: no existing table is touched. The downgrade drops it.

Revision ID: 0054_servicenow_last_requests
Revises: 0053_request_service
Create Date: 2026-10-28

"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0054_servicenow_last_requests"
down_revision: str | None = "0053_request_service"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "servicenow_last_requests",
        sa.Column("source_instance", sa.String(length=255), nullable=False),
        sa.Column("source_table", sa.String(length=128), nullable=False),
        sa.Column("request_url", sa.Text(), nullable=False),
        sa.Column("requested_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("context", sa.String(length=16), nullable=False),
        sa.Column("purpose", sa.String(length=48), nullable=True),
        sa.Column("run_id", sa.BigInteger(), nullable=True),
        sa.Column("dispatch_id", sa.BigInteger(), nullable=True),
        sa.Column("status_code", sa.Integer(), nullable=True),
        sa.Column("finished_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("error", sa.String(length=64), nullable=True),
        sa.Column("result_rows", sa.Integer(), nullable=True),
        sa.ForeignKeyConstraint(
            ["run_id"],
            ["sync_runs.id"],
            name=op.f("fk_servicenow_last_requests_run_id_sync_runs"),
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["dispatch_id"],
            ["servicenow_dispatches.id"],
            name=op.f("fk_servicenow_last_requests_dispatch_id_servicenow_dispatches"),
            ondelete="SET NULL",
        ),
        sa.PrimaryKeyConstraint(
            "source_instance", "source_table", name=op.f("pk_servicenow_last_requests")
        ),
    )
    # How a request's end (and its row count) finds the row it describes. The table is a few dozen
    # rows, so this is for correctness of the lookup, not for speed.
    op.create_index(
        "ix_servicenow_last_requests_dispatch", "servicenow_last_requests", ["dispatch_id"]
    )


def downgrade() -> None:
    op.drop_index("ix_servicenow_last_requests_dispatch", table_name="servicenow_last_requests")
    op.drop_table("servicenow_last_requests")
