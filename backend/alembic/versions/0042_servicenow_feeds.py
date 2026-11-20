"""The hourly feeds: one answer per source table per round, kept for every local job to read.

Adds two tables and lets ``sync_runs`` hold a ``feed_sync`` run (one more value in its run-type
check). No existing row or position is touched, so there is nothing to back up and the rollback is
dropping the tables and narrowing the check again:

``servicenow_feed_rows``       what each feed read (source table + sys_id, the fields the local jobs
                               need as JSON), replaced when the source row is read again;
``servicenow_feed_baselines``  where each feed's coverage starts. A feed without a baseline is not
                               read; the bootstrap command writes it.

The feed positions themselves are rows of the existing ``sync_state`` (source name
``servicenow_feed``), so the position and the rows they describe commit together.

Revision ID: 0042_servicenow_feeds
Revises: 0041_updated_ticket_fields
Create Date: 2026-10-15

"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

#: Kept in step with `app.models.sync.RUN_TYPES`: a feed round is one run record per table.
OLD_RUN_TYPES = (
    "initial_import",
    "incremental_sync",
    "manual_sync",
    "whatsapp_import",
    "grafana_sync",
    "activity_children_sync",
    "activity_children_reconcile",
)
NEW_RUN_TYPES = (*OLD_RUN_TYPES, "feed_sync")


def _run_type_check(types: Sequence[str]) -> str:
    return "run_type IN ('" + "', '".join(types) + "')"


revision: str = "0042_servicenow_feeds"
down_revision: str | None = "0041_updated_ticket_fields"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.drop_constraint(op.f("ck_sync_runs_run_type_allowed"), "sync_runs", type_="check")
    op.create_check_constraint(
        op.f("ck_sync_runs_run_type_allowed"), "sync_runs", _run_type_check(NEW_RUN_TYPES)
    )

    op.create_table(
        "servicenow_feed_rows",
        sa.Column("source_table", sa.String(length=128), nullable=False),
        sa.Column("sys_id", sa.String(length=32), nullable=False),
        sa.Column("sys_created_on", sa.DateTime(timezone=True), nullable=True),
        sa.Column("sys_updated_on", sa.DateTime(timezone=True), nullable=True),
        sa.Column(
            "payload",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default="{}",
            nullable=False,
        ),
        sa.Column("run_id", sa.BigInteger(), nullable=True),
        sa.Column(
            "read_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
        sa.ForeignKeyConstraint(
            ["run_id"],
            ["sync_runs.id"],
            name=op.f("fk_servicenow_feed_rows_run_id_sync_runs"),
            ondelete="SET NULL",
        ),
        sa.PrimaryKeyConstraint("source_table", "sys_id", name=op.f("pk_servicenow_feed_rows")),
    )
    op.create_index(
        "ix_servicenow_feed_rows_table_updated",
        "servicenow_feed_rows",
        ["source_table", "sys_updated_on"],
    )
    op.create_index(
        "ix_feed_rows_task_sla_task",
        "servicenow_feed_rows",
        [sa.text("(payload ->> 'task')")],
        postgresql_where=sa.text("source_table = 'task_sla'"),
    )
    op.create_index(
        "ix_feed_rows_journal_element",
        "servicenow_feed_rows",
        [sa.text("(payload ->> 'element_id')")],
        postgresql_where=sa.text("source_table = 'sys_journal_field'"),
    )
    op.create_index(
        "ix_feed_rows_mtom_request_item",
        "servicenow_feed_rows",
        [sa.text("(payload ->> 'request_item')")],
        postgresql_where=sa.text("source_table = 'sc_item_option_mtom'"),
    )
    op.create_index(
        "ix_feed_rows_mtom_option",
        "servicenow_feed_rows",
        [sa.text("(payload ->> 'sc_item_option')")],
        postgresql_where=sa.text("source_table = 'sc_item_option_mtom'"),
    )

    op.create_table(
        "servicenow_feed_baselines",
        sa.Column("source_table", sa.String(length=128), nullable=False),
        sa.Column("baseline_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("mode", sa.String(length=16), nullable=False),
        sa.Column(
            "established_at",
            sa.DateTime(timezone=True),
            server_default=sa.func.now(),
            nullable=False,
        ),
        sa.Column("note", sa.Text(), nullable=True),
        sa.PrimaryKeyConstraint("source_table", name=op.f("pk_servicenow_feed_baselines")),
    )


def downgrade() -> None:
    op.drop_table("servicenow_feed_baselines")
    op.drop_table("servicenow_feed_rows")
    # Runs of the new type would violate the narrower constraint; they describe only what the
    # dropped tables held.
    op.execute("DELETE FROM sync_runs WHERE run_type = 'feed_sync'")
    op.drop_constraint(op.f("ck_sync_runs_run_type_allowed"), "sync_runs", type_="check")
    op.create_check_constraint(
        op.f("ck_sync_runs_run_type_allowed"), "sync_runs", _run_type_check(OLD_RUN_TYPES)
    )
