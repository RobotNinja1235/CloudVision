"""The one door Phase 11 uses into Phase 10 retrieval.

Everything semantic goes through here, and this module calls
``retrieval.search`` and nothing else. It never reads ``search_chunks``, never
resolves a generation itself, and never assembles its own similarity query -
those are Phase 10's, along with the guarantees that come with them: one active
generation proven in the same statement as the search, bounded retry when a
cutover lands mid-query, and provenance on every row.

What this adds is the eligible population. A constraint the index cannot
express - a team, a service, a customer - is resolved authoritatively in SQL and
handed over as a ``SELECT``, so PostgreSQL narrows the candidates *before* the
vector ordering. The alternative, ranking globally and dropping rows
afterwards, returns nothing whenever the nearest chunks all belong to records
the question excluded.

No database transaction is open while the query is embedded. That is Phase 10's
rule and this module does not get to relax it: it passes the session factory
down rather than a session, so retrieval keeps owning its own short reads.
"""

from __future__ import annotations

from dataclasses import dataclass

from sqlalchemy import Select, select
from sqlalchemy.orm import Session, sessionmaker

from app.models.offline_knowledge import KnowledgeDocument
from app.models.search import SearchDocument, SearchIndexGeneration
from app.services.ai.embedding_types import EmbeddingBackend
from app.services.assistant import selection
from app.services.assistant.evidence import split_chunk
from app.services.assistant.plans import QuestionPlan, RecordRef
from app.services.assistant.structured_queries import eligible_identities
from app.services.assistant.support import content_words
from app.services.search import retrieval
from app.services.search.exceptions import (
    EmbeddingBackendError,
    IncompatibleGenerationError,
    NoActiveGenerationError,
)
from app.services.search.filters import SearchFilters
from app.services.search.knowledge_builders import (
    GENERAL_KNOWLEDGE_TABLE,
    SOURCE_GENERAL_KNOWLEDGE,
    build_general_knowledge_document,
)
from app.services.search.retrieval import SearchResult

DEFAULT_TOP_K = 8


@dataclass(frozen=True)
class RetrievalOutcome:
    """What retrieval produced, and whether it could run at all.

    ``unavailable`` is not the same as "found nothing", and collapsing them
    would let a missing index masquerade as an empty answer. No active
    generation means the index has not been built; that is worth saying out
    loud rather than reporting as absence of evidence.
    """

    results: list[SearchResult]
    unavailable_reason: str = ""

    @property
    def available(self) -> bool:
        return not self.unavailable_reason


def eligibility_for(plan: QuestionPlan) -> Select[tuple[str]] | None:
    """The population this plan permits, or None when it permits everything.

    Built from :func:`structured_queries.constraints` - the *same* function the
    structured count uses - so the two halves of a hybrid answer cannot be
    describing different sets of records. That is the entire reason this
    returns a query built there rather than predicates assembled here.

    Skipped only when the plan carries no constraint at all, since a subquery
    that excludes nothing is cost without meaning.
    """
    table = plan.source_tables[0] if plan.source_tables else None
    if table is None:
        return None
    if plan.filters.is_empty and plan.time_range is None:
        return None
    return eligible_identities(table, filters=plan.filters, time_range=plan.time_range)


def filters_for(plan: QuestionPlan) -> SearchFilters:
    """Translate a plan into constraints the retrieval statement can apply.

    **One population, defined once.** Every constraint the question carried -
    team, state, classification, and the time window on whichever axis was
    asked for - goes into the eligibility subquery against the authoritative
    mirror. None of it is re-expressed as index-metadata predicates here.

    That is a deliberate correction rather than an omission. ``SearchFilters``
    can bound ``source_version``, and ``source_version`` is the indexed
    document's *update* stamp. Using it for a question about when records were
    *opened* silently answers a different question, and it brackets inclusively
    (``<=``) where the structured half brackets half-open (``<``), so even the
    matching axis disagreed at the boundary. The mirror column named by the
    plan's ``TimeAxis`` is the only authority for both halves.

    ``source_tables`` stays a direct predicate: it scopes which documents exist
    to rank, which is a property of the corpus rather than of the population.
    """
    if plan.technology_subject:
        return SearchFilters(
            source_kinds=(SOURCE_GENERAL_KNOWLEDGE,),
            source_tables=(GENERAL_KNOWLEDGE_TABLE,),
            source_identities=plan.knowledge_keys,
        )
    if plan.open_concept:
        # No article was named, so none is required - but nothing outside the library may be
        # ranked: a conceptual question is never answered from a ticket that reads like it.
        return SearchFilters(
            source_kinds=(SOURCE_GENERAL_KNOWLEDGE,),
            source_tables=(GENERAL_KNOWLEDGE_TABLE,),
        )

    exact = tuple(ref.sys_id for ref in plan.exact_records if ref.sys_id)
    if exact:
        # A record was named outright. It is the subject regardless of any
        # window the sentence also carried - the window describes which records
        # to consider, not which named record to believe in.
        return SearchFilters(source_tables=plan.source_tables, source_identities=exact)

    # **A constraint with nowhere to apply must not become no constraint.** A
    # service-scoped turn with no table scope produced `source_tables=()`,
    # `source_identities=()` and `eligible_identities=None` - globally
    # unconstrained retrieval, free to decorate a MongoDB answer with any
    # document in the corpus. The structured half had resolved the service; the
    # semantic half was told nothing about it.
    if not plan.filters.retrievable_only and eligibility_for(plan) is None:
        return SearchFilters(source_tables=plan.source_tables, source_identities=())

    return SearchFilters(
        source_tables=plan.source_tables,
        eligible_identities=eligibility_for(plan),
    )


def _spread(results: list[SearchResult], limit: int, *, per_document: int) -> list[SearchResult]:
    """The best chunks of each article first, then the best of the rest, in ranked order."""
    taken: dict[str, int] = {}
    chosen: list[int] = []
    for index, result in enumerate(results):
        if taken.get(result.source_identity, 0) < per_document:
            taken[result.source_identity] = taken.get(result.source_identity, 0) + 1
            chosen.append(index)
    for index in range(len(results)):
        if len(chosen) >= limit:
            break
        if index not in chosen:
            chosen.append(index)
    return [results[index] for index in sorted(chosen[:limit])]


def _open_concept_candidates(
    results: list[SearchResult], question: str, limit: int
) -> list[SearchResult]:
    """Rerank a bounded vector shortlist by the subject words, never by article identity.

    E5 can put an exact answer far below rank 8 for an unnamed concept. The answer
    selector cannot recover an article it never receives. This only reorders *current*
    general-knowledge chunks already retrieved from the active generation; it does not
    widen the corpus, embed another query, or add chunks to the model's eight-result page.
    No lexical overlap leaves the vector order untouched, so a fabricated word is not
    promoted merely because a different article happens to rank nearby.
    """
    wanted = selection.question_terms(question)
    if not wanted:
        return results[:limit]
    ranked = sorted(
        enumerate(results),
        key=lambda item: (-len(wanted & content_words(split_chunk(item[1].content)[1])), item[0]),
    )
    return [result for _, result in ranked[:limit]]


def _indexed_current(
    session_factory: sessionmaker[Session], keys: tuple[str, ...], results: list[SearchResult]
) -> tuple[set[str], str]:
    """``(keys, reason)``: the articles the active generation holds exactly as they are now.

    An article counts only if its current imported row exists, the index holds a document for it
    that is marked current, and that document's hash is the one the builder would produce from
    the row today. ``reason`` is set instead when there is no active generation to compare with,
    or the results came from another one.
    """
    with session_factory() as session:
        active_id = session.execute(
            select(SearchIndexGeneration.id).where(SearchIndexGeneration.status == "active")
        ).scalar_one_or_none()
        if active_id is None or (results and results[0].generation_id != active_id):
            return set(), "incompatible_generation"
        current = (
            session.execute(
                select(KnowledgeDocument).where(
                    KnowledgeDocument.canonical_key.in_(keys),
                    KnowledgeDocument.is_current.is_(True),
                )
            )
            .scalars()
            .all()
        )
        indexed = (
            session.execute(
                select(SearchDocument).where(
                    SearchDocument.generation_id == active_id,
                    SearchDocument.source_kind == SOURCE_GENERAL_KNOWLEDGE,
                    SearchDocument.source_table == GENERAL_KNOWLEDGE_TABLE,
                    SearchDocument.source_identity.in_(keys),
                )
            )
            .scalars()
            .all()
        )
    expected = {
        row.canonical_key: build_general_knowledge_document(row).document_hash for row in current
    }
    stored = {row.source_identity: row for row in indexed}
    return (
        {
            key
            for key in keys
            if key in expected
            and key in stored
            and stored[key].status == "current"
            and stored[key].document_hash == expected[key]
        },
        "",
    )


def retrieve(
    session_factory: sessionmaker[Session],
    backend: EmbeddingBackend,
    plan: QuestionPlan,
    *,
    top_k: int = DEFAULT_TOP_K,
) -> RetrievalOutcome:
    """Search the active generation within the population this plan allows."""
    # The question as typed. `semantic_query` is only set when the plan
    # genuinely wants to search for something other than the question; falling
    # back to the normalized copy would embed a reflowed version of the user's
    # words, which is not what they asked.
    query = plan.semantic_query or plan.question
    # A question that sets two technologies side by side needs both of them in front of the
    # model. Ranked by one vector, the chunks of whichever article reads more like the
    # question fill the page and the other article never appears.
    spread = bool(plan.technology_subject) and len(plan.technologies) >= 2
    # The library is small, but E5 placed an exact load-balancer answer at vector rank 247.
    # Read a bounded *reference-only* shortlist and still pass only top_k chunks to the
    # answer selector. Operational records never take this broader path.
    if plan.open_concept:
        candidate_limit = max(top_k, min(top_k * 32, 256))
    elif spread:
        candidate_limit = max(top_k, min(top_k * 4, 48))
    else:
        candidate_limit = top_k
    try:
        results = retrieval.search(
            session_factory,
            backend,
            query,
            limit=candidate_limit,
            filters=filters_for(plan),
        )
    except NoActiveGenerationError:
        return RetrievalOutcome(results=[], unavailable_reason="no_active_generation")
    except IncompatibleGenerationError:
        # Either the configured backend does not match the active generation,
        # or activation churned through every retry. Both mean "cannot answer
        # semantically right now" and neither means "nothing matched".
        return RetrievalOutcome(results=[], unavailable_reason="incompatible_generation")
    except EmbeddingBackendError:
        # A real embedding backend is a network call, and a network call can
        # fail. It fails here rather than at import: the backend is asked for
        # its dimension to prove compatibility, and that is the first thing
        # that touches the service.
        #
        # Reported as unavailable, never as absence of evidence. The message
        # carries nothing from the exception - an embedding base URL can hold
        # a deployment key in its path, and this string reaches an operator log.
        return RetrievalOutcome(results=[], unavailable_reason="embedding_backend_unavailable")
    if spread:
        results = _spread(
            results, top_k, per_document=max(2, top_k // max(len(plan.knowledge_keys), 1))
        )
    if plan.technology_subject:
        # A file that exists in the repository or a current imported row is
        # not necessarily represented in the active generation. Compare the
        # exact representation the builder would produce now, not timestamps.
        current, reason = _indexed_current(session_factory, plan.knowledge_keys, results)
        if reason:
            return RetrievalOutcome(results=[], unavailable_reason=reason)
        if not results or any(key not in current for key in plan.knowledge_keys):
            return RetrievalOutcome(results=[], unavailable_reason="knowledge_not_indexed")
    elif plan.open_concept and results:
        # No article was required, so none is waited for - but an article the index holds in
        # a form older than the library's is not presented as what the library says now. It
        # is left out, and if nothing is left the index is what needs attention.
        identities = tuple(dict.fromkeys(result.source_identity for result in results))
        current, reason = _indexed_current(session_factory, identities, results)
        if reason:
            return RetrievalOutcome(results=[], unavailable_reason=reason)
        results = [result for result in results if result.source_identity in current]
        if not results:
            return RetrievalOutcome(results=[], unavailable_reason="knowledge_not_indexed")
        results = _open_concept_candidates(results, query, top_k)
    return RetrievalOutcome(results=results)


def exact_identities(refs: tuple[RecordRef, ...]) -> set[str]:
    return {ref.sys_id for ref in refs if ref.sys_id}


def exact_identities_for(plan: QuestionPlan, table: str) -> tuple[str, ...]:
    """The named records belonging to one dataset, for the structured half.

    Scoped by table because a structured request names one, and a question can
    name records in two: passing an incident's sys_id to a query over
    ``change_request`` would match nothing and silently turn a resolved
    reference into an empty answer.

    Ordered, so a lookup over several records is stable between runs.
    """
    return tuple(ref.sys_id for ref in plan.exact_records if ref.table == table and ref.sys_id)


__all__ = [
    "DEFAULT_TOP_K",
    "RetrievalOutcome",
    "eligibility_for",
    "exact_identities",
    "filters_for",
    "retrieve",
]
