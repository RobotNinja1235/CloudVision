"""Database access for conversation grouping and correlation.

Three things shape this module.

**The conversation is global, not per-import.** Since Phase 17.1 an import
writes occurrences only for the messages it *introduced*, so no single import
holds the whole conversation any more. Grouping therefore reads the canonical
message stream ordered by ``source_key``. See `read_timeline_batch`, which
carries the full reasoning and the regression it prevents.

**It is read in bounded keyset batches.** A corpus has no ceiling on its size,
and a job that needs the whole conversation resident stops being runnable
exactly when it is most needed. Keyset, not ``OFFSET``: ``source_key`` is unique
and already the ordering.

**A rebuild replaces, it does not accumulate.** Grouping recorded against an
import under one algorithm version is deleted and rewritten, so a corrected gap
or a corrected rule leaves no orphaned interpretation behind.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal
from typing import Any

from sqlalchemy import delete, func, select, tuple_
from sqlalchemy.orm import Session

from app.models.correlation import MessageRecordLink
from app.models.whatsapp import (
    ConversationGroup,
    ConversationGroupMessage,
    WhatsAppMessage,
    WhatsAppMessageOccurrence,
)
from app.services.whatsapp.normalization import normalize_body
from app.services.whatsapp.source_key import occurred_at
from app.services.whatsapp_correlation.types import (
    CORRELATION_STATUS,
    EVIDENCE_OWNER,
    GROUP_TYPE,
    Conversation,
    CorrelationMessage,
)

TimelineRow = tuple[int, int, int, str | None, str]


def read_timeline_batch(
    session: Session,
    *,
    after_source_key: int | None = None,
    batch_size: int = 500,
) -> list[TimelineRow]:
    """One ordered page of the **whole** canonical conversation.

    **Not scoped to one import, and that is the Phase 17.1 §25 change.** It used
    to read the selected import's occurrences, which was right while every
    import carried the whole export: the newest import *was* the conversation.

    Incremental ingestion ended that. An import now writes occurrences only for
    the messages it introduced, so "the newest import's occurrences" is the last
    upload's tail - a few hundred messages - and grouping them would have
    produced a projection containing only the most recent conversation. The Big
    Project page and the search index both read that projection, so a year of
    history would have disappeared from both the moment a second export was
    uploaded. Reading the canonical stream instead restores what the old query
    meant rather than what it said.

    Ordered by ``source_key``, which is the global conversation order:
    chronological, and exact within a second because the ordinal is inside the
    key. ``source_message_index`` cannot order this - it numbers positions
    *within one import*, so it repeats across imports.

    ``DISTINCT ON`` keeps one row per message. A message reprocessed under a new
    parser version has an occurrence in each import it appeared in, and the join
    would otherwise yield it once per occurrence; the lowest occurrence id - the
    first time this system saw the message - is the one carried, so group
    membership points at the earliest evidence rather than an arbitrary one.
    """
    occurrence = WhatsAppMessageOccurrence
    message = WhatsAppMessage
    statement = (
        select(
            occurrence.id,
            # Carries the instant *and* the order. `message_timestamp` was its
            # high bits stored a second time; `source_key.occurred_at` decodes
            # it exactly.
            message.source_key,
            message.id,
            # Decides authored-vs-system, which is what `kind` stored. The
            # parser defines `kind` as `SYSTEM if sender_raw is None`, so this
            # is the same fact read from the column that always held it.
            message.sender_raw,
            message.message_text,
        )
        .join(occurrence, occurrence.whatsapp_message_id == message.id)
        .distinct(message.source_key)
        .order_by(message.source_key.asc(), occurrence.id.asc())
        .limit(batch_size)
    )
    if after_source_key is not None:
        statement = statement.where(message.source_key > after_source_key)
    return list(session.execute(statement).all())


# `count_occurrences(session, source_import_id)` was here. It counted one
# import's occurrences, which was the size of the stream a run was about to
# read while an import carried the whole export. It no longer describes that -
# the stream spans every import now - and nothing called it.


# -- grouping ---------------------------------------------------------------


def delete_grouping(session: Session, source_import_id: int, grouping_version: str) -> int:
    """Drop **every** group of this algorithm version, whichever import wrote it.

    Scoped to the algorithm version, not the gap: a rerun with a different gap is
    a *correction* of the same interpretation, and leaving the old gap's groups
    in place would present two contradictory groupings as equally current.
    Memberships go with them by cascade.

    It used to be scoped to `source_import_id` as well, and that had to change
    with the grouping itself. A run now groups the whole canonical conversation
    and records the result against the import that triggered it, so scoping the
    delete to that import would leave the *previous* run's complete grouping
    behind - a full copy of the corpus's groups per upload, accumulating for
    ever, invisible to the projection and impossible to explain.

    `source_import_id` is kept in the signature because it is still what the new
    groups are attributed to, and a caller that passes one is stating which run
    is replacing the current grouping.
    """
    del source_import_id
    result = session.execute(
        delete(ConversationGroup).where(
            ConversationGroup.group_type == GROUP_TYPE,
            ConversationGroup.algorithm_version == grouping_version,
        )
    )
    return result.rowcount or 0


def insert_conversation(session: Session, conversation: Conversation) -> int:
    """Persist one group and its occurrence memberships."""
    group = ConversationGroup(
        group_type=GROUP_TYPE,
        algorithm_version=conversation.grouping_version,
        source_import_id=conversation.source_import_id,
        effective_gap_seconds=conversation.effective_gap_seconds,
        start_source_message_index=conversation.start_index,
        end_source_message_index=conversation.end_index,
        # The stable identity: the first message's own key. Indexed and unique
        # per (algorithm, gap), so the same conversation cannot be stored twice
        # and a later run can find it to extend rather than recreate it.
        start_source_key=conversation.start_source_key,
        started_at=conversation.started_at,
        ended_at=conversation.ended_at,
        # The deterministic logical key, stored so a group found in the
        # database can be matched to a recomputed one without re-deriving it.
        extra={"conversation_key": conversation.key},
    )
    session.add(group)
    session.flush()

    session.add_all(
        [
            ConversationGroupMessage(
                conversation_group_id=group.id,
                whatsapp_message_id=message.whatsapp_message_id,
                whatsapp_message_occurrence_id=message.occurrence_id,
                position=position,
            )
            for position, message in enumerate(conversation.messages)
        ]
    )
    session.flush()
    return group.id


@dataclass(frozen=True)
class TailGroup:
    """The last conversation of the current projection, and where it ends.

    The whole of the "minimal prior context" an incremental append needs. A
    burst grouping is decided by silence, so every conversation except the last
    is closed by a gap that messages arriving later cannot reopen: the only
    group a new message can possibly affect is this one.
    """

    group_id: int
    start_source_key: int
    end_source_key: int
    ended_at: datetime
    #: How many memberships it already holds, so appended ones continue the
    #: numbering rather than colliding with it.
    member_count: int
    end_source_message_index: int


def read_tail_group(
    session: Session, *, grouping_version: str, gap_seconds: int
) -> TailGroup | None:
    """The last group of the current projection, or ``None`` if there is none.

    Two indexed lookups and an aggregate - not a scan. This is the entirety of
    the history an ordinary append has to load, and it is why an append does not
    cost the size of the corpus.
    """
    group = session.execute(
        select(ConversationGroup)
        .where(
            ConversationGroup.group_type == GROUP_TYPE,
            ConversationGroup.algorithm_version == grouping_version,
            ConversationGroup.effective_gap_seconds == gap_seconds,
            ConversationGroup.start_source_key.is_not(None),
        )
        .order_by(ConversationGroup.start_source_key.desc())
        .limit(1)
    ).scalar_one_or_none()
    if group is None:
        return None

    end_key, members = session.execute(
        select(
            func.max(WhatsAppMessage.source_key),
            func.count(ConversationGroupMessage.id),
        )
        .select_from(ConversationGroupMessage)
        .join(WhatsAppMessage, WhatsAppMessage.id == ConversationGroupMessage.whatsapp_message_id)
        .where(ConversationGroupMessage.conversation_group_id == group.id)
    ).one()
    if end_key is None:
        return None

    return TailGroup(
        group_id=group.id,
        start_source_key=int(group.start_source_key or 0),
        end_source_key=int(end_key),
        ended_at=group.ended_at or occurred_at(int(end_key)),
        member_count=int(members or 0),
        end_source_message_index=int(group.end_source_message_index or 0),
    )


def extend_conversation(
    session: Session, tail: TailGroup, messages: Sequence[CorrelationMessage]
) -> int:
    """Append messages to an existing group, **keeping its identity**.

    The group row is updated, never replaced: the same primary key, the same
    `start_source_key`, the same `conversation_key`. Only its end moves. That is
    what lets a search document derived from this conversation stay the same
    document instead of being retired and rebuilt because two more lines were
    said in it.
    """
    if not messages:
        return 0

    group = session.get(ConversationGroup, tail.group_id)
    if group is None:  # pragma: no cover - defensive
        return 0

    session.add_all(
        [
            ConversationGroupMessage(
                conversation_group_id=group.id,
                whatsapp_message_id=message.whatsapp_message_id,
                whatsapp_message_occurrence_id=message.occurrence_id,
                position=tail.member_count + offset,
            )
            for offset, message in enumerate(messages)
        ]
    )
    group.ended_at = messages[-1].timestamp
    group.end_source_message_index = tail.end_source_message_index + len(messages)
    session.flush()
    return len(messages)


def count_groups(session: Session, *, grouping_version: str) -> int:
    """How many groups of this algorithm version exist."""
    return int(
        session.execute(
            select(func.count(ConversationGroup.id)).where(
                ConversationGroup.group_type == GROUP_TYPE,
                ConversationGroup.algorithm_version == grouping_version,
            )
        ).scalar_one()
    )


def load_group_members(session: Session, group_id: int) -> list[TimelineRow]:
    """The messages already in one group, in order, shaped like the stream.

    Used to re-correlate a group that has just been extended: correlation is a
    property of the whole conversation - a context link is justified by the
    conversation naming exactly one record - so extending a group means its
    existing messages have to be reconsidered along with the new ones. Only
    *this* group's, though, which is what keeps it affected-context work.
    """
    occurrence = WhatsAppMessageOccurrence
    message = WhatsAppMessage
    statement = (
        select(
            occurrence.id,
            message.source_key,
            message.id,
            message.sender_raw,
            message.message_text,
        )
        .join(occurrence, occurrence.whatsapp_message_id == message.id)
        .join(
            ConversationGroupMessage,
            ConversationGroupMessage.whatsapp_message_occurrence_id == occurrence.id,
        )
        .where(ConversationGroupMessage.conversation_group_id == group_id)
        .distinct(message.source_key)
        .order_by(message.source_key.asc(), occurrence.id.asc())
    )
    return list(session.execute(statement).all())


# -- links ------------------------------------------------------------------


def load_owned_links(session: Session, owner: str = EVIDENCE_OWNER) -> list[MessageRecordLink]:
    """Every link carrying at least one signal this phase wrote.

    Found by JSONB containment rather than by recomputing which links a
    previous run might have produced - the payload itself records ownership,
    so stale work stays findable even after the input that produced it is
    gone.

    **Whole-corpus, and therefore only for a whole-corpus run.** An incremental
    append uses :func:`load_owned_links_for_messages` instead: a link belongs to
    a canonical message, and a message in no affected conversation cannot have
    had its justification changed by messages that arrived afterwards. Diffing
    every link in the database against a projection covering the last few
    hundred would have deleted the rest.
    """
    return list(
        session.execute(
            select(MessageRecordLink).where(
                MessageRecordLink.evidence.contains({"signals": [{"owner": owner}]})
            )
        )
        .scalars()
        .all()
    )


def load_owned_links_for_messages(
    session: Session, message_ids: Sequence[int], owner: str = EVIDENCE_OWNER
) -> list[MessageRecordLink]:
    """Owned links attached to these canonical messages, and no others.

    The affected-context half of stale-link cleanup: within the conversations
    this run actually recomputed, a link the run no longer justifies still has
    its signals removed and still disappears if nothing else holds it up.
    Outside them, nothing is compared and nothing is touched.
    """
    if not message_ids:
        return []
    return list(
        session.execute(
            select(MessageRecordLink).where(
                MessageRecordLink.whatsapp_message_id.in_(list(message_ids)),
                MessageRecordLink.evidence.contains({"signals": [{"owner": owner}]}),
            )
        )
        .scalars()
        .all()
    )


def load_links(
    session: Session, pairs: Sequence[tuple[int, int]]
) -> dict[tuple[int, int], MessageRecordLink]:
    """Existing links for the given (message, record) pairs."""
    if not pairs:
        return {}
    rows = (
        session.execute(
            select(MessageRecordLink).where(
                tuple_(
                    MessageRecordLink.whatsapp_message_id,
                    MessageRecordLink.source_record_id,
                ).in_(list(pairs))
            )
        )
        .scalars()
        .all()
    )
    return {(row.whatsapp_message_id, row.source_record_id): row for row in rows}


def create_link(
    session: Session,
    *,
    whatsapp_message_id: int,
    source_record_id: int,
    evidence: dict[str, Any],
    confidence: Decimal,
) -> MessageRecordLink:
    link = MessageRecordLink(
        whatsapp_message_id=whatsapp_message_id,
        source_record_id=source_record_id,
        correlation_status=CORRELATION_STATUS,
        confidence=confidence,
        evidence=evidence,
    )
    session.add(link)
    return link


def delete_link(session: Session, link: MessageRecordLink) -> None:
    session.delete(link)


def to_correlation_message(
    row: TimelineRow, source_import_id: int, position: int
) -> CorrelationMessage:
    """One streamed row as the grouper's input.

    ``position`` is supplied by the caller rather than read from the row: it is
    the message's 0-based place in *this run's* stream, which is what
    `source_message_index` meant back when one import was the whole export. It
    stays a small, dense, run-local integer, so the group bounds it produces
    still fit the columns that hold them and are still unique within a run.
    """
    (
        occurrence_id,
        source_key,
        whatsapp_message_id,
        sender_raw,
        message_text,
    ) = row
    return CorrelationMessage(
        occurrence_id=occurrence_id,
        source_import_id=source_import_id,
        source_message_index=position,
        whatsapp_message_id=whatsapp_message_id,
        source_key=source_key,
        # Exact, and never absent: the instant is part of the row's identity
        # now, so the "message with no timestamp" case the caller used to have
        # to reject cannot be constructed.
        timestamp=occurred_at(source_key),
        sender_raw=sender_raw,
        # `normalized_text` was this, stored a second time in every row. The
        # canonical form - NFC, LF line endings, nothing else touched - is
        # cheap to compute and record numbers and URLs survive it exactly, so
        # it is computed at read time rather than duplicated at rest.
        body=normalize_body(message_text),
    )


__all__ = [
    "TailGroup",
    "TimelineRow",
    "count_groups",
    "create_link",
    "delete_grouping",
    "delete_link",
    "extend_conversation",
    "insert_conversation",
    "load_group_members",
    "load_links",
    "load_owned_links",
    "load_owned_links_for_messages",
    "read_tail_group",
    "read_timeline_batch",
    "to_correlation_message",
]
