"""Drop the monitor's filesystem signature columns.

Phase 17.1 §37 removed the `(mtime_ns, size)` fast path from the export monitor.
It let a cycle answer "unchanged" without reading the file, and it had a hole
that could not be closed, only bounded: a replacement preserving the timestamp
and happening to be the same length is indistinguishable from no change, and
timestamp-preserving copies are something real tools do deliberately. The hole
was bounded by re-hashing after six hours and on every restart.

Every cycle hashes now. The monitored export is one file read at a ten-minute
cadence, so the saving was unmeasurable and the window it left open was the one
failure this module exists to prevent - reporting `unchanged` for an export that
had in fact been replaced.

With the fast path gone the two columns record nothing and are read by nothing,
so they go too. This is **pipeline state, not data**: no message, no import and
no correlation is touched, and the rows themselves survive with their content
hash, stage and semantics intact - which is everything resumption needs.

The downgrade recreates the columns and leaves them NULL, which is the honest
restoration. A NULL signature is a state the old code already handled correctly:
`_must_hash` treated it as "cannot answer from the cheap signal" and hashed, so
a downgraded deployment re-reads the file on its next cycle and repopulates
them itself.

Revision ID: 0028_monitor_signature
Revises: 0027_whatsapp_source_key
Create Date: 2026-09-15

"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0028_monitor_signature"
down_revision: str | None = "0027_whatsapp_source_key"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.drop_column("whatsapp_monitor_state", "signature_mtime_ns")
    op.drop_column("whatsapp_monitor_state", "signature_size")


def downgrade() -> None:
    op.add_column(
        "whatsapp_monitor_state",
        sa.Column("signature_mtime_ns", sa.BigInteger(), nullable=True),
    )
    op.add_column(
        "whatsapp_monitor_state",
        sa.Column("signature_size", sa.BigInteger(), nullable=True),
    )
