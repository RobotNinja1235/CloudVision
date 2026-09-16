"""Separate the published projection from the latest successful ingestion.

An independent review reproduced this against PostgreSQL directly: with one
accepted projection visible, a *successful* ingestion whose grouping then failed
took the Big Project page from one message to zero. Nothing was wrong with the
old projection; it simply stopped being selected, because every current reader
resolved "the projection" as *the most recently finished successful import* and
a brand-new import that had not been grouped yet is exactly that.

A successful ingestion is not a publication. It is a claim that some bytes were
read and stored. What a reader must see is the last projection that was actually
*built*, and it must keep seeing it until a replacement has been built
successfully.

So this migration introduces the third boundary the pipeline was missing. There
are now three, and they are monotonic and ordered:

    last_source_key        ingested   - bytes are stored
    published_source_key   projected  - groups exist and are current
    search_acked_source_key indexed   - the search index has caught up

with the invariant ``acked <= published <= last``. Every stage of the pipeline
is then readable from durable state without any flag to get out of step: a crash
after ingestion leaves ``published < last`` and the projection is owed; a crash
after projection leaves ``acked < published`` and the index is owed. Neither can
be mistaken for the other, and the second can never run ahead of the first.

**Group identity stops being import-scoped.** `conversation_groups` identified a
conversation by ``(source_import_id, algorithm_version, gap, start_index)``,
where ``start_index`` is a position *within one import*. Under incremental
ingestion an import is the new messages only, so both halves move on every
upload: a conversation that nobody touched acquired a new identity every time a
successor export arrived, and the search documents derived from it were retired
and rebuilt for no reason. `start_source_key` replaces the position - it is the
``source_key`` of the conversation's first message, which is a global, ordered,
content-derived fact. A conversation nothing changed keeps its identity for
ever; one that gains messages at its end keeps it too, and only its end moves.

`source_import_id` stays on the row. It is still true and still useful - it says
which run last wrote this group - but it is provenance now, not authority, and
nothing selects by it.

**Redundant copies of one conversation are collapsed.** The import-scoped
identity did not merely label a group by the run that wrote it - it allowed the
same conversation to exist once per import. The live database this was first run
against held four rows for one conversation, 22/24/24/26 members, one per
upload. That is the accumulation the old model produced, and it is why an
independent review found the projection growing a full copy of the corpus per
upload. The most complete copy survives and the rest go; the messages themselves
are in `whatsapp_messages` and are never touched.

**What is seeded, and how honestly.** `published_source_key` is set to the
highest `source_key` the *surviving* groups actually cover, not to the ingestion
watermark: the claim being recorded is "this much has been projected", and
reading it off the projection itself is the only way to make that claim true. A
deployment with no groups gets NULL, which reads as "nothing is published yet"
and is correct.

`search_acked_source_key` is then clamped down to `published_source_key` where
it exceeds it. That is not tidying: an acknowledgement above the published
projection is precisely the defect the review found, and carrying one forward
would let this migration launder it. Clamping means the next cycle discovers the
index is owed and refreshes it, which is the truthful outcome.

Revision ID: 0029_publication_authority
Revises: 0028_monitor_signature
Create Date: 2026-09-16

"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0029_publication_authority"
down_revision: str | None = "0028_monitor_signature"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

GROUPING_VERSION = "whatsapp-conversation-v1"


def upgrade() -> None:
    # --- the published boundary --------------------------------------------
    op.add_column(
        "whatsapp_sync_state",
        sa.Column("published_source_key", sa.BigInteger(), nullable=True),
    )
    op.add_column(
        "whatsapp_sync_state",
        sa.Column("published_at", sa.DateTime(timezone=True), nullable=True),
    )

    # --- stable, content-derived group identity ----------------------------
    op.add_column(
        "conversation_groups",
        sa.Column("start_source_key", sa.BigInteger(), nullable=True),
    )

    # Backfill from what the groups actually contain. Source order is
    # non-decreasing, so the first message of a conversation is the one with the
    # smallest key in it.
    op.execute(
        sa.text(
            """
            UPDATE conversation_groups AS g
               SET start_source_key = sub.start_key
              FROM (
                    SELECT gm.conversation_group_id AS group_id,
                           MIN(m.source_key)        AS start_key
                      FROM conversation_group_messages AS gm
                      JOIN whatsapp_messages AS m ON m.id = gm.whatsapp_message_id
                     GROUP BY gm.conversation_group_id
                   ) AS sub
             WHERE g.id = sub.group_id
            """
        )
    )

    # --- collapse the copies the old identity accumulated -------------------
    #
    # The import-scoped identity did not only *label* groups by run - it let the
    # same conversation exist once per import. On the live database this
    # migration was first run against, one conversation had four rows: the same
    # first message, 22 then 24 then 24 then 26 members, one per upload. They
    # are not four conversations; they are one conversation recorded four times,
    # each a fuller copy of the last. The unique index below refuses them, and
    # rightly - so they are collapsed here rather than the migration failing on
    # every real deployment.
    #
    # The survivor is the **most complete** copy, ties broken by the most recent
    # run. Nothing is lost: a shorter copy's messages are a prefix of the longer
    # one's, and the messages themselves live in `whatsapp_messages` and are
    # untouched. Memberships of the deleted rows go by cascade.
    #
    # Search documents that referenced a deleted group are retired and rebuilt
    # by reverse reconciliation on the next cycle, which is the ordinary
    # response to a group id changing and is why that machinery exists.
    op.execute(
        sa.text(
            """
            WITH keyed AS (
                SELECT g.id,
                       g.algorithm_version,
                       g.effective_gap_seconds,
                       MIN(m.source_key) AS start_key,
                       COUNT(*)          AS members
                  FROM conversation_groups AS g
                  JOIN conversation_group_messages AS gm
                    ON gm.conversation_group_id = g.id
                  JOIN whatsapp_messages AS m
                    ON m.id = gm.whatsapp_message_id
                 GROUP BY g.id, g.algorithm_version, g.effective_gap_seconds
            ),
            ranked AS (
                SELECT id,
                       ROW_NUMBER() OVER (
                           PARTITION BY algorithm_version, effective_gap_seconds, start_key
                               ORDER BY members DESC, id DESC
                       ) AS copy_rank
                  FROM keyed
            )
            DELETE FROM conversation_groups
             WHERE id IN (SELECT id FROM ranked WHERE copy_rank > 1)
            """
        )
    )

    # The readable key stored beside the columns has to say the same thing they
    # do. A surviving group still carries `import=5|…|start=0`, which is the
    # identity that was just abolished; the code now computes
    # `whatsapp-conversation-v1|gap=1800|start_key=…`, and leaving the two
    # disagreeing would mean a group whose stored key no longer matches its own
    # identity - for ever, because an append extends a group in place and never
    # rewrites its metadata.
    #
    # **This re-identifies the WhatsApp search documents once.** Their
    # `source_identity` is the old key, so reverse reconciliation retires them
    # and the next build indexes the conversations under the new one. That is a
    # single deliberate cost at a scheme change, not the per-upload churn this
    # phase exists to remove, and it is what the reconciliation machinery is
    # for.
    op.execute(
        sa.text(
            """
            UPDATE conversation_groups
               SET metadata = jsonb_set(
                       COALESCE(metadata, '{}'::jsonb),
                       '{conversation_key}',
                       to_jsonb(
                           algorithm_version || '|gap=' ||
                           effective_gap_seconds::text || '|start_key=' ||
                           start_source_key::text
                       )
                   )
             WHERE start_source_key IS NOT NULL
               AND algorithm_version IS NOT NULL
               AND effective_gap_seconds IS NOT NULL
            """
        )
    )

    op.create_index(
        "ix_conversation_groups_start_source_key",
        "conversation_groups",
        ["start_source_key"],
    )
    # The new identity. Partial, so a group that predates the backfill - or a
    # future grouping that is not derived from the canonical stream - is not
    # forced into this shape.
    op.create_index(
        "uq_conversation_groups_identity",
        "conversation_groups",
        ["algorithm_version", "effective_gap_seconds", "start_source_key"],
        unique=True,
        postgresql_where=sa.text("start_source_key IS NOT NULL"),
    )

    # The import-scoped identity goes. Keeping it would forbid exactly the
    # behaviour this change exists to allow: the same conversation being updated
    # in place by a later run instead of being recreated under a new import.
    op.drop_index("uq_conversation_groups_scope", table_name="conversation_groups")

    # --- seed the published boundary from the existing projection ----------
    op.execute(
        sa.text(
            """
            UPDATE whatsapp_sync_state AS s
               SET published_source_key = sub.published,
                   published_at = NOW()
              FROM (
                    SELECT MAX(m.source_key) AS published
                      FROM conversation_groups AS g
                      JOIN conversation_group_messages AS gm
                        ON gm.conversation_group_id = g.id
                      JOIN whatsapp_messages AS m
                        ON m.id = gm.whatsapp_message_id
                     WHERE g.algorithm_version = :grouping
                   ) AS sub
             WHERE sub.published IS NOT NULL
            """
        ).bindparams(grouping=GROUPING_VERSION)
    )

    # An acknowledgement above the published projection is the defect, not a
    # state to preserve.
    op.execute(
        sa.text(
            """
            UPDATE whatsapp_sync_state
               SET search_acked_source_key = published_source_key
             WHERE published_source_key IS NOT NULL
               AND search_acked_source_key IS NOT NULL
               AND search_acked_source_key > published_source_key
            """
        )
    )


def downgrade() -> None:
    # The import-scoped identity comes back exactly as it was. Any group whose
    # `source_import_id` is NULL was outside that index's partial predicate
    # before and is outside it again.
    op.create_index(
        "uq_conversation_groups_scope",
        "conversation_groups",
        [
            "source_import_id",
            "algorithm_version",
            "effective_gap_seconds",
            "start_source_message_index",
        ],
        unique=True,
        postgresql_where=sa.text("source_import_id IS NOT NULL"),
    )
    op.drop_index("uq_conversation_groups_identity", table_name="conversation_groups")
    op.drop_index("ix_conversation_groups_start_source_key", table_name="conversation_groups")
    op.drop_column("conversation_groups", "start_source_key")

    # The published boundary is dropped, which is a real loss of information:
    # a downgraded deployment cannot tell "ingested" from "projected" any more
    # and falls back to treating the newest successful import as the
    # projection. That is the behaviour it had before, restored honestly.
    op.drop_column("whatsapp_sync_state", "published_at")
    op.drop_column("whatsapp_sync_state", "published_source_key")
