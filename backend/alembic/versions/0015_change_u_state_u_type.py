"""Change source realignment: u_state and u_type replace state and type.

The instance carries the company's Change lifecycle in custom fields. ``state``
and ``type`` exist on ``change_request`` - they are ServiceNow's own - but they
are not the authority for anything CloudVision reports, and the built-in state
ladder is similar enough to the company's to be mistaken for it. So the mirror
stops carrying them and gains ``u_state`` and ``u_type`` instead.

**These are not renames.** ``state`` and ``u_state`` are different physical
columns holding different enumerations; the same is true of ``type`` and
``u_type``. Renaming would keep every existing value and relabel it as though
it had come from the other field, which is the one outcome worse than having no
value at all: a Change sitting at built-in ``3`` would arrive as company ``3``
and be reported as finished. So the old columns are dropped, the new ones are
added empty and nullable, and the authoritative synchronisation populates them.

``change_request`` alone. ``incident``, ``problem`` and ``sc_req_item`` keep the
built-in ``state``, which is correct for them - the ORM split it out of the
shared mirror core into a mixin those three carry, for the same reason ``0013``
split ``active`` and ``assigned_to``.

Revision ID: 0015_change_u_state_u_type
Revises: 0014_changeforge_source_exact
Create Date: 2026-09-03

"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0015_change_u_state_u_type"
down_revision: str | None = "0014_changeforge_source_exact"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

CHANGE = "change_request"

#: Retired Change source authorities. ServiceNow keeps both; CloudVision no
#: longer mirrors either.
REMOVED: tuple[str, ...] = ("state", "type")

STATE_INDEX = "ix_change_request_u_state"


def upgrade() -> None:
    # Added before the old ones go, so the table is never without a lifecycle
    # column mid-transaction. Nullable because they are genuinely empty until
    # the authoritative synchronisation fills them - a NOT NULL here would
    # demand a default, and any default would be a fabricated lifecycle value.
    op.add_column(CHANGE, sa.Column("u_state", sa.Integer(), nullable=True))
    op.add_column(CHANGE, sa.Column("u_type", sa.Integer(), nullable=True))
    op.create_index(STATE_INDEX, CHANGE, ["u_state"])

    # The built-in state index goes with the column it indexed.
    op.drop_index(op.f("ix_change_request_state"), table_name=CHANGE)
    for column in REMOVED:
        op.drop_column(CHANGE, column)


def downgrade() -> None:
    """Restore the built-in columns, empty, and drop the custom ones.

    Deliberately not a value-preserving reversal, in either direction. Nothing
    copies ``u_state`` back into ``state``: they are different enumerations, and
    a downgrade that produced plausible-looking built-in values would leave a
    database that cannot be told apart from one which genuinely had them.

    That means a downgrade discards whatever the authoritative synchronisation
    put in ``u_state`` and ``u_type``. It is stated here rather than smoothed
    over, and it matches ``0013``/``0014``: restoring a dropped column restores
    the *column*, never its content. A re-import repopulates the mirror from
    ServiceNow, which is the only place either value was ever authoritative.
    """
    op.add_column(CHANGE, sa.Column("state", sa.Integer(), nullable=True))
    op.add_column(CHANGE, sa.Column("type", sa.Text(), nullable=True))
    op.create_index(op.f("ix_change_request_state"), CHANGE, ["state"])

    op.drop_index(STATE_INDEX, table_name=CHANGE)
    for column in ("u_state", "u_type"):
        op.drop_column(CHANGE, column)
