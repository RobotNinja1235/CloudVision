"""A request's service and its closing time.

The Requests dashboard shows the service a request is for and ends its timeline at the moment it
was closed. Both are fields of the task the request item extends and neither was mirrored:
``sc_req_item.business_service`` (a reference to ``cmdb_ci_service``, its identity, as a ticket's)
and ``sc_req_item.closed_at``. Additive and nullable; a request already mirrored holds NULL until it
is read again (the initial import's ``--refresh-existing``). The downgrade drops both columns.

Revision ID: 0053_request_service
Revises: 0052_drop_u_new_status
Create Date: 2026-10-22

"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0053_request_service"
down_revision: str | None = "0052_drop_u_new_status"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column("sc_req_item", sa.Column("closed_at", sa.DateTime(timezone=True), nullable=True))
    op.add_column("sc_req_item", sa.Column("business_service", sa.String(length=32), nullable=True))


def downgrade() -> None:
    op.drop_column("sc_req_item", "business_service")
    op.drop_column("sc_req_item", "closed_at")
