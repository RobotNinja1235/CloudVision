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

from dataclasses import replace
from datetime import UTC, datetime
from typing import Any

from sqlalchemy import select, update
from sqlalchemy.orm import Session

from app.models.assistant import (
    ROLE_ASSISTANT,
    ROLE_USER,
    AiConversation,
    AiMessage,
    AiMessageSource,
)
from app.models.servicenow import STATE_LABELS_BY_TABLE
from app.services.assistant.evidence import (
    SOURCE_LABELS,
    STRUCTURED,
    STRUCTURED_LABEL,
    EvidencePackage,
)
from app.services.assistant.plans import ConversationContext, StructuredOperation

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

    **A pending clarification is read from the immediately preceding turn
    only**, and travels with whichever population is in play. The two answer
    different questions: the population is what the conversation is about and
    survives a clarification, while "what did I just ask back?" is true of one
    turn and stops being true the moment another answers. Taking both from the
    same row would make a clarification erase the team and window already
    established - the conversation would have to start again because it was
    asked a question.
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
    pending = ConversationContext()
    for position, extra in enumerate(rows):
        if not isinstance(extra, dict):
            continue
        context = ConversationContext.from_dict(extra.get(CONTEXT_KEY))
        if position == 0:
            pending = context
        if not context.is_empty:
            return replace(
                context,
                pending_question=pending.pending_question,
                pending_proposal=pending.pending_proposal,
            )
    return pending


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
                # The whole live payload, as the answer returned it. The
                # columns above are a projection of this same dict, kept
                # because they are what queries and reports read; this is what
                # reopening the conversation gives back, so history and the
                # live turn cannot describe the same evidence differently.
                #
                # Already JSON-safe: `as_dict` renders the timestamp and
                # `_readable` normalises numeric values before they get here.
                extra={PAYLOAD: record.as_dict()},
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
                # Same contract as a record's. A structured citation used to
                # keep three of its ten fields, which left a reopened aggregate
                # with no value, no filters and no contributing count - a
                # number a reader had no way to judge.
                extra={PAYLOAD: fact.as_dict()},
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


#: Where a source row keeps the payload the live turn returned.
PAYLOAD = "payload"


def _legacy_label(source: AiMessageSource) -> str:
    """The display label for a row written before labels were stored."""
    if source.evidence_type == STRUCTURED:
        return STRUCTURED_LABEL
    origin = SOURCE_LABELS.get(source.source_kind or "", source.source_kind or "")
    reference = (source.source_reference or "").strip()
    return f"{origin} · {reference}" if origin and reference else (origin or reference)


def _with_state_labels(payload: dict[str, Any]) -> dict[str, Any]:
    """A stored listing, with the status word on every row.

    Rows stored before the table had a status column carry the state's number and no word. The
    word is the dashboards' own, read from the same ladder the executor uses now, so a
    conversation reopened from yesterday shows the same status a new answer would - and the
    word is never stored twice, in a form that could drift from the ladder.
    """
    if payload.get("operation") != str(StructuredOperation.LIST_RECORDS):
        return payload
    ladder = STATE_LABELS_BY_TABLE.get(str(payload.get("source_table")))
    if not ladder:
        return payload

    def labelled(rows: Any) -> Any:
        if not isinstance(rows, list):
            return rows
        out: list[Any] = []
        for row in rows:
            if isinstance(row, dict) and "state_label" not in row:
                try:
                    label = ladder.get(int(row["state"])) if row.get("state") is not None else None
                except (TypeError, ValueError):
                    label = None
                row = {**row, "state_label": label}
            out.append(row)
        return out

    return {
        **payload,
        "value": labelled(payload.get("value")),
        "representative_records": labelled(payload.get("representative_records")),
    }


def replayed_source(source: AiMessageSource) -> dict[str, Any]:
    """One stored source, as the turn that cited it returned it.

    Rows written since the payload exists give it back verbatim - the same
    dictionary the live answer carried, so a reopened conversation renders
    identically to the one that was just asked.

    Older rows have only the typed columns. They are returned as they are:
    every value that row actually holds, and nothing for the fields it never
    stored. A title it never recorded comes back absent rather than as an
    invented blank, and a structured fact keeps whatever it kept - guessing a
    contributing count of zero would turn "not recorded" into "none found",
    which is a different and wrong claim.
    """
    stored = source.extra or {}
    payload = stored.get(PAYLOAD)
    if isinstance(payload, dict):
        return _with_state_labels(dict(payload))

    legacy: dict[str, Any] = {
        "evidence_id": source.evidence_id,
        "evidence_type": source.evidence_type,
        # Rebuilt from the columns the old row does have, so a conversation
        # written before the label existed still shows where its evidence came
        # from rather than falling back to "S1" in the card's title.
        "display_label": _legacy_label(source),
        "source_kind": source.source_kind,
        "source_table": source.source_table,
        "source_identity": source.source_identity,
        "source_reference": source.source_reference,
        "search_generation_id": source.search_generation_id,
        "search_document_id": source.search_document_id,
        "score": source.score,
        "source_timestamp": (
            source.source_timestamp.isoformat() if source.source_timestamp else None
        ),
    }
    # Whatever the old row happened to keep beside the columns, without the
    # marker key that distinguishes the two shapes.
    legacy.update({key: value for key, value in stored.items() if key != PAYLOAD})
    return legacy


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
                replayed_source(source) for source in sources_by_message.get(message.id, [])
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
