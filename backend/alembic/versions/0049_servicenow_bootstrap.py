"""Where the first load of each ServiceNow table stands.

``servicenow_bootstrap`` keeps one row per (instance, table): the state of the first load
(``NOT_STARTED`` ... ``VERIFIED``), the strategy chosen, the scope it is *of* (a fingerprint), the
plan's numbers, the anchor (the moment the pass began), the continuation (where to resume), the
counters and the verification's evidence. It is separate from the delta's position
(``sync_state``) on purpose: the delta reads what changed since a position, the first load reads
what was there before it, and the hand-over between them is a recorded act.

Additive; nothing is written until an operator plans a load. The downgrade drops the table.

Revision ID: 0049_servicenow_bootstrap
Revises: 0048_servicenow_users
Create Date: 2026-10-19

"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0049_servicenow_bootstrap"
down_revision: str | None = "0048_servicenow_users"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

STATES = (
    "NOT_STARTED",
    "PLANNED",
    "RUNNING",
    "PAUSED",
    "BLOCKED",
    "BASELINE_LOADED",
    "CATCHING_UP",
    "VERIFIED",
)
STRATEGIES = ("offline_import", "staged_api", "api_exception")


def upgrade() -> None:
    op.create_table(
        "servicenow_bootstrap",
        sa.Column("id", sa.BigInteger(), autoincrement=True, nullable=False),
        sa.Column("source_instance", sa.String(length=255), nullable=False),
        sa.Column("source_table", sa.String(length=128), nullable=False),
        sa.Column("state", sa.String(length=24), server_default="NOT_STARTED", nullable=False),
        sa.Column("strategy", sa.String(length=24), nullable=True),
        sa.Column("scope_fingerprint", sa.String(length=64), nullable=False),
        sa.Column("contract_version", sa.Integer(), server_default="1", nullable=False),
        sa.Column(
            "field_projection",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default="[]",
            nullable=False,
        ),
        sa.Column(
            "plan", postgresql.JSONB(astext_type=sa.Text()), server_default="{}", nullable=False
        ),
        sa.Column("lower_bound_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("anchor_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("continuation", postgresql.JSONB(astext_type=sa.Text()), nullable=True),
        sa.Column("pass_number", sa.Integer(), server_default="1", nullable=False),
        sa.Column("expected_rows", sa.BigInteger(), nullable=True),
        sa.Column("batches", sa.Integer(), server_default="0", nullable=False),
        sa.Column("rows_received", sa.BigInteger(), server_default="0", nullable=False),
        sa.Column("rows_written", sa.BigInteger(), server_default="0", nullable=False),
        sa.Column("rows_failed", sa.BigInteger(), server_default="0", nullable=False),
        sa.Column("bytes_received", sa.BigInteger(), server_default="0", nullable=False),
        sa.Column(
            "failures",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default="[]",
            nullable=False,
        ),
        sa.Column("blockage", sa.Text(), nullable=True),
        sa.Column("note", sa.Text(), nullable=True),
        sa.Column(
            "evidence",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default="{}",
            nullable=False,
        ),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
        sa.Column(
            "updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
        sa.Column("started_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("loaded_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("verified_at", sa.DateTime(timezone=True), nullable=True),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_servicenow_bootstrap")),
        sa.UniqueConstraint(
            "source_instance", "source_table", name=op.f("uq_servicenow_bootstrap_table")
        ),
        sa.CheckConstraint(
            "state IN ('" + "', '".join(STATES) + "')",
            name=op.f("ck_servicenow_bootstrap_state_allowed"),
        ),
        sa.CheckConstraint(
            "strategy IS NULL OR strategy IN ('" + "', '".join(STRATEGIES) + "')",
            name=op.f("ck_servicenow_bootstrap_strategy_allowed"),
        ),
    )


def downgrade() -> None:
    op.drop_table("servicenow_bootstrap")
