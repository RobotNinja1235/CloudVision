"""The registry's columns, the request-variables projection, and the hourly request claims.

Adds, and changes nothing that exists:

* ``attributes`` (JSONB, ``{}``) on ``incident``, ``problem`` and ``sc_req_item``: the registry's
  open-ended fields, so a field added to ``config/servicenow_schema.toml`` needs no migration;
* typed columns for what is filtered, grouped or searched on: ``incident.category`` and
  ``incident.u_environment``; ``problem.u_internal_info`` (the company's text of a problem),
  ``problem.work_start``, ``problem.work_end`` and ``problem.u_reason_incident``. All nullable: a
  row that ServiceNow has not sent again holds NULL, and nothing is backfilled;
* ``request_variables``: one row per variable ownership, the *only* local home of what a request's
  form said (no copy of ``sc_item_option_mtom`` or ``sc_item_option``), with the two source clocks
  kept apart and ``source_oldest_updated_on`` as a stored generated column for people to read;
* ``servicenow_request_claims``: the durable hourly budget - a table's request in a slot is claimed
  before it is sent, so a second worker or a restart in the same slot does not ask again;
* five columns on ``incident_first_responses`` (the journal entry, the evidence level, the rule
  version, the coverage and the cohort) so a first response says what it rests on;
* two more allowed ``sync_runs.run_type`` values, ``variables_sync`` and ``first_response_sync``.

The downgrade drops what was added (the claims and the variables are re-derivable from the next
rounds) and narrows the run-type check again; every mirror row and position is kept.

Revision ID: 0043_registry_variables_claims
Revises: 0042_servicenow_feeds
Create Date: 2026-10-16

"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0043_registry_variables_claims"
down_revision: str | None = "0042_servicenow_feeds"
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
)
NEW_RUN_TYPES = (*OLD_RUN_TYPES, "variables_sync", "first_response_sync")


def _run_type_check(types: Sequence[str]) -> str:
    return "run_type IN ('" + "', '".join(types) + "')"


def _attributes() -> sa.Column:
    return sa.Column(
        "attributes",
        postgresql.JSONB(astext_type=sa.Text()),
        server_default="{}",
        nullable=False,
    )


def upgrade() -> None:
    op.drop_constraint(op.f("ck_sync_runs_run_type_allowed"), "sync_runs", type_="check")
    op.create_check_constraint(
        op.f("ck_sync_runs_run_type_allowed"), "sync_runs", _run_type_check(NEW_RUN_TYPES)
    )

    for table in ("incident", "problem", "sc_req_item"):
        op.add_column(table, _attributes())

    op.add_column("incident", sa.Column("category", sa.String(length=64), nullable=True))
    op.add_column("incident", sa.Column("u_environment", sa.String(length=32), nullable=True))

    op.add_column("problem", sa.Column("u_internal_info", sa.Text(), nullable=True))
    op.add_column("problem", sa.Column("work_start", sa.DateTime(timezone=True), nullable=True))
    op.add_column("problem", sa.Column("work_end", sa.DateTime(timezone=True), nullable=True))
    op.add_column("problem", sa.Column("u_reason_incident", sa.String(length=32), nullable=True))

    op.add_column(
        "incident_first_responses",
        sa.Column("source_journal_id", sa.String(length=32), nullable=True),
    )
    op.add_column(
        "incident_first_responses", sa.Column("evidence_level", sa.String(length=64), nullable=True)
    )
    op.add_column(
        "incident_first_responses", sa.Column("rule_version", sa.String(length=32), nullable=True)
    )
    op.add_column(
        "incident_first_responses", sa.Column("coverage", sa.String(length=24), nullable=True)
    )
    op.add_column(
        "incident_first_responses", sa.Column("cohort", sa.String(length=32), nullable=True)
    )

    op.create_table(
        "request_variables",
        sa.Column("ownership_sys_id", sa.String(length=32), nullable=False),
        sa.Column("request_sys_id", sa.String(length=32), nullable=False),
        sa.Column("option_sys_id", sa.String(length=32), nullable=True),
        sa.Column("definition_sys_id", sa.String(length=32), nullable=True),
        sa.Column("variable_name", sa.Text(), nullable=False),
        sa.Column("variable_label", sa.Text(), nullable=True),
        sa.Column("variable_type", sa.String(length=32), nullable=True),
        sa.Column("variable_order", sa.Integer(), nullable=True),
        sa.Column("value_kind", sa.String(length=16), nullable=False),
        sa.Column("value_text", sa.Text(), nullable=True),
        sa.Column("is_empty", sa.Boolean(), nullable=False),
        sa.Column("masked", sa.Boolean(), nullable=False),
        sa.Column("ownership_created_on", sa.DateTime(timezone=True), nullable=True),
        sa.Column("ownership_updated_on", sa.DateTime(timezone=True), nullable=False),
        sa.Column("option_created_on", sa.DateTime(timezone=True), nullable=True),
        sa.Column("option_updated_on", sa.DateTime(timezone=True), nullable=True),
        sa.Column(
            "source_oldest_updated_on",
            sa.DateTime(timezone=True),
            sa.Computed(
                "CASE WHEN ownership_updated_on IS NOT NULL AND option_updated_on IS NOT NULL "
                "THEN LEAST(ownership_updated_on, option_updated_on) END",
                persisted=True,
            ),
            nullable=True,
        ),
        sa.Column("run_id", sa.BigInteger(), nullable=True),
        sa.Column(
            "fetched_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
        sa.ForeignKeyConstraint(
            ["run_id"],
            ["sync_runs.id"],
            name=op.f("fk_request_variables_run_id_sync_runs"),
            ondelete="SET NULL",
        ),
        sa.PrimaryKeyConstraint("ownership_sys_id", name=op.f("pk_request_variables")),
    )
    op.create_index("ix_request_variables_request", "request_variables", ["request_sys_id"])
    op.create_index(
        "ix_request_variables_option",
        "request_variables",
        ["option_sys_id"],
        postgresql_where=sa.text("option_sys_id IS NOT NULL"),
    )
    op.create_index("ix_request_variables_name", "request_variables", ["variable_name"])

    op.create_table(
        "servicenow_request_claims",
        sa.Column("source_name", sa.String(length=64), nullable=False),
        sa.Column("source_table", sa.String(length=128), nullable=False),
        sa.Column("slot_start", sa.DateTime(timezone=True), nullable=False),
        sa.Column(
            "claimed_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
        sa.Column("run_id", sa.BigInteger(), nullable=True),
        sa.Column("state", sa.String(length=16), nullable=False),
        sa.Column("finished_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("note", sa.String(length=200), nullable=True),
        sa.ForeignKeyConstraint(
            ["run_id"],
            ["sync_runs.id"],
            name=op.f("fk_servicenow_request_claims_run_id_sync_runs"),
            ondelete="SET NULL",
        ),
        sa.PrimaryKeyConstraint(
            "source_name", "source_table", "slot_start", name=op.f("pk_servicenow_request_claims")
        ),
    )


def downgrade() -> None:
    op.drop_table("servicenow_request_claims")
    op.drop_table("request_variables")
    for column in ("cohort", "coverage", "rule_version", "evidence_level", "source_journal_id"):
        op.drop_column("incident_first_responses", column)
    for column in ("u_reason_incident", "work_end", "work_start", "u_internal_info"):
        op.drop_column("problem", column)
    for column in ("u_environment", "category"):
        op.drop_column("incident", column)
    for table in ("sc_req_item", "problem", "incident"):
        op.drop_column(table, "attributes")
    op.execute("DELETE FROM sync_runs WHERE run_type IN ('variables_sync', 'first_response_sync')")
    op.drop_constraint(op.f("ck_sync_runs_run_type_allowed"), "sync_runs", type_="check")
    op.create_check_constraint(
        op.f("ck_sync_runs_run_type_allowed"), "sync_runs", _run_type_check(OLD_RUN_TYPES)
    )
