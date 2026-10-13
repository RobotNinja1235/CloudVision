"""Temporary snapshots of the files a page's "apply filters" refreshed.

Five new tables, none of which touches the permanent copy of the files
(``activity_attachment_files`` / ``activity_attachment_content``):

* ``activity_file_refresh_runs`` - the audit of each refresh that reached for ServiceNow:
  correlation, counters (metadata and content requests apart), outcome. Kept after the
  snapshot is gone; it holds no response body.
* ``activity_file_snapshots`` - one complete answer, valid until ``expires_at``
  (``fetched_at`` + 600 s).
* ``activity_file_snapshot_activities`` - the activities an answer covers, with files or
  without.
* ``activity_file_snapshot_files`` - the normalised answer, and where each file's bytes are.
* ``activity_file_cache_content`` - bytes downloaded for a snapshot, one copy per file
  version.

Everything but the runs is deleted when it expires. **Downgrade** drops all five (the
snapshots are temporary by definition; the permanent copy is unaffected).

Revision ID: 0035_activity_file_snapshots
Revises: 0034_attachment_content
Create Date: 2026-10-07

"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0035_activity_file_snapshots"
down_revision: str | None = "0034_attachment_content"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

#: Kept in step with `app.models.activity_files`.
RUN_STATUSES = ("running", "succeeded", "incomplete", "failed")
CONTENT_STATES = ("available", "pending", "failed", "too_large")
CONTENT_SOURCES = ("temp", "permanent", "none")


def _in(values: Sequence[str]) -> str:
    return "', '".join(values)


def upgrade() -> None:
    op.create_table(
        "activity_file_refresh_runs",
        sa.Column("id", sa.BigInteger(), autoincrement=True, nullable=False),
        sa.Column(
            "started_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False
        ),
        sa.Column("finished_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("status", sa.String(length=16), server_default="running", nullable=False),
        sa.Column("reason", sa.String(length=64), nullable=True),
        sa.Column("context", sa.String(length=64), nullable=False),
        sa.Column("trigger", sa.String(length=32), server_default="page_apply", nullable=False),
        sa.Column("source_instance", sa.String(length=255), nullable=False),
        sa.Column("coverage_hash", sa.String(length=64), nullable=False),
        sa.Column("activity_count", sa.Integer(), nullable=False),
        sa.Column("metadata_get_count", sa.Integer(), server_default="0", nullable=False),
        sa.Column("content_get_count", sa.Integer(), server_default="0", nullable=False),
        sa.Column("list_rows", sa.Integer(), nullable=True),
        sa.Column("list_total", sa.Integer(), nullable=True),
        sa.Column("file_count", sa.Integer(), nullable=True),
        sa.Column("content_downloaded", sa.Integer(), server_default="0", nullable=False),
        sa.Column("content_reused", sa.Integer(), server_default="0", nullable=False),
        sa.Column("content_failed", sa.Integer(), server_default="0", nullable=False),
        sa.Column("bytes_downloaded", sa.BigInteger(), server_default="0", nullable=False),
        sa.Column("files_removed", sa.Integer(), nullable=True),
        sa.Column("files_added", sa.Integer(), nullable=True),
        sa.Column("snapshot_id", sa.BigInteger(), nullable=True),
        sa.Column("elapsed_ms", sa.Integer(), nullable=True),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_activity_file_refresh_runs")),
        sa.CheckConstraint(
            f"status IN ('{_in(RUN_STATUSES)}')",
            name=op.f("ck_activity_file_refresh_runs_status_allowed"),
        ),
    )
    op.create_index(
        "ix_activity_file_refresh_runs_coverage",
        "activity_file_refresh_runs",
        ["coverage_hash", "started_at"],
    )

    op.create_table(
        "activity_file_snapshots",
        sa.Column("id", sa.BigInteger(), autoincrement=True, nullable=False),
        sa.Column("run_id", sa.BigInteger(), nullable=False),
        sa.Column("source_instance", sa.String(length=255), nullable=False),
        sa.Column("integration_key", sa.String(length=32), nullable=False),
        sa.Column("contract_version", sa.Integer(), nullable=False),
        sa.Column("coverage_hash", sa.String(length=64), nullable=False),
        sa.Column("fetched_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("activity_count", sa.Integer(), nullable=False),
        sa.Column("file_count", sa.Integer(), nullable=False),
        sa.Column("list_rows", sa.Integer(), nullable=False),
        sa.Column("list_total", sa.Integer(), nullable=False),
        sa.Column(
            "request",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default="{}",
            nullable=False,
        ),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_activity_file_snapshots")),
        sa.CheckConstraint(
            "expires_at > fetched_at", name=op.f("ck_activity_file_snapshots_expires_after_fetch")
        ),
    )
    op.create_index("ix_activity_file_snapshots_expires", "activity_file_snapshots", ["expires_at"])
    op.create_index(
        "ix_activity_file_snapshots_coverage",
        "activity_file_snapshots",
        ["coverage_hash", "fetched_at"],
    )

    op.create_table(
        "activity_file_snapshot_activities",
        sa.Column("snapshot_id", sa.BigInteger(), nullable=False),
        sa.Column("activity_sys_id", sa.String(length=32), nullable=False),
        sa.PrimaryKeyConstraint(
            "snapshot_id", "activity_sys_id", name=op.f("pk_activity_file_snap_acts")
        ),
        sa.ForeignKeyConstraint(
            ["snapshot_id"],
            ["activity_file_snapshots.id"],
            name=op.f("fk_activity_file_snap_acts_snapshot"),
            ondelete="CASCADE",
        ),
    )
    op.create_index(
        "ix_activity_file_snap_acts_activity",
        "activity_file_snapshot_activities",
        ["activity_sys_id"],
    )

    op.create_table(
        "activity_file_snapshot_files",
        sa.Column("snapshot_id", sa.BigInteger(), nullable=False),
        sa.Column("sys_id", sa.String(length=32), nullable=False),
        sa.Column("source_instance", sa.String(length=255), nullable=False),
        sa.Column("activity_sys_id", sa.String(length=32), nullable=False),
        sa.Column("table_name", sa.String(length=128), nullable=False),
        sa.Column("file_name", sa.Text(), nullable=True),
        sa.Column("content_type", sa.String(length=255), nullable=True),
        sa.Column("size_bytes", sa.BigInteger(), nullable=True),
        sa.Column("source_created_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("source_created_by", sa.String(length=255), nullable=True),
        sa.Column("source_updated_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("source_updated_raw", sa.Text(), nullable=True),
        sa.Column("content_state", sa.String(length=16), server_default="pending", nullable=False),
        sa.Column("content_source", sa.String(length=16), server_default="none", nullable=False),
        sa.Column("content_failure", sa.String(length=64), nullable=True),
        sa.PrimaryKeyConstraint("snapshot_id", "sys_id", name=op.f("pk_activity_file_snap_files")),
        sa.ForeignKeyConstraint(
            ["snapshot_id"],
            ["activity_file_snapshots.id"],
            name=op.f("fk_activity_file_snap_files_snapshot"),
            ondelete="CASCADE",
        ),
        sa.CheckConstraint(
            f"content_state IN ('{_in(CONTENT_STATES)}')",
            name=op.f("ck_activity_file_snapshot_files_content_state_allowed"),
        ),
        sa.CheckConstraint(
            f"content_source IN ('{_in(CONTENT_SOURCES)}')",
            name=op.f("ck_activity_file_snapshot_files_content_source_allowed"),
        ),
    )
    op.create_index(
        "ix_activity_file_snap_files_identity",
        "activity_file_snapshot_files",
        ["source_instance", "sys_id"],
    )
    op.create_index(
        "ix_activity_file_snap_files_activity",
        "activity_file_snapshot_files",
        ["snapshot_id", "activity_sys_id"],
    )

    op.create_table(
        "activity_file_cache_content",
        sa.Column("source_instance", sa.String(length=255), nullable=False),
        sa.Column("sys_id", sa.String(length=32), nullable=False),
        sa.Column("source_updated_raw", sa.Text(), nullable=False),
        sa.Column("source_updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("content", sa.LargeBinary(), nullable=False),
        sa.Column("byte_count", sa.BigInteger(), nullable=False),
        sa.Column("sha256", sa.String(length=64), nullable=False),
        sa.Column("content_type", sa.String(length=255), nullable=True),
        sa.Column("file_name", sa.Text(), nullable=True),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False
        ),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.PrimaryKeyConstraint(
            "source_instance",
            "sys_id",
            "source_updated_raw",
            name=op.f("pk_activity_file_cache_content"),
        ),
        sa.CheckConstraint(
            "byte_count >= 0", name=op.f("ck_activity_file_cache_content_byte_count_non_negative")
        ),
        sa.CheckConstraint(
            "octet_length(content) = byte_count",
            name=op.f("ck_activity_file_cache_content_content_length_ok"),
        ),
        sa.CheckConstraint(
            "encode(sha256(content), 'hex') = sha256",
            name=op.f("ck_activity_file_cache_content_checksum_ok"),
        ),
    )
    op.create_index(
        "ix_activity_file_cache_content_expires", "activity_file_cache_content", ["expires_at"]
    )


def downgrade() -> None:
    # "If exists": revision 0036 drops them first (the refresh they served was removed), and a
    # downgrade through it does not bring them back.
    op.drop_table("activity_file_cache_content", if_exists=True)
    op.drop_table("activity_file_snapshot_files", if_exists=True)
    op.drop_table("activity_file_snapshot_activities", if_exists=True)
    op.drop_table("activity_file_snapshots", if_exists=True)
    op.drop_table("activity_file_refresh_runs", if_exists=True)
