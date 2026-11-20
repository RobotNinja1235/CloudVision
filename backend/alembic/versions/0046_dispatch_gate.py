"""The request budget belongs to the physical instance, and every physical GET leaves a record.

``servicenow_request_claims`` was keyed by the *consumer* that claimed a table (``servicenow``
for the mirror and the children, ``servicenow_feed`` for the source round). A budget that is "one
GET per table per slot" is a fact about the **instance's table**, not about who asked, so the key
becomes ``(source_instance, source_table, slot_start)``; the consumer stays as attribution. Rows
written before this have no instance (``''``): the new claim code treats such a row as a claim of
whichever instance asks, for the slot it belongs to, so a restart on the day of the upgrade cannot
ask again for a table the old code had already claimed.

Two columns record the second phase of a claim - the **dispatch**: ``dispatch_count`` and
``dispatched_at`` are set by the transport, atomically, when the request is about to leave. A claim
without a dispatch is a request that never left; a claim whose ``dispatch_count`` is already 1
admits no second send.

``servicenow_dispatches`` is the append-only evidence of what the transport saw: one row per
physical GET that was admitted (or refused before it left), with the table or the file, the slot,
the execution that asked, whether it was admitted against a claim (``budgeted``) or recorded as an
explicit unbudgeted operator action, and how it ended. The traffic report counts these rows, never
the claims.

The downgrade drops the evidence and returns the claim key to the consumer; rows of two consumers
for one table and slot (possible only after this revision) keep the earliest.

Revision ID: 0046_dispatch_gate
Revises: 0045_variables_projection_names
Create Date: 2026-10-19

"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0046_dispatch_gate"
down_revision: str | None = "0045_variables_projection_names"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

CLAIMS = "servicenow_request_claims"


def upgrade() -> None:
    op.add_column(
        CLAIMS,
        sa.Column("source_instance", sa.String(length=255), server_default="", nullable=False),
    )
    op.add_column(
        CLAIMS, sa.Column("dispatch_count", sa.Integer(), server_default="0", nullable=False)
    )
    op.add_column(CLAIMS, sa.Column("dispatched_at", sa.DateTime(timezone=True), nullable=True))
    # One claim per physical table and slot, whichever consumer asked: keep the earliest.
    op.execute(
        f"DELETE FROM {CLAIMS} a USING {CLAIMS} b "  # noqa: S608 - fixed identifiers
        "WHERE a.source_table = b.source_table AND a.slot_start = b.slot_start "
        "AND (a.claimed_at, a.source_name) > (b.claimed_at, b.source_name)"
    )
    op.drop_constraint(op.f("pk_servicenow_request_claims"), CLAIMS, type_="primary")
    op.create_primary_key(
        op.f("pk_servicenow_request_claims"),
        CLAIMS,
        ["source_instance", "source_table", "slot_start"],
    )

    op.create_table(
        "servicenow_dispatches",
        sa.Column("id", sa.BigInteger(), autoincrement=True, nullable=False),
        sa.Column("source_instance", sa.String(length=255), nullable=False),
        sa.Column("resource", sa.String(length=16), nullable=False),
        sa.Column("source_table", sa.String(length=128), nullable=False),
        sa.Column("resource_key", sa.String(length=64), nullable=True),
        sa.Column("slot_start", sa.DateTime(timezone=True), nullable=True),
        sa.Column(
            "dispatched_at",
            sa.DateTime(timezone=True),
            server_default=sa.func.now(),
            nullable=False,
        ),
        sa.Column("context", sa.String(length=16), nullable=False),
        sa.Column("purpose", sa.String(length=48), nullable=True),
        sa.Column("run_id", sa.BigInteger(), nullable=True),
        sa.Column("budgeted", sa.Boolean(), nullable=False),
        sa.Column("admitted", sa.Boolean(), nullable=False),
        sa.Column("refusal", sa.String(length=32), nullable=True),
        sa.Column("status_code", sa.Integer(), nullable=True),
        sa.Column("finished_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("error", sa.String(length=64), nullable=True),
        sa.Column("pid", sa.Integer(), nullable=True),
        sa.ForeignKeyConstraint(
            ["run_id"],
            ["sync_runs.id"],
            name=op.f("fk_servicenow_dispatches_run_id_sync_runs"),
            ondelete="SET NULL",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_servicenow_dispatches")),
        sa.CheckConstraint(
            "resource IN ('table', 'binary')", name=op.f("ck_servicenow_dispatches_resource")
        ),
    )
    op.create_index(
        "ix_servicenow_dispatches_key",
        "servicenow_dispatches",
        ["source_instance", "source_table", "slot_start"],
    )
    op.create_index(
        "ix_servicenow_dispatches_dispatched_at", "servicenow_dispatches", ["dispatched_at"]
    )


def downgrade() -> None:
    op.drop_index("ix_servicenow_dispatches_dispatched_at", table_name="servicenow_dispatches")
    op.drop_index("ix_servicenow_dispatches_key", table_name="servicenow_dispatches")
    op.drop_table("servicenow_dispatches")
    op.execute(
        f"DELETE FROM {CLAIMS} a USING {CLAIMS} b "  # noqa: S608 - fixed identifiers
        "WHERE a.source_name = b.source_name AND a.source_table = b.source_table "
        "AND a.slot_start = b.slot_start "
        "AND (a.claimed_at, a.source_instance) > (b.claimed_at, b.source_instance)"
    )
    op.drop_constraint(op.f("pk_servicenow_request_claims"), CLAIMS, type_="primary")
    op.create_primary_key(
        op.f("pk_servicenow_request_claims"), CLAIMS, ["source_name", "source_table", "slot_start"]
    )
    op.drop_column(CLAIMS, "dispatched_at")
    op.drop_column(CLAIMS, "dispatch_count")
    op.drop_column(CLAIMS, "source_instance")
