"""WhatsApp, correlation, organisation and DCI foundation

Canonical WhatsApp messages separated from their per-import
occurrences, pair-unique cross-source correlation, one-person
organisation model with role relationships, and DCI sites/links/
observations supporting several links between the same two sites.

No parser, no Grafana query, no correlation logic - schema only.

Revision ID: 0004_whatsapp_org_dci
Revises: 0003_servicenow_mirror
Create Date: 2026-08-19

"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0004_whatsapp_org_dci"
down_revision: str | None = "0003_servicenow_mirror"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "conversation_groups",
        sa.Column("id", sa.BigInteger(), autoincrement=True, nullable=False),
        sa.Column("group_type", sa.String(length=64), nullable=False),
        sa.Column("title", sa.Text(), nullable=True),
        sa.Column("started_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("ended_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("confidence", sa.Float(), nullable=True),
        sa.Column("algorithm_version", sa.String(length=64), nullable=True),
        sa.Column(
            "metadata", postgresql.JSONB(astext_type=sa.Text()), server_default="{}", nullable=False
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
        sa.PrimaryKeyConstraint("id", name=op.f("pk_conversation_groups")),
    )
    op.create_index(
        "ix_conversation_groups_started_at", "conversation_groups", ["started_at"], unique=False
    )
    op.create_table(
        "dci_sites",
        sa.Column("id", sa.BigInteger(), autoincrement=True, nullable=False),
        sa.Column("site_key", sa.String(length=64), nullable=False),
        sa.Column("display_name", sa.String(length=128), nullable=False),
        sa.Column("active", sa.Boolean(), server_default="true", nullable=False),
        sa.Column(
            "metadata", postgresql.JSONB(astext_type=sa.Text()), server_default="{}", nullable=False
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
        sa.PrimaryKeyConstraint("id", name=op.f("pk_dci_sites")),
        sa.UniqueConstraint("site_key", name="uq_dci_sites_site_key"),
    )
    op.create_table(
        "org_units",
        sa.Column("id", sa.BigInteger(), autoincrement=True, nullable=False),
        sa.Column("unit_key", sa.String(length=128), nullable=False),
        sa.Column("display_name", sa.String(length=256), nullable=False),
        sa.Column("parent_unit_id", sa.BigInteger(), nullable=True),
        sa.Column("active", sa.Boolean(), server_default="true", nullable=False),
        sa.Column(
            "metadata", postgresql.JSONB(astext_type=sa.Text()), server_default="{}", nullable=False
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
        sa.Column("valid_from", sa.DateTime(timezone=True), nullable=True),
        sa.Column("valid_to", sa.DateTime(timezone=True), nullable=True),
        sa.ForeignKeyConstraint(
            ["parent_unit_id"],
            ["org_units.id"],
            name=op.f("fk_org_units_parent_unit_id_org_units"),
            ondelete="RESTRICT",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_org_units")),
        sa.UniqueConstraint("unit_key", name="uq_org_units_unit_key"),
    )
    op.create_index("ix_org_units_parent_unit_id", "org_units", ["parent_unit_id"], unique=False)
    op.create_table(
        "people",
        sa.Column("id", sa.BigInteger(), autoincrement=True, nullable=False),
        sa.Column("external_key", sa.String(length=128), nullable=True),
        sa.Column("display_name", sa.String(length=256), nullable=False),
        sa.Column("email", sa.String(length=320), nullable=True),
        sa.Column("phone", sa.String(length=64), nullable=True),
        sa.Column("active", sa.Boolean(), server_default="true", nullable=False),
        sa.Column(
            "metadata", postgresql.JSONB(astext_type=sa.Text()), server_default="{}", nullable=False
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
        sa.PrimaryKeyConstraint("id", name=op.f("pk_people")),
        sa.UniqueConstraint("external_key", name="uq_people_external_key"),
    )
    op.create_index("ix_people_display_name", "people", ["display_name"], unique=False)
    op.create_table(
        "whatsapp_messages",
        sa.Column("id", sa.BigInteger(), autoincrement=True, nullable=False),
        sa.Column("fingerprint", sa.String(length=128), nullable=False),
        sa.Column("message_timestamp", sa.DateTime(timezone=True), nullable=True),
        sa.Column("sender_raw", sa.Text(), nullable=True),
        sa.Column("sender_normalized", sa.Text(), nullable=True),
        sa.Column("message_text", sa.Text(), nullable=False),
        sa.Column("normalized_text", sa.Text(), nullable=True),
        sa.Column("reply_to_message_id", sa.BigInteger(), nullable=True),
        sa.Column(
            "metadata", postgresql.JSONB(astext_type=sa.Text()), server_default="{}", nullable=False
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
            ["reply_to_message_id"],
            ["whatsapp_messages.id"],
            name=op.f("fk_whatsapp_messages_reply_to_message_id_whatsapp_messages"),
            ondelete="SET NULL",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_whatsapp_messages")),
        sa.UniqueConstraint("fingerprint", name="uq_whatsapp_messages_fingerprint"),
    )
    op.create_index(
        "ix_whatsapp_messages_message_timestamp",
        "whatsapp_messages",
        ["message_timestamp"],
        unique=False,
    )
    op.create_index(
        "ix_whatsapp_messages_sender_normalized",
        "whatsapp_messages",
        ["sender_normalized"],
        unique=False,
    )
    op.create_table(
        "conversation_group_messages",
        sa.Column("id", sa.BigInteger(), autoincrement=True, nullable=False),
        sa.Column("conversation_group_id", sa.BigInteger(), nullable=False),
        sa.Column("whatsapp_message_id", sa.BigInteger(), nullable=False),
        sa.Column("position", sa.Integer(), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.ForeignKeyConstraint(
            ["conversation_group_id"],
            ["conversation_groups.id"],
            name=op.f("fk_conversation_group_messages_conversation_group_id_conversation_groups"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["whatsapp_message_id"],
            ["whatsapp_messages.id"],
            name=op.f("fk_conversation_group_messages_whatsapp_message_id_whatsapp_messages"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_conversation_group_messages")),
        sa.UniqueConstraint(
            "conversation_group_id", "whatsapp_message_id", name="uq_conversation_group_message"
        ),
    )
    op.create_index(
        "ix_conversation_group_messages_message_id",
        "conversation_group_messages",
        ["whatsapp_message_id"],
        unique=False,
    )
    op.create_table(
        "dci_links",
        sa.Column("id", sa.BigInteger(), autoincrement=True, nullable=False),
        sa.Column("link_key", sa.String(length=128), nullable=False),
        sa.Column("site_a_id", sa.BigInteger(), nullable=False),
        sa.Column("site_b_id", sa.BigInteger(), nullable=False),
        sa.Column("link_type", sa.String(length=8), nullable=False),
        sa.Column("display_name", sa.String(length=128), nullable=True),
        sa.Column("active", sa.Boolean(), server_default="true", nullable=False),
        sa.Column(
            "metadata", postgresql.JSONB(astext_type=sa.Text()), server_default="{}", nullable=False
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
        sa.CheckConstraint(
            "link_type IN ('data', 'OOB')", name=op.f("ck_dci_links_link_type_allowed")
        ),
        sa.CheckConstraint("site_a_id <> site_b_id", name=op.f("ck_dci_links_sites_differ")),
        sa.ForeignKeyConstraint(
            ["site_a_id"],
            ["dci_sites.id"],
            name=op.f("fk_dci_links_site_a_id_dci_sites"),
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["site_b_id"],
            ["dci_sites.id"],
            name=op.f("fk_dci_links_site_b_id_dci_sites"),
            ondelete="RESTRICT",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_dci_links")),
        sa.UniqueConstraint("link_key", name="uq_dci_links_link_key"),
    )
    op.create_index("ix_dci_links_link_type", "dci_links", ["link_type"], unique=False)
    op.create_index("ix_dci_links_site_a_id", "dci_links", ["site_a_id"], unique=False)
    op.create_index("ix_dci_links_site_b_id", "dci_links", ["site_b_id"], unique=False)
    op.create_table(
        "message_record_links",
        sa.Column("id", sa.BigInteger(), autoincrement=True, nullable=False),
        sa.Column("whatsapp_message_id", sa.BigInteger(), nullable=False),
        sa.Column("source_record_id", sa.BigInteger(), nullable=False),
        sa.Column("confidence", sa.Numeric(precision=5, scale=4), nullable=True),
        sa.Column(
            "correlation_status", sa.String(length=16), server_default="candidate", nullable=False
        ),
        sa.Column(
            "evidence", postgresql.JSONB(astext_type=sa.Text()), server_default="{}", nullable=False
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
        sa.CheckConstraint(
            "correlation_status IN ('candidate', 'confirmed', 'rejected')",
            name=op.f("ck_message_record_links_correlation_status_allowed"),
        ),
        sa.CheckConstraint(
            "confidence IS NULL OR (confidence >= 0 AND confidence <= 1)",
            name=op.f("ck_message_record_links_confidence_between_zero_and_one"),
        ),
        sa.ForeignKeyConstraint(
            ["source_record_id"],
            ["source_records.id"],
            name=op.f("fk_message_record_links_source_record_id_source_records"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["whatsapp_message_id"],
            ["whatsapp_messages.id"],
            name=op.f("fk_message_record_links_whatsapp_message_id_whatsapp_messages"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_message_record_links")),
        sa.UniqueConstraint(
            "whatsapp_message_id", "source_record_id", name="uq_message_record_pair"
        ),
    )
    op.create_index(
        "ix_message_record_links_confidence", "message_record_links", ["confidence"], unique=False
    )
    op.create_index(
        "ix_message_record_links_source_record_id",
        "message_record_links",
        ["source_record_id"],
        unique=False,
    )
    op.create_table(
        "org_relationships",
        sa.Column("id", sa.BigInteger(), autoincrement=True, nullable=False),
        sa.Column("person_id", sa.BigInteger(), nullable=False),
        sa.Column("org_unit_id", sa.BigInteger(), nullable=False),
        sa.Column("relationship_type", sa.String(length=32), nullable=False),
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
        sa.Column("valid_from", sa.DateTime(timezone=True), nullable=True),
        sa.Column("valid_to", sa.DateTime(timezone=True), nullable=True),
        sa.CheckConstraint(
            "relationship_type IN ('manager', 'executive_owner', 'member')",
            name=op.f("ck_org_relationships_relationship_type_allowed"),
        ),
        sa.ForeignKeyConstraint(
            ["org_unit_id"],
            ["org_units.id"],
            name=op.f("fk_org_relationships_org_unit_id_org_units"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["person_id"],
            ["people.id"],
            name=op.f("fk_org_relationships_person_id_people"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_org_relationships")),
    )
    op.create_index(
        "ix_org_relationships_org_unit_id", "org_relationships", ["org_unit_id"], unique=False
    )
    op.create_index(
        "ix_org_relationships_person_id", "org_relationships", ["person_id"], unique=False
    )
    op.create_table(
        "teams",
        sa.Column("id", sa.BigInteger(), autoincrement=True, nullable=False),
        sa.Column("team_key", sa.String(length=128), nullable=False),
        sa.Column("display_name", sa.String(length=256), nullable=False),
        sa.Column("org_unit_id", sa.BigInteger(), nullable=True),
        sa.Column("servicenow_group_sys_id", sa.String(length=32), nullable=True),
        sa.Column("active", sa.Boolean(), server_default="true", nullable=False),
        sa.Column(
            "metadata", postgresql.JSONB(astext_type=sa.Text()), server_default="{}", nullable=False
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
        sa.Column("valid_from", sa.DateTime(timezone=True), nullable=True),
        sa.Column("valid_to", sa.DateTime(timezone=True), nullable=True),
        sa.ForeignKeyConstraint(
            ["org_unit_id"],
            ["org_units.id"],
            name=op.f("fk_teams_org_unit_id_org_units"),
            ondelete="SET NULL",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_teams")),
        sa.UniqueConstraint("team_key", name="uq_teams_team_key"),
    )
    op.create_index("ix_teams_org_unit_id", "teams", ["org_unit_id"], unique=False)
    op.create_table(
        "dci_observations",
        sa.Column("id", sa.BigInteger(), autoincrement=True, nullable=False),
        sa.Column("dci_link_id", sa.BigInteger(), nullable=False),
        sa.Column("observed_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("status", sa.String(length=8), nullable=False),
        sa.Column("source_name", sa.String(length=64), nullable=False),
        sa.Column("source_observation_key", sa.String(length=256), nullable=True),
        sa.Column("payload_hash", sa.String(length=64), nullable=True),
        sa.Column(
            "metadata", postgresql.JSONB(astext_type=sa.Text()), server_default="{}", nullable=False
        ),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.CheckConstraint(
            "status IN ('up', 'down', 'unknown')", name=op.f("ck_dci_observations_status_allowed")
        ),
        sa.ForeignKeyConstraint(
            ["dci_link_id"],
            ["dci_links.id"],
            name=op.f("fk_dci_observations_dci_link_id_dci_links"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_dci_observations")),
        sa.UniqueConstraint("dci_link_id", "observed_at", name="uq_dci_observation_point"),
    )
    op.create_index(
        "ix_dci_observations_link_status",
        "dci_observations",
        ["dci_link_id", "status"],
        unique=False,
    )
    op.create_index(
        "ix_dci_observations_observed_at", "dci_observations", ["observed_at"], unique=False
    )
    op.create_index(
        "uq_dci_observations_source_key",
        "dci_observations",
        ["source_name", "source_observation_key"],
        unique=True,
        postgresql_where="source_observation_key IS NOT NULL",
    )
    op.create_table(
        "team_memberships",
        sa.Column("id", sa.BigInteger(), autoincrement=True, nullable=False),
        sa.Column("team_id", sa.BigInteger(), nullable=False),
        sa.Column("person_id", sa.BigInteger(), nullable=False),
        sa.Column("role", sa.String(length=32), server_default="member", nullable=False),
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
        sa.Column("valid_from", sa.DateTime(timezone=True), nullable=True),
        sa.Column("valid_to", sa.DateTime(timezone=True), nullable=True),
        sa.CheckConstraint(
            "role IN ('member', 'team_leader')", name=op.f("ck_team_memberships_role_allowed")
        ),
        sa.ForeignKeyConstraint(
            ["person_id"],
            ["people.id"],
            name=op.f("fk_team_memberships_person_id_people"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["team_id"],
            ["teams.id"],
            name=op.f("fk_team_memberships_team_id_teams"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_team_memberships")),
    )
    op.create_index(
        "ix_team_memberships_person_id", "team_memberships", ["person_id"], unique=False
    )
    op.create_index("ix_team_memberships_team_id", "team_memberships", ["team_id"], unique=False)
    op.create_table(
        "whatsapp_message_occurrences",
        sa.Column("id", sa.BigInteger(), autoincrement=True, nullable=False),
        sa.Column("whatsapp_message_id", sa.BigInteger(), nullable=False),
        sa.Column("source_import_id", sa.BigInteger(), nullable=False),
        sa.Column("source_message_index", sa.Integer(), nullable=False),
        sa.Column("source_line_start", sa.Integer(), nullable=True),
        sa.Column("source_line_end", sa.Integer(), nullable=True),
        sa.Column("raw_timestamp_text", sa.Text(), nullable=True),
        sa.Column("raw_sender_text", sa.Text(), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.ForeignKeyConstraint(
            ["source_import_id"],
            ["source_imports.id"],
            name=op.f("fk_whatsapp_message_occurrences_source_import_id_source_imports"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["whatsapp_message_id"],
            ["whatsapp_messages.id"],
            name=op.f("fk_whatsapp_message_occurrences_whatsapp_message_id_whatsapp_messages"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_whatsapp_message_occurrences")),
        sa.UniqueConstraint(
            "source_import_id", "source_message_index", name="uq_whatsapp_occurrence_position"
        ),
    )
    op.create_index(
        "ix_whatsapp_message_occurrences_message_id",
        "whatsapp_message_occurrences",
        ["whatsapp_message_id"],
        unique=False,
    )


def downgrade() -> None:
    op.drop_table("whatsapp_message_occurrences")
    op.drop_table("team_memberships")
    op.drop_table("dci_observations")
    op.drop_table("teams")
    op.drop_table("org_relationships")
    op.drop_table("message_record_links")
    op.drop_table("dci_links")
    op.drop_table("conversation_group_messages")
    op.drop_table("whatsapp_messages")
    op.drop_table("people")
    op.drop_table("org_units")
    op.drop_table("dci_sites")
    op.drop_table("conversation_groups")
