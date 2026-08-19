"""ServiceNow mirror schema and change analysis foundation

Mirror tables use the internal table and column names verified against
the live instance in Phase 02 (docs/servicenow/discovery.json):
problem, change_request, incident, sc_req_item.

CloudVision-derived columns on change_request carry the _db suffix so
they can never be mistaken for source facts. They are created empty;
nothing computes them in this phase.

Revision ID: 0003_servicenow_mirror
Revises: 0002_sync_and_provenance
Create Date: 2026-08-19

"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0003_servicenow_mirror"
down_revision: str | None = "0002_sync_and_provenance"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "change_type_values",
        sa.Column("key", sa.String(length=64), nullable=False),
        sa.Column("display_name_en", sa.String(length=128), nullable=False),
        sa.Column("display_name_he", sa.String(length=128), nullable=False),
        sa.Column("active", sa.Boolean(), server_default="true", nullable=False),
        sa.Column("sort_order", sa.Integer(), server_default="0", nullable=False),
        sa.PrimaryKeyConstraint("key", name=op.f("pk_change_type_values")),
    )
    op.create_table(
        "incident",
        sa.Column("priority", sa.Integer(), nullable=True),
        sa.Column("urgency", sa.Integer(), nullable=True),
        sa.Column("impact", sa.Integer(), nullable=True),
        sa.Column("opened_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("resolved_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("caller_id", sa.String(length=32), nullable=True),
        sa.Column("company", sa.String(length=32), nullable=True),
        sa.Column("business_service", sa.String(length=32), nullable=True),
        sa.Column("comments", sa.Text(), nullable=True),
        sa.Column("work_notes", sa.Text(), nullable=True),
        sa.Column("sys_id", sa.String(length=32), nullable=False),
        sa.Column("sys_created_on", sa.DateTime(timezone=True), nullable=True),
        sa.Column("sys_updated_on", sa.DateTime(timezone=True), nullable=False),
        sa.Column("number", sa.String(length=64), nullable=True),
        sa.Column("state", sa.Integer(), nullable=True),
        sa.Column("active", sa.Boolean(), nullable=True),
        sa.Column("short_description", sa.Text(), nullable=True),
        sa.Column("description", sa.Text(), nullable=True),
        sa.Column("assignment_group", sa.String(length=32), nullable=True),
        sa.Column("assigned_to", sa.String(length=32), nullable=True),
        sa.PrimaryKeyConstraint("sys_id", name=op.f("pk_incident")),
    )
    op.create_index("ix_incident_assignment_group", "incident", ["assignment_group"], unique=False)
    op.create_index(op.f("ix_incident_number"), "incident", ["number"], unique=False)
    op.create_index("ix_incident_opened_at", "incident", ["opened_at"], unique=False)
    op.create_index("ix_incident_priority", "incident", ["priority"], unique=False)
    op.create_index(op.f("ix_incident_state"), "incident", ["state"], unique=False)
    op.create_index(
        op.f("ix_incident_sys_updated_on"), "incident", ["sys_updated_on"], unique=False
    )
    op.create_table(
        "problem",
        sa.Column("opened_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("resolved_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("cause_notes", sa.Text(), nullable=True),
        sa.Column("business_service", sa.String(length=32), nullable=True),
        sa.Column("sys_id", sa.String(length=32), nullable=False),
        sa.Column("sys_created_on", sa.DateTime(timezone=True), nullable=True),
        sa.Column("sys_updated_on", sa.DateTime(timezone=True), nullable=False),
        sa.Column("number", sa.String(length=64), nullable=True),
        sa.Column("state", sa.Integer(), nullable=True),
        sa.Column("active", sa.Boolean(), nullable=True),
        sa.Column("short_description", sa.Text(), nullable=True),
        sa.Column("description", sa.Text(), nullable=True),
        sa.Column("assignment_group", sa.String(length=32), nullable=True),
        sa.Column("assigned_to", sa.String(length=32), nullable=True),
        sa.PrimaryKeyConstraint("sys_id", name=op.f("pk_problem")),
    )
    op.create_index("ix_problem_assignment_group", "problem", ["assignment_group"], unique=False)
    op.create_index(op.f("ix_problem_number"), "problem", ["number"], unique=False)
    op.create_index("ix_problem_opened_at", "problem", ["opened_at"], unique=False)
    op.create_index(op.f("ix_problem_state"), "problem", ["state"], unique=False)
    op.create_index(op.f("ix_problem_sys_updated_on"), "problem", ["sys_updated_on"], unique=False)
    op.create_table(
        "sc_req_item",
        sa.Column("priority", sa.Integer(), nullable=True),
        sa.Column("urgency", sa.Integer(), nullable=True),
        sa.Column("opened_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("requested_for", sa.String(length=32), nullable=True),
        sa.Column("opened_by", sa.String(length=32), nullable=True),
        sa.Column("company", sa.String(length=32), nullable=True),
        sa.Column("cat_item", sa.String(length=32), nullable=True),
        sa.Column("request", sa.String(length=32), nullable=True),
        sa.Column("sys_id", sa.String(length=32), nullable=False),
        sa.Column("sys_created_on", sa.DateTime(timezone=True), nullable=True),
        sa.Column("sys_updated_on", sa.DateTime(timezone=True), nullable=False),
        sa.Column("number", sa.String(length=64), nullable=True),
        sa.Column("state", sa.Integer(), nullable=True),
        sa.Column("active", sa.Boolean(), nullable=True),
        sa.Column("short_description", sa.Text(), nullable=True),
        sa.Column("description", sa.Text(), nullable=True),
        sa.Column("assignment_group", sa.String(length=32), nullable=True),
        sa.Column("assigned_to", sa.String(length=32), nullable=True),
        sa.PrimaryKeyConstraint("sys_id", name=op.f("pk_sc_req_item")),
    )
    op.create_index(op.f("ix_sc_req_item_number"), "sc_req_item", ["number"], unique=False)
    op.create_index("ix_sc_req_item_opened_at", "sc_req_item", ["opened_at"], unique=False)
    op.create_index("ix_sc_req_item_priority", "sc_req_item", ["priority"], unique=False)
    op.create_index(op.f("ix_sc_req_item_state"), "sc_req_item", ["state"], unique=False)
    op.create_index(
        op.f("ix_sc_req_item_sys_updated_on"), "sc_req_item", ["sys_updated_on"], unique=False
    )
    op.create_table(
        "change_request",
        sa.Column("start_date", sa.DateTime(timezone=True), nullable=True),
        sa.Column("end_date", sa.DateTime(timezone=True), nullable=True),
        sa.Column("calendar_duration", sa.String(length=40), nullable=True),
        sa.Column("work_start", sa.DateTime(timezone=True), nullable=True),
        sa.Column("work_end", sa.DateTime(timezone=True), nullable=True),
        sa.Column("implementation_plan", sa.Text(), nullable=True),
        sa.Column("close_notes", sa.Text(), nullable=True),
        sa.Column("business_service", sa.String(length=32), nullable=True),
        sa.Column("company", sa.String(length=32), nullable=True),
        sa.Column("type", sa.Text(), nullable=True),
        sa.Column("date_start_actual_db", sa.DateTime(timezone=True), nullable=True),
        sa.Column("date_end_actual_db", sa.DateTime(timezone=True), nullable=True),
        sa.Column("duration_actual_db", sa.Interval(), nullable=True),
        sa.Column("unused_percent_actual_db", sa.Numeric(precision=7, scale=3), nullable=True),
        sa.Column("exceeded_percent_actual_db", sa.Numeric(precision=7, scale=3), nullable=True),
        sa.Column("duration_delay_db", sa.Interval(), nullable=True),
        sa.Column("change_type_db", sa.String(length=64), nullable=True),
        sa.Column("sys_id", sa.String(length=32), nullable=False),
        sa.Column("sys_created_on", sa.DateTime(timezone=True), nullable=True),
        sa.Column("sys_updated_on", sa.DateTime(timezone=True), nullable=False),
        sa.Column("number", sa.String(length=64), nullable=True),
        sa.Column("state", sa.Integer(), nullable=True),
        sa.Column("active", sa.Boolean(), nullable=True),
        sa.Column("short_description", sa.Text(), nullable=True),
        sa.Column("description", sa.Text(), nullable=True),
        sa.Column("assignment_group", sa.String(length=32), nullable=True),
        sa.Column("assigned_to", sa.String(length=32), nullable=True),
        sa.CheckConstraint(
            "duration_actual_db IS NULL OR duration_actual_db >= INTERVAL '0'",
            name=op.f("ck_change_request_duration_actual_non_negative"),
        ),
        sa.CheckConstraint(
            "duration_delay_db IS NULL OR duration_delay_db >= INTERVAL '0'",
            name=op.f("ck_change_request_duration_delay_non_negative"),
        ),
        sa.CheckConstraint(
            "exceeded_percent_actual_db IS NULL OR exceeded_percent_actual_db >= 0",
            name=op.f("ck_change_request_exceeded_percent_non_negative"),
        ),
        sa.CheckConstraint(
            "unused_percent_actual_db IS NULL OR unused_percent_actual_db >= 0",
            name=op.f("ck_change_request_unused_percent_non_negative"),
        ),
        sa.ForeignKeyConstraint(
            ["change_type_db"],
            ["change_type_values.key"],
            name=op.f("fk_change_request_change_type_db_change_type_values"),
            ondelete="RESTRICT",
        ),
        sa.PrimaryKeyConstraint("sys_id", name=op.f("pk_change_request")),
    )
    op.create_index(
        "ix_change_request_assignment_group", "change_request", ["assignment_group"], unique=False
    )
    op.create_index(
        op.f("ix_change_request_change_type_db"), "change_request", ["change_type_db"], unique=False
    )
    op.create_index(op.f("ix_change_request_number"), "change_request", ["number"], unique=False)
    op.create_index(
        "ix_change_request_planned_window",
        "change_request",
        ["start_date", "end_date"],
        unique=False,
    )
    op.create_index(op.f("ix_change_request_state"), "change_request", ["state"], unique=False)
    op.create_index(
        op.f("ix_change_request_sys_updated_on"), "change_request", ["sys_updated_on"], unique=False
    )
    op.create_table(
        "change_classifications",
        sa.Column("id", sa.BigInteger(), autoincrement=True, nullable=False),
        sa.Column("change_sys_id", sa.String(length=32), nullable=False),
        sa.Column(
            "classification_type",
            sa.String(length=64),
            server_default="change_type",
            nullable=False,
        ),
        sa.Column("classification_value", sa.String(length=64), nullable=True),
        sa.Column("confidence", sa.Numeric(precision=5, scale=4), nullable=True),
        sa.Column("reason", sa.Text(), nullable=True),
        sa.Column("model_name", sa.String(length=128), nullable=True),
        sa.Column("model_version", sa.String(length=64), nullable=True),
        sa.Column("classifier_version", sa.String(length=64), nullable=True),
        sa.Column(
            "classified_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column("is_current", sa.Boolean(), server_default="true", nullable=False),
        sa.Column(
            "metadata", postgresql.JSONB(astext_type=sa.Text()), server_default="{}", nullable=False
        ),
        sa.CheckConstraint(
            "confidence IS NULL OR (confidence >= 0 AND confidence <= 1)",
            name=op.f("ck_change_classifications_confidence_between_zero_and_one"),
        ),
        sa.ForeignKeyConstraint(
            ["change_sys_id"],
            ["change_request.sys_id"],
            name=op.f("fk_change_classifications_change_sys_id_change_request"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["classification_value"],
            ["change_type_values.key"],
            name=op.f("fk_change_classifications_classification_value_change_type_values"),
            ondelete="RESTRICT",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_change_classifications")),
    )
    op.create_index(
        "ix_change_classifications_change_sys_id",
        "change_classifications",
        ["change_sys_id"],
        unique=False,
    )
    op.create_index(
        "uq_change_classifications_current",
        "change_classifications",
        ["change_sys_id", "classification_type"],
        unique=True,
        postgresql_where=sa.text("is_current"),
    )
    op.create_table(
        "change_state_history",
        sa.Column("id", sa.BigInteger(), autoincrement=True, nullable=False),
        sa.Column("change_sys_id", sa.String(length=32), nullable=False),
        sa.Column("previous_state", sa.Integer(), nullable=True),
        sa.Column("new_state", sa.Integer(), nullable=False),
        sa.Column("source_sys_updated_on", sa.DateTime(timezone=True), nullable=False),
        sa.Column(
            "observed_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column("sync_run_id", sa.BigInteger(), nullable=True),
        sa.Column(
            "metadata", postgresql.JSONB(astext_type=sa.Text()), server_default="{}", nullable=False
        ),
        sa.ForeignKeyConstraint(
            ["change_sys_id"],
            ["change_request.sys_id"],
            name=op.f("fk_change_state_history_change_sys_id_change_request"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["sync_run_id"],
            ["sync_runs.id"],
            name=op.f("fk_change_state_history_sync_run_id_sync_runs"),
            ondelete="SET NULL",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_change_state_history")),
        sa.UniqueConstraint(
            "change_sys_id",
            "source_sys_updated_on",
            "previous_state",
            "new_state",
            name="uq_change_state_history_transition",
            postgresql_nulls_not_distinct=True,
        ),
    )
    op.create_index(
        "ix_change_state_history_change_sys_id",
        "change_state_history",
        ["change_sys_id"],
        unique=False,
    )
    op.create_index(
        "ix_change_state_history_new_state", "change_state_history", ["new_state"], unique=False
    )
    op.create_index(
        "ix_change_state_history_observed_at", "change_state_history", ["observed_at"], unique=False
    )
    # Project-defined change types with their Hebrew UI labels. A lookup table
    # rather than a PostgreSQL ENUM: the category list is a product decision
    # that may evolve, and adding a row is far cheaper than altering an ENUM.
    op.bulk_insert(
        sa.table(
            "change_type_values",
            sa.column("key", sa.String),
            sa.column("display_name_en", sa.String),
            sa.column("display_name_he", sa.String),
            sa.column("sort_order", sa.Integer),
        ),
        [
            {
                "key": "maintenance",
                "display_name_en": "Maintenance",
                "display_name_he": "תחזוקה",
                "sort_order": 10,
            },
            {
                "key": "upgrade",
                "display_name_en": "Upgrade",
                "display_name_he": "שדרוג",
                "sort_order": 20,
            },
            {
                "key": "backup_restore",
                "display_name_en": "Backup and Restore",
                "display_name_he": "גיבוי ושחזור",
                "sort_order": 30,
            },
            {
                "key": "migration",
                "display_name_en": "Migration",
                "display_name_he": "מיגרציה",
                "sort_order": 40,
            },
            {
                "key": "decommissioning",
                "display_name_en": "Decommissioning",
                "display_name_he": "גריטה",
                "sort_order": 50,
            },
            {
                "key": "certificate_renewal",
                "display_name_en": "Certificate Renewal",
                "display_name_he": "חידוש תעודות",
                "sort_order": 60,
            },
            {
                "key": "incident_remediation",
                "display_name_en": "Incident Remediation",
                "display_name_he": "טיפול בתקלה",
                "sort_order": 70,
            },
        ],
    )


def downgrade() -> None:
    op.drop_table("change_state_history")
    op.drop_table("change_classifications")
    op.drop_table("change_request")
    op.drop_table("sc_req_item")
    op.drop_table("problem")
    op.drop_table("incident")
    op.drop_table("change_type_values")
