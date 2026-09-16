"""Compact WhatsApp identity, a global ingestion watermark, and batch provenance.

The architecture this replaces was built for repeated *full* exports: every
upload re-imported every historical message, wrote an occurrence row for each of
them, and identified messages by a 64-character SHA-256 hex string. At the
million-message scale CloudVision is now designed for, a single upload of an
export containing 1,000,000 old and 700 new messages produced 1,000,000
redundant provenance rows and re-fingerprinted 1,000,000 unchanged messages.

This migration lays the schema for append-dominant ingestion.

**`source_key` replaces six things at once.**

    source_key = (epoch_seconds << 20) | ordinal_within_second

* it is the message's *identity*, replacing `fingerprint` and
  `fingerprint_version` - 8 bytes of integer instead of 64 bytes of hex, which
  at a million rows is 8 MB instead of 64 MB before indexes;
* it carries the message's *time*, replacing `message_timestamp` - the parser
  builds `datetime(y, m, d, h, m, s)` and never constructs a microsecond, so
  second resolution is lossless by construction. Verified on the live corpus:
  zero rows carry a fractional second;
* it carries *source order within a second*, which is what makes the ingestion
  watermark exact. A timestamp-only watermark cannot separate two messages
  written in the same second, so `timestamp > watermark` silently drops the
  second of them;
* and because it is ordered, it is directly comparable - the watermark is one
  integer, not a row per message.

**Dropped columns.** `sender_normalized` and `normalized_text` duplicated
`sender_raw` and `message_text`; normalisation is now computed at comparison
time. `kind` stored the string `authored` a million times over, because noise is
filtered *before* canonical persistence and nothing else is ever stored.
`edited` stored `false` a million times for a fact nothing read.

**Nothing is destroyed before its replacement is proven.** The order here is
add, backfill, validate, constrain, and only then drop - so an upgrade that
fails part-way leaves a database that still has everything it started with.

Revision ID: 0027_whatsapp_source_key
Revises: 0026_whatsapp_message_columns
Create Date: 2026-09-15

"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0027_whatsapp_source_key"
down_revision: str | None = "0026_whatsapp_message_columns"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

#: Must match `app.services.whatsapp.source_key.ORDINAL_BITS`. Declared here
#: rather than imported: a migration has to keep describing the schema it wrote
#: even if the application constant is changed later.
ORDINAL_BITS = 20


def upgrade() -> None:
    # --- 1. the compact identity, added empty ------------------------------
    op.add_column(
        "whatsapp_messages",
        sa.Column("source_key", sa.BigInteger(), nullable=True),
    )

    # --- 2. backfill it from what is already stored ------------------------
    #
    # The ordinal is assigned by source order *within each second*. Source order
    # is the earliest occurrence index the message was ever seen at; `id` breaks
    # a tie deterministically, so re-running this produces identical keys.
    op.execute(
        sa.text(
            f"""
            WITH ordered AS (
                SELECT
                    m.id,
                    floor(extract(epoch FROM m.message_timestamp))::bigint AS seconds,
                    row_number() OVER (
                        PARTITION BY floor(extract(epoch FROM m.message_timestamp))::bigint
                        ORDER BY COALESCE(o.first_index, 0), m.id
                    ) - 1 AS ordinal
                FROM whatsapp_messages m
                LEFT JOIN (
                    SELECT whatsapp_message_id, MIN(source_message_index) AS first_index
                    FROM whatsapp_message_occurrences
                    GROUP BY whatsapp_message_id
                ) o ON o.whatsapp_message_id = m.id
                WHERE m.message_timestamp IS NOT NULL
            )
            UPDATE whatsapp_messages m
            SET source_key = (ordered.seconds << {ORDINAL_BITS}) | ordered.ordinal
            FROM ordered
            WHERE m.id = ordered.id
            """
        )
    )

    # --- 3. validate before constraining -----------------------------------
    #
    # A row with no timestamp cannot be given a key, and a duplicate key would
    # mean two messages claiming one identity. Both are refused loudly here
    # rather than surfacing later as a failed index build or a silent collision.
    connection = op.get_bind()

    unkeyed = connection.execute(
        sa.text("SELECT count(*) FROM whatsapp_messages WHERE source_key IS NULL")
    ).scalar_one()
    if unkeyed:
        raise RuntimeError(
            f"{unkeyed} whatsapp_messages row(s) have no message_timestamp and cannot be "
            "given a source_key. Resolve them before upgrading; dropping the timestamp "
            "would lose them permanently."
        )

    collisions = connection.execute(
        sa.text(
            "SELECT count(*) FROM (SELECT source_key FROM whatsapp_messages "
            "GROUP BY source_key HAVING count(*) > 1) t"
        )
    ).scalar_one()
    if collisions:
        raise RuntimeError(
            f"{collisions} source_key collision(s) after backfill. Two messages cannot "
            "share one identity; investigate before upgrading."
        )

    op.alter_column("whatsapp_messages", "source_key", nullable=False)
    op.create_unique_constraint(
        "uq_whatsapp_messages_source_key", "whatsapp_messages", ["source_key"]
    )
    # The watermark scan (`source_key > :watermark`) and every chronological
    # read use this. It replaces the timestamp index being dropped below.
    op.create_index(
        "ix_whatsapp_messages_source_key", "whatsapp_messages", ["source_key"]
    )

    # --- 4. batch provenance, one row per ingestion ------------------------
    #
    # Replaces one occurrence row per historical message per export. An upload
    # that carries a million unchanged messages now records *one* row here.
    op.create_table(
        "whatsapp_ingest_batches",
        sa.Column("id", sa.BigInteger(), autoincrement=True, nullable=False),
        sa.Column("status", sa.String(length=32), nullable=False),
        sa.Column("started_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.Column("finished_at", sa.DateTime(timezone=True), nullable=True),
        # The boundary this batch moved, so a batch is auditable without
        # re-reading the export it came from.
        sa.Column("watermark_before", sa.BigInteger(), nullable=True),
        sa.Column("watermark_after", sa.BigInteger(), nullable=True),
        sa.Column("messages_inserted", sa.Integer(), nullable=False, server_default=sa.text("0")),
        sa.Column("messages_skipped_historical", sa.BigInteger(), nullable=False, server_default=sa.text("0")),
        # Compact source provenance: enough to identify the export, never its
        # contents.
        sa.Column("source_file_name", sa.String(length=255), nullable=True),
        sa.Column("source_file_size", sa.BigInteger(), nullable=True),
        sa.Column("source_sha256", sa.String(length=64), nullable=True),
        sa.Column("failure_reason", sa.Text(), nullable=True),
        sa.PrimaryKeyConstraint("id", name="pk_whatsapp_ingest_batches"),
    )
    op.create_index(
        "ix_whatsapp_ingest_batches_status", "whatsapp_ingest_batches", ["status"]
    )

    # Which batch introduced a message. Nullable because every row that exists
    # today predates batches; historical provenance stays in the occurrence
    # table, which this migration deliberately does not delete.
    op.add_column(
        "whatsapp_messages",
        sa.Column("ingest_batch_id", sa.BigInteger(), nullable=True),
    )
    op.create_foreign_key(
        "fk_whatsapp_messages_ingest_batch",
        "whatsapp_messages",
        "whatsapp_ingest_batches",
        ["ingest_batch_id"],
        ["id"],
        ondelete="SET NULL",
    )

    # --- 5. the global ingestion watermark ---------------------------------
    #
    # Pipeline state, not a message column: one row, not one per message. The
    # same shape as ServiceNow's `sync_state`, for the same reason.
    op.create_table(
        "whatsapp_sync_state",
        sa.Column("id", sa.BigInteger(), autoincrement=True, nullable=False),
        # One logical monitored stream. Named rather than implicit so a second
        # source could exist later without a schema change.
        sa.Column("stream_name", sa.String(length=64), nullable=False),
        # The highest source_key whose database publication has committed.
        sa.Column("last_source_key", sa.BigInteger(), nullable=True),
        # The highest source_key whose *search* publication has been
        # acknowledged. Deliberately separate: a committed database batch whose
        # indexing failed must leave owed work behind rather than roll back.
        sa.Column("search_acked_source_key", sa.BigInteger(), nullable=True),
        sa.Column("last_batch_id", sa.BigInteger(), nullable=True),
        # The interpretation the watermark was produced under. A change here
        # means the stored boundary was computed by different rules.
        sa.Column("semantics", sa.String(length=255), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.PrimaryKeyConstraint("id", name="pk_whatsapp_sync_state"),
        sa.UniqueConstraint("stream_name", name="uq_whatsapp_sync_state_stream"),
        sa.ForeignKeyConstraint(
            ["last_batch_id"],
            ["whatsapp_ingest_batches.id"],
            name="fk_whatsapp_sync_state_batch",
            ondelete="SET NULL",
        ),
    )

    # Seed the watermark from what is already published, so the first upload
    # after this migration is incremental rather than re-importing everything.
    op.execute(
        sa.text(
            """
            INSERT INTO whatsapp_sync_state (stream_name, last_source_key, search_acked_source_key)
            SELECT 'default', MAX(source_key), MAX(source_key)
            FROM whatsapp_messages
            """
        )
    )

    # --- 6. only now, remove what has been replaced ------------------------
    op.drop_index("ix_whatsapp_messages_message_timestamp", table_name="whatsapp_messages")
    op.drop_index("ix_whatsapp_messages_sender_normalized", table_name="whatsapp_messages")
    op.drop_constraint("uq_whatsapp_messages_fingerprint", "whatsapp_messages", type_="unique")
    op.drop_constraint("kind_allowed", "whatsapp_messages", type_="check")

    for column in (
        "message_timestamp",
        "sender_normalized",
        "normalized_text",
        "kind",
        "fingerprint",
        "fingerprint_version",
        "edited",
    ):
        op.drop_column("whatsapp_messages", column)


def downgrade() -> None:
    """Rebuild what the upgrade removed, as far as the data allows.

    Three of the seven come back exactly:

    * `message_timestamp` is the key's high bits;
    * `kind` is `SYSTEM if sender_raw IS NULL else AUTHORED`, which is the
      parser's own definition of it and the reason it was safe to drop;
    * `sender_normalized` and `normalized_text` are recomputed by the same rule
      the normaliser applies.

    `fingerprint` is *not* recoverable. The SHA-256 was computed from normalised
    content under a specific scheme, and inventing a different value under the
    same column name would be worse than an honest placeholder - so the column
    is rebuilt and filled with the source key's text form, which is unique and
    stable but is explicitly not the old hash.

    `edited` comes back as `false` for every row. That is what it held for every
    row in the live corpus, so nothing measurable is lost, but a corpus where it
    had been true could not be restored from this direction.
    """
    op.add_column(
        "whatsapp_messages", sa.Column("message_timestamp", sa.DateTime(timezone=True), nullable=True)
    )
    op.add_column("whatsapp_messages", sa.Column("sender_normalized", sa.Text(), nullable=True))
    op.add_column("whatsapp_messages", sa.Column("normalized_text", sa.Text(), nullable=True))
    op.add_column(
        "whatsapp_messages",
        sa.Column("kind", sa.String(length=16), nullable=False, server_default="authored"),
    )
    op.add_column("whatsapp_messages", sa.Column("fingerprint", sa.String(length=128), nullable=True))
    op.add_column(
        "whatsapp_messages", sa.Column("fingerprint_version", sa.String(length=64), nullable=True)
    )
    op.add_column(
        "whatsapp_messages",
        sa.Column("edited", sa.Boolean(), nullable=False, server_default=sa.text("false")),
    )

    op.execute(
        sa.text(
            f"""
            UPDATE whatsapp_messages
            SET message_timestamp = to_timestamp(source_key >> {ORDINAL_BITS}),
                kind = CASE WHEN sender_raw IS NULL THEN 'system' ELSE 'authored' END,
                sender_normalized = nullif(
                    lower(regexp_replace(coalesce(sender_raw, ''), '\\s+', ' ', 'g')), ''
                ),
                normalized_text   = lower(regexp_replace(message_text, '\\s+', ' ', 'g')),
                fingerprint       = 'sourcekey:' || source_key::text,
                fingerprint_version = 'downgraded-from-0027'
            """
        )
    )

    op.alter_column("whatsapp_messages", "fingerprint", nullable=False)
    op.create_unique_constraint(
        "uq_whatsapp_messages_fingerprint", "whatsapp_messages", ["fingerprint"]
    )
    op.create_check_constraint(
        "kind_allowed", "whatsapp_messages", "kind IN ('authored', 'system')"
    )
    op.create_index(
        "ix_whatsapp_messages_message_timestamp", "whatsapp_messages", ["message_timestamp"]
    )
    op.create_index(
        "ix_whatsapp_messages_sender_normalized", "whatsapp_messages", ["sender_normalized"]
    )

    op.drop_table("whatsapp_sync_state")
    op.drop_constraint("fk_whatsapp_messages_ingest_batch", "whatsapp_messages", type_="foreignkey")
    op.drop_column("whatsapp_messages", "ingest_batch_id")
    op.drop_index("ix_whatsapp_ingest_batches_status", table_name="whatsapp_ingest_batches")
    op.drop_table("whatsapp_ingest_batches")

    op.drop_index("ix_whatsapp_messages_source_key", table_name="whatsapp_messages")
    op.drop_constraint("uq_whatsapp_messages_source_key", "whatsapp_messages", type_="unique")
    op.drop_column("whatsapp_messages", "source_key")
