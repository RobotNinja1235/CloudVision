"""Safe, read-only facts about the index.

Everything here is a count, an identifier or a version string. No source text,
no vector values, no endpoint, no credential. That constraint is not a
formality: the documents are customer operational content and the vectors are
derived from it, so a status view that "just showed a sample" would be a
disclosure channel that nobody would think to audit.

Nothing here runs at import time or during a health check either. The queries
are cheap, but they are only run when an operator asks.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.models.search import SearchDocument, SearchIndexGeneration
from app.services.search import repository


@dataclass(frozen=True)
class GenerationStatus:
    """One generation, described without revealing anything it contains."""

    generation_id: int
    status: str
    compatibility_key: str
    embedding_backend: str
    embedding_model: str
    embedding_model_version: str | None
    dimension: int
    document_version: str
    source_boundary: dict[str, Any]
    documents_current: int
    documents_pending: int
    documents_failed: int
    documents_stale: int
    chunks: int
    activated_at: str | None
    completed_at: str | None
    failure_reason: str | None

    def as_dict(self) -> dict[str, Any]:
        return {
            "generation_id": self.generation_id,
            "status": self.status,
            "compatibility_key": self.compatibility_key,
            "embedding_backend": self.embedding_backend,
            "embedding_model": self.embedding_model,
            "embedding_model_version": self.embedding_model_version,
            "dimension": self.dimension,
            "document_version": self.document_version,
            "source_boundary": self.source_boundary,
            "documents_current": self.documents_current,
            "documents_pending": self.documents_pending,
            "documents_failed": self.documents_failed,
            "documents_stale": self.documents_stale,
            "chunks": self.chunks,
            "activated_at": self.activated_at,
            "completed_at": self.completed_at,
            "failure_reason": self.failure_reason,
        }


@dataclass(frozen=True)
class IndexStatus:
    """The whole picture: what answers queries, and what else exists."""

    active: GenerationStatus | None
    generations: dict[str, int] = field(default_factory=dict)

    @property
    def is_queryable(self) -> bool:
        return self.active is not None

    def as_dict(self) -> dict[str, Any]:
        return {
            "queryable": self.is_queryable,
            "active": self.active.as_dict() if self.active else None,
            "generations_by_status": self.generations,
        }


def describe_generation(session: Session, generation: SearchIndexGeneration) -> GenerationStatus:
    counts = repository.document_status_counts(session, generation.id)
    return GenerationStatus(
        generation_id=generation.id,
        status=generation.status,
        compatibility_key=generation.compatibility_key,
        embedding_backend=generation.embedding_backend,
        embedding_model=generation.embedding_model,
        embedding_model_version=generation.embedding_model_version,
        dimension=generation.dimension,
        document_version=generation.document_version,
        source_boundary=generation.source_boundary or {},
        documents_current=counts.get(repository.DOC_CURRENT, 0),
        documents_pending=counts.get(repository.DOC_PENDING, 0),
        documents_failed=counts.get(repository.DOC_FAILED, 0),
        documents_stale=counts.get(repository.DOC_STALE, 0),
        chunks=repository.chunk_count(session, generation.id),
        activated_at=generation.activated_at.isoformat() if generation.activated_at else None,
        completed_at=generation.completed_at.isoformat() if generation.completed_at else None,
        failure_reason=generation.failure_reason,
    )


def index_status(session: Session) -> IndexStatus:
    """What an operator needs to answer "is search working, and how well".

    An absent active generation is a normal state, not an error: a deployment
    that has never run a build has no index, and every other part of
    CloudVision works without one.
    """
    active = repository.active_generation(session)
    by_status = {
        status: count
        for status, count in session.execute(
            select(SearchIndexGeneration.status, func.count()).group_by(
                SearchIndexGeneration.status
            )
        ).all()
    }
    return IndexStatus(
        active=describe_generation(session, active) if active else None,
        generations=by_status,
    )


def failed_documents(session: Session, generation_id: int, limit: int = 20) -> list[dict[str, Any]]:
    """Identities of records whose indexing failed, with the reason code.

    Identities and codes only. An operator troubleshooting a stalled index
    needs to know *which* records are stuck and *why* in stable terms; the
    text of the record tells them nothing they cannot get from ServiceNow, and
    putting it here would put customer content into a diagnostic view.
    """
    rows = session.execute(
        select(
            SearchDocument.source_kind,
            SearchDocument.source_table,
            SearchDocument.source_identity,
            SearchDocument.source_reference,
            SearchDocument.failure_reason,
            SearchDocument.attempts,
        )
        .where(
            SearchDocument.generation_id == generation_id,
            SearchDocument.status == repository.DOC_FAILED,
        )
        .order_by(SearchDocument.attempts.desc(), SearchDocument.id.asc())
        .limit(limit)
    ).all()
    return [
        {
            "source_kind": row.source_kind,
            "source_table": row.source_table,
            "source_identity": row.source_identity,
            "source_reference": row.source_reference,
            "failure_reason": row.failure_reason,
            "attempts": row.attempts,
        }
        for row in rows
    ]


__all__ = [
    "GenerationStatus",
    "IndexStatus",
    "describe_generation",
    "failed_documents",
    "index_status",
]
