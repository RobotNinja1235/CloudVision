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

from sqlalchemy import Select
from sqlalchemy.orm import Session, sessionmaker

from app.services.ai.embedding_types import EmbeddingBackend
from app.services.assistant.plans import QuestionPlan, RecordRef
from app.services.assistant.structured_queries import eligible_identities
from app.services.search import retrieval
from app.services.search.exceptions import (
    EmbeddingBackendError,
    IncompatibleGenerationError,
    NoActiveGenerationError,
)
from app.services.search.filters import SearchFilters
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
    try:
        results = retrieval.search(
            session_factory,
            backend,
            query,
            limit=top_k,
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
