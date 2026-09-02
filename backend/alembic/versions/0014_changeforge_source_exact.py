"""ChangeForge: make the Change source contract exactly thirteen fields.

``0013`` dropped the six columns the amendment names in its removal list, and
left ``work_start`` and ``work_end`` in place on the reasoning that a list of
six removals is a list of six removals.

That was the wrong list to read. The amendment's source contract is stated
positively - thirteen ServiceNow facts that ``change_request`` keeps - and it
is exhaustive. ``work_start`` and ``work_end`` are not among them, so the
mirror was carrying fifteen source fields against a contract of thirteen, and
every synchronisation was requesting two columns the adopted contract does not
include.

These were ServiceNow's own actual-work timestamps. They were never
CloudVision's actual-timing authority - that is ``db_actual_start_date`` and
``db_actual_end_date``, derived by the ChangeForge state machine from the
persisted-versus-incoming comparison - so nothing reads them and nothing needs
them. The risk in keeping them was not that something would break; it was that
two source facts would sit in the mirror looking authoritative, next to the
derived pair they are most likely to be confused with.

``change_request`` only. ``incident``, ``problem`` and ``sc_req_item`` have no
such columns, and this migration names its table explicitly rather than
iterating mirrors.

Revision ID: 0014_changeforge_source_exact
Revises: 0013_changeforge_change_contract
Create Date: 2026-09-02

"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0014_changeforge_source_exact"
down_revision: str | None = "0013_changeforge_change_contract"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

CHANGE = "change_request"

#: Dropped from `change_request` alone.
REMOVED: tuple[str, ...] = ("work_start", "work_end")


def upgrade() -> None:
    for column in REMOVED:
        op.drop_column(CHANGE, column)


def downgrade() -> None:
    """Restore the columns, empty.

    Their contents are not preserved anywhere: ChangeForge's position is that
    CloudVision should stop mirroring them, and a hidden backup table would be
    a second, ageing account of ServiceNow data. A re-import repopulates them
    if a downgraded deployment reinstates the field mapping.
    """
    for column in REMOVED:
        op.add_column(CHANGE, sa.Column(column, sa.DateTime(timezone=True), nullable=True))
