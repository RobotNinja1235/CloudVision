"""Remember what the scheduler knows about the watched export.

One new table. Nothing existing is dropped, narrowed or rewritten.

**What it enables.** Until now an export was imported because an operator ran a
command. Phase 17.1 lets the ordinary ten-minute scheduler notice that the same
``_chat.txt`` has been replaced in place - the owner's actual workflow, which
produces no new filename to notice.

Doing that safely needs durable state, because every cheap way of detecting a
change is only a hint:

* ``(mtime_ns, size)`` is what a filesystem answers without reading the file. A
  changed signature is a reason to hash. An unchanged one is **not** proof the
  bytes are unchanged - a timestamp-preserving copy of the same length looks
  identical - so ``verified_at`` bounds how long an unchanged signature is
  trusted before the file is rehashed anyway.
* ``content_hash`` is the proof, and is what the importer's own idempotence is
  keyed on.
* ``semantics`` carries the parser, fingerprint and grouping versions. The same
  bytes read under a new parser are a different import, so a semantics change
  must defeat the no-op even when the filesystem signature has not moved. This
  is the column that stops a version bump being invisible.

**The stages are separate on purpose.** ``stage`` records how far this content
actually got: imported, projected, indexed. A cycle that finds unchanged bytes
still inspects the stage, so an import that succeeded and whose projection then
failed is retried on the next cycle rather than being skipped as "nothing to
do". One boolean would have made "the file has not changed" mean "there is no
work", which is exactly how a half-published projection survives.

**Nullable almost everywhere.** A monitored path that does not exist yet is a
truthful no-input state, not an error, and it is representable: the row can name
the path and hold no signature at all.

``source_import_id`` is ``ON DELETE SET NULL`` rather than ``CASCADE``. Losing
the import row should cost the *link*, not the operator's record that this path
is being watched - and a monitor row whose import has gone is exactly the state
that should cause a fresh import rather than disappear.

**Downgrade drops the table.** Everything in it is either re-derivable from the
filesystem in one cycle (signature, hash) or already recorded in
``source_imports`` (which import, and whether it succeeded). A downgraded
deployment returns to manual imports, which is the pre-migration contract.

Revision ID: 0025_whatsapp_monitor_state
Revises: 0024_sys_user_group_mirror
Create Date: 2026-09-14

"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0025_whatsapp_monitor_state"
down_revision: str | None = "0024_sys_user_group_mirror"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

#: Kept in step with `app.models.whatsapp.MONITOR_STAGES`.
STAGES = ("imported", "projected", "indexed")


def upgrade() -> None:
    op.create_table(
        "whatsapp_monitor_state",
        sa.Column("id", sa.BigInteger(), autoincrement=True, nullable=False),
        sa.Column("monitored_path", sa.Text(), nullable=False),
        sa.Column("signature_mtime_ns", sa.BigInteger(), nullable=True),
        sa.Column("signature_size", sa.BigInteger(), nullable=True),
        sa.Column("content_hash", sa.String(length=64), nullable=True),
        sa.Column("semantics", sa.String(length=200), nullable=True),
        sa.Column("source_import_id", sa.BigInteger(), nullable=True),
        sa.Column("stage", sa.String(length=32), nullable=False),
        sa.Column("verified_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("last_outcome", sa.String(length=64), nullable=True),
        # `server_default`, matching `TimestampMixin`: the model does not send
        # these on insert, it lets the database clock set them and reads them
        # back. Declaring them NOT NULL without a default makes every insert
        # fail - which is exactly what it did until a test caught it.
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.text("now()"),
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.text("now()"),
        ),
        sa.PrimaryKeyConstraint("id", name="pk_whatsapp_monitor_state"),
        sa.UniqueConstraint("monitored_path", name="uq_whatsapp_monitor_path"),
        sa.CheckConstraint(
            "stage IN ('" + "', '".join(STAGES) + "')",
            name="monitor_stage_allowed",
        ),
        sa.ForeignKeyConstraint(
            ["source_import_id"],
            ["source_imports.id"],
            name="fk_whatsapp_monitor_state_import",
            ondelete="SET NULL",
        ),
    )


def downgrade() -> None:
    op.drop_table("whatsapp_monitor_state")
