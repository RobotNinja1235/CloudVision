"""What the Tickets, Requests and Problems dashboards read that the mirrors did not hold.

Four new mirror columns and three new tables. Nothing existing is changed or removed.

``incident.u_new_status`` / ``problem.u_new_status`` / ``sc_req_item.u_new_status``
    The instance's custom *new status* choice - the dashboards' status source. The raw stored
    value, NULL until ServiceNow has one. The native ``state`` column is untouched and is not
    translated into it. Existing rows hold NULL until ServiceNow next reports them; rows the
    instance has not given a new status stay NULL, which the dashboards count as unclassified.
``incident.closed_at``
    When the incident was closed, so a closed ticket's handling time can end at its closure.
    Existing rows hold NULL until re-read.
``record_classifications``
    What a model decided about a record, for one task: the nature of a problem. Keyed by
    (table, record, task); the vocabulary is closed by CHECK constraints as well as in code.
``incident_first_responses``
    When a ticket was first answered, from its customer-visible journal.
``request_item_variables``
    What a request item's catalogue form said: whether it is an urgent production issue, the
    project, and the resources it asks for.

Revision ID: 0038_dashboard_record_facts
Revises: 0037_client_presence
Create Date: 2026-10-13

"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0038_dashboard_record_facts"
down_revision: str | None = "0037_client_presence"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

# Written out rather than imported from the application: a migration is a statement about
# the schema at one moment, and must keep meaning that after the vocabulary has moved on.
CLASSIFICATION_STATUSES = (
    "accepted",
    "insufficient_evidence",
    "low_confidence",
    "invalid_response",
    "empty_input",
    "model_unavailable",
)
PROBLEM_NATURES = (
    "availability",
    "performance",
    "network",
    "storage",
    "database",
    "security",
    "identity",
    "configuration",
    "containers",
    "integration",
    "monitoring",
    "application",
    "other",
)
FACT_SOURCES = ("variables", "description", "title")


def _in(column: str, values: Sequence[str]) -> str:
    return f"{column} IN ({', '.join(repr(value) for value in values)})"


def upgrade() -> None:
    for table in ("incident", "problem", "sc_req_item"):
        op.add_column(table, sa.Column("u_new_status", sa.String(length=64), nullable=True))
    op.add_column("incident", sa.Column("closed_at", sa.DateTime(timezone=True), nullable=True))

    op.create_table(
        "record_classifications",
        sa.Column("source_table", sa.String(length=32), nullable=False),
        sa.Column("source_sys_id", sa.String(length=32), nullable=False),
        sa.Column("task", sa.String(length=32), nullable=False),
        sa.Column("label", sa.String(length=32), nullable=True),
        sa.Column("status", sa.String(length=32), nullable=False),
        sa.Column("confidence", sa.Numeric(4, 3), nullable=True),
        sa.Column("reason", sa.Text(), nullable=True),
        sa.Column("input_fingerprint", sa.String(length=64), nullable=False),
        sa.Column("classifier_version", sa.String(length=32), nullable=False),
        sa.Column("model_name", sa.Text(), nullable=True),
        sa.Column("source_updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("classified_at", sa.DateTime(timezone=True), nullable=False),
        sa.PrimaryKeyConstraint(
            "source_table", "source_sys_id", "task", name=op.f("pk_record_classifications")
        ),
        sa.CheckConstraint(
            _in("status", CLASSIFICATION_STATUSES),
            name=op.f("ck_record_classifications_status_known"),
        ),
        sa.CheckConstraint(
            "(status = 'accepted') = (label IS NOT NULL)",
            name=op.f("ck_record_classifications_label_iff_accepted"),
        ),
        sa.CheckConstraint(
            f"label IS NULL OR (task = 'problem_nature' AND {_in('label', PROBLEM_NATURES)})",
            name=op.f("ck_record_classifications_label_in_vocabulary"),
        ),
    )
    op.create_index(
        "ix_record_classifications_task_label", "record_classifications", ["task", "label"]
    )

    op.create_table(
        "incident_first_responses",
        sa.Column("incident_sys_id", sa.String(length=32), nullable=False),
        sa.Column("first_response_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("responder", sa.Text(), nullable=True),
        sa.Column("checked_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(
            ["incident_sys_id"],
            ["incident.sys_id"],
            name=op.f("fk_incident_first_responses_incident_sys_id_incident"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("incident_sys_id", name=op.f("pk_incident_first_responses")),
    )

    op.create_table(
        "request_item_variables",
        sa.Column("request_item_sys_id", sa.String(length=32), nullable=False),
        sa.Column("urgent_production_issue", sa.Boolean(), nullable=True),
        sa.Column("project", sa.Text(), nullable=True),
        sa.Column("project_source", sa.String(length=16), nullable=True),
        sa.Column("object_storage_tb", sa.Numeric(18, 3), nullable=True),
        sa.Column("block_storage_tb", sa.Numeric(18, 3), nullable=True),
        sa.Column("memory_gb", sa.Numeric(18, 3), nullable=True),
        sa.Column("cpu_vcpu", sa.Numeric(18, 3), nullable=True),
        sa.Column("resources_source", sa.String(length=16), nullable=True),
        sa.Column("planned_date", sa.Date(), nullable=True),
        sa.Column(
            "variables",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default="{}",
            nullable=False,
        ),
        sa.Column("source_updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("checked_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(
            ["request_item_sys_id"],
            ["sc_req_item.sys_id"],
            name=op.f("fk_request_item_variables_request_item_sys_id_sc_req_item"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("request_item_sys_id", name=op.f("pk_request_item_variables")),
        sa.CheckConstraint(
            _in("resources_source", FACT_SOURCES),
            name=op.f("ck_request_item_variables_resources_source_known"),
        ),
        sa.CheckConstraint(
            _in("project_source", FACT_SOURCES),
            name=op.f("ck_request_item_variables_project_source_known"),
        ),
    )
    op.create_index(
        "ix_request_item_variables_checked_at", "request_item_variables", ["checked_at"]
    )


def downgrade() -> None:
    op.drop_index("ix_request_item_variables_checked_at", table_name="request_item_variables")
    op.drop_table("request_item_variables")
    op.drop_table("incident_first_responses")
    op.drop_index("ix_record_classifications_task_label", table_name="record_classifications")
    op.drop_table("record_classifications")
    op.drop_column("incident", "closed_at")
    for table in ("sc_req_item", "problem", "incident"):
        op.drop_column(table, "u_new_status")
