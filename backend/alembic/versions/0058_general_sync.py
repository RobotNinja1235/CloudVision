"""The general sync: its run, its tables, and a last request per phase.

The system's first sync (the owner, 2026-11-10) reads every record created in the last twelve months
of every table it reads, once, and then hands the hourly sync its position. Two tables keep it
(``servicenow_general_syncs``: one row per run; ``servicenow_general_sync_tables``: one per table of
a run, with the position of its last committed page, so a run resumes where it stopped).

The window that lists the requests CloudVision sends to ServiceNow shows both kinds of pull, so the
last request of a table is now kept per *phase*: ``servicenow_last_requests`` gains ``phase``
(``hourly`` for every row that exists, ``general`` for the new kind) and it becomes part of the
primary key. It also lets ``sync_runs`` record a table's pass of the general sync
(``general_sync``). Additive: every existing row keeps its meaning. The downgrade removes the
general rows, the column and the two tables.

Revision ID: 0058_general_sync
Revises: 0057_change_attributes
Create Date: 2026-11-10

"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0058_general_sync"
down_revision: str | None = "0057_change_attributes"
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
    "user_contacts_sync",
)
NEW_RUN_TYPES = (*OLD_RUN_TYPES, "general_sync")


def _run_type_check(types: Sequence[str]) -> str:
    return "run_type IN ('" + "', '".join(types) + "')"


def upgrade() -> None:
    # The audit trail records a table's pass of the general sync like every other run.
    op.drop_constraint(op.f("ck_sync_runs_run_type_allowed"), "sync_runs", type_="check")
    op.create_check_constraint(
        op.f("ck_sync_runs_run_type_allowed"), "sync_runs", _run_type_check(NEW_RUN_TYPES)
    )
    op.create_table(
        "servicenow_general_syncs",
        sa.Column("id", sa.BigInteger(), autoincrement=True, nullable=False),
        sa.Column("source_instance", sa.String(length=255), nullable=False),
        sa.Column("status", sa.String(length=16), server_default="running", nullable=False),
        sa.Column("months", sa.Integer(), nullable=False),
        sa.Column("window_from", sa.DateTime(timezone=True), nullable=False),
        sa.Column("anchor_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("handover_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column(
            "started_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
        sa.Column("finished_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column(
            "updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
        sa.Column("note", sa.Text(), nullable=True),
        sa.CheckConstraint(
            "status IN ('running', 'succeeded', 'partial', 'failed')",
            name=op.f("ck_servicenow_general_syncs_status_allowed"),
        ),
        sa.CheckConstraint("months >= 1", name=op.f("ck_servicenow_general_syncs_months_positive")),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_servicenow_general_syncs")),
    )
    op.create_index(
        "ix_servicenow_general_syncs_instance",
        "servicenow_general_syncs",
        ["source_instance", "id"],
    )

    op.create_table(
        "servicenow_general_sync_tables",
        sa.Column("run_id", sa.BigInteger(), nullable=False),
        sa.Column("source_table", sa.String(length=128), nullable=False),
        sa.Column("family", sa.String(length=16), nullable=False),
        sa.Column("status", sa.String(length=16), server_default="pending", nullable=False),
        sa.Column("date_field", sa.String(length=48), nullable=False),
        sa.Column("window_from", sa.DateTime(timezone=True), nullable=True),
        sa.Column("scope", sa.Text(), nullable=True),
        sa.Column("continuation", postgresql.JSONB(astext_type=sa.Text()), nullable=True),
        sa.Column("expected_rows", sa.BigInteger(), nullable=True),
        sa.Column("requests", sa.Integer(), server_default="0", nullable=False),
        sa.Column("rows_received", sa.BigInteger(), server_default="0", nullable=False),
        sa.Column("rows_written", sa.BigInteger(), server_default="0", nullable=False),
        sa.Column("rows_failed", sa.BigInteger(), server_default="0", nullable=False),
        sa.Column("started_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("finished_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("handed_over_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column(
            "updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
        sa.Column("error", sa.Text(), nullable=True),
        sa.Column(
            "detail",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default="{}",
            nullable=False,
        ),
        sa.CheckConstraint(
            "status IN ('pending', 'running', 'loaded', 'handed_over', 'failed', 'skipped')",
            name=op.f("ck_servicenow_general_sync_tables_status_allowed"),
        ),
        sa.CheckConstraint(
            "family IN ('mirror', 'feed', 'children', 'files', 'journal')",
            name=op.f("ck_servicenow_general_sync_tables_family_allowed"),
        ),
        sa.ForeignKeyConstraint(
            ["run_id"],
            ["servicenow_general_syncs.id"],
            name=op.f("fk_servicenow_general_sync_tables_run_id_servicenow_general_syncs"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint(
            "run_id", "source_table", name=op.f("pk_servicenow_general_sync_tables")
        ),
    )

    op.add_column(
        "servicenow_last_requests",
        sa.Column("phase", sa.String(length=16), server_default="hourly", nullable=False),
    )
    op.drop_constraint(
        op.f("pk_servicenow_last_requests"), "servicenow_last_requests", type_="primary"
    )
    op.create_primary_key(
        op.f("pk_servicenow_last_requests"),
        "servicenow_last_requests",
        ["source_instance", "source_table", "phase"],
    )


def downgrade() -> None:
    op.execute("DELETE FROM sync_runs WHERE run_type = 'general_sync'")
    op.drop_constraint(op.f("ck_sync_runs_run_type_allowed"), "sync_runs", type_="check")
    op.create_check_constraint(
        op.f("ck_sync_runs_run_type_allowed"), "sync_runs", _run_type_check(OLD_RUN_TYPES)
    )
    op.execute("DELETE FROM servicenow_last_requests WHERE phase <> 'hourly'")
    op.drop_constraint(
        op.f("pk_servicenow_last_requests"), "servicenow_last_requests", type_="primary"
    )
    op.create_primary_key(
        op.f("pk_servicenow_last_requests"),
        "servicenow_last_requests",
        ["source_instance", "source_table"],
    )
    op.drop_column("servicenow_last_requests", "phase")
    op.drop_table("servicenow_general_sync_tables")
    op.drop_index("ix_servicenow_general_syncs_instance", table_name="servicenow_general_syncs")
    op.drop_table("servicenow_general_syncs")
