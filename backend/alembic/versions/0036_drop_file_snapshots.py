"""Drop the page-files snapshots: the files are now kept up to date by the cycle itself.

Migration 0035 added five tables for a refresh a person's use of the page's filters started:
one answer kept for ten minutes, the activities it covered, the files it listed, the bytes it
downloaded, and an audit of each refresh. That refresh no longer exists. The files of the
activities from last week to next month are listed in one request per cycle by the scheduled
synchronisation and applied to the permanent copy (``activity_attachment_files`` /
``activity_attachment_content``), which this migration does not touch; the cycle's own run
record carries what the refresh did.

The five tables only ever held temporary data and an audit of the removed feature, so
**downgrade does not recreate them**: revision 0035's own downgrade drops them if they exist.

Revision ID: 0036_drop_file_snapshots
Revises: 0035_activity_file_snapshots
Create Date: 2026-10-08

"""

from __future__ import annotations

from collections.abc import Sequence

from alembic import op

revision: str = "0036_drop_file_snapshots"
down_revision: str | None = "0035_activity_file_snapshots"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

#: Children first: the three that reference ``activity_file_snapshots``, then the table itself.
TABLES = (
    "activity_file_cache_content",
    "activity_file_snapshot_files",
    "activity_file_snapshot_activities",
    "activity_file_snapshots",
    "activity_file_refresh_runs",
)


def upgrade() -> None:
    for table in TABLES:
        op.drop_table(table, if_exists=True)


def downgrade() -> None:
    # Temporary data and the audit of a removed feature: nothing to restore.
    pass
