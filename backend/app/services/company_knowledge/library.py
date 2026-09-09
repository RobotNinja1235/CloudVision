"""Reading the offline knowledge library. Reading, and nothing else.

Phase 15.4 imports general reference material from prepared packs. This module
lets an operator see what is in there - what was imported, from which pack,
under which licence, and whether a document is still current.

**There is no writer here, and that is the design.** An editor over these rows
would quietly turn general knowledge into company truth: somebody would correct
a reference page to match how this company runs the technology, the row would
still say ``general_knowledge``, and the assistant's whole precedence rule -
company evidence wins on company facts - would be resting on a distinction that
had stopped being true. Reference material changes by importing a new pack
version, which keeps the provenance attached to it.

Collection reads deliberately leave the body behind. A library page listing
forty documents does not need forty pages of prose to render a title and a
licence, and sending them makes an ordinary list request expensive for no
reader's benefit.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass

from sqlalchemy import func, or_, select
from sqlalchemy.orm import Session

from app.models.offline_knowledge import KnowledgeDocument
from app.services.company_knowledge.exceptions import NotFoundError

DEFAULT_PAGE_SIZE = 50
MAX_PAGE_SIZE = 200

#: What state a document is in, said in one word rather than three columns.
STATE_CURRENT = "current"
STATE_SUPERSEDED = "superseded"
STATE_RETIRED = "retired"


@dataclass(frozen=True)
class DocumentPage:
    documents: Sequence[KnowledgeDocument]
    total: int


def document_state(document: KnowledgeDocument) -> str:
    """Which of the three states a row is in.

    Read from the row rather than stored as a fourth column: ``is_current``,
    ``retired_at`` and ``superseded_at`` already say it between them, and a
    denormalised label would be the thing that disagreed with them.
    """
    if document.is_current:
        return STATE_CURRENT
    if document.retired_at is not None:
        return STATE_RETIRED
    return STATE_SUPERSEDED


def list_documents(
    session: Session,
    *,
    query: str | None = None,
    current_only: bool = True,
    limit: int = DEFAULT_PAGE_SIZE,
    offset: int = 0,
) -> DocumentPage:
    """A page of the library, without the bodies.

    ``current_only`` defaults to true because that is what the library *is*
    today; superseded and retired versions are history, available when somebody
    is asking what a citation used to say.
    """
    limit = max(1, min(limit, MAX_PAGE_SIZE))
    statement = select(KnowledgeDocument)
    total_statement = select(func.count()).select_from(KnowledgeDocument)

    if current_only:
        statement = statement.where(KnowledgeDocument.is_current.is_(True))
        total_statement = total_statement.where(KnowledgeDocument.is_current.is_(True))
    if query:
        pattern = f"%{query.strip()}%"
        predicate = or_(
            KnowledgeDocument.title.ilike(pattern),
            KnowledgeDocument.technology.ilike(pattern),
            KnowledgeDocument.topic.ilike(pattern),
            KnowledgeDocument.canonical_key.ilike(pattern),
        )
        statement = statement.where(predicate)
        total_statement = total_statement.where(predicate)

    documents = (
        session.execute(
            statement.order_by(KnowledgeDocument.canonical_key, KnowledgeDocument.version.desc())
            .limit(limit)
            .offset(max(0, offset))
        )
        .scalars()
        .all()
    )
    return DocumentPage(
        documents=documents, total=int(session.execute(total_statement).scalar_one())
    )


def get_document(session: Session, document_id: int) -> KnowledgeDocument:
    """One document, body included. The only read that carries the prose."""
    document = session.get(KnowledgeDocument, document_id)
    if document is None:
        raise NotFoundError(f"knowledge document {document_id} does not exist")
    return document


__all__ = [
    "DEFAULT_PAGE_SIZE",
    "MAX_PAGE_SIZE",
    "STATE_CURRENT",
    "STATE_RETIRED",
    "STATE_SUPERSEDED",
    "DocumentPage",
    "document_state",
    "get_document",
    "list_documents",
]
