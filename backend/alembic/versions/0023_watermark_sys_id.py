"""Give the synchronisation watermark a tie-breaker.

One nullable column. Nothing is dropped, nothing is narrowed, and no existing
value changes.

**What it fixes.** ``sync_state.last_successful_watermark`` recorded a second,
and ``sys_updated_on`` has one-second resolution and is not unique. A bulk
update stamps many rows with the same second, so a timestamp alone cannot say
which of them have been processed. The sync compensated by re-reading a
configured overlap window on every run - correct, and it re-read minutes of
history to protect against a boundary that is usually a handful of rows.

``watermark_sys_id`` completes the position: ``(sys_updated_on, sys_id)`` is a
strict total order over source rows, so the next run can ask for everything
after an exact row instead of everything after a second minus a safety margin.

**The backfill is deliberately empty.** Existing rows keep their timestamp and
get ``NULL``, which the cursor reads as "every row at this second is still
unprocessed" - so the first run after this migration re-reads that whole second
and then records an exact position.

The alternatives are both wrong. Backfilling the greatest ``sys_id`` at that
second claims rows were processed that may never have been reached, and that is
a silent skip - the one failure this column exists to prevent. Backfilling the
smallest replays the second too, but asserts a position that was never held.
``NULL`` says the true thing: the second is a boundary, not a row, and it has
not been drained.

Mirror writes are idempotent upserts keyed on ``sys_id``, so the replay costs a
page of reads and changes nothing.

**Downgrade re-enters boundary replay.** Dropping the column loses the
tie-breaker, and the timestamp left behind names a second whose members are no
longer distinguishable. That is exactly the pre-migration contract, and the
overlap window that compensated for it is still configured, so a downgraded
deployment resumes conservatively rather than believing it holds an exact
position it can no longer represent.

Revision ID: 0023_watermark_sys_id
Revises: 0022_dependency_revision_repair
Create Date: 2026-09-09

"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0023_watermark_sys_id"
down_revision: str | None = "0022_dependency_revision_repair"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column(
        "sync_state",
        # 32 characters, like every other `sys_id` in this schema. Nullable
        # because "this second has not been drained" is a state the cursor
        # must be able to hold - see the module docstring.
        sa.Column("watermark_sys_id", sa.String(length=32), nullable=True),
    )


def downgrade() -> None:
    op.drop_column("sync_state", "watermark_sys_id")
