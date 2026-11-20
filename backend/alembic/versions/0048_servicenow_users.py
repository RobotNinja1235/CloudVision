"""The people a record shows: a name and a phone per ServiceNow user, with a clock of their own.

A phone that travels with an incident or a request is a snapshot of the moment that record was
read: a user whose phone changes while their tickets do not is never sent again. The narrow
``sys_user`` plan (``sys_id,name,mobile_phone,sys_updated_on``) reads only the users the local
records point at, in one request, and keeps one row per user here.

``checked_through`` is the moment up to which the row was confirmed against the source - the
user's own clock. A user the instance did not return stays a row (``resolution = 'not_found'``) so
the same identity is not asked for every hour; ``phone_state`` tells a phone the source returned
empty (cleared: nothing older is shown in its place) from one it did not return at all (access
rules may have omitted it: the stored one stands, marked).

It also allows one more ``sync_runs.run_type``, ``user_contacts_sync``, so the plan's runs are
recorded like every other plan's. Additive. The downgrade drops the table and its runs.

Revision ID: 0048_servicenow_users
Revises: 0047_servicenow_fences
Create Date: 2026-10-19

"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0048_servicenow_users"
down_revision: str | None = "0047_servicenow_fences"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


OLD_RUN_TYPES = (
    "initial_import",
    "incremental_sync",
    "manual_sync",
    "whatsapp_import",
    "grafana_sync",
    "activity_children_sync",
    "activity_children_reconcile",
    "feed_sync",
    "variables_sync",
    "first_response_sync",
)
NEW_RUN_TYPES = (*OLD_RUN_TYPES, "user_contacts_sync")


def _run_type_check(types: Sequence[str]) -> str:
    return "run_type IN ('" + "', '".join(types) + "')"


def upgrade() -> None:
    op.drop_constraint(op.f("ck_sync_runs_run_type_allowed"), "sync_runs", type_="check")
    op.create_check_constraint(
        op.f("ck_sync_runs_run_type_allowed"), "sync_runs", _run_type_check(NEW_RUN_TYPES)
    )
    op.create_table(
        "servicenow_users",
        sa.Column("sys_id", sa.String(length=32), nullable=False),
        sa.Column("name", sa.Text(), nullable=True),
        sa.Column("mobile_phone", sa.Text(), nullable=True),
        sa.Column("resolution", sa.String(length=16), server_default="resolved", nullable=False),
        sa.Column("phone_state", sa.String(length=16), server_default="unknown", nullable=False),
        sa.Column("source_updated_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("checked_through", sa.DateTime(timezone=True), nullable=False),
        sa.Column(
            "fetched_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
        sa.Column("run_id", sa.BigInteger(), nullable=True),
        sa.PrimaryKeyConstraint("sys_id", name=op.f("pk_servicenow_users")),
        sa.CheckConstraint(
            "resolution IN ('resolved', 'not_found')", name=op.f("ck_servicenow_users_resolution")
        ),
        sa.CheckConstraint(
            "phone_state IN ('known', 'empty', 'unknown')",
            name=op.f("ck_servicenow_users_phone_state"),
        ),
    )
    op.create_index("ix_servicenow_users_checked_through", "servicenow_users", ["checked_through"])


def downgrade() -> None:
    op.drop_index("ix_servicenow_users_checked_through", table_name="servicenow_users")
    op.drop_table("servicenow_users")
    op.execute("DELETE FROM sync_runs WHERE run_type = 'user_contacts_sync'")
    op.drop_constraint(op.f("ck_sync_runs_run_type_allowed"), "sync_runs", type_="check")
    op.create_check_constraint(
        op.f("ck_sync_runs_run_type_allowed"), "sync_runs", _run_type_check(OLD_RUN_TYPES)
    )
