"""Reading and writing the conversation trail.

Short transactions only. Every function here is called between the expensive
parts of a turn, never around them, so a conversation write can never be what
is holding a connection while a model thinks.

What is stored is the trail, its citations, and the typed population each turn
established. What is never stored is a copy of a source record:
:func:`inherited_context` hands back *constraints* - a table, a team, a window,
a record identity - so a follow-up can be understood, and the records behind
them are read again from the current database every time. That is the
difference between remembering what someone was talking about and remembering
what was true.
"""

from __future__ import annotations

from datetime import UTC, datetime

from sqlalchemy import select, update
from sqlalchemy.orm import Session

from app.models.assistant import (
    ROLE_ASSISTANT,
    ROLE_USER,
    AiConversation,
    AiMessage,
    AiMessageSource,
)
from app.services.assistant.evidence import STRUCTURED, EvidencePackage
from app.services.assistant.plans import ConversationContext

#: Titles are a truncation of the first question. Long enough to recognise a
#: conversation in a list, short enough to be a label rather than a paragraph.
TITLE_LENGTH = 120

#: Where the typed population lives inside ``ai_messages.extra``.
CONTEXT_KEY = "context"


def ensure(session: Session, conversation_id: int | None, question: str) -> AiConversation:
    """The conversation this turn belongs to, creating one if needed.

    An unknown id creates a new conversation rather than raising. The id comes
    from a client that may be holding a stale one after a database reset, and
    losing a turn to a 404 is a worse outcome than starting a thread.

    A **deleted** id is treated the same way, and that is the point rather than
    a shortcut: someone who removed a conversation and then sent a question
    from a stale tab gets a new thread, not the resurrection of one they
    already chose to be rid of. Their question still gets answered.

    ``last_message_at`` is stamped here rather than only when the turn is
    written, because this transaction commits before the model is called. A
    turn that fails afterwards leaves a conversation with no messages, and one
    with no activity signal at all would sort below everything for the rest of
    its life.
    """
    if conversation_id is not None:
        existing = session.get(AiConversation, conversation_id)
        if existing is not None and existing.deleted_at is None:
            return existing
    conversation = AiConversation(
        title=question.strip()[:TITLE_LENGTH] or None,
        last_message_at=datetime.now(tz=UTC),
    )
    session.add(conversation)
    session.flush()
    return conversation


def inherited_context(session: Session, conversation_id: int, *, limit: int) -> ConversationContext:
    """The typed population the conversation has established, if any.

    Read from what the *application* stored about its own plan - never parsed
    back out of the assistant's prose. The previous answer is not an authority
    about anything: it was true when it was written, the source has been
    mutable ever since, and re-deriving intent from it would quietly turn a
    stale sentence into this turn's constraints.

    The most recent turn that recorded a context wins. Older ones are not
    merged in: a conversation that moved from one team to another has moved,
    and unioning the two would answer about both.
    """
    rows = (
        session.execute(
            select(AiMessage.extra)
            .where(
                AiMessage.conversation_id == conversation_id,
                AiMessage.role == ROLE_ASSISTANT,
            )
            .order_by(AiMessage.id.desc())
            .limit(limit)
        )
        .scalars()
        .all()
    )
    for extra in rows:
        if not isinstance(extra, dict):
            continue
        context = ConversationContext.from_dict(extra.get(CONTEXT_KEY))
        if not context.is_empty:
            return context
    return ConversationContext()


def append_turn(
    session: Session,
    conversation_id: int,
    *,
    question: str,
    answer: str,
    route: str,
    status: str,
    package: EvidencePackage,
    cited: list[str],
    model_id: str | None,
    latency_ms: int,
    insufficient_evidence: bool,
    timings: dict[str, int],
    context: ConversationContext | None = None,
) -> None:
    """Write the user turn, the assistant turn, and the sources it stood on.

    One transaction, owned by the caller. The two messages and their sources
    belong together: an answer persisted without its evidence would be a claim
    with no way to check it.

    Only cited records are stored, and every structured fact is - the same
    policy :meth:`EvidencePackage.selected` applies to the live response, so
    reopening a conversation shows what the answer showed.

    ``context`` is the typed population this turn established, recorded so the
    next turn can inherit intent. It is application-generated structured data:
    tables, identities, filters and a window. It is not reasoning, not a chain
    of thought, and not a copy of any record.
    """
    session.add(AiMessage(conversation_id=conversation_id, role=ROLE_USER, content=question))
    extra: dict[str, object] = {"timings_ms": timings, "status": status}
    if context is not None and not context.is_empty:
        extra[CONTEXT_KEY] = context.as_dict()
    assistant = AiMessage(
        conversation_id=conversation_id,
        role=ROLE_ASSISTANT,
        content=answer,
        route=route,
        model=model_id,
        latency_ms=latency_ms,
        insufficient_evidence=insufficient_evidence,
        extra=extra,
    )
    session.add(assistant)
    session.flush()

    kept = {item["evidence_id"] for item in package.selected(cited)}
    ordinal = 0
    for record in package.records:
        if record.evidence_id not in kept:
            continue
        session.add(
            AiMessageSource(
                message_id=assistant.id,
                evidence_id=record.evidence_id,
                evidence_type=record.evidence_type,
                ordinal=ordinal,
                source_kind=record.source_kind,
                source_table=record.source_table,
                source_identity=record.source_identity,
                source_reference=record.source_reference,
                search_generation_id=record.search_generation_id,
                search_document_id=record.search_document_id,
                search_chunk_index=record.chunk_indexes[0] if record.chunk_indexes else None,
                score=record.score,
                source_timestamp=record.source_timestamp,
                extra={"chunk_indexes": list(record.chunk_indexes)},
            )
        )
        ordinal += 1

    # The activity signal the history list sorts on, taken from the turn just
    # written rather than the clock, so ordering agrees with what is stored.
    session.execute(
        update(AiConversation)
        .where(AiConversation.id == conversation_id)
        .values(last_message_at=assistant.created_at or datetime.now(tz=UTC))
    )

    for fact in package.facts:
        session.add(
            AiMessageSource(
                message_id=assistant.id,
                evidence_id=fact.evidence_id,
                evidence_type=STRUCTURED,
                ordinal=ordinal,
                source_table=fact.table,
                extra={
                    "operation": str(fact.operation),
                    "contributing_count": fact.contributing_count,
                    "time_range": fact.time_range.as_dict() if fact.time_range else None,
                },
            )
        )
        ordinal += 1


def last_assistant_message_id(session: Session, conversation_id: int) -> int:
    return session.execute(
        select(AiMessage.id)
        .where(
            AiMessage.conversation_id == conversation_id,
            AiMessage.role == ROLE_ASSISTANT,
        )
        .order_by(AiMessage.id.desc())
        .limit(1)
    ).scalar_one()


def transcript(session: Session, conversation_id: int) -> list[dict[str, object]]:
    """The conversation as the AI/Home page restores it."""
    messages = (
        session.execute(
            select(AiMessage)
            .where(AiMessage.conversation_id == conversation_id)
            .order_by(AiMessage.id.asc())
        )
        .scalars()
        .all()
    )
    sources_by_message: dict[int, list[AiMessageSource]] = {}
    if messages:
        rows = (
            session.execute(
                select(AiMessageSource)
                .where(AiMessageSource.message_id.in_([message.id for message in messages]))
                .order_by(AiMessageSource.ordinal.asc())
            )
            .scalars()
            .all()
        )
        for row in rows:
            sources_by_message.setdefault(row.message_id, []).append(row)

    return [
        {
            "message_id": message.id,
            "role": message.role,
            "content": message.content,
            "route": message.route,
            "status": (message.extra or {}).get("status"),
            "created_at": message.created_at.isoformat(),
            "insufficient_evidence": bool(message.insufficient_evidence),
            "sources": [
                {
                    "evidence_id": source.evidence_id,
                    "evidence_type": source.evidence_type,
                    # The origin, which the reader sees as the badge on the
                    # source card. Stored on every row and returned by the live
                    # turn; leaving it out here meant a conversation reopened
                    # from history showed its evidence with no kind at all.
                    "source_kind": source.source_kind,
                    "source_table": source.source_table,
                    "source_identity": source.source_identity,
                    "source_reference": source.source_reference,
                    "search_generation_id": source.search_generation_id,
                }
                for source in sources_by_message.get(message.id, [])
            ],
        }
        for message in messages
    ]


__all__ = [
    "TITLE_LENGTH",
    "CONTEXT_KEY",
    "append_turn",
    "ensure",
    "inherited_context",
    "last_assistant_message_id",
    "transcript",
]
