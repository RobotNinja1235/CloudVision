"""Incremental refresh and reconciliation against the active generation.

The two entry points here differ only in how much they are willing to look at.

``refresh`` walks the forward candidate query - every eligible record with no
proven current representation - and is what the scheduled job and the post-sync
hook use. ``reconcile`` does that and then runs the reverse pass, which is the
part that can *remove* things and therefore the part that needs the whole
picture rather than a list of identities a sync happened to mention.

``refresh_targets`` is the narrow one: the identities a sync page just
committed. It is an optimisation and nothing depends on it for correctness. If
the process dies before it runs, if the in-memory list is lost, if the hook is
disabled entirely - the forward candidate query still finds those records,
because it asks about index state rather than about what happened recently.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass, field
from typing import Any

from sqlalchemy import Engine
from sqlalchemy.orm import Session, sessionmaker

from app.core.logging import get_logger
from app.models.search import SearchIndexGeneration
from app.models.servicenow import SERVICENOW_INDEXED_TABLES
from app.services.ai.embedding_types import EmbeddingBackend
from app.services.search import authority as authority_module
from app.services.search import repository
from app.services.search.builders import INDEX_DOCUMENT_VERSION
from app.services.search.documents import CHUNK_VERSION
from app.services.search.embedding import compatibility_key
from app.services.search.exceptions import (
    IncompatibleGenerationError,
    NoActiveGenerationError,
)
from app.services.search.freshness import (
    count_candidates,
    servicenow_candidates,
    whatsapp_candidates,
)
from app.services.search.indexing import DocumentIndexer, IndexCounters
from app.services.search.knowledge_refresh import (
    affected_company_documents,
    live_knowledge_keys,
    outstanding_knowledge,
)
from app.services.search.locks import DEFAULT_BARRIER_WAIT_SECONDS
from app.services.search.reconciliation import (
    DEFAULT_PAGE_SIZE,
    ReconciliationCounters,
    reconcile,
    retirement_barrier,
)
from app.services.search.sources import current_whatsapp_boundary, load_servicenow_documents

logger = get_logger(__name__)

COMPONENT = "search_index"


@dataclass
class RefreshOutcome:
    """What one refresh or reconciliation pass did."""

    generation_id: int
    dry_run: bool = False
    counters: IndexCounters = field(default_factory=IndexCounters)
    reconciliation: ReconciliationCounters | None = None
    pending_work: dict[str, int] = field(default_factory=dict)

    def as_dict(self) -> dict[str, Any]:
        payload: dict[str, Any] = {
            "generation_id": self.generation_id,
            "dry_run": self.dry_run,
            **self.counters.as_dict(),
        }
        if self.reconciliation is not None:
            payload.update(self.reconciliation.as_dict())
        if self.pending_work:
            payload["pending_work"] = self.pending_work
        return payload


class SearchIndexService:
    """Keeps the active generation aligned with its sources."""

    def __init__(
        self,
        session_factory: sessionmaker[Session],
        backend: EmbeddingBackend,
        *,
        batch_size: int | None = None,
        engine: Engine | None = None,
        barrier_wait_seconds: float = DEFAULT_BARRIER_WAIT_SECONDS,
    ) -> None:
        self._session_factory = session_factory
        self._backend = backend
        self._indexer = DocumentIndexer(
            session_factory,
            backend,
            engine=engine,
            barrier_wait_seconds=barrier_wait_seconds,
            # Incremental work only ever belongs in the generation that is
            # answering queries. Publishing into one that has been superseded
            # mid-pass would file the work where nobody reads it while the
            # record stays missing from the generation that is.
            # Ordinary, always. This service is the runtime path - the
            # post-sync hook, the scheduled refresh, forward reconciliation -
            # and none of it may write a generation that is not the one
            # answering queries. There is deliberately no parameter for this:
            # a privileged capability is obtainable only from a live cutover
            # scope, and this class never has one.
            authority=authority_module.ORDINARY,
            **({"batch_size": batch_size} if batch_size else {}),
        )

    # -- resolving the space to write into ---------------------------------

    def require_active(self, session: Session) -> SearchIndexGeneration:
        """The generation incremental work may write into.

        The compatibility check is not ceremony. A deployment that changed
        embedding model or document framework has an active generation whose
        vectors this backend cannot produce comparable ones for; writing new
        vectors into it would put two spaces in one retrieval path, and every
        similarity score computed across them afterwards would be fiction.
        """
        generation = repository.active_generation(session)
        if generation is None:
            raise NoActiveGenerationError(
                "no search index generation is active; run the initial build first"
            )
        expected = compatibility_key(self._backend, INDEX_DOCUMENT_VERSION, CHUNK_VERSION)
        if expected != generation.compatibility_key:
            raise IncompatibleGenerationError(
                "the configured embedding backend is not compatible with the active "
                "generation; a full rebuild is required before incremental work can "
                "continue"
            )
        return generation

    # -- passes -------------------------------------------------------------

    def refresh(
        self, *, dry_run: bool = False, page_size: int = DEFAULT_PAGE_SIZE
    ) -> RefreshOutcome:
        """Forward pass over everything that owes work.

        The generation and the WhatsApp projection are resolved in a session
        that is closed before any indexing starts. Holding it open would put a
        source read transaction behind every embedding call in the pass.
        """
        with self._session_factory() as session:
            generation = self.require_active(session)
            outcome = RefreshOutcome(generation_id=generation.id, dry_run=dry_run)
            if dry_run:
                outcome.pending_work = self._pending_work(session, generation)
                return outcome
            boundary = current_whatsapp_boundary(session)

        outcome.counters = reconcile(
            self._session_factory,
            generation,
            self._indexer,
            reverse=False,
            whatsapp_boundary=boundary,
            page_size=page_size,
        ).repaired
        return outcome

    def reconcile(
        self, *, dry_run: bool = False, page_size: int = DEFAULT_PAGE_SIZE
    ) -> RefreshOutcome:
        """Forward pass, then the reverse pass that retires what no longer fits."""
        with self._session_factory() as session:
            generation = self.require_active(session)
            outcome = RefreshOutcome(generation_id=generation.id, dry_run=dry_run)
            if dry_run:
                outcome.pending_work = self._pending_work(session, generation)
                return outcome
            boundary = current_whatsapp_boundary(session)

        counters = reconcile(
            self._session_factory,
            generation,
            self._indexer,
            whatsapp_boundary=boundary,
            page_size=page_size,
        )
        outcome.counters = counters.repaired
        outcome.reconciliation = counters
        logger.info(
            "search_reconciliation_finished",
            extra={"component": COMPONENT, **outcome.as_dict()},
        )
        return outcome

    def refresh_targets(self, source_table: str, sys_ids: list[str]) -> IndexCounters:
        """Refresh the identities a sync page just committed.

        Called after the source transaction has committed, never inside it.
        An embedding failure here can therefore do nothing worse than leave
        index work owed - which the forward candidate query will find anyway.
        """
        if not sys_ids or source_table not in SERVICENOW_INDEXED_TABLES:
            return IndexCounters()
        with self._session_factory() as session:
            generation = self.require_active(session)
            documents = load_servicenow_documents(session, source_table, sys_ids)
        return self._indexer.index(generation, documents)

    def refresh_company_knowledge(
        self,
        *,
        service_ids: Sequence[str] = (),
        customer_ids: Sequence[int] = (),
        system_ids: Sequence[int] = (),
    ) -> IndexCounters:
        """Re-index the documents one company-knowledge edit changed.

        Called after the operator's transaction has committed, never inside it.
        That ordering is the whole contract: an embedding backend that is down
        must not be able to roll back a knowledge profile somebody just spent
        twenty minutes writing. The worst this can do is leave index work
        owed, and owed work is what the forward pass exists to find.

        The affected set is resolved through the graph rather than guessed -
        renaming a customer changes every service profile that lists one of its
        systems - and it is a handful of documents, not the corpus.
        """
        with self._session_factory() as session:
            generation = self.require_active(session)
            documents = affected_company_documents(
                session,
                service_ids=service_ids,
                customer_ids=customer_ids,
                system_ids=system_ids,
            )
        if not documents:
            return IndexCounters()
        return self._indexer.index(generation, documents)

    def retire_company_knowledge(self) -> int:
        """Retire knowledge representations whose source is gone.

        Deletion is the one company-knowledge edit a forward refresh cannot
        express: there is no document to rebuild, only one that should stop
        answering. Runs under the same exclusive barrier as any other
        retirement, and re-checks eligibility inside the UPDATE.
        """
        with retirement_barrier(self._indexer), self._session_factory() as session:
            generation = self.require_active(session)
            retired = repository.retire_vanished_knowledge(
                session,
                generation.id,
                sorted(live_knowledge_keys(session)),
                authority=self._indexer.authority,
            )
            session.commit()
        return retired

    # -- internals ----------------------------------------------------------

    def _pending_work(self, session: Session, generation: SearchIndexGeneration) -> dict[str, int]:
        """How much work exists, without building or embedding anything."""
        pending = {
            table: count_candidates(session, servicenow_candidates(generation.id, table))
            for table in SERVICENOW_INDEXED_TABLES
        }
        boundary = current_whatsapp_boundary(session)
        pending["whatsapp"] = count_candidates(
            session, whatsapp_candidates(generation.id, boundary)
        )
        # Knowledge work is counted by building the documents and asking the
        # ordinary freshness rule. A count derived from timestamps would report
        # zero for the two cases this corpus actually hits - a deleted row and
        # a builder change - and a dry run that under-reports is worse than one
        # that costs a few queries. Nothing is embedded to answer it.
        pending.update(outstanding_knowledge(session, generation.id))
        return {table: count for table, count in pending.items() if count}


__all__ = ["RefreshOutcome", "SearchIndexService"]
