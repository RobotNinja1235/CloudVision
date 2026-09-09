"""The history a person keeps: listing, searching, renaming and hiding threads.

This module owns the *lifecycle* of a conversation. It deliberately owns none
of the turn: asking a question still goes through
:class:`~app.services.assistant.service.AssistantService`, which plans,
retrieves, generates and writes the trail exactly as it did before Phase 15.2.
A second path that appended messages of its own would be a second answer engine
with its own idea of what provenance means, and the two would drift.

So there is no ``create`` here. A conversation comes into being when somebody
asks something, in :func:`~app.services.assistant.conversations.ensure`, and
"new chat" is the absence of an id rather than a row written ahead of time.
That is what keeps the history free of empty threads: a person who opens the
page, reads the suggestions and leaves has started nothing, and an empty
session they never used would be indistinguishable in the sidebar from one they
did.

Deletion is soft, and only the thread is hidden. Messages and their sources
stay: an assistant answer is a record of what CloudVision said and what it
stood on, and destroying that trail to satisfy a tidying gesture would trade an
audit record for a list that looks neater.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, datetime

from sqlalchemy import Select, func, select
from sqlalchemy.orm import Session

from app.models.assistant import AiConversation, AiMessage
from app.services.assistant.conversations import TITLE_LENGTH, transcript

#: How many conversations one page of history holds by default.
DEFAULT_PAGE_SIZE = 30

#: The most a caller may ask for at once. A sidebar shows a page; a request for
#: ten thousand rows is a mistake or a scrape, and either way the answer is no.
MAX_PAGE_SIZE = 100

#: Shown when a conversation has no usable title. It can happen: the title is
#: the first question truncated, and a question of nothing but whitespace
#: leaves NULL behind.
UNTITLED = "שיחה ללא כותרת"


@dataclass(frozen=True)
class SessionSummary:
    """One row of history. Deliberately without message bodies.

    The sidebar shows a title and a time. Loading transcripts to render that
    would read every message of every conversation on the page to display none
    of them.
    """

    id: int
    title: str
    created_at: datetime
    updated_at: datetime
    last_message_at: datetime | None
    message_count: int


@dataclass(frozen=True)
class SessionPage:
    """One page, plus what the caller needs to ask for the next."""

    sessions: tuple[SessionSummary, ...]
    total: int
    limit: int
    offset: int

    @property
    def has_more(self) -> bool:
        return self.offset + len(self.sessions) < self.total


def _live() -> Select[tuple[AiConversation]]:
    """Every conversation a user may see. Hidden ones are not among them."""
    return select(AiConversation).where(AiConversation.deleted_at.is_(None))


def _matching(
    statement: Select[tuple[AiConversation]], query: str | None
) -> Select[tuple[AiConversation]]:
    """Narrow to titles containing ``query``.

    Case-insensitive and unanchored, because a person searching their own
    history is remembering a word from the middle of a question, not typing a
    prefix. ``%`` and ``_`` are escaped so a title containing them is searched
    for literally rather than becoming a wildcard the user did not write.
    """
    if query is None:
        return statement
    needle = query.strip()
    if not needle:
        return statement
    escaped = needle.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
    return statement.where(AiConversation.title.ilike(f"%{escaped}%", escape="\\"))


def _ordered(statement: Select[tuple[AiConversation]]) -> Select[tuple[AiConversation]]:
    """Newest activity first, deterministically.

    ``NULLS LAST`` keeps a conversation that never got a turn out of the top of
    the list. ``id`` breaks ties: two conversations can share a timestamp, and
    without a second key a page boundary can show one row twice and never show
    another.
    """
    return statement.order_by(
        AiConversation.last_message_at.desc().nullslast(),
        AiConversation.id.desc(),
    )


def list_sessions(
    session: Session,
    *,
    query: str | None = None,
    limit: int = DEFAULT_PAGE_SIZE,
    offset: int = 0,
) -> SessionPage:
    """One page of history, newest activity first.

    Two queries, whatever the page size: the rows, and the counts for exactly
    those rows. Counting messages per conversation in a loop would be the N+1
    this is written to avoid, and a correlated subquery per row would do the
    same work in one statement rather than none.
    """
    bounded = max(1, min(limit, MAX_PAGE_SIZE))
    start = max(0, offset)

    filtered = _matching(_live(), query)
    total = session.execute(select(func.count()).select_from(filtered.subquery())).scalar_one()

    rows = session.execute(_ordered(filtered).limit(bounded).offset(start)).scalars().all()
    counts = _message_counts(session, [row.id for row in rows])

    return SessionPage(
        sessions=tuple(
            SessionSummary(
                id=row.id,
                title=display_title(row.title),
                created_at=row.created_at,
                updated_at=row.updated_at,
                last_message_at=row.last_message_at,
                message_count=counts.get(row.id, 0),
            )
            for row in rows
        ),
        total=total,
        limit=bounded,
        offset=start,
    )


def _message_counts(session: Session, conversation_ids: list[int]) -> dict[int, int]:
    """How many turns each of these conversations holds. One query for the page."""
    if not conversation_ids:
        return {}
    rows = session.execute(
        select(AiMessage.conversation_id, func.count())
        .where(AiMessage.conversation_id.in_(conversation_ids))
        .group_by(AiMessage.conversation_id)
    ).all()
    return {conversation_id: count for conversation_id, count in rows}


def display_title(title: str | None) -> str:
    """What the sidebar shows. Never empty, never a lie about the content."""
    cleaned = (title or "").strip()
    return cleaned or UNTITLED


def get_session(session: Session, conversation_id: int) -> AiConversation | None:
    """One live conversation. A hidden one is not found, on purpose."""
    conversation = session.get(AiConversation, conversation_id)
    if conversation is None or conversation.deleted_at is not None:
        return None
    return conversation


def session_detail(session: Session, conversation_id: int) -> dict[str, object] | None:
    """A conversation and its ordered turns, with each answer's own evidence.

    :func:`~app.services.assistant.conversations.transcript` already batches
    the sources for every message into one query, and reusing it is what keeps
    a reopened conversation showing exactly what the live turn showed - source
    for source, attached to the message that cited it.
    """
    conversation = get_session(session, conversation_id)
    if conversation is None:
        return None
    return {
        "id": conversation.id,
        "title": display_title(conversation.title),
        "created_at": conversation.created_at,
        "updated_at": conversation.updated_at,
        "last_message_at": conversation.last_message_at,
        "messages": transcript(session, conversation_id),
    }


def rename(session: Session, conversation_id: int, title: str) -> AiConversation | None:
    """Give a conversation a name of the user's choosing.

    The title only. Messages are not touched, and neither is
    ``last_message_at``: renaming is not talking, and letting it move the
    activity signal would send a conversation from last month to the top of
    today's history because somebody fixed a typo in its name.

    A blank title is rejected rather than stored, because an empty name in the
    sidebar is indistinguishable from a broken row. Over-long titles are
    truncated to the column's width instead of failing the request - the user
    typed something meaningful, and refusing it over its length would lose it.
    """
    cleaned = " ".join(title.split())
    if not cleaned:
        raise ValueError("title must not be blank")
    conversation = get_session(session, conversation_id)
    if conversation is None:
        return None
    conversation.title = cleaned[:TITLE_LENGTH]
    session.flush()
    return conversation


def soft_delete(session: Session, conversation_id: int) -> AiConversation | None:
    """Hide a conversation. Its messages and their sources stay where they are.

    Idempotent by construction: a conversation already hidden is simply not
    found, so a second delete is a 404 rather than a rewritten timestamp.
    """
    conversation = get_session(session, conversation_id)
    if conversation is None:
        return None
    conversation.deleted_at = datetime.now(tz=UTC)
    session.flush()
    return conversation


__all__ = [
    "DEFAULT_PAGE_SIZE",
    "MAX_PAGE_SIZE",
    "UNTITLED",
    "SessionPage",
    "SessionSummary",
    "display_title",
    "get_session",
    "list_sessions",
    "rename",
    "session_detail",
    "soft_delete",
]
