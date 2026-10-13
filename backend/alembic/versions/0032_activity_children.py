"""Synchronise the activity record's related data into PostgreSQL.

Four new tables, and one constraint widened. Nothing existing is dropped, narrowed
or rewritten.

**What it enables.** The coordination record shows the rows of six related
ServiceNow tables and the metadata of the Change's files. They were read from
ServiceNow every time a record was opened - and, because the page loads a board's
records in the background, every time a filter was chosen. These tables hold a
copy that a scheduled job keeps current, so the record, the board and the
background load are answered from PostgreSQL and make no ServiceNow request.

* ``activity_child_sources`` - the verified mapping of each section: table, the
  column that links a row to its Change, the columns kept. The synchronisation
  reads only what is stored here.
* ``activity_child_rows`` - one row per related-table row: an envelope and the
  approved columns as JSONB, because the six company tables have different,
  company-owned columns.
* ``activity_attachment_files`` - file *metadata*. The bytes stay in ServiceNow and
  are read when somebody opens a file.
* ``activity_child_state`` - per activity: published (a read of every stream
  completed and was written together), waiting to be refreshed, and which
  attachment each file column holds.

``sync_runs.run_type`` gains ``activity_children_sync`` and
``activity_children_reconcile``, so the runs of this job are recorded with the
others.

**No foreign key to the Change mirror**, as with the approvals: a full re-import
rebuilds the mirror and must neither be blocked by these rows nor cascade them
away.

**Rows are never deleted by the synchronisation**: a row the source stops
returning gets ``missing_at``. The downgrade does drop the four tables, which
discards the copy (it can be collected again) but is not lossless for the
mapping's operator-visible state.

Revision ID: 0032_activity_children
Revises: 0031_activity_approval_events
Create Date: 2026-10-06

"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0032_activity_children"
down_revision: str | None = "0031_activity_approval_events"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

#: Kept in step with `app.models.activity_children.SOURCE_STATES`.
SOURCE_STATES = ("mapped", "unavailable", "unmapped", "forbidden", "changed", "error")

OLD_RUN_TYPES = (
    "initial_import",
    "incremental_sync",
    "manual_sync",
    "whatsapp_import",
    "grafana_sync",
)
NEW_RUN_TYPES = (*OLD_RUN_TYPES, "activity_children_sync", "activity_children_reconcile")


def _run_type_check(types: Sequence[str]) -> str:
    return "run_type IN ('" + "', '".join(types) + "')"


def upgrade() -> None:
    op.drop_constraint(op.f("ck_sync_runs_run_type_allowed"), "sync_runs", type_="check")
    op.create_check_constraint(
        op.f("ck_sync_runs_run_type_allowed"), "sync_runs", _run_type_check(NEW_RUN_TYPES)
    )

    op.create_table(
        "activity_child_sources",
        sa.Column("section_key", sa.String(length=40), nullable=False),
        sa.Column("table_name", sa.String(length=128), nullable=False),
        sa.Column("state", sa.String(length=16), nullable=False),
        sa.Column("reason", sa.String(length=64), nullable=True),
        sa.Column("parent_field", sa.String(length=128), nullable=True),
        sa.Column("relationship_source", sa.String(length=32), nullable=True),
        sa.Column("order_field", sa.String(length=128), nullable=True),
        sa.Column(
            "columns",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default="[]",
            nullable=False,
        ),
        sa.Column("mapping_version", sa.Integer(), server_default="1", nullable=False),
        sa.Column("instance_host", sa.String(length=255), nullable=True),
        sa.Column(
            "verified_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column("proposed", postgresql.JSONB(astext_type=sa.Text()), nullable=True),
        sa.PrimaryKeyConstraint("section_key", name=op.f("pk_activity_child_sources")),
        sa.CheckConstraint(
            "state IN ('" + "', '".join(SOURCE_STATES) + "')",
            name=op.f("ck_activity_child_sources_activity_child_source_state_allowed"),
        ),
    )

    op.create_table(
        "activity_child_rows",
        sa.Column("source_table", sa.String(length=128), nullable=False),
        sa.Column("sys_id", sa.String(length=32), nullable=False),
        sa.Column("section_key", sa.String(length=40), nullable=False),
        sa.Column("activity_sys_id", sa.String(length=32), nullable=False),
        sa.Column(
            "values",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default="{}",
            nullable=False,
        ),
        sa.Column("source_created_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("source_updated_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column(
            "collected_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column("mapping_version", sa.Integer(), server_default="1", nullable=False),
        sa.Column("missing_at", sa.DateTime(timezone=True), nullable=True),
        sa.PrimaryKeyConstraint("source_table", "sys_id", name="pk_activity_child_rows"),
    )
    op.create_index(
        "ix_activity_child_rows_activity_section",
        "activity_child_rows",
        ["activity_sys_id", "section_key"],
        postgresql_where=sa.text("missing_at IS NULL"),
    )

    op.create_table(
        "activity_attachment_files",
        sa.Column("sys_id", sa.String(length=32), nullable=False),
        sa.Column("activity_sys_id", sa.String(length=32), nullable=False),
        sa.Column("table_name", sa.String(length=128), nullable=False),
        sa.Column("file_name", sa.Text(), nullable=True),
        sa.Column("content_type", sa.String(length=255), nullable=True),
        sa.Column("size_bytes", sa.BigInteger(), nullable=True),
        sa.Column("source_created_by", sa.String(length=255), nullable=True),
        sa.Column("source_created_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("source_updated_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column(
            "collected_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column("missing_at", sa.DateTime(timezone=True), nullable=True),
        sa.PrimaryKeyConstraint("sys_id", name=op.f("pk_activity_attachment_files")),
    )
    op.create_index(
        "ix_activity_attachment_files_activity",
        "activity_attachment_files",
        ["activity_sys_id"],
        postgresql_where=sa.text("missing_at IS NULL"),
    )

    op.create_table(
        "activity_child_state",
        sa.Column("activity_sys_id", sa.String(length=32), nullable=False),
        sa.Column("synced_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("dirty_since", sa.DateTime(timezone=True), nullable=True),
        sa.Column(
            "file_columns",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default="{}",
            nullable=False,
        ),
        sa.Column("mapping_version", sa.Integer(), server_default="1", nullable=False),
        sa.Column("attempted_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("failure_count", sa.Integer(), server_default="0", nullable=False),
        sa.Column("last_error", sa.Text(), nullable=True),
        sa.PrimaryKeyConstraint("activity_sys_id", name=op.f("pk_activity_child_state")),
    )
    op.create_index(
        "ix_activity_child_state_dirty",
        "activity_child_state",
        ["dirty_since"],
        postgresql_where=sa.text("dirty_since IS NOT NULL"),
    )


def downgrade() -> None:
    op.drop_index("ix_activity_child_state_dirty", table_name="activity_child_state")
    op.drop_table("activity_child_state")
    op.drop_index("ix_activity_attachment_files_activity", table_name="activity_attachment_files")
    op.drop_table("activity_attachment_files")
    op.drop_index("ix_activity_child_rows_activity_section", table_name="activity_child_rows")
    op.drop_table("activity_child_rows")
    op.drop_table("activity_child_sources")

    # Runs of the two new types would violate the narrower constraint.
    op.execute(
        "DELETE FROM sync_runs WHERE run_type IN "
        "('activity_children_sync', 'activity_children_reconcile')"
    )
    op.drop_constraint(op.f("ck_sync_runs_run_type_allowed"), "sync_runs", type_="check")
    op.create_check_constraint(
        op.f("ck_sync_runs_run_type_allowed"), "sync_runs", _run_type_check(OLD_RUN_TYPES)
    )
