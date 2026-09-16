"""Repair the projection membership 0029 dropped, and tell the truth about the index.

0029 did two necessary things and one damaging one.

**What it got right.** Group identity had to stop being import-scoped, and the
copies the old identity had accumulated - the same conversation stored once per
upload - had to be collapsed into one row before a unique identity could exist.

**What it got wrong.** It kept the *largest* copy and deleted the rest, on the
stated assumption that "a shorter copy's messages are a prefix of the longer
one's". On the live database that assumption was false. The four copies were
22, 24, 24 and 26 members, and they were **overlapping but not nested**: the two
smaller ones contained two messages the largest one did not, because those
messages were edited in a later export and the later export's grouping recorded
the edited editions instead. Keeping the largest copy therefore deleted two
canonical messages from the projection. They are still in `whatsapp_messages` -
nothing was lost from the corpus - but no published group contained them, so
every reader that resolves the published projection stopped showing them.

"Keep the biggest" cannot be repaired by choosing a different copy: the copies
are gone, and no choice among them was right in the first place. What this
migration does instead is reconstruct membership from the authority that
outlived them. Under the boundary model the projection is not a snapshot of one
import - it is the canonical stream up to `published_source_key` - so the rule
is exact and checkable:

    every canonical message at or below the published boundary belongs to
    exactly one published group

Each group owns the span from its own `start_source_key` up to the next group's,
the first group's span extending down without limit, and an unattached canonical
message inside a span joins that span's group. Positions are renumbered in
source order so the conversation reads in the order it happened, and the group's
instants are recomputed from the keys of the messages it now holds.

**The grouping rule is verified, not assumed.** A message is only ever placed
where the gap rule already puts its neighbours, so after the repair every
adjacency this migration created is checked against the group's own
`effective_gap_seconds`. A placement that would exceed it is not a repair, it is
a different conversation, and the migration refuses rather than writing a
projection the grouping algorithm would never have produced.

**The search acknowledgement is corrected too.** 0029 rewrote every group's
`conversation_key` to the new identity, which is what makes an unchanged
conversation keep its search document across uploads - but the documents already
in the index carry the *old* import-scoped identities, and nothing lowered the
acknowledgement to say so. The result was a watermark reporting an index level
with the projection while not one current conversation was retrievable under an
identity the projection still uses. So where that transition is unfinished - or
where this migration changed what a group contains - the acknowledgement is
cleared. It is not a rebuild: the next cycle's forward pass materialises only the
conversations that owe work, and its reverse pass retires the stale identities.
ServiceNow and the knowledge corpora are not touched.

Revision ID: 0030_repair_published_projection
Revises: 0029_publication_authority
Create Date: 2026-09-16

"""

from __future__ import annotations

from collections.abc import Sequence
from typing import Any

import sqlalchemy as sa
from alembic import op

revision: str = "0030_repair_published_projection"
down_revision: str | None = "0029_publication_authority"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

GROUPING_VERSION = "whatsapp-conversation-v1"
DEFAULT_GAP_SECONDS = 1800
#: The lowest value a ``source_key`` can take, used to extend the first group's
#: span downwards so a message before it is still attached rather than orphaned.
FLOOR = -(2**63)


#: Canonical messages inside the published boundary that no published group
#: holds, each paired with the group whose span contains it.
#:
#: The span of a group runs from its own ``start_source_key`` to the next
#: group's, so the spans tile the whole stream without overlap. ``LAG`` is what
#: identifies the first group: it alone has nothing before it, and its span is
#: opened downwards so that a message ingested before the projection's first
#: conversation has somewhere to belong.
ORPHAN_ASSIGNMENTS = sa.text(
    """
    WITH spans AS (
        SELECT g.id,
               g.start_source_key,
               COALESCE(g.effective_gap_seconds, :default_gap) AS gap_seconds,
               CASE
                   WHEN LAG(g.start_source_key) OVER w IS NULL THEN :floor
                   ELSE g.start_source_key
               END AS lower_key,
               LEAD(g.start_source_key) OVER w AS next_start
          FROM conversation_groups AS g
         WHERE g.algorithm_version = :grouping
           AND g.start_source_key IS NOT NULL
        WINDOW w AS (ORDER BY g.start_source_key)
    ),
    boundary AS (
        SELECT MAX(published_source_key) AS published FROM whatsapp_sync_state
    ),
    orphans AS (
        SELECT m.id AS message_id, m.source_key
          FROM whatsapp_messages AS m, boundary AS b
         WHERE b.published IS NOT NULL
           AND m.source_key <= b.published
           AND NOT EXISTS (
                   SELECT 1
                     FROM conversation_group_messages AS gm
                     JOIN conversation_groups AS held
                       ON held.id = gm.conversation_group_id
                    WHERE gm.whatsapp_message_id = m.id
                      AND held.algorithm_version = :grouping
                      AND held.start_source_key IS NOT NULL
               )
    )
    SELECT o.message_id,
           o.source_key,
           s.id AS group_id,
           (
               SELECT occ.id
                 FROM whatsapp_message_occurrences AS occ
                WHERE occ.whatsapp_message_id = o.message_id
                ORDER BY occ.id DESC
                LIMIT 1
           ) AS occurrence_id
      FROM orphans AS o
      JOIN spans AS s
        ON o.source_key >= s.lower_key
       AND (s.next_start IS NULL OR o.source_key < s.next_start)
     ORDER BY o.source_key
    """
)

INSERT_MEMBERSHIP = sa.text(
    """
    INSERT INTO conversation_group_messages
                (conversation_group_id, whatsapp_message_id,
                 whatsapp_message_occurrence_id, position)
         VALUES (:group_id, :message_id, :occurrence_id, NULL)
    """
)

#: Renumber a repaired group in source order.
#:
#: A repair inserts into the middle of a conversation, so the dense 0..n-1
#: numbering an append maintains no longer holds. Every reader that shows a
#: conversation orders by this column, and a message restored to the projection
#: but printed at the end of it would read as a different afternoon.
RENUMBER = sa.text(
    """
    WITH ordered AS (
        SELECT gm.id,
               ROW_NUMBER() OVER (ORDER BY m.source_key, gm.id) - 1 AS ordinal
          FROM conversation_group_messages AS gm
          JOIN whatsapp_messages AS m ON m.id = gm.whatsapp_message_id
         WHERE gm.conversation_group_id = :group_id
    )
    UPDATE conversation_group_messages AS gm
       SET position = ordered.ordinal
      FROM ordered
     WHERE ordered.id = gm.id
    """
)

#: The group's own facts, recomputed from what it now holds.
#:
#: The instants are derived rather than stored: a `source_key` is
#: ``(epoch_seconds << 20) | ordinal``, so the second a message happened is the
#: key shifted back. `end_source_message_index` advances by the number of
#: members added, which is the arithmetic an append already performs on it - it
#: is a run-local counter, not a global position, and is left saying what it has
#: always said.
REBOUND = sa.text(
    """
    UPDATE conversation_groups AS g
       SET started_at = bounds.started,
           ended_at = bounds.ended,
           end_source_message_index = COALESCE(g.end_source_message_index, 0) + :added,
           updated_at = NOW()
      FROM (
            SELECT to_timestamp(MIN(m.source_key) >> 20) AS started,
                   to_timestamp(MAX(m.source_key) >> 20) AS ended
              FROM conversation_group_messages AS gm
              JOIN whatsapp_messages AS m ON m.id = gm.whatsapp_message_id
             WHERE gm.conversation_group_id = :group_id
           ) AS bounds
     WHERE g.id = :group_id
    """
)

#: Adjacencies this repair created that the grouping rule would have split.
#:
#: Only pairs involving a restored message are examined. A group that already
#: violated its own gap before this migration ran is a pre-existing condition
#: and not something to refuse an unrelated repair over.
GAP_VIOLATIONS = sa.text(
    """
    WITH members AS (
        SELECT gm.conversation_group_id AS group_id,
               gm.whatsapp_message_id AS message_id,
               (m.source_key >> 20) AS second,
               LAG(gm.whatsapp_message_id) OVER w AS previous_message_id,
               LAG(m.source_key >> 20) OVER w AS previous_second
          FROM conversation_group_messages AS gm
          JOIN whatsapp_messages AS m ON m.id = gm.whatsapp_message_id
         WHERE gm.conversation_group_id = ANY(:group_ids)
        WINDOW w AS (
            PARTITION BY gm.conversation_group_id ORDER BY m.source_key, gm.id
        )
    )
    SELECT members.group_id,
           members.message_id,
           members.second - members.previous_second AS gap
      FROM members
      JOIN conversation_groups AS g ON g.id = members.group_id
     WHERE members.previous_second IS NOT NULL
       AND (members.message_id = ANY(:restored)
            OR members.previous_message_id = ANY(:restored))
       AND (members.second - members.previous_second)
           > COALESCE(g.effective_gap_seconds, :default_gap)
    """
)

#: Whether the WhatsApp half of the search index still owes the 0029 transition.
#:
#: Two ways it can: a conversation answering queries under an identity the
#: projection no longer uses, or a published conversation with no current
#: representation at all. Both are asked against the generation that is actually
#: answering, and neither fires on a deployment that has never built an index -
#: there is no acknowledgement to correct there.
SEARCH_TRANSITION_OWED = sa.text(
    """
    WITH active AS (
        SELECT id
          FROM search_index_generations
         WHERE status = 'active'
         ORDER BY id DESC
         LIMIT 1
    ),
    live_keys AS (
        SELECT g.metadata->>'conversation_key' AS conversation_key
          FROM conversation_groups AS g
         WHERE g.algorithm_version = :grouping
           AND g.start_source_key IS NOT NULL
           AND g.metadata->>'conversation_key' IS NOT NULL
    )
    SELECT EXISTS (SELECT 1 FROM active) AND (
        EXISTS (
            SELECT 1
              FROM search_documents AS d, active
             WHERE d.generation_id = active.id
               AND d.source_kind = 'whatsapp'
               AND d.status = 'current'
               AND d.source_identity NOT IN (SELECT conversation_key FROM live_keys)
        )
        OR EXISTS (
            SELECT 1
              FROM live_keys, active
             WHERE NOT EXISTS (
                       SELECT 1
                         FROM search_documents AS d
                        WHERE d.generation_id = active.id
                          AND d.source_kind = 'whatsapp'
                          AND d.status = 'current'
                          AND d.source_identity = live_keys.conversation_key
                   )
        )
    ) AS owed
    """
)

CLEAR_ACKNOWLEDGEMENT = sa.text(
    """
    UPDATE whatsapp_sync_state
       SET search_acked_source_key = NULL,
           updated_at = NOW()
     WHERE published_source_key IS NOT NULL
       AND search_acked_source_key IS NOT NULL
    """
)


def upgrade() -> None:
    bind = op.get_bind()
    repaired = _repair_membership(bind)
    _correct_search_acknowledgement(bind, repaired=repaired)


def _repair_membership(bind: Any) -> int:
    """Reattach every unattached canonical message inside the published boundary.

    Returns how many memberships were written, which is zero on a healthy
    deployment - this migration is a repair, and a database that never ran the
    damaging collapse has nothing here to do.
    """
    assignments = (
        bind.execute(
            ORPHAN_ASSIGNMENTS,
            {"grouping": GROUPING_VERSION, "default_gap": DEFAULT_GAP_SECONDS, "floor": FLOOR},
        )
        .mappings()
        .all()
    )
    if not assignments:
        return 0

    for row in assignments:
        bind.execute(
            INSERT_MEMBERSHIP,
            {
                "group_id": row["group_id"],
                "message_id": row["message_id"],
                "occurrence_id": row["occurrence_id"],
            },
        )

    added: dict[int, int] = {}
    for row in assignments:
        added[int(row["group_id"])] = added.get(int(row["group_id"]), 0) + 1

    # Checked before anything is renumbered, and inside the migration's own
    # transaction, so a refusal leaves the database exactly as it was found.
    violations = bind.execute(
        GAP_VIOLATIONS,
        {
            "group_ids": sorted(added),
            "restored": sorted({int(row["message_id"]) for row in assignments}),
            "default_gap": DEFAULT_GAP_SECONDS,
        },
    ).all()
    if violations:
        raise RuntimeError(
            "refusing to repair the projection: "
            f"{len(violations)} message(s) would join a conversation they are further "
            "from than the grouping gap allows, which means they belong to a "
            "conversation of their own rather than to the one whose span they fall "
            "in. Rebuild the projection with the correlation service instead of "
            "repairing it here. "
            f"Affected groups: {sorted({int(row[0]) for row in violations})}"
        )

    for group_id, count in sorted(added.items()):
        bind.execute(RENUMBER, {"group_id": group_id})
        bind.execute(REBOUND, {"group_id": group_id, "added": count})
    return len(assignments)


def _correct_search_acknowledgement(bind: Any, *, repaired: int) -> None:
    """Stop the watermark claiming an index level it is not.

    Cleared rather than lowered to a particular key. The 0029 identity change
    does not owe "everything above some boundary" - it owes every conversation,
    because every one of them is indexed under a name the projection has stopped
    using. Any value other than "nothing is acknowledged" would leave part of
    that debt invisible.
    """
    owed = bool(bind.execute(SEARCH_TRANSITION_OWED, {"grouping": GROUPING_VERSION}).scalar())
    if repaired or owed:
        bind.execute(CLEAR_ACKNOWLEDGEMENT)


def downgrade() -> None:
    """Nothing to undo, and saying so is more honest than pretending.

    This migration adds no schema. What it changes is data that was wrong: two
    canonical messages that belong to a published conversation, and an
    acknowledgement claiming coverage the index did not have. Removing the
    memberships again would restore the defect, and re-asserting an untrue
    acknowledgement would restore a worse one. A downgrade past this point
    leaves both repairs in place, which is correct under either schema.
    """
