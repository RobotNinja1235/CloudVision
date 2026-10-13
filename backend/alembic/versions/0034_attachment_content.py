"""Store the files' bytes in PostgreSQL.

The activity record served a file by reading it from ServiceNow every time somebody
opened it: metadata first, the bytes second. From this revision the bytes are stored
with the rest of the record, and opening, previewing and downloading a file read
PostgreSQL and nothing else.

**What changes**

* ``activity_attachment_files`` becomes the *observed* version of each file and the
  durable record of the download work for it: the instance the identity belongs to
  (``source_instance`` - a clone of an instance shares ``sys_id`` values, so the
  identity is now ``(source_instance, sys_id)``), the source's ``sys_updated_on`` as it
  was written (``source_updated_raw``), and ``content_status`` with its failure
  classification, attempt time, failure count and back-off.
* ``activity_attachment_content`` (new) holds the bytes of the *stored* version and the
  metadata of that version, one row per file, replaced in place. The database itself
  checks that ``byte_count`` is the length of the bytes and that ``sha256`` is their
  digest, so metadata that does not describe the bytes cannot be stored.

**Existing rows.** Every file already in the mirror (metadata only) is left with
``content_status = 'pending'``: that *is* the backfill. The next synchronisation cycle
downloads them, resumably and within its budget, without resetting any watermark. Their
``source_instance`` is taken from the stored mapping (``activity_child_sources``), which
records the instance the mirror was built from.

**Downgrade** drops the content table and the new columns, and returns the identity to
``sys_id`` alone - which discards a file row whose ``sys_id`` exists under two instances
(the later one), the one thing a single-instance key cannot hold. The stored bytes are
lost; they can be downloaded again.

Revision ID: 0034_attachment_content
Revises: 0033_child_pending_removals
Create Date: 2026-10-06

"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0034_attachment_content"
down_revision: str | None = "0033_child_pending_removals"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

#: Kept in step with `app.models.activity_children.CONTENT_STATUSES`.
CONTENT_STATUSES = ("pending", "available", "failed", "oversize")


def upgrade() -> None:
    # --- the identity: the instance a file belongs to ---------------------------------
    op.add_column(
        "activity_attachment_files",
        sa.Column("source_instance", sa.String(length=255), server_default="", nullable=False),
    )
    op.execute(
        "UPDATE activity_attachment_files SET source_instance = COALESCE(("
        "SELECT instance_host FROM activity_child_sources "
        "WHERE instance_host IS NOT NULL AND instance_host <> '' "
        "ORDER BY verified_at DESC LIMIT 1), '')"
    )
    op.drop_constraint(op.f("pk_activity_attachment_files"), "activity_attachment_files", type_="primary")
    op.create_primary_key(
        op.f("pk_activity_attachment_files"),
        "activity_attachment_files",
        ["source_instance", "sys_id"],
    )

    # --- the observed version, and the durable state of the download work ------------
    op.add_column("activity_attachment_files", sa.Column("source_updated_raw", sa.Text(), nullable=True))
    op.execute(
        "UPDATE activity_attachment_files SET source_updated_raw = "
        "to_char(source_updated_at AT TIME ZONE 'UTC', 'YYYY-MM-DD HH24:MI:SS') "
        "WHERE source_updated_at IS NOT NULL"
    )
    op.add_column(
        "activity_attachment_files",
        sa.Column("content_status", sa.String(length=16), server_default="pending", nullable=False),
    )
    op.add_column(
        "activity_attachment_files",
        sa.Column("content_failure", sa.String(length=64), nullable=True),
    )
    op.add_column(
        "activity_attachment_files",
        sa.Column("content_attempted_at", sa.DateTime(timezone=True), nullable=True),
    )
    op.add_column(
        "activity_attachment_files",
        sa.Column("content_failure_count", sa.Integer(), server_default="0", nullable=False),
    )
    op.add_column(
        "activity_attachment_files",
        sa.Column("content_retry_after", sa.DateTime(timezone=True), nullable=True),
    )
    op.create_check_constraint(
        op.f("ck_activity_attachment_files_content_status_allowed"),
        "activity_attachment_files",
        "content_status IN ('" + "', '".join(CONTENT_STATUSES) + "')",
    )
    op.create_index(
        "ix_activity_attachment_files_pending",
        "activity_attachment_files",
        ["content_status", "content_retry_after"],
        postgresql_where=sa.text("missing_at IS NULL AND content_status <> 'available'"),
    )

    # --- the bytes --------------------------------------------------------------------
    op.create_table(
        "activity_attachment_content",
        sa.Column("source_instance", sa.String(length=255), nullable=False),
        sa.Column("sys_id", sa.String(length=32), nullable=False),
        sa.Column("content", sa.LargeBinary(), nullable=False),
        sa.Column("byte_count", sa.BigInteger(), nullable=False),
        sa.Column("sha256", sa.String(length=64), nullable=False),
        sa.Column("source_updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("source_updated_raw", sa.Text(), nullable=True),
        sa.Column("file_name", sa.Text(), nullable=True),
        sa.Column("content_type", sa.String(length=255), nullable=True),
        sa.Column("source_size_bytes", sa.BigInteger(), nullable=True),
        sa.Column(
            "published_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.PrimaryKeyConstraint("source_instance", "sys_id", name=op.f("pk_activity_attachment_content")),
        sa.ForeignKeyConstraint(
            ["source_instance", "sys_id"],
            ["activity_attachment_files.source_instance", "activity_attachment_files.sys_id"],
            name=op.f("fk_attachment_content_file"),
            ondelete="CASCADE",
        ),
        sa.CheckConstraint(
            "byte_count >= 0",
            name=op.f("ck_activity_attachment_content_byte_count_non_negative"),
        ),
        sa.CheckConstraint(
            "octet_length(content) = byte_count",
            name=op.f("ck_activity_attachment_content_content_length_ok"),
        ),
        sa.CheckConstraint(
            "encode(sha256(content), 'hex') = sha256",
            name=op.f("ck_activity_attachment_content_checksum_ok"),
        ),
    )


def downgrade() -> None:
    op.drop_table("activity_attachment_content")

    op.drop_index("ix_activity_attachment_files_pending", table_name="activity_attachment_files")
    op.drop_constraint(
        op.f("ck_activity_attachment_files_content_status_allowed"),
        "activity_attachment_files",
        type_="check",
    )
    for column in (
        "content_retry_after",
        "content_failure_count",
        "content_attempted_at",
        "content_failure",
        "content_status",
        "source_updated_raw",
    ):
        op.drop_column("activity_attachment_files", column)

    # A single-instance key cannot hold the same sys_id twice: the later row goes.
    op.execute(
        "DELETE FROM activity_attachment_files a USING activity_attachment_files b "
        "WHERE a.sys_id = b.sys_id AND a.ctid > b.ctid"
    )
    op.drop_constraint(op.f("pk_activity_attachment_files"), "activity_attachment_files", type_="primary")
    op.create_primary_key(op.f("pk_activity_attachment_files"), "activity_attachment_files", ["sys_id"])
    op.drop_column("activity_attachment_files", "source_instance")
