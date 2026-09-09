"""The service catalogue becomes ServiceNow's again: mirror cmdb_ci_service, drop cloud_services.

Migration ``0018`` created ``cloud_services`` - a CloudVision-owned service
table with a ``source`` column that allowed ``local`` rows, so an operator could
author a service the company does not have. That is a second catalogue of the
same real things, free to drift from the one ServiceNow maintains, and nothing
downstream could tell which was true. It was written that way because
``cmdb_ci_service`` could not be mirrored at the time: discovery could not
authenticate, and the source column names for a mirror are derived from
discovery rather than assumed.

Authentication was restored, discovery ran, and the contract is real. So this
migration puts identity back where it belongs:

* ``cmdb_ci_service`` is mirrored, with the eight fields discovery verified.
* The three CloudVision-owned relations - system usage, service dependency and
  service knowledge - point at its ``sys_id`` instead of at a local surrogate.
* ``cloud_services`` is dropped, and with it ``source='local'`` and every other
  way to invent a service.

**It refuses rather than discards.** The relation tables were verified empty in
both databases before this was written, which is what makes a column swap safe.
The guard below re-checks that at run time on whatever database it meets: a
non-empty table means somebody entered real relationships against the old local
catalogue, and those rows can only be re-pointed by proving each service against
a discovered ServiceNow identity. That is a reconciliation, not a migration, and
silently dropping the columns would destroy the evidence needed to perform it.

``customers`` and ``customer_systems`` are untouched - they never referenced a
service and their contents were always CloudVision's own.

Revision ID: 0019_cmdb_service_authority
Revises: 0018_cloud_knowledge_model
Create Date: 2026-09-09

"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0019_cmdb_service_authority"
down_revision: str | None = "0018_cloud_knowledge_model"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

SERVICE_TABLE = "cmdb_ci_service"
SYS_ID_LENGTH = 32

#: Tables whose service reference is being re-pointed. Emptiness is what makes
#: a column swap lossless, so it is checked rather than assumed.
RELATION_TABLES: tuple[str, ...] = (
    "customer_system_services",
    "cloud_service_dependencies",
    "cloud_service_knowledge",
)


def _refuse_if_populated(tables: tuple[str, ...]) -> None:
    """Stop loudly if any table holds rows this migration cannot carry across."""
    connection = op.get_bind()
    populated = {
        table: connection.execute(sa.text(f"SELECT count(*) FROM {table}")).scalar_one()
        for table in tables
    }
    occupied = {table: count for table, count in populated.items() if count}
    if occupied:
        raise RuntimeError(
            "Refusing to migrate: "
            + ", ".join(f"{table} holds {count} row(s)" for table, count in occupied.items())
            + ". These reference the retired local service catalogue and must be "
            "reconciled against discovered ServiceNow service identities before "
            "this migration can run. Nothing has been changed."
        )


def upgrade() -> None:
    _refuse_if_populated((*RELATION_TABLES, "cloud_services"))

    # --- the authoritative catalogue, mirrored -----------------------------
    #
    # Eight columns, every one confirmed by discovery against the instance.
    # `description` is absent because `cmdb_ci_service` does not have it; it
    # carries `short_description` alone.
    op.create_table(
        SERVICE_TABLE,
        sa.Column("sys_id", sa.String(length=SYS_ID_LENGTH), nullable=False),
        sa.Column("sys_created_on", sa.DateTime(timezone=True), nullable=True),
        sa.Column("sys_updated_on", sa.DateTime(timezone=True), nullable=False),
        sa.Column("name", sa.Text(), nullable=True),
        sa.Column("number", sa.String(length=64), nullable=True),
        sa.Column("short_description", sa.Text(), nullable=True),
        sa.Column("operational_status", sa.Integer(), nullable=True),
        # The owning cloud team, as the group's display name. `teams` holds no
        # group mapping to resolve an identity against.
        sa.Column("assignment_group", sa.Text(), nullable=True),
        sa.PrimaryKeyConstraint("sys_id"),
    )
    op.create_index("ix_cmdb_ci_service_sys_updated_on", SERVICE_TABLE, ["sys_updated_on"])
    op.create_index("ix_cmdb_ci_service_number", SERVICE_TABLE, ["number"])
    op.create_index("ix_cmdb_ci_service_name", SERVICE_TABLE, ["name"])
    op.create_index("ix_cmdb_ci_service_assignment_group", SERVICE_TABLE, ["assignment_group"])

    # --- re-point system usage ---------------------------------------------
    op.drop_constraint(
        "uq_customer_system_services_pair", "customer_system_services", type_="unique"
    )
    op.drop_column("customer_system_services", "service_id")
    op.add_column(
        "customer_system_services",
        sa.Column("service_id", sa.String(length=SYS_ID_LENGTH), nullable=False),
    )
    op.create_foreign_key(
        "fk_customer_system_services_service",
        "customer_system_services",
        SERVICE_TABLE,
        ["service_id"],
        ["sys_id"],
        ondelete="RESTRICT",
    )
    op.create_unique_constraint(
        "uq_customer_system_services_pair",
        "customer_system_services",
        ["system_id", "service_id"],
    )
    op.create_index(
        "ix_customer_system_services_service", "customer_system_services", ["service_id"]
    )

    # --- re-point service dependencies -------------------------------------
    op.drop_constraint(
        "uq_cloud_service_dependencies_edge", "cloud_service_dependencies", type_="unique"
    )
    op.drop_constraint(
        "ck_cloud_service_dependencies_not_self",
        "cloud_service_dependencies",
        type_="check",
    )
    op.drop_column("cloud_service_dependencies", "dependent_service_id")
    op.drop_column("cloud_service_dependencies", "required_service_id")
    op.add_column(
        "cloud_service_dependencies",
        sa.Column("dependent_service_id", sa.String(length=SYS_ID_LENGTH), nullable=False),
    )
    op.add_column(
        "cloud_service_dependencies",
        sa.Column("required_service_id", sa.String(length=SYS_ID_LENGTH), nullable=False),
    )
    op.create_foreign_key(
        "fk_cloud_service_dependencies_dependent",
        "cloud_service_dependencies",
        SERVICE_TABLE,
        ["dependent_service_id"],
        ["sys_id"],
        ondelete="RESTRICT",
    )
    op.create_foreign_key(
        "fk_cloud_service_dependencies_required",
        "cloud_service_dependencies",
        SERVICE_TABLE,
        ["required_service_id"],
        ["sys_id"],
        ondelete="RESTRICT",
    )
    op.create_unique_constraint(
        "uq_cloud_service_dependencies_edge",
        "cloud_service_dependencies",
        ["dependent_service_id", "required_service_id"],
    )
    op.create_check_constraint(
        "ck_cloud_service_dependencies_not_self",
        "cloud_service_dependencies",
        "dependent_service_id <> required_service_id",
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

    # --- re-point service knowledge ----------------------------------------
    op.drop_constraint(
        "uq_cloud_service_knowledge_service", "cloud_service_knowledge", type_="unique"
    )
    op.drop_column("cloud_service_knowledge", "service_id")
    op.add_column(
        "cloud_service_knowledge",
        sa.Column("service_id", sa.String(length=SYS_ID_LENGTH), nullable=False),
    )
    # RESTRICT, not CASCADE: a knowledge profile is the most expensive content
    # in the schema and must not evaporate as a side effect.
    op.create_foreign_key(
        "fk_cloud_service_knowledge_service",
        "cloud_service_knowledge",
        SERVICE_TABLE,
        ["service_id"],
        ["sys_id"],
        ondelete="RESTRICT",
    )
    op.create_unique_constraint(
        "uq_cloud_service_knowledge_service", "cloud_service_knowledge", ["service_id"]
    )

    # --- and the duplicate catalogue goes ----------------------------------
    op.drop_index("ix_cloud_services_name", table_name="cloud_services")
    op.drop_index("ix_cloud_services_owner_team", table_name="cloud_services")
    op.drop_table("cloud_services")


def downgrade() -> None:
    """Restore ``0018``'s shape.

    Same guard, same reason: the relations point at ``cmdb_ci_service`` now, and
    a populated table cannot be carried back to a catalogue that does not
    contain those services.
    """
    _refuse_if_populated(RELATION_TABLES)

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
        sa.ForeignKeyConstraint(["owner_team_id"], ["teams.id"], ondelete="SET NULL"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("service_key", name="uq_cloud_services_key"),
        sa.UniqueConstraint("servicenow_sys_id", name="uq_cloud_services_sys_id"),
        sa.CheckConstraint("source IN ('servicenow', 'local')", name="ck_cloud_services_source"),
    )
    op.create_index("ix_cloud_services_owner_team", "cloud_services", ["owner_team_id"])
    op.create_index("ix_cloud_services_name", "cloud_services", ["name"])

    op.drop_constraint(
        "uq_cloud_service_knowledge_service", "cloud_service_knowledge", type_="unique"
    )
    op.drop_column("cloud_service_knowledge", "service_id")
    op.add_column(
        "cloud_service_knowledge", sa.Column("service_id", sa.BigInteger(), nullable=False)
    )
    op.create_foreign_key(
        "fk_cloud_service_knowledge_service",
        "cloud_service_knowledge",
        "cloud_services",
        ["service_id"],
        ["id"],
        ondelete="CASCADE",
    )
    op.create_unique_constraint(
        "uq_cloud_service_knowledge_service", "cloud_service_knowledge", ["service_id"]
    )

    op.drop_index("ix_cloud_service_dependencies_required", table_name="cloud_service_dependencies")
    op.drop_index(
        "ix_cloud_service_dependencies_dependent", table_name="cloud_service_dependencies"
    )
    op.drop_constraint(
        "uq_cloud_service_dependencies_edge", "cloud_service_dependencies", type_="unique"
    )
    op.drop_constraint(
        "ck_cloud_service_dependencies_not_self",
        "cloud_service_dependencies",
        type_="check",
    )
    op.drop_column("cloud_service_dependencies", "dependent_service_id")
    op.drop_column("cloud_service_dependencies", "required_service_id")
    op.add_column(
        "cloud_service_dependencies",
        sa.Column("dependent_service_id", sa.BigInteger(), nullable=False),
    )
    op.add_column(
        "cloud_service_dependencies",
        sa.Column("required_service_id", sa.BigInteger(), nullable=False),
    )
    op.create_foreign_key(
        "fk_cloud_service_dependencies_dependent",
        "cloud_service_dependencies",
        "cloud_services",
        ["dependent_service_id"],
        ["id"],
        ondelete="RESTRICT",
    )
    op.create_foreign_key(
        "fk_cloud_service_dependencies_required",
        "cloud_service_dependencies",
        "cloud_services",
        ["required_service_id"],
        ["id"],
        ondelete="RESTRICT",
    )
    op.create_unique_constraint(
        "uq_cloud_service_dependencies_edge",
        "cloud_service_dependencies",
        ["dependent_service_id", "required_service_id"],
    )
    op.create_check_constraint(
        "ck_cloud_service_dependencies_not_self",
        "cloud_service_dependencies",
        "dependent_service_id <> required_service_id",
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

    op.drop_index("ix_customer_system_services_service", table_name="customer_system_services")
    op.drop_constraint(
        "uq_customer_system_services_pair", "customer_system_services", type_="unique"
    )
    op.drop_column("customer_system_services", "service_id")
    op.add_column(
        "customer_system_services", sa.Column("service_id", sa.BigInteger(), nullable=False)
    )
    op.create_foreign_key(
        "fk_customer_system_services_service",
        "customer_system_services",
        "cloud_services",
        ["service_id"],
        ["id"],
        ondelete="RESTRICT",
    )
    op.create_unique_constraint(
        "uq_customer_system_services_pair",
        "customer_system_services",
        ["system_id", "service_id"],
    )
    op.create_index(
        "ix_customer_system_services_service", "customer_system_services", ["service_id"]
    )

    op.drop_index("ix_cmdb_ci_service_assignment_group", table_name=SERVICE_TABLE)
    op.drop_index("ix_cmdb_ci_service_name", table_name=SERVICE_TABLE)
    op.drop_index("ix_cmdb_ci_service_number", table_name=SERVICE_TABLE)
    op.drop_index("ix_cmdb_ci_service_sys_updated_on", table_name=SERVICE_TABLE)
    op.drop_table(SERVICE_TABLE)
