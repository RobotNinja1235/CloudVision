"""Widen the change percentage columns so a legitimate overrun cannot fail

``unused_percent_actual_db`` and ``exceeded_percent_actual_db`` were created
as ``NUMERIC(7, 3)``, which caps at ``9999.999``. That is only about 100x the
planned duration, and the project explicitly refuses to cap the exceeded
percentage at all.

Ordinary operational data passes that ceiling. Measured against the Phase 06
formula::

    planned 1h,     actual 3h   ->       200.000 %   fits
    planned 15min,  actual 2d   ->    19 100.000 %   REJECTED by NUMERIC(7,3)
    planned 5min,   actual 12h  ->    14 300.000 %   REJECTED by NUMERIC(7,3)

A short planned window that genuinely overran is not exotic. PostgreSQL
raises ``numeric field overflow``, and because the timing projection runs
inside the incremental-sync page transaction, that error would abort the
page, fail the table, hold its watermark back, and then fail again on every
retry - a permanent stall caused by one arithmetically correct value.

The alternatives were both worse. Clamping to 9999.999 would silently report
a 191-fold overrun as a 100-fold one; storing NULL would throw away a real
measurement and make "unknown" ambiguous.

``NUMERIC(12, 3)`` holds up to ``999 999 999.999`` %, i.e. an actual duration
ten million times the plan. The scale stays 3, so no stored value changes and
no rounding policy moves.

Widening a NUMERIC is a metadata-only change in PostgreSQL for this
direction; no table rewrite and no value conversion occur.

The downgrade narrows back to ``NUMERIC(7, 3)`` and will legitimately fail if
any stored percentage no longer fits. That is intended: silently discarding a
measured value to make a downgrade succeed would be the same bug this
migration exists to remove.

Revision ID: 0007_widen_percent_columns
Revises: 0006_calendar_duration_interval
Create Date: 2026-08-20

"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0007_widen_percent_columns"
down_revision: str | None = "0006_calendar_duration_interval"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

TABLE = "change_request"
COLUMNS = ("unused_percent_actual_db", "exceeded_percent_actual_db")

WIDE = sa.Numeric(12, 3)
NARROW = sa.Numeric(7, 3)


def upgrade() -> None:
    for column in COLUMNS:
        op.alter_column(
            TABLE,
            column,
            existing_type=NARROW,
            type_=WIDE,
            existing_nullable=True,
        )


def downgrade() -> None:
    # Fails loudly if a stored value needs the extra width. See the module
    # docstring: that failure is the correct outcome, not a defect.
    for column in COLUMNS:
        op.alter_column(
            TABLE,
            column,
            existing_type=WIDE,
            type_=NARROW,
            existing_nullable=True,
        )
