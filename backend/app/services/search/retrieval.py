"""Top-k vector retrieval. Infrastructure only.

This module embeds a query, compares it against one generation's vectors, and
returns rows with their source provenance. It does not call a model with the
results, assemble a prompt, keep conversation state or answer in Hebrew. Those
are Phase 11's, and putting any of them here would make the retrieval layer
untestable on its own.

Two rules decide whether a similarity score means anything.

**Scope before compare.** The active generation is resolved first and every
candidate chunk is filtered to it inside the same statement, before the
distance operator is applied. Querying across generations and trusting pgvector
to reject the mismatches would not work - pgvector compares any two vectors of
equal width quite happily, and two different models can share a width. The
result would be a ranked list that looks completely normal and is meaningless.

**Refuse rather than approximate.** If the configured backend is not the one
that built the active generation, retrieval raises instead of embedding the
query. A query vector from a different model has no defined relationship to
the stored ones, and returning something is worse than returning nothing.

No database transaction is ever open while the query embedding runs, and the
generation the vector belongs to is re-checked *by the search statement
itself* - a cutover mid-query means a retry, never a search of one space with
another space's vector.

The metric is **cosine distance** (pgvector's ``<=>``), fixed for the phase and
recorded here rather than chosen per call. Switching metrics between
generations would silently change what "closest" means.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from sqlalchemy import Select, select, true
from sqlalchemy.orm import Session, sessionmaker

from app.core.logging import get_logger
from app.models.search import SearchChunk, SearchDocument, SearchIndexGeneration
from app.services.ai.embedding_types import EmbeddingBackend
from app.services.search import repository
from app.services.search.builders import INDEX_DOCUMENT_VERSION
from app.services.search.documents import CHUNK_VERSION
from app.services.search.embedding import compatibility_key, validate_embeddings
from app.services.search.exceptions import (
    EmbeddingBackendError,
    IncompatibleGenerationError,
    NoActiveGenerationError,
)
from app.services.search.filters import NO_FILTERS, SearchFilters, visibility_predicates

#: The similarity metric, fixed for Phase 10. Cosine distance: 0 identical,
#: 2 opposite. Recorded on every result so a caller never has to guess whether
#: a smaller number is better.
METRIC = "cosine"

DEFAULT_LIMIT = 10

#: How many times a query re-resolves and re-embeds when a cutover lands
#: mid-flight. More than one because a rebuild finishing during a query is
#: ordinary; bounded because a deployment cutting over continuously should
#: fail visibly rather than spin.
MAX_RESOLUTION_ATTEMPTS = 3

COMPONENT = "search_index"

logger = get_logger(__name__)


@dataclass(frozen=True)
class SearchResult:
    """One retrieved chunk, with enough provenance to cite it later.

    Never only an internal row id. A result a reader cannot trace back to
    CHG0031234 or to a conversation is not usable as a citation, which is the
    entire reason Phase 11 will want these.
    """

    source_kind: str
    source_table: str
    source_identity: str
    source_reference: str | None
    chunk_index: int
    content: str
    distance: float
    metric: str
    generation_id: int
    document_id: int
    metadata: dict[str, Any]


@dataclass(frozen=True)
class ResolvedGeneration:
    """The generation a query is being answered from, as a plain value.

    Read in one short session and used after it closes, so the query embedding
    never runs behind an open read transaction. A detached ORM instance would
    work by accident; a value says so on purpose.
    """

    id: int
    compatibility_key: str
    dimension: int
    embedding_model: str
    embedding_model_version: str | None


def resolve_generation(session: Session, backend: EmbeddingBackend) -> ResolvedGeneration:
    """The generation this backend may query, or an explicit refusal."""
    generation = repository.active_generation(session)
    if generation is None:
        raise NoActiveGenerationError(
            "no search index generation is active; build one before querying"
        )
    expected = compatibility_key(backend, INDEX_DOCUMENT_VERSION, CHUNK_VERSION)
    if expected != generation.compatibility_key:
        raise IncompatibleGenerationError(
            "the configured embedding backend does not match the active generation; "
            "rebuild the index before querying"
        )
    if backend.dimension != generation.dimension:
        # Belt and braces: the compatibility key already carries the width, so
        # reaching here means a backend whose reported dimension disagrees with
        # the key it produced.
        raise IncompatibleGenerationError(
            "the configured embedding backend reports a different vector width "
            "than the active generation holds"
        )
    return ResolvedGeneration(
        id=generation.id,
        compatibility_key=generation.compatibility_key,
        dimension=generation.dimension,
        embedding_model=generation.embedding_model,
        embedding_model_version=generation.embedding_model_version,
    )


def embed_query(
    backend: EmbeddingBackend, generation: ResolvedGeneration, text: str
) -> tuple[float, ...]:
    """Embed one query string under the resolved generation's contract.

    ``embed_query``, not ``embed``: the model is asymmetric, and a question
    carries a retrieval instruction that a stored passage must not. The
    instruction is applied inside the backend seam and never reaches the
    caller's ``text``, which is still the user's own words.

    Called with **no database session open**. The embedding backend is the
    slowest thing in a query, and holding a read transaction across it would
    pin a connection for the duration of every search.
    """
    try:
        result = backend.embed_query(text)
    except EmbeddingBackendError:
        raise
    except Exception as exc:  # noqa: BLE001
        raise EmbeddingBackendError(f"the embedding backend raised {type(exc).__name__}") from None
    vectors = validate_embeddings(
        result,
        expected_count=1,
        generation_dimension=generation.dimension,
        generation_model=generation.embedding_model,
        generation_model_version=generation.embedding_model_version,
    )
    return vectors[0]


def build_query(
    generation_id: int,
    compatibility_key: str,
    vector: Any,
    *,
    limit: int,
    source_kinds: tuple[str, ...] | None = None,
    source_tables: tuple[str, ...] | None = None,
    filters: SearchFilters = NO_FILTERS,
) -> Select[Any]:
    """One statement that proves the generation is still active *and* searches it.

    The shape is a guard row left-joined to a lateral top-k, and it is that
    shape for one reason: a single statement takes a single snapshot. Asking
    "is A still active?" and then searching A are two statements, and under
    READ COMMITTED the second one gets its own snapshot - so a cutover
    committing between them produces a perfectly ordinary looking result list
    drawn from a generation that is no longer the one answering queries. The
    check passed, and it described the past.

    Here the guard is a row source. If ``search_index_generations`` does not
    hold this id as active with this compatibility key *in the snapshot the
    search runs in*, the guard yields nothing, the join yields nothing, and the
    caller gets zero rows. If it does, the lateral is correlated to the guard's
    own id, so the candidate chunks are scoped by the very row that proved the
    generation current.

    That leaves the two zero-row cases needing to be told apart, which the outer
    join does:

    ============================  ==========================================
    no rows at all                the generation is no longer active
    one row, ``document_id`` NULL still active, nothing matched the query
    n rows with a document id     results
    ============================  ==========================================

    Collapsing those two into "empty list" would turn a cutover into a
    confident "no results found", which is the worst of the three answers: it
    is wrong, and it looks fine.
    """
    guard = (
        select(SearchIndexGeneration.id.label("generation_id"))
        .where(
            SearchIndexGeneration.id == generation_id,
            SearchIndexGeneration.status == repository.STATUS_ACTIVE,
            SearchIndexGeneration.compatibility_key == compatibility_key,
        )
        .subquery("active_generation")
    )

    distance = SearchChunk.embedding.cosine_distance(vector).label("distance")
    matches = (
        select(
            SearchDocument.source_kind.label("source_kind"),
            SearchDocument.source_table.label("source_table"),
            SearchDocument.source_identity.label("source_identity"),
            SearchDocument.source_reference.label("source_reference"),
            SearchDocument.extra.label("extra"),
            SearchDocument.id.label("document_id"),
            SearchChunk.chunk_index.label("chunk_index"),
            SearchChunk.content.label("content"),
            distance,
        )
        .join(SearchDocument, SearchDocument.id == SearchChunk.document_id)
        .where(
            # Correlated to the guard, not to a Python variable. This is what
            # makes the scoping and the proof the same fact.
            SearchDocument.generation_id == guard.c.generation_id,
            SearchDocument.status == repository.DOC_CURRENT,
        )
    )
    # Every metadata constraint lands here: in the same WHERE as the join,
    # *above* the ORDER BY and LIMIT below. That placement is the whole point.
    # Ranking first and filtering the rows afterwards answers a different
    # question - if the nearest ten chunks all belong to other records, a
    # post-filter returns nothing while the evidence the question asked about
    # sits just outside the cut, indexed and current and unreachable.
    for predicate in filters.merged_with(
        source_kinds=source_kinds, source_tables=source_tables
    ).predicates():
        matches = matches.where(predicate)
    # What is shown nowhere is ranked nowhere: a hidden request is not evidence for an answer.
    for predicate in visibility_predicates():
        matches = matches.where(predicate)

    # Ordering is (distance, document_id, chunk_index). Ties are real - two
    # identical descriptions produce identical vectors - and without the second
    # and third keys the same query would return a different order on different
    # runs, which makes any test of retrieval worthless.
    matches = (
        matches.order_by(distance.asc(), SearchDocument.id.asc(), SearchChunk.chunk_index.asc())
        .limit(limit)
        .lateral("matches")
    )

    return select(
        guard.c.generation_id,
        matches.c.source_kind,
        matches.c.source_table,
        matches.c.source_identity,
        matches.c.source_reference,
        matches.c.extra,
        matches.c.document_id,
        matches.c.chunk_index,
        matches.c.content,
        matches.c.distance,
    ).select_from(guard.outerjoin(matches, true()))


def search(
    session_factory: sessionmaker[Session],
    backend: EmbeddingBackend,
    query: str,
    *,
    limit: int = DEFAULT_LIMIT,
    source_kinds: tuple[str, ...] | None = None,
    source_tables: tuple[str, ...] | None = None,
    filters: SearchFilters = NO_FILTERS,
    max_attempts: int = MAX_RESOLUTION_ATTEMPTS,
) -> list[SearchResult]:
    """Top-k chunks from the active generation, with provenance.

    Three steps, and the shape of them is the point:

    1. resolve the active generation in a short session, and **close it**
    2. embed the query with no database transaction open
    3. open a new session and run one statement that re-proves the generation
       and searches it together

    Step 2 is outside any transaction because the embedding backend is the
    slowest thing in a query; holding a read open across it would pin a
    connection for the duration of every search.

    Step 3 is one statement because two would not be enough. The vector
    produced in step 2 belongs to the generation resolved in step 1, and a
    cutover can land at any point after that - including after a separate
    confirming SELECT had already returned. Searching the new generation with
    the old generation's vector compares against whichever embedding space won
    the race: a ranked list that looks entirely normal and means nothing.

    A cutover therefore causes a retry rather than a wrong answer. Retries are
    bounded: under pathological churn this fails loudly instead of looping.

    ``filters`` narrows which records may be ranked at all, inside the same
    statement. An empty filter set produces no predicates, so a caller that
    passes none gets exactly the query it always got.
    """
    if limit < 1:
        raise ValueError("limit must be at least 1")

    for _attempt in range(max(1, max_attempts)):
        with session_factory() as session:
            resolved = resolve_generation(session, backend)

        vector = embed_query(backend, resolved, query)

        with session_factory() as session:
            statement = build_query(
                resolved.id,
                resolved.compatibility_key,
                list(vector),
                limit=limit,
                source_kinds=source_kinds,
                source_tables=source_tables,
                filters=filters,
            )
            rows = session.execute(statement).all()

        if not rows:
            # The guard row was absent in the statement snapshot: this
            # generation stopped being the active one, so the vector in hand
            # describes a space nothing reads any more. Resolve again and
            # re-embed rather than search the new one with it.
            logger.info(
                "search_query_generation_changed",
                extra={"component": COMPONENT, "resolved_generation_id": resolved.id},
            )
            continue

        if rows[0].document_id is None:
            # The generation was still active and simply held nothing close
            # enough - a real, correct empty answer, and a different fact from
            # the one above.
            return []

        return [
            SearchResult(
                source_kind=row.source_kind,
                source_table=row.source_table,
                source_identity=row.source_identity,
                source_reference=row.source_reference,
                chunk_index=row.chunk_index,
                content=row.content,
                distance=float(row.distance),
                metric=METRIC,
                # From the statement, not from the Python variable: this is the
                # generation the rows were actually drawn from.
                generation_id=row.generation_id,
                document_id=row.document_id,
                metadata=row.extra or {},
            )
            for row in rows
        ]

    raise IncompatibleGenerationError(
        "the active generation changed while every query embedding was in flight; "
        "retry once the rebuild has settled"
    )


__all__ = [
    "DEFAULT_LIMIT",
    "NO_FILTERS",
    "SearchFilters",
    "MAX_RESOLUTION_ATTEMPTS",
    "METRIC",
    "ResolvedGeneration",
    "SearchResult",
    "build_query",
    "embed_query",
    "resolve_generation",
    "search",
]
