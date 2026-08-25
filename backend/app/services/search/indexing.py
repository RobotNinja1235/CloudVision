"""Turning decisions into vectors, and vectors into published representations.

The order of operations here is the phase's main safety property, so it is
worth stating plainly:

1. read the existing representations for a batch, and decide;
2. embed **outside every transaction**;
3. publish each document in its own short transaction.

Nothing in step 2 holds a database transaction open. That is what keeps a slow
or dead embedding backend from holding locks across a model call, and - far
more importantly - it is why an embedding failure can never roll back the
ServiceNow commit that preceded it. The mirror is authority; the index is a
derived projection, and a projection must never be able to veto its source.

Publication is per document rather than per batch for the same reason at a
smaller scale: one poisonous record must not discard the fifty that were built
correctly alongside it.
"""

from __future__ import annotations

from collections.abc import Iterable, Iterator, Sequence
from contextlib import contextmanager
from dataclasses import dataclass, field
from datetime import UTC, datetime

from sqlalchemy import Engine
from sqlalchemy.orm import Session, sessionmaker

from app.core.logging import get_logger
from app.models.search import SearchIndexGeneration
from app.services.ai.embedding_types import EmbeddingBackend
from app.services.search import authority as authority_module
from app.services.search import repository
from app.services.search.documents import SearchableDocument
from app.services.search.embedding import validate_embeddings
from app.services.search.exceptions import (
    EmbeddingBackendError,
    EmbeddingContractError,
    SearchIndexError,
)
from app.services.search.freshness import Decision, IndexAction, decide
from app.services.search.locks import DEFAULT_BARRIER_WAIT_SECONDS, writer_barrier

logger = get_logger(__name__)

COMPONENT = "search_index"

#: How many documents are decided, embedded and published together. Small
#: enough that a failed batch loses little work, large enough that a real
#: backend is not called once per record.
DEFAULT_BATCH_SIZE = 50

#: Failure codes stored on a document row. Codes, never provider messages: the
#: row is read by an operator and by a status endpoint, and a backend body can
#: quote the very text that was being embedded.
FAILURE_BACKEND = "embedding_backend_error"
FAILURE_CONTRACT = "embedding_contract_error"
FAILURE_PERSISTENCE = "persistence_error"


@dataclass
class IndexCounters:
    """What a pass saw and did.

    ``skipped_unchanged`` and ``touched`` are the two counters worth watching.
    A healthy deployment shows a large skipped count, a small touched count
    and a tiny embedded count; embedded rising to match scanned means the
    hash has stopped doing its job and every cycle is paying for the model.
    """

    scanned: int = 0
    indexed: int = 0
    replaced: int = 0
    touched: int = 0
    skipped_unchanged: int = 0
    failed: int = 0
    #: Work this pass built but did not write, because a faster worker had
    #: already stored something newer for the same record. Not a failure and
    #: not owed work - the index is already ahead of what this pass carried.
    superseded: int = 0
    embed_calls: int = 0
    chunks_written: int = 0

    @property
    def embedded(self) -> int:
        return self.indexed + self.replaced

    def merge(self, other: IndexCounters) -> None:
        self.scanned += other.scanned
        self.indexed += other.indexed
        self.replaced += other.replaced
        self.touched += other.touched
        self.skipped_unchanged += other.skipped_unchanged
        self.failed += other.failed
        self.superseded += other.superseded
        self.embed_calls += other.embed_calls
        self.chunks_written += other.chunks_written

    def as_dict(self) -> dict[str, int]:
        return {
            "scanned": self.scanned,
            "indexed": self.indexed,
            "replaced": self.replaced,
            "touched": self.touched,
            "skipped_unchanged": self.skipped_unchanged,
            "failed": self.failed,
            "superseded": self.superseded,
            "embedded": self.embedded,
            "embed_calls": self.embed_calls,
            "chunks_written": self.chunks_written,
        }


@dataclass
class _Planned:
    document: SearchableDocument
    decision: Decision
    existing_id: int | None
    #: True when a good representation is currently retrievable for this
    #: identity. It must survive until the replacement commits.
    protects_current: bool
    #: The hash of what was stored when this plan was made. Every guarded
    #: write pins itself to it, so a decision taken against one representation
    #: can never be applied to a different one that arrived meanwhile.
    stored_hash: str | None = None
    chunks: tuple[str, ...] = field(default_factory=tuple)


class DocumentIndexer:
    """Embeds and publishes searchable documents into one generation.

    Holds a session factory rather than a session: publication needs its own
    transaction boundaries, and borrowing a caller's session would put the
    whole pass into one transaction - exactly the thing that must not happen.
    """

    def __init__(
        self,
        session_factory: sessionmaker[Session],
        backend: EmbeddingBackend,
        *,
        batch_size: int = DEFAULT_BATCH_SIZE,
        engine: Engine | None = None,
        barrier_wait_seconds: float = DEFAULT_BARRIER_WAIT_SECONDS,
        authority: authority_module.WriteAuthority = authority_module.ORDINARY,
    ) -> None:
        self._session_factory = session_factory
        self._backend = backend
        self._batch_size = max(1, batch_size)
        #: Used only for the shared writer barrier. None in unit tests, where
        #: the row-level guards remain the guarantee that matters.
        self._engine = engine
        self._barrier_wait_seconds = barrier_wait_seconds
        #: The capability every write carries into SQL. ORDINARY - the active
        #: generation and nothing else - is the default precisely because the
        #: dangerous case is a runtime writer that has been overtaken by a
        #: cutover, and a default that let it write would be the bug.
        self._authority = authority
        self._barrier_held = False

    @property
    def engine(self) -> Engine | None:
        """The engine used for the writer barrier, for callers that need it too."""
        return self._engine

    @contextmanager
    def barrier_already_held(self) -> Iterator[None]:
        """Publish without re-taking the barrier, because the caller holds it.

        The cutover holds the barrier *exclusively* and then runs a final
        catch-up through this indexer. Those publications must not try to take
        the shared side: the barrier lives on its own connection, so the same
        thread asking for shared while holding exclusive would wait for itself
        until the deadline and then fail the cutover.

        Process-local state describing a process-local fact - this call stack
        already holds the barrier - rather than a substitute for it.
        """
        previous = self._barrier_held
        self._barrier_held = True
        try:
            yield
        finally:
            self._barrier_held = previous

    @contextmanager
    def using(self, authority: authority_module.WriteAuthority) -> Iterator[None]:
        """Write under a different capability for the duration of the block.

        The cutover coordinator is the only caller that has anything to pass.
        A privileged capability exists only inside the scope that minted it, so
        this cannot be used to elevate an ordinary indexer: there is nothing to
        hand it that is both privileged and alive unless the caller is inside
        that scope.

        A capability that has already expired is refused here rather than at
        the first write. Both refuse - the repository re-reads ``statuses`` on
        every statement - but failing at the swap names the actual mistake
        instead of surfacing three frames later as a write that did nothing.

        Restores the previous authority on the way out, so a cutover that fails
        cannot leave the indexer permanently privileged.
        """
        if not isinstance(authority, authority_module.WriteAuthority):
            raise authority_module.ForgedAuthorityError(
                "an indexer can only be switched into a capability issued by a cutover "
                "coordinator, not into an arbitrary authority-shaped value"
            )
        # Raises for a capability that is expired, was never issued, or belongs
        # to a different cutover. Not the last word: the repository re-reads the
        # permitted statuses on every statement, so one that expires between
        # here and the write still fails the write.
        _ = authority.statuses
        previous = self._authority
        self._authority = authority
        try:
            yield
        finally:
            self._authority = previous

    @property
    def authority(self) -> authority_module.WriteAuthority:
        return self._authority

    @contextmanager
    def _publishing(self) -> Iterator[None]:
        """Hold the shared writer barrier for one publication transaction.

        Shared, so publishers never block each other. It exists so that the two
        operations which take it *exclusively* - reverse retirement and the
        cutover - can wait for in-flight publications instead of racing them.

        Scoped to the transaction, never around an embedding call: a barrier
        held across a model call would let one slow backend stall every cutover
        in the deployment.
        """
        if self._engine is None or self._barrier_held:
            yield
            return
        with writer_barrier(
            self._engine,
            exclusive=False,
            component=COMPONENT,
            wait_seconds=self._barrier_wait_seconds,
        ) as acquired:
            if not acquired:
                raise SearchIndexError(
                    "the search writer barrier is held; indexing will retry on the next pass"
                )
            yield

    @property
    def sessions(self) -> sessionmaker[Session]:
        """Short-lived sessions for callers that must close a read before embedding.

        Exposed rather than kept private because reconciliation has the same
        constraint this class does: find the work in one transaction, then let
        that transaction end before any model call. Handing out the factory is
        what lets it obey the rule instead of holding its own read open.
        """
        return self._session_factory

    def index(
        self,
        generation: SearchIndexGeneration,
        documents: Iterable[SearchableDocument],
        *,
        dry_run: bool = False,
    ) -> IndexCounters:
        """Bring a stream of documents up to date inside one generation."""
        totals = IndexCounters()
        batch: list[SearchableDocument] = []
        for document in documents:
            batch.append(document)
            if len(batch) >= self._batch_size:
                totals.merge(self._process(generation, batch, dry_run=dry_run))
                batch = []
        if batch:
            totals.merge(self._process(generation, batch, dry_run=dry_run))
        return totals

    # -- one batch ---------------------------------------------------------

    def _process(
        self,
        generation: SearchIndexGeneration,
        batch: Sequence[SearchableDocument],
        *,
        dry_run: bool,
    ) -> IndexCounters:
        counters = IndexCounters(scanned=len(batch))
        plans = self._plan(generation.id, batch)

        touch = [plan for plan in plans if plan.decision.action is IndexAction.TOUCH]
        work = [
            plan
            for plan in plans
            if plan.decision.action in (IndexAction.INDEX, IndexAction.REPLACE)
        ]
        counters.skipped_unchanged = sum(
            1 for plan in plans if plan.decision.action is IndexAction.SKIP
        )

        if dry_run:
            counters.touched = len(touch)
            # Counted, never called. A dry run that embedded would cost real
            # model time to answer a question about what work exists.
            counters.indexed = sum(1 for plan in work if plan.decision.action is IndexAction.INDEX)
            counters.replaced = sum(
                1 for plan in work if plan.decision.action is IndexAction.REPLACE
            )
            return counters

        if touch:
            self._apply_touches(touch, counters)

        if not work:
            return counters

        for plan in work:
            plan.chunks = plan.document.chunks()

        self._reserve_new(generation, work)
        self._embed_and_publish(generation, work, counters)
        return counters

    def _plan(self, generation_id: int, batch: Sequence[SearchableDocument]) -> list[_Planned]:
        """Read current index state for the batch and apply the freshness rule."""
        with self._session_factory() as session:
            existing = repository.load_documents(
                session, generation_id, [document.key for document in batch]
            )
            plans = []
            for document in batch:
                current = existing.get(document.key)
                decision = decide(document, current)
                plans.append(
                    _Planned(
                        document=document,
                        decision=decision,
                        existing_id=current.id if current else None,
                        protects_current=(
                            current is not None and current.status == repository.DOC_CURRENT
                        ),
                        stored_hash=current.document_hash if current else None,
                    )
                )
            return plans

    def _apply_touches(self, plans: Sequence[_Planned], counters: IndexCounters) -> None:
        """Carry newer provenance onto a representation whose text did not move.

        No embedding call and no chunk is touched: the vectors are still
        exactly right. What does move is everything around them - the source
        version, the filterable metadata, the display reference - because a
        state code, a priority or a regrouped conversation are all live facts
        that changed while the searchable text did not.

        One transaction for the batch. Nothing retrievable changes, so there is
        no isolation to preserve between these rows.

        A touch that does not apply is not an error. It means another worker
        replaced or advanced the representation in between, and the next pass
        decides again from what is actually stored.
        """
        with self._publishing(), self._session_factory() as session:
            for plan in plans:
                if plan.existing_id is None or plan.stored_hash is None:
                    continue
                applied = repository.touch_document(
                    session,
                    plan.existing_id,
                    plan.document,
                    expected_hash=plan.stored_hash,
                    authority=self._authority,
                )
                if applied:
                    counters.touched += 1
                else:
                    counters.superseded += 1
            session.commit()

    def _reserve_new(self, generation: SearchIndexGeneration, plans: Sequence[_Planned]) -> None:
        """Write a pending row for identities that have nothing retrievable yet.

        Only for those. A record with a current representation keeps it
        untouched until the replacement commits - marking it pending first
        would take a working answer out of retrieval for the whole duration of
        an embedding call, to protect against a failure that has not happened.

        The pending row is what makes owed work visible if the process dies
        mid-embed. Reconciliation would find the record anyway; this just
        means the status report says "pending" instead of saying nothing.
        """
        fresh = [plan for plan in plans if not plan.protects_current]
        if not fresh:
            return
        with self._publishing(), self._session_factory() as session:
            for plan in fresh:
                claimed = repository.reserve_document(
                    session, generation.id, plan.document, authority=self._authority
                )
                if claimed is None:
                    # Another worker published a current representation while
                    # this one was planning. The claim is refused rather than
                    # downgrading that row to pending; the id is still wanted so
                    # a later failure can be recorded against the right row.
                    claimed = repository.find_document_id(session, generation.id, plan.document)
                    plan.protects_current = True
                plan.existing_id = claimed
            session.commit()

    # -- embedding ---------------------------------------------------------

    def _embed_and_publish(
        self,
        generation: SearchIndexGeneration,
        plans: Sequence[_Planned],
        counters: IndexCounters,
    ) -> None:
        try:
            vectors = self._embed(generation, plans, counters)
        except (EmbeddingBackendError, EmbeddingContractError) as exc:
            # The batch as a whole failed. Retry the documents one at a time so
            # a single unusable record cannot permanently block the others -
            # otherwise one poisonous document stalls its batch on every run
            # forever.
            if len(plans) > 1:
                for plan in plans:
                    self._embed_and_publish(generation, [plan], counters)
                return
            self._record_failure(generation, plans[0], exc)
            counters.failed += 1
            return

        for plan, chunk_vectors in zip(plans, vectors, strict=True):
            self._publish(generation, plan, chunk_vectors, counters)

    def _embed(
        self,
        generation: SearchIndexGeneration,
        plans: Sequence[_Planned],
        counters: IndexCounters,
    ) -> list[tuple[tuple[float, ...], ...]]:
        """One backend call for the batch, validated before anything is stored.

        Chunks from several documents are flattened into one request and split
        apart again by count. Validation happens on the whole response, so a
        backend that silently changed model or width is refused before a
        single vector reaches a column that would have accepted it.
        """
        texts: list[str] = []
        for plan in plans:
            texts.extend(plan.chunks)

        counters.embed_calls += 1
        try:
            result = self._backend.embed(texts)
        except EmbeddingContractError:
            raise
        except EmbeddingBackendError:
            raise
        except Exception as exc:  # noqa: BLE001 - any backend defect is an outage
            raise EmbeddingBackendError(
                f"the embedding backend raised {type(exc).__name__}"
            ) from None

        validated = validate_embeddings(
            result,
            expected_count=len(texts),
            generation_dimension=generation.dimension,
            generation_model=generation.embedding_model,
            generation_model_version=generation.embedding_model_version,
        )

        grouped: list[tuple[tuple[float, ...], ...]] = []
        offset = 0
        for plan in plans:
            size = len(plan.chunks)
            grouped.append(tuple(validated[offset : offset + size]))
            offset += size
        return grouped

    # -- publication -------------------------------------------------------

    def _publish(
        self,
        generation: SearchIndexGeneration,
        plan: _Planned,
        vectors: Sequence[Sequence[float]],
        counters: IndexCounters,
    ) -> None:
        """Make one replacement visible, all of it or none of it.

        The document row and every chunk move in a single transaction. Until it
        commits, retrieval keeps returning the previous representation in full;
        after it commits, it returns the new one in full. There is no instant at
        which a query could see three new chunks and two old ones.

        The publication is also refused outright if the stored representation
        already reflects a newer source version. This worker planned and
        embedded some time ago, and a faster one may have overtaken it since;
        letting it write now would regress the index to text the source has
        already moved past, and waiting for reconciliation to notice is not a
        correctness mechanism - it is a window during which the index is
        wrong.
        """
        try:
            with self._publishing(), self._session_factory() as session:
                document_id = repository.publish_document(
                    session,
                    generation.id,
                    plan.document,
                    chunks=plan.chunks,
                    vectors=vectors,
                    indexed_at=datetime.now(UTC),
                    authority=self._authority,
                )
                session.commit()
        except Exception as exc:  # noqa: BLE001 - the source commit must survive
            self._record_failure(generation, plan, exc, code=FAILURE_PERSISTENCE)
            counters.failed += 1
            return

        if document_id is None:
            counters.superseded += 1
            logger.info(
                "search_document_publication_superseded",
                extra={
                    "component": COMPONENT,
                    "generation_id": generation.id,
                    "source_kind": plan.document.source_kind,
                    "sn_table": plan.document.source_table,
                    "source_identity": plan.document.source_identity,
                },
            )
            return

        counters.chunks_written += len(plan.chunks)
        if plan.decision.action is IndexAction.REPLACE:
            counters.replaced += 1
        else:
            counters.indexed += 1

    def _record_failure(
        self,
        generation: SearchIndexGeneration,
        plan: _Planned,
        exc: Exception,
        *,
        code: str | None = None,
    ) -> None:
        """Leave owed work visible without retiring a working representation.

        If a current representation exists, it stays current and keeps
        answering: it is a valid older answer, and dropping it would replace a
        slightly stale result with no result. Its ``source_version`` is
        deliberately *not* advanced, so the freshness rule keeps returning the
        record until a retry succeeds.

        If nothing retrievable exists, the row is marked failed - visible in
        the status report, retried by the next pass, and never mistaken for
        something a query may return.
        """
        reason = code or (
            FAILURE_CONTRACT if isinstance(exc, EmbeddingContractError) else FAILURE_BACKEND
        )
        logger.error(
            "search_document_index_failed",
            extra={
                "component": COMPONENT,
                "generation_id": generation.id,
                "source_kind": plan.document.source_kind,
                "sn_table": plan.document.source_table,
                "source_identity": plan.document.source_identity,
                "reason": reason,
            },
        )
        try:
            with self._publishing(), self._session_factory() as session:
                document_id = plan.existing_id
                if document_id is None:
                    # No row was ever claimed for this identity - the reserve
                    # itself is what failed. Claim one now so the owed work is
                    # visible rather than silent.
                    document_id = repository.reserve_document(
                        session, generation.id, plan.document, authority=self._authority
                    ) or repository.find_document_id(session, generation.id, plan.document)
                if document_id is not None:
                    repository.record_attempt_failure(
                        session,
                        document_id,
                        reason,
                        authority=self._authority,
                        # A representation that is still answering queries stays
                        # current. Only a row with nothing behind it is retired,
                        # and the guard inside refuses even that once another
                        # worker has published something good.
                        retire=not plan.protects_current,
                        expected_hash=plan.stored_hash,
                    )
                session.commit()
        except Exception:  # noqa: BLE001 - nothing left to escalate to
            logger.exception(
                "search_document_failure_not_recorded",
                extra={"component": COMPONENT, "generation_id": generation.id},
            )


__all__ = [
    "DEFAULT_BATCH_SIZE",
    "FAILURE_BACKEND",
    "FAILURE_CONTRACT",
    "FAILURE_PERSISTENCE",
    "DocumentIndexer",
    "IndexCounters",
]
