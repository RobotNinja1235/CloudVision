"""Mirror ``sys_user_group`` so assignment groups can be named.

One new table, three columns, two indexes. Nothing existing is dropped,
narrowed or rewritten, and no existing value changes.

**What it fixes.** Incident, Problem and Request Item store
``assignment_group`` as the referenced ``sys_id``. CloudVision had nothing to
resolve those identities against: ``teams`` is CloudVision's own mapping table
and it is empty, so every owning group on three of the four statistics pages
rendered as "צוות לא ממופה · <short id>" - ten distinct Tickets groups, eight
distinct Problems groups and seven distinct Requests groups, each truthfully
distinguished by its identity and none of them named.

The names exist; they were simply on the other side of a reference CloudVision
did not mirror. Read-only discovery against the live instance confirmed
``sys_user_group`` is readable and that ``sys_id``, ``name`` and
``sys_updated_on`` are all present on it, and that all eight distinct
identities held by the three mirrors resolve there.

**Three columns, deliberately.** ``sys_user_group`` also exposes ``manager``,
``parent``, ``roles``, ``cost_center``, ``default_assignee``, ``email``,
``description``, ``active`` and ``type``. None is mirrored. The authorisation
this table ships under is for display-name resolution, and several of those
fields are Phase 21's subject matter - people, hierarchy and membership. A
column nothing reads has no business being fetched, and here it would also be
the first step of a phase this one is not.

``name`` is ``VARCHAR(80)``: the width is read from the instance's own
dictionary entry, so it is a source fact rather than a guess. Contrast
``change_request.assignment_group``, which holds a reference *label* copied into
another table's column and is therefore unbounded ``TEXT`` - a label has no
declared maximum, and sizing one to 32 is what once turned a legitimate team
name into a synchronisation failure.

**Nullable ``name``.** The column is the reason the table exists, but a source
row with no name is a source fact, not a schema violation, and rejecting it at
insert time would fail a whole sync page over one unnamed group. An unnamed
group simply stays unresolved, which is the state the resolver already handles.

**No foreign keys, in either direction.** The three event mirrors keep storing a
bare ``sys_id`` with no constraint, exactly as they do today. A record may point
at a group outside the mirrored set - one the account cannot read, or one
deleted after the record was written - and an FK would turn that ordinary source
condition into an ingestion failure. The same rule already governs
``cmdb_ci_service`` and every other ServiceNow reference in this schema.

**Downgrade drops the table.** The mirror is fully reconstructable from
ServiceNow by the ordinary sync, so nothing unrecoverable is lost: a downgraded
deployment returns to the pre-migration contract and renders unresolved groups
by their identity again. The ``sync_state`` cursor row for the dataset, if one
exists, is removed with it so a later re-upgrade re-imports from the start
rather than resuming a position against a table that no longer holds the rows.

Revision ID: 0024_sys_user_group_mirror
Revises: 0023_watermark_sys_id
Create Date: 2026-09-14

"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0024_sys_user_group_mirror"
down_revision: str | None = "0023_watermark_sys_id"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "sys_user_group",
        sa.Column("sys_id", sa.String(length=32), nullable=False),
        sa.Column("sys_updated_on", sa.DateTime(timezone=True), nullable=False),
        # Nullable: an unnamed source group is a source fact. See the docstring.
        sa.Column("name", sa.String(length=80), nullable=True),
        sa.PrimaryKeyConstraint("sys_id", name="pk_sys_user_group"),
    )
    # Incremental sync filters on this every cycle, as it does for every mirror.
    op.create_index(
        "ix_sys_user_group_sys_updated_on",
        "sys_user_group",
        ["sys_updated_on"],
    )
    # The resolver reads the whole table as one small batched lookup rather than
    # seeking by name, so this index is for operators and ad-hoc queries rather
    # than for the hot path - the same reason `cmdb_ci_service` carries one.
    op.create_index("ix_sys_user_group_name", "sys_user_group", ["name"])


def downgrade() -> None:
    # Drop the cursor before the table: a retained position would otherwise
    # describe rows that no longer exist, and a later re-upgrade would resume
    # from it and silently import nothing before that watermark.
    op.execute(sa.text("DELETE FROM sync_state WHERE source_table = 'sys_user_group'"))
    op.drop_index("ix_sys_user_group_name", table_name="sys_user_group")
    op.drop_index("ix_sys_user_group_sys_updated_on", table_name="sys_user_group")
    op.drop_table("sys_user_group")
