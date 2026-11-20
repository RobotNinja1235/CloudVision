"""The next page of a table of records an answer showed.

An answer shows the ten most recent records of a population, and the reader pages for the rest.
A page is never asked for by what it should contain. The request names an answer and the
evidence that listed the records; the query is the one stored with that evidence - its table, its
filters and its window - run again at another offset. Nothing about *which* records reaches this
module from the caller, so a page can only show what the question had already established, and
the interface needs no way to say what to look for.

The records are read from the mirror now, not replayed: a page opened later shows the population
as it is, with its own total. The order is the listing's - newest first, ``sys_id`` breaking ties
- so one page never repeats a row of another.

**One narrowing, never a widening.** A page may be asked for the records of the answer that have
one of a few *stored states* - what a click on a status chip under the table means ("all of the
answer's tickets that are נסגר"). The states are intersected with whatever the question already
said about state, and the stored query is otherwise untouched, so the page can only be a smaller
part of what the question had established: a state the question had excluded stays excluded, and
a state of another table's ladder finds nothing. It is still not a way to ask for anything else.
"""

from __future__ import annotations

from dataclasses import dataclass, replace
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models.assistant import AiMessage, AiMessageSource
from app.services.assistant import sessions
from app.services.assistant.conversations import PAYLOAD
from app.services.assistant.evidence import STRUCTURED
from app.services.assistant.plans import (
    DEFAULT_RESULT_LIMIT,
    STRUCTURED_TABLES,
    PlanFilters,
    StructuredOperation,
    StructuredRequest,
    TimeRange,
)
from app.services.assistant.structured_queries import execute

#: The deepest offset a page may ask for. Far beyond any real population here, and a bound on
#: how much work one request can ask the database to skip over.
MAX_OFFSET = 100_000


@dataclass(frozen=True)
class RecordPage:
    """One page of a stored listing."""

    rows: list[dict[str, Any]]
    offset: int
    page_size: int
    total: int


def read_page(
    session: Session,
    conversation_id: int,
    message_id: int,
    evidence_id: str,
    offset: int,
    *,
    states: tuple[int, ...] = (),
) -> RecordPage | None:
    """The records ``offset`` places into the listing a stored answer cited, or ``None``.

    ``None`` is every way the question has no answer: the conversation is hidden or is not the
    answer's, the evidence is not a listing, or what was stored no longer parses. They are not
    told apart, because telling them apart would let a caller probe what exists. ``states``
    narrows the listing to the records in those stored states (see the module's note).
    """
    if not 0 <= offset <= MAX_OFFSET:
        return None
    if sessions.get_session(session, conversation_id) is None:
        return None
    stored = (
        session.execute(
            select(AiMessageSource)
            .join(AiMessage, AiMessage.id == AiMessageSource.message_id)
            .where(
                AiMessage.conversation_id == conversation_id,
                AiMessageSource.message_id == message_id,
                AiMessageSource.evidence_id == evidence_id,
                AiMessageSource.evidence_type == STRUCTURED,
            )
        )
        .scalars()
        .first()
    )
    payload = (stored.extra or {}).get(PAYLOAD) if stored is not None else None
    if not isinstance(payload, dict) or payload.get("operation") != str(
        StructuredOperation.LIST_RECORDS
    ):
        return None
    table = payload.get("source_table")
    if table not in STRUCTURED_TABLES:
        return None
    try:
        filters = PlanFilters.from_dict(payload.get("filters"))
        window = TimeRange.from_dict(payload.get("time_range"))
    except (KeyError, TypeError, ValueError):
        return None
    if states:
        # Narrowing only: what the question said about state stays, and the states asked for are
        # those of them it allows. None left is an empty page, not the whole listing.
        allowed = tuple(state for state in states if not filters.states or state in filters.states)
        if not allowed:
            return RecordPage(rows=[], offset=offset, page_size=DEFAULT_RESULT_LIMIT, total=0)
        filters = replace(filters, states=allowed)

    fact = execute(
        session,
        StructuredRequest(
            operation=StructuredOperation.LIST_RECORDS,
            table=str(table),
            limit=DEFAULT_RESULT_LIMIT,
            offset=offset,
        ),
        filters=filters,
        time_range=window,
    )
    return RecordPage(
        rows=list(fact.value or []),
        offset=offset,
        page_size=DEFAULT_RESULT_LIMIT,
        total=fact.contributing_count,
    )


__all__ = ["MAX_OFFSET", "RecordPage", "read_page"]
