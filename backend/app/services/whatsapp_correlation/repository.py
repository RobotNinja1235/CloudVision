"""Database access for conversation grouping and correlation.

Two things shape this module.

**Occurrences are read in bounded keyset batches.** An export has no ceiling
on its size, and a job that needs the whole conversation resident stops being
runnable exactly when it is most needed. Keyset, not ``OFFSET``: the
occurrence index is unique within an import and already ordered.

**A rebuild replaces, it does not accumulate.** Grouping for an import under
one algorithm version is deleted and rewritten, so a corrected gap or a
corrected rule leaves no orphaned interpretation behind.
"""

from __future__ import annotations

from collections.abc import Sequence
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
from app.services.whatsapp_correlation.types import (
    CORRELATION_STATUS,
    EVIDENCE_OWNER,
    GROUP_TYPE,
    Conversation,
    CorrelationMessage,
)

TimelineRow = tuple[int, int, int, datetime | None, str, str | None, str, str | None]


def read_timeline_batch(
    session: Session,
    source_import_id: int,
    *,
    after_index: int | None = None,
    batch_size: int = 500,
) -> list[TimelineRow]:
    """One ordered page of occurrences, joined to their canonical message.

    Ordered by ``source_message_index`` because that - not a timestamp and
    not canonical insertion order - is what the export actually said. Two
    messages can share a minute, and the same fingerprint can occupy two
    positions.
    """
    occurrence = WhatsAppMessageOccurrence
    message = WhatsAppMessage
    statement = (
        select(
            occurrence.id,
            occurrence.source_message_index,
            occurrence.whatsapp_message_id,
            message.message_timestamp,
            message.kind,
            # The canonical form: NFC, LF line endings, nothing else touched.
            # Record numbers and URLs survive it exactly.
            message.normalized_text,
            message.message_text,
            message.fingerprint_version,
        )
        .join(message, message.id == occurrence.whatsapp_message_id)
        .where(occurrence.source_import_id == source_import_id)
        .order_by(occurrence.source_message_index.asc())
        .limit(batch_size)
    )
    if after_index is not None:
        statement = statement.where(occurrence.source_message_index > after_index)
    return list(session.execute(statement).all())


def count_occurrences(session: Session, source_import_id: int) -> int:
    return session.execute(
        select(func.count())
        .select_from(WhatsAppMessageOccurrence)
        .where(WhatsAppMessageOccurrence.source_import_id == source_import_id)
    ).scalar_one()


# -- grouping ---------------------------------------------------------------


def delete_grouping(session: Session, source_import_id: int, grouping_version: str) -> int:
    """Drop this import's grouping under this algorithm version.

    Scoped to the algorithm version, not the gap: a rerun with a different
    gap is a *correction* of the same interpretation, and leaving the old
    gap's groups in place would present two contradictory groupings of one
    import as equally current. Memberships go with them by cascade.
    """
    result = session.execute(
        delete(ConversationGroup).where(
            ConversationGroup.source_import_id == source_import_id,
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


# -- links ------------------------------------------------------------------


def load_owned_links(session: Session, owner: str = EVIDENCE_OWNER) -> list[MessageRecordLink]:
    """Every link carrying at least one signal this phase wrote.

    Found by JSONB containment rather than by recomputing which links a
    previous run might have produced - the payload itself records ownership,
    so stale work stays findable even after the input that produced it is
    gone.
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


def to_correlation_message(row: TimelineRow, source_import_id: int) -> CorrelationMessage:
    (
        occurrence_id,
        source_message_index,
        whatsapp_message_id,
        timestamp,
        kind,
        normalized_text,
        message_text,
        fingerprint_version,
    ) = row
    return CorrelationMessage(
        occurrence_id=occurrence_id,
        source_import_id=source_import_id,
        source_message_index=source_message_index,
        whatsapp_message_id=whatsapp_message_id,
        # The caller rejects a missing timestamp before grouping; the cast
        # keeps that contract visible rather than silently widening the type.
        timestamp=timestamp,  # type: ignore[arg-type]
        kind=kind,
        body=normalized_text if normalized_text is not None else message_text,
        fingerprint_version=fingerprint_version,
    )


__all__ = [
    "TimelineRow",
    "count_occurrences",
    "create_link",
    "delete_grouping",
    "delete_link",
    "insert_conversation",
    "load_links",
    "load_owned_links",
    "read_timeline_batch",
    "to_correlation_message",
]
