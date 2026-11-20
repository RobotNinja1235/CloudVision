"""The answer to the last request of each ServiceNow table, as much of it as is kept.

``servicenow_last_requests`` (0054) keeps the exact address of a table's last request and how many
rows the answer held. The window that shows it also offers the **output**: the JSON the instance
answered with, so that whoever copied the address and ran it by hand can compare. Three nullable
columns hold it, on the same row, replaced by the next request - so the table still never grows:

* ``output_json`` - the answer: the body itself when it fits ``SERVICENOW_LAST_ANSWER_BYTES`` (the
  empty ``{"result":[]}``, six rows, a page), else its first records as valid JSON;
* ``output_bytes`` - its size, so a list can say there is something to show without reading it;
* ``output_omitted`` - how many records of the answer are not in it (0 when it is whole);
* ``output_dispatch_id`` - the request the answer is the answer *of*. A writer that replaces the
  row without knowing about answers moves ``dispatch_id`` and leaves the old answer behind; the
  answer is shown only while the two agree, so it is never shown beside the address of another
  request.

Additive and nullable: no existing row or statement is touched. The downgrade drops the four.

Revision ID: 0055_servicenow_last_answers
Revises: 0054_servicenow_last_requests
Create Date: 2026-10-28

"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0055_servicenow_last_answers"
down_revision: str | None = "0054_servicenow_last_requests"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

TABLE = "servicenow_last_requests"


def upgrade() -> None:
    op.add_column(TABLE, sa.Column("output_json", sa.Text(), nullable=True))
    op.add_column(TABLE, sa.Column("output_bytes", sa.Integer(), nullable=True))
    op.add_column(TABLE, sa.Column("output_omitted", sa.Integer(), nullable=True))
    op.add_column(TABLE, sa.Column("output_dispatch_id", sa.BigInteger(), nullable=True))


def downgrade() -> None:
    op.drop_column(TABLE, "output_dispatch_id")
    op.drop_column(TABLE, "output_omitted")
    op.drop_column(TABLE, "output_bytes")
    op.drop_column(TABLE, "output_json")
