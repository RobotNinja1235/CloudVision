"""A request's cluster: the catalogue variable ``cluster``.

The Requests page filters by the cluster a request is for, lists it as a column and draws it beside the
project in the request's dialog. It is not a column of ``sc_req_item``: it is the request's catalogue
variable ``cluster``, which the one read of the table asks for by its dotted name
(``variables.cluster``) and keeps by its display text. Additive and nullable; a request already
mirrored holds NULL until it is read again (the initial import's ``--refresh-existing``), and a
catalogue item with no such variable never fills it. The downgrade drops the index and the column.

Revision ID: 0056_request_cluster
Revises: 0055_servicenow_last_answers
Create Date: 2026-11-03

"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0056_request_cluster"
down_revision: str | None = "0055_servicenow_last_answers"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column("sc_req_item", sa.Column("cluster", sa.Text(), nullable=True))
    op.create_index("ix_sc_req_item_cluster", "sc_req_item", ["cluster"])


def downgrade() -> None:
    op.drop_index("ix_sc_req_item_cluster", table_name="sc_req_item")
    op.drop_column("sc_req_item", "cluster")
