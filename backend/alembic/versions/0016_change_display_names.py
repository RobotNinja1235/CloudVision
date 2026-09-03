"""Change stores reference display names, so those columns become text.

``assignment_group`` and ``business_service`` on ``change_request`` hold the
ServiceNow reference's *display value* - "Database San Diego", "SAP Financial
Accounting" - because they are dashboard dimensions and assistant filters, and
a 32-character ``sys_id`` is unreadable in both places.

The columns were still ``VARCHAR(32)``: the width of the identity they no
longer store. That is not a cosmetic mismatch. A team or service whose name
exceeds 32 characters would fail to synchronise, and it would fail at the
write rather than anywhere a reader would connect to the cause.

``TEXT``, not a wider ``VARCHAR``. Any number picked here would be a guess
about business names nobody has written yet, and the mirror already stores its
other business strings - ``short_description``, ``description`` - as text.

``change_request`` only. ``incident``, ``problem`` and ``sc_req_item`` still
store the referenced ``sys_id`` in ``assignment_group``, and ``VARCHAR(32)`` is
exactly right for that - widening theirs would relax a constraint that is doing
real work. The ORM split accordingly: those three carry the identity column
through a mixin, and Change declares its own text columns.

Revision ID: 0016_change_display_names
Revises: 0015_change_u_state_u_type
Create Date: 2026-09-03

"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0016_change_display_names"
down_revision: str | None = "0015_change_u_state_u_type"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

CHANGE = "change_request"
WIDENED: tuple[str, ...] = ("assignment_group", "business_service")

#: The width these columns had, as reference identities.
SYS_ID_LENGTH = 32


def upgrade() -> None:
    for column in WIDENED:
        op.alter_column(
            CHANGE,
            column,
            existing_type=sa.String(SYS_ID_LENGTH),
            type_=sa.Text(),
            existing_nullable=True,
        )


def downgrade() -> None:
    """Narrow back to the identity width.

    ``USING`` is deliberately absent: PostgreSQL will refuse this if any stored
    value is longer than 32 characters, and that refusal is the correct
    outcome. Silently truncating a team name to fit would leave a mirror full
    of values that look like data and are not - "Database San Diego" and
    "Database San Dieg" are indistinguishable to everything downstream.

    A downgrade past this revision therefore requires the operator to deal with
    the long values first, which matches the repository's position that a
    downgrade restores a *shape*, never invents content to fit it.
    """
    for column in WIDENED:
        op.alter_column(
            CHANGE,
            column,
            existing_type=sa.Text(),
            type_=sa.String(SYS_ID_LENGTH),
            existing_nullable=True,
        )
