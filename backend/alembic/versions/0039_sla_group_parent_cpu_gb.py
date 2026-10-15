"""The Requests customers/supporters filter, the CPU unit, and the False Urgent card's SLA facts.

``sys_user_group.parent``
    The group a team sits under, as ServiceNow's reference (a sys_id). The Requests dashboard
    separates the requests of the support group's children from every other team's by it. Existing
    rows hold NULL until the instance next reports them (or ``--refresh-existing`` reads them).
``request_item_variables.cpu_vcpu`` becomes ``cpu_gb``
    The owner's CPU figure is in GB, not a processor count; the column is renamed, not converted -
    the numbers were stored as read and are the same numbers.
``sla_definitions``, ``incident_slas``, ``incident_sla_checks``
    Which SLA definitions exist and which of them each ticket carries (``contract_sla`` and
    ``task_sla``, GET only), so the False Urgent card can count tickets by an SLA by name.

Revision ID: 0039_sla_group_parent_cpu_gb
Revises: 0038_dashboard_record_facts
Create Date: 2026-10-14

"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0039_sla_group_parent_cpu_gb"
down_revision: str | None = "0038_dashboard_record_facts"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column("sys_user_group", sa.Column("parent", sa.String(length=32), nullable=True))
    op.alter_column("request_item_variables", "cpu_vcpu", new_column_name="cpu_gb")

    op.create_table(
        "sla_definitions",
        sa.Column("sys_id", sa.String(length=32), nullable=False),
        sa.Column("name", sa.Text(), nullable=True),
        sa.Column("checked_at", sa.DateTime(timezone=True), nullable=False),
        sa.PrimaryKeyConstraint("sys_id", name=op.f("pk_sla_definitions")),
    )
    op.create_table(
        "incident_slas",
        sa.Column("task_sla_sys_id", sa.String(length=32), nullable=False),
        sa.Column("incident_sys_id", sa.String(length=32), nullable=False),
        sa.Column("sla_sys_id", sa.String(length=32), nullable=False),
        sa.Column("checked_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(
            ["incident_sys_id"],
            ["incident.sys_id"],
            name=op.f("fk_incident_slas_incident_sys_id_incident"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("task_sla_sys_id", name=op.f("pk_incident_slas")),
    )
    op.create_index(
        "ix_incident_slas_sla_incident", "incident_slas", ["sla_sys_id", "incident_sys_id"]
    )
    op.create_table(
        "incident_sla_checks",
        sa.Column("incident_sys_id", sa.String(length=32), nullable=False),
        sa.Column("source_updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("checked_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(
            ["incident_sys_id"],
            ["incident.sys_id"],
            name=op.f("fk_incident_sla_checks_incident_sys_id_incident"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("incident_sys_id", name=op.f("pk_incident_sla_checks")),
    )


def downgrade() -> None:
    op.drop_table("incident_sla_checks")
    op.drop_index("ix_incident_slas_sla_incident", table_name="incident_slas")
    op.drop_table("incident_slas")
    op.drop_table("sla_definitions")
    op.alter_column("request_item_variables", "cpu_gb", new_column_name="cpu_vcpu")
    op.drop_column("sys_user_group", "parent")
