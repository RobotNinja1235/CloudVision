"""The registry's open-ended column on ``change_request``: the activity record's added form fields.

The Change mirror's thirteen typed columns are an exhaustive contract and stay exactly as they are.
What the owner added to the activity record's dialog on 2026-11-04 -
``u_operational_impact_selectbox`` (a glide list of the field's own choices), ``u_affected_sites``
(a glide list of ``cmdb_ci_datacenter`` references) and ``u_merhav`` - is not typed: it is declared
in ``config/servicenow_schema.toml`` as ``attributes`` fields of the ``change_request`` source and
kept in the same JSONB column the incident, problem and request mirrors already have (migration
0043), merged key by key. Additive: one column, ``NOT NULL DEFAULT '{}'``, so every existing row is
valid as it is. A Change already mirrored holds ``{}`` until ServiceNow sends it again (or the
initial import's ``--refresh-existing`` reads it on purpose). The downgrade drops the column.

Revision ID: 0057_change_attributes
Revises: 0056_request_cluster
Create Date: 2026-11-04

"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0057_change_attributes"
down_revision: str | None = "0056_request_cluster"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column(
        "change_request",
        sa.Column(
            "attributes",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default="{}",
            nullable=False,
        ),
    )


def downgrade() -> None:
    op.drop_column("change_request", "attributes")
