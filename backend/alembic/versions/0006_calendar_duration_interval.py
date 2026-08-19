"""Store change_request.calendar_duration as a real INTERVAL

ServiceNow encodes a ``glide_duration`` as a datetime offset from
``1970-01-01 00:00:00``. The wire value ``1970-01-08 06:55:44`` therefore
means *7 days 6 hours 55 minutes 44 seconds*, not a date in 1970.

Phase 04 originally mirrored that string verbatim. That is wrong for an
analytics system: ``SUM``, ``AVG``, comparison and timestamp arithmetic all
need a duration type, and a text column silently gives lexical ordering
instead. The column becomes ``INTERVAL`` and existing values are decoded.

The conversion is lossless and second-exact::

    '1970-01-08 06:55:44'::timestamp - TIMESTAMP '1970-01-01 00:00:00'
    = 7 days 06:55:44

``timestamp without time zone`` appears only as the intermediate parse. The
encoded value has no timezone meaning, so attaching one would be wrong.

A non-empty value that cannot be decoded aborts the migration rather than
being coerced to zero or dropped: a duration that silently becomes 0 would
corrupt every average computed from it.

Revision ID: 0006_calendar_duration_interval
Revises: 0005_sync_run_parent_link
Create Date: 2026-08-19

"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0006_calendar_duration_interval"
down_revision: str | None = "0005_sync_run_parent_link"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

TABLE = "change_request"
COLUMN = "calendar_duration"

#: The instant a glide_duration is measured from.
DURATION_EPOCH = "1970-01-01 00:00:00"

#: Matches the exact wire form. Anything else is not a decodable duration.
WIRE_PATTERN = r"^\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2}$"


def _abort_on_undecodable_values(connection: sa.Connection) -> None:
    """Refuse to proceed if any stored value is not a decodable duration."""
    offenders = connection.execute(
        sa.text(
            f"SELECT count(*) FROM {TABLE} "  # noqa: S608 - fixed identifiers
            f"WHERE {COLUMN} IS NOT NULL AND btrim({COLUMN}) <> '' "
            f"AND btrim({COLUMN}) !~ :pattern"
        ),
        {"pattern": WIRE_PATTERN},
    ).scalar_one()
    if offenders:
        raise RuntimeError(
            f"{TABLE}.{COLUMN}: {offenders} row(s) hold a value that is not a "
            "decodable ServiceNow duration. Inspect them before migrating; "
            "they are not converted to zero and are not discarded."
        )


def upgrade() -> None:
    connection = op.get_bind()
    _abort_on_undecodable_values(connection)

    # Empty strings mean "unset" in ServiceNow and must become NULL, not
    # zero: an unknown duration is not a duration of zero.
    connection.execute(
        sa.text(
            f"UPDATE {TABLE} SET {COLUMN} = NULL "  # noqa: S608 - fixed identifiers
            f"WHERE {COLUMN} IS NOT NULL AND btrim({COLUMN}) = ''"
        )
    )

    op.alter_column(
        TABLE,
        COLUMN,
        existing_type=sa.String(length=40),
        type_=sa.Interval(),
        existing_nullable=True,
        postgresql_using=(
            f"CASE WHEN {COLUMN} IS NULL THEN NULL "
            f"ELSE btrim({COLUMN})::timestamp - TIMESTAMP '{DURATION_EPOCH}' END"
        ),
    )


def downgrade() -> None:
    """Re-encode the interval back into its ServiceNow wire form."""
    op.alter_column(
        TABLE,
        COLUMN,
        existing_type=sa.Interval(),
        type_=sa.String(length=40),
        existing_nullable=True,
        postgresql_using=(
            f"CASE WHEN {COLUMN} IS NULL THEN NULL "
            f"ELSE to_char(TIMESTAMP '{DURATION_EPOCH}' + {COLUMN}, "
            "'YYYY-MM-DD HH24:MI:SS') END"
        ),
    )
