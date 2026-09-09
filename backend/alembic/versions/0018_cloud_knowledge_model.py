"""The company's cloud as a graph: services, customers, systems, dependencies, knowledge.

Six tables, all additive. Nothing existing is altered, nothing is backfilled and
no row is seeded - the company's real customers and services are entered later
through the management surface, and a migration that invented a plausible-looking
"PostgreSQL" would put fabricated facts into a graph whose entire purpose is to
be trusted.

``cloud_services`` is the one table worth pausing on. ``cmdb_ci_service`` in
ServiceNow is the authoritative catalogue and CloudVision does not mirror it yet,
so this is the landing table that mirror will populate rather than a catalogue of
its own: ``servicenow_sys_id`` is unique, so a future synchronisation reconciles
on source identity and updates these rows instead of inserting a second copy
beside each one, and ``source`` records on the row itself whether a service has
been confirmed against ServiceNow or was entered locally while waiting.

The delete rules are the other half of that boundary, and they are asymmetric on
purpose. Ownership cascades downward inside CloudVision - a customer's systems
and a system's service links have no meaning without them. Every reference *to* a
service restricts instead: a service that customer systems still depend on cannot
be deleted until those links are cleared, because dropping them silently would
erase the answer to "who is affected" at the moment somebody is asking it.

Revision ID: 0018_cloud_knowledge_model
Revises: 0017_ai_conversation_sessions
Create Date: 2026-09-09

"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0018_cloud_knowledge_model"
down_revision: str | None = "0017_ai_conversation_sessions"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "cloud_services",
        sa.Column("id", sa.BigInteger(), autoincrement=True, nullable=False),
        sa.Column("service_key", sa.String(length=128), nullable=False),
        sa.Column("name", sa.String(length=256), nullable=False),
        sa.Column("description", sa.Text(), nullable=True),
        sa.Column("owner_team_id", sa.BigInteger(), nullable=True),
        sa.Column("servicenow_sys_id", sa.String(length=32), nullable=True),
        sa.Column("source", sa.String(length=16), server_default="local", nullable=False),
        sa.Column("active", sa.Boolean(), server_default="true", nullable=False),
        sa.Column(
            "metadata",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default="{}",
            nullable=False,
        ),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        # A team can be disbanded without deleting the services it ran.
        sa.ForeignKeyConstraint(["owner_team_id"], ["teams.id"], ondelete="SET NULL"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("service_key", name="uq_cloud_services_key"),
        sa.UniqueConstraint("servicenow_sys_id", name="uq_cloud_services_sys_id"),
        sa.CheckConstraint("source IN ('servicenow', 'local')", name="ck_cloud_services_source"),
    )
    op.create_index("ix_cloud_services_owner_team", "cloud_services", ["owner_team_id"])
    op.create_index("ix_cloud_services_name", "cloud_services", ["name"])

    op.create_table(
        "customers",
        sa.Column("id", sa.BigInteger(), autoincrement=True, nullable=False),
        sa.Column("customer_key", sa.String(length=128), nullable=False),
        sa.Column("name", sa.String(length=256), nullable=False),
        sa.Column("description", sa.Text(), nullable=True),
        sa.Column("active", sa.Boolean(), server_default="true", nullable=False),
        sa.Column(
            "metadata",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default="{}",
            nullable=False,
        ),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("customer_key", name="uq_customers_key"),
    )
    op.create_index("ix_customers_name", "customers", ["name"])

    op.create_table(
        "customer_systems",
        sa.Column("id", sa.BigInteger(), autoincrement=True, nullable=False),
        sa.Column("customer_id", sa.BigInteger(), nullable=False),
        sa.Column("name", sa.String(length=256), nullable=False),
        sa.Column("description", sa.Text(), nullable=True),
        sa.Column("owner_contact", sa.String(length=256), nullable=True),
        sa.Column("active", sa.Boolean(), server_default="true", nullable=False),
        sa.Column(
            "metadata",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default="{}",
            nullable=False,
        ),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        # A system has no meaning without the customer that owns it.
        sa.ForeignKeyConstraint(["customer_id"], ["customers.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("customer_id", "name", name="uq_customer_systems_name_per_customer"),
    )
    op.create_index("ix_customer_systems_customer", "customer_systems", ["customer_id"])

    op.create_table(
        "customer_system_services",
        sa.Column("id", sa.BigInteger(), autoincrement=True, nullable=False),
        sa.Column("system_id", sa.BigInteger(), nullable=False),
        sa.Column("service_id", sa.BigInteger(), nullable=False),
        sa.Column("usage_note", sa.Text(), nullable=True),
        sa.Column(
            "metadata",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default="{}",
            nullable=False,
        ),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.ForeignKeyConstraint(["system_id"], ["customer_systems.id"], ondelete="CASCADE"),
        # RESTRICT: a service customers still depend on cannot quietly vanish.
        sa.ForeignKeyConstraint(["service_id"], ["cloud_services.id"], ondelete="RESTRICT"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("system_id", "service_id", name="uq_customer_system_services_pair"),
    )
    op.create_index("ix_customer_system_services_system", "customer_system_services", ["system_id"])
    op.create_index(
        "ix_customer_system_services_service",
        "customer_system_services",
        ["service_id"],
    )

    op.create_table(
        "cloud_service_dependencies",
        sa.Column("id", sa.BigInteger(), autoincrement=True, nullable=False),
        sa.Column("dependent_service_id", sa.BigInteger(), nullable=False),
        sa.Column("required_service_id", sa.BigInteger(), nullable=False),
        sa.Column("description", sa.Text(), nullable=True),
        sa.Column(
            "metadata",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default="{}",
            nullable=False,
        ),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.ForeignKeyConstraint(
            ["dependent_service_id"], ["cloud_services.id"], ondelete="RESTRICT"
        ),
        sa.ForeignKeyConstraint(
            ["required_service_id"], ["cloud_services.id"], ondelete="RESTRICT"
        ),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint(
            "dependent_service_id",
            "required_service_id",
            name="uq_cloud_service_dependencies_edge",
        ),
        # A service requiring itself is always a slip, and it makes every
        # traversal cycle trivially.
        sa.CheckConstraint(
            "dependent_service_id <> required_service_id",
            name="ck_cloud_service_dependencies_not_self",
        ),
    )
    op.create_index(
        "ix_cloud_service_dependencies_dependent",
        "cloud_service_dependencies",
        ["dependent_service_id"],
    )
    op.create_index(
        "ix_cloud_service_dependencies_required",
        "cloud_service_dependencies",
        ["required_service_id"],
    )

    op.create_table(
        "cloud_service_knowledge",
        sa.Column("id", sa.BigInteger(), autoincrement=True, nullable=False),
        sa.Column("service_id", sa.BigInteger(), nullable=False),
        sa.Column("purpose", sa.Text(), nullable=True),
        sa.Column("internal_description", sa.Text(), nullable=True),
        sa.Column("customer_usage", sa.Text(), nullable=True),
        sa.Column("common_use_cases", sa.Text(), nullable=True),
        sa.Column("operational_notes", sa.Text(), nullable=True),
        sa.Column("architecture_notes", sa.Text(), nullable=True),
        sa.Column("support_context", sa.Text(), nullable=True),
        sa.Column("source_note", sa.Text(), nullable=True),
        sa.Column(
            "knowledge_scope",
            sa.String(length=32),
            server_default="company_internal",
            nullable=False,
        ),
        sa.Column(
            "metadata",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default="{}",
            nullable=False,
        ),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        # A profile describes a service and outlives nothing.
        sa.ForeignKeyConstraint(["service_id"], ["cloud_services.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
        # One profile per service: two competing internal descriptions is a
        # service nobody can quote with confidence.
        sa.UniqueConstraint("service_id", name="uq_cloud_service_knowledge_service"),
        sa.CheckConstraint(
            "knowledge_scope IN ('company_internal')",
            name="ck_cloud_service_knowledge_scope",
        ),
    )


def downgrade() -> None:
    # Reverse creation order, so a dependent table never outlives its target.
    op.drop_table("cloud_service_knowledge")
    op.drop_index("ix_cloud_service_dependencies_required", table_name="cloud_service_dependencies")
    op.drop_index(
        "ix_cloud_service_dependencies_dependent",
        table_name="cloud_service_dependencies",
    )
    op.drop_table("cloud_service_dependencies")
    op.drop_index("ix_customer_system_services_service", table_name="customer_system_services")
    op.drop_index("ix_customer_system_services_system", table_name="customer_system_services")
    op.drop_table("customer_system_services")
    op.drop_index("ix_customer_systems_customer", table_name="customer_systems")
    op.drop_table("customer_systems")
    op.drop_index("ix_customers_name", table_name="customers")
    op.drop_table("customers")
    op.drop_index("ix_cloud_services_name", table_name="cloud_services")
    op.drop_index("ix_cloud_services_owner_team", table_name="cloud_services")
    op.drop_table("cloud_services")
