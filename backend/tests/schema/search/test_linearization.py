"""Retrieval and writes both linearize against the active generation.

Two findings met here, because they are the same mistake in two places: a
Python check that answers a question about the past, and a statement afterwards
that acts on an answer no longer guaranteed to hold.

For retrieval it looked like ``confirm the generation is active`` followed by
``search that generation``. Two statements, two snapshots under READ COMMITTED,
and a cutover free to commit between them - so the search returned an ordinary
looking ranked list from a generation that had already stopped answering
queries. The fix is one statement in which the guard is a row source.

For writes it looked like an indexer that had been told which statuses it may
write, checking nothing at the moment it wrote. A worker resolves a generation,
spends real time embedding, and arrives to find it superseded; without a
predicate in the statement it wrote anyway. The fix is that every write carries
its capability into SQL.

Both are tested the same way: make the world move at the exact point the old
code assumed it would not.
"""

from __future__ import annotations

import copy
import pickle
import threading
from datetime import UTC, datetime, timedelta
from typing import Any

import pytest
from sqlalchemy import Engine, func, select
from sqlalchemy.orm import Session, sessionmaker

from app.models.search import SearchChunk, SearchDocument
from app.models.servicenow import ChangeRequest
from app.services.search import authority, repository, retrieval
from app.services.search.documents import SearchableDocument
from app.services.search.embedding import DeterministicFakeEmbeddingBackend
from app.services.search.exceptions import (
    ActivationBusyError,
    CutoverUnavailableError,
    IncompatibleGenerationError,
)
from app.services.search.generations import CutoverCoordinator, GenerationBuilder
from app.services.search.indexing import DocumentIndexer
from app.services.search.locks import SEARCH_ACTIVATION_LOCK_KEY, writer_barrier
from app.services.search.service import SearchIndexService
from tests.schema.search.conftest import NOW, add_change, documents_of

pytestmark = pytest.mark.integration


def _superseded(
    session_factory: sessionmaker[Session],
    backend: DeterministicFakeEmbeddingBackend,
    engine: Engine,
    old_generation_id: int,
) -> int:
    """Build a second generation so the first becomes superseded."""
    outcome = GenerationBuilder(session_factory, backend, engine=engine).build()
    assert outcome.activated
    assert outcome.generation_id != old_generation_id
    assert outcome.generation_id is not None
    return outcome.generation_id


def _document_of(session: Session, generation_id: int) -> SearchDocument:
    documents = documents_of(session, generation_id)
    assert documents
    return documents[0]


def _rebuilt(document: SearchDocument, *, version_shift_hours: int) -> SearchableDocument:
    """A plausible newer document for the same identity."""
    return SearchableDocument(
        source_kind=document.source_kind,
        source_table=document.source_table,
        source_identity=document.source_identity,
        source_reference=document.source_reference,
        source_version=NOW + timedelta(hours=version_shift_hours),
        document_version=document.document_version,
        text="newer text nobody should store here",
        metadata={"u_state": 7},
    )


class TestRetrievalCannotReturnASupersededGeneration:
    def test_the_statement_yields_nothing_once_the_generation_is_superseded(
        self,
        db: Session,
        session_factory: sessionmaker[Session],
        backend: DeterministicFakeEmbeddingBackend,
        schema_engine: Engine,
        indexed: tuple[int, ChangeRequest],
    ) -> None:
        """The finding, reduced to its smallest form.

        The old generation still physically holds current documents and their
        vectors - nothing deletes them, that is what makes rollback possible -
        so a query explicitly scoped to it would happily return them. The guard
        inside the statement is the only thing standing between that and a
        result list drawn from a generation nobody is reading.
        """
        old_generation_id = indexed[0]
        with session_factory() as session:
            old = _document_of(session, old_generation_id)
            old_key = repository.get_generation(session, old_generation_id).compatibility_key
            assert old.status == repository.DOC_CURRENT
            chunks = session.execute(
                select(func.count())
                .select_from(SearchChunk)
                .where(SearchChunk.document_id == old.id)
            ).scalar_one()
        assert chunks, "the old generation must still hold vectors for this to prove anything"

        _superseded(session_factory, backend, schema_engine, old_generation_id)

        vector = list(backend.embed(["original title"]).vectors[0])
        statement = retrieval.build_query(old_generation_id, old_key, vector, limit=10)
        with session_factory() as session:
            rows = session.execute(statement).all()

        assert rows == [], (
            "a superseded generation answered a query; the guard is not in the statement"
        )

    def test_zero_matches_is_distinguishable_from_a_changed_generation(
        self,
        db: Session,
        session_factory: sessionmaker[Session],
        backend: DeterministicFakeEmbeddingBackend,
        indexed: tuple[int, ChangeRequest],
    ) -> None:
        """The two empty answers are different facts and must stay different.

        Collapsing them would turn a cutover into a confident "nothing found",
        which is the worst of the three possible answers: it is wrong, and it
        looks entirely normal.
        """
        generation_id = indexed[0]
        with session_factory() as session:
            key = repository.get_generation(session, generation_id).compatibility_key

        vector = list(backend.embed(["anything at all"]).vectors[0])
        statement = retrieval.build_query(
            generation_id, key, vector, limit=10, source_tables=("a_table_that_is_not_indexed",)
        )
        with session_factory() as session:
            rows = session.execute(statement).all()

        assert len(rows) == 1, "an active generation with no matches must still prove it is active"
        assert rows[0].document_id is None
        assert rows[0].generation_id == generation_id

    def test_a_search_with_no_matches_returns_an_empty_list(
        self,
        db: Session,
        session_factory: sessionmaker[Session],
        backend: DeterministicFakeEmbeddingBackend,
        indexed: tuple[int, ChangeRequest],
    ) -> None:
        results = retrieval.search(
            session_factory,
            backend,
            "anything at all",
            limit=5,
            source_tables=("a_table_that_is_not_indexed",),
        )
        assert results == []

    def test_a_cutover_between_resolution_and_the_statement_causes_a_retry(
        self,
        db: Session,
        session_factory: sessionmaker[Session],
        backend: DeterministicFakeEmbeddingBackend,
        schema_engine: Engine,
        indexed: tuple[int, ChangeRequest],
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        """The exact window the old two-statement protocol left open.

        Not during embedding - that window was already closed - but after the
        vector exists and immediately before the search runs. The old code had
        confirmed the generation by then and would have gone on to search it.
        """
        add_change(db, "m" * 32, number="CHG0009300", title="Only in the second generation")
        db.commit()

        original = retrieval.build_query
        cutovers: list[int] = []

        def cut_over_then_build(*args, **kwargs):  # type: ignore[no-untyped-def]
            if not cutovers:
                cutovers.append(1)
                outcome = GenerationBuilder(session_factory, backend, engine=schema_engine).build()
                assert outcome.activated
            return original(*args, **kwargs)

        monkeypatch.setattr(retrieval, "build_query", cut_over_then_build)
        results = retrieval.search(session_factory, backend, "second generation", limit=5)

        assert cutovers, "the test must have cut over between resolution and the statement"
        assert results, "the retry produced no results at all"
        with session_factory() as session:
            active = repository.active_generation(session)
            assert active is not None
        assert {result.generation_id for result in results} == {active.id}

    def test_results_name_the_generation_they_actually_came_from(
        self,
        db: Session,
        session_factory: sessionmaker[Session],
        backend: DeterministicFakeEmbeddingBackend,
        indexed: tuple[int, ChangeRequest],
    ) -> None:
        """Provenance from the statement, not from a Python variable.

        A caller citing these results needs to know which vector space produced
        them. Reporting the id resolved earlier would report an intention; this
        reports the row the guard actually matched.
        """
        results = retrieval.search(session_factory, backend, "original title", limit=5)
        assert results
        assert {result.generation_id for result in results} == {indexed[0]}

    def test_endless_churn_fails_visibly_rather_than_looping(
        self,
        db: Session,
        session_factory: sessionmaker[Session],
        backend: DeterministicFakeEmbeddingBackend,
        indexed: tuple[int, ChangeRequest],
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        """Bounded retries, and exhaustion is an error rather than an empty list.

        A deployment cutting over continuously should tell an operator that
        retrieval cannot settle. Returning ``[]`` would report "no results" -
        indistinguishable from a genuinely empty index, and therefore the one
        answer that hides the problem.
        """
        generation_id = indexed[0]
        with session_factory() as session:
            resolved_now = retrieval.resolve_generation(session, backend)

        def always_stale(session: Session, backend_: object) -> retrieval.ResolvedGeneration:
            # Points at a generation id that is not active, so the guard never
            # matches however many times the query re-resolves.
            return retrieval.ResolvedGeneration(
                id=generation_id + 10_000,
                compatibility_key=resolved_now.compatibility_key,
                dimension=resolved_now.dimension,
                embedding_model=resolved_now.embedding_model,
                embedding_model_version=resolved_now.embedding_model_version,
            )

        monkeypatch.setattr(retrieval, "resolve_generation", always_stale)

        with pytest.raises(IncompatibleGenerationError, match="changed while every query"):
            retrieval.search(session_factory, backend, "original title", limit=5)

    def test_every_returned_chunk_belongs_to_the_active_generation(
        self,
        db: Session,
        session_factory: sessionmaker[Session],
        backend: DeterministicFakeEmbeddingBackend,
        schema_engine: Engine,
        indexed: tuple[int, ChangeRequest],
    ) -> None:
        """Provenance is reported from the guard, so the documents must be checked.

        The guard column names the generation that proved itself active, which
        is the right thing to report - but it means a result's
        ``generation_id`` says nothing about where the *chunk* came from. Two
        generations hold representations of the same records with identical
        vectors, so a lateral that lost its correlation to the guard would
        return chunks from both and every result would still carry the active
        generation's id. Only the document rows reveal it.
        """
        old_generation_id = indexed[0]
        new_generation_id = _superseded(session_factory, backend, schema_engine, old_generation_id)

        results = retrieval.search(session_factory, backend, "original title", limit=10)
        assert results

        with session_factory() as session:
            owners = {
                session.get(SearchDocument, result.document_id).generation_id for result in results
            }
        assert owners == {new_generation_id}, (
            "a chunk from a generation that is not active was compared and returned"
        )

    def test_a_refresh_overtaken_by_a_cutover_writes_nothing_into_the_old_space(
        self,
        db: Session,
        session_factory: sessionmaker[Session],
        backend: DeterministicFakeEmbeddingBackend,
        schema_engine: Engine,
        indexed: tuple[int, ChangeRequest],
    ) -> None:
        """The capability boundary, exercised through the service rather than the primitive.

        The refresh resolves the active generation, plans, and embeds. A
        rebuild activates while that embedding is in flight, so by the time the
        refresh arrives to publish, the generation it resolved is superseded.
        An ordinary writer must be refused. Handing the same code path the
        privileged capability - the one the cutover barrier grants - would let
        it write, and the record would sit where no query reads it while the
        newly active generation still lacked it.
        """
        add_change(db, "s" * 32, number="CHG0009600", title="Arrives during the refresh")
        db.commit()

        old_generation_id = indexed[0]
        cutovers: list[int] = []

        class CuttingOverBackend(DeterministicFakeEmbeddingBackend):
            def embed(self, texts):  # type: ignore[no-untyped-def]
                if not cutovers:
                    cutovers.append(1)
                    outcome = GenerationBuilder(
                        session_factory, backend, engine=schema_engine
                    ).build()
                    assert outcome.activated
                return super().embed(texts)

        cutting = CuttingOverBackend(model_id=backend.model_id)
        SearchIndexService(session_factory, cutting, engine=schema_engine).refresh()

        assert cutovers, "the test must have cut over while the refresh was embedding"
        with session_factory() as session:
            stranded = [
                row
                for row in documents_of(session, old_generation_id)
                if row.source_identity == "s" * 32
            ]
            # A pending row here is expected and harmless. The reservation was
            # made while this generation was still the active one, which is
            # precisely when a reservation is legitimate; what must not have
            # happened is the publication that arrived after the cutover.
            assert all(row.status != repository.DOC_CURRENT for row in stranded), (
                "an ordinary refresh published into a generation that had been superseded"
            )
            written = session.execute(
                select(func.count())
                .select_from(SearchChunk)
                .where(SearchChunk.document_id.in_([row.id for row in stranded] or [-1]))
            ).scalar_one()
        assert written == 0, "vectors were written into a generation nothing reads"


class TestOrdinaryWritesRefuseASupersededGeneration:
    """Each primitive, guarded independently.

    Separately rather than through the indexer, because the indexer takes the
    shared writer barrier and a cutover cannot interleave while it is held.
    That barrier is a real defence, and it is also what would mask a missing
    predicate: with both in place the two hide each other's absence. These call
    the primitives directly, which is the only way to see whether the predicate
    is there.
    """

    def test_touch_is_refused(
        self,
        db: Session,
        session_factory: sessionmaker[Session],
        backend: DeterministicFakeEmbeddingBackend,
        schema_engine: Engine,
        indexed: tuple[int, ChangeRequest],
    ) -> None:
        old_generation_id = indexed[0]
        with session_factory() as session:
            document = _document_of(session, old_generation_id)
            document_id, stored_hash = document.id, document.document_hash
            before = document.source_version

        _superseded(session_factory, backend, schema_engine, old_generation_id)

        with session_factory() as session:
            applied = repository.touch_document(
                session,
                document_id,
                _rebuilt(document, version_shift_hours=9),
                expected_hash=stored_hash,
                authority=authority.ORDINARY,
            )
            session.commit()

        assert not applied
        with session_factory() as session:
            assert session.get(SearchDocument, document_id).source_version == before

    def test_reservation_is_refused(
        self,
        db: Session,
        session_factory: sessionmaker[Session],
        backend: DeterministicFakeEmbeddingBackend,
        schema_engine: Engine,
        indexed: tuple[int, ChangeRequest],
    ) -> None:
        """No fresh pending row in a generation nobody will ever finish.

        A reservation is a promise to publish. Left in a superseded generation
        it reads as owed work that no ordinary writer is permitted to complete,
        so that generation's completeness never settles again.
        """
        old_generation_id = indexed[0]
        add_change(db, "p" * 32, number="CHG0009400", title="Never reserved anywhere")
        db.commit()

        _superseded(session_factory, backend, schema_engine, old_generation_id)

        with session_factory() as session:
            document = _document_of(session, old_generation_id)
            fresh = SearchableDocument(
                source_kind=document.source_kind,
                source_table=document.source_table,
                source_identity="p" * 32,
                source_reference="CHG0009400",
                source_version=document.source_version,
                document_version=document.document_version,
                text="never reserved anywhere",
                metadata={},
            )
            claimed = repository.reserve_document(
                session, old_generation_id, fresh, authority=authority.ORDINARY
            )
            session.commit()

        assert claimed is None
        with session_factory() as session:
            identities = {row.source_identity for row in documents_of(session, old_generation_id)}
        assert "p" * 32 not in identities

    def test_failure_recording_is_refused(
        self,
        db: Session,
        session_factory: sessionmaker[Session],
        backend: DeterministicFakeEmbeddingBackend,
        schema_engine: Engine,
        indexed: tuple[int, ChangeRequest],
    ) -> None:
        """A stale worker's verdict does not land on a generation it never examined."""
        old_generation_id = indexed[0]
        with session_factory() as session:
            document = _document_of(session, old_generation_id)
            document_id, stored_hash = document.id, document.document_hash
            attempts_before = document.attempts

        _superseded(session_factory, backend, schema_engine, old_generation_id)

        with session_factory() as session:
            written = repository.record_attempt_failure(
                session,
                document_id,
                "embedding_backend_error",
                retire=False,
                expected_hash=stored_hash,
                authority=authority.ORDINARY,
            )
            session.commit()

        assert not written
        with session_factory() as session:
            after = session.get(SearchDocument, document_id)
            assert after.failure_reason is None
            assert after.attempts == attempts_before

    def test_publication_is_refused(
        self,
        db: Session,
        session_factory: sessionmaker[Session],
        backend: DeterministicFakeEmbeddingBackend,
        schema_engine: Engine,
        indexed: tuple[int, ChangeRequest],
    ) -> None:
        old_generation_id = indexed[0]
        with session_factory() as session:
            document = _document_of(session, old_generation_id)
            stored_hash = document.document_hash

        _superseded(session_factory, backend, schema_engine, old_generation_id)

        replacement = _rebuilt(document, version_shift_hours=12)
        with session_factory() as session:
            chunks = replacement.chunks()
            written = repository.publish_document(
                session,
                old_generation_id,
                replacement,
                chunks=chunks,
                vectors=(backend.embed(list(chunks)).vectors[0],),
                indexed_at=datetime.now(UTC),
                authority=authority.ORDINARY,
            )
            session.commit()

        assert written is None
        with session_factory() as session:
            assert _document_of(session, old_generation_id).document_hash == stored_hash

    def test_retirement_is_refused(
        self,
        db: Session,
        session_factory: sessionmaker[Session],
        backend: DeterministicFakeEmbeddingBackend,
        schema_engine: Engine,
        indexed: tuple[int, ChangeRequest],
    ) -> None:
        """A stale reconciliation must not gut the rollback candidate.

        Reverse retirement runs under the exclusive writer barrier, so no
        cutover interleaves with it. What the barrier does not cover is a
        reconciliation that resolved a generation, waited for the barrier, and
        acquired it only after a cutover had superseded that generation.
        Retiring inside it harms nothing retrieval can see - it is not active -
        but it deletes the chunks of the generation a rollback would return to.
        A rollback would still be correct, because the catch-up re-indexes what
        is missing; it would just silently pay to re-embed everything the stale
        pass discarded.
        """
        old_generation_id = indexed[0]
        row = indexed[1]
        _superseded(session_factory, backend, schema_engine, old_generation_id)

        # The source row disappears, which is exactly what reverse
        # reconciliation exists to notice.
        db.rollback()
        db.delete(db.get(ChangeRequest, row.sys_id))
        db.commit()

        with session_factory() as session:
            retired = repository.retire_missing_source_rows(
                session,
                old_generation_id,
                "change_request",
                ChangeRequest.__table__,
                authority=authority.ORDINARY,
            )
            session.commit()

        assert retired == 0
        with session_factory() as session:
            document = _document_of(session, old_generation_id)
            assert document.status == repository.DOC_CURRENT
            surviving = session.execute(
                select(func.count())
                .select_from(SearchChunk)
                .where(SearchChunk.document_id == document.id)
            ).scalar_one()
        assert surviving, "the rollback candidate lost its vectors to a stale pass"


class TestPrivilegedCatchUpStillWorks:
    def test_a_rollback_catches_up_the_candidate_it_puts_back(
        self,
        db: Session,
        session_factory: sessionmaker[Session],
        backend: DeterministicFakeEmbeddingBackend,
        schema_engine: Engine,
        indexed: tuple[int, ChangeRequest],
    ) -> None:
        """The capability exists because this has to keep working.

        A superseded generation receives no ordinary work - that is what
        superseded means - so by the time anyone wants it back it is missing
        everything that happened since. Rolling back has to be able to write
        into it, which is precisely the thing an ordinary writer must not do.
        """
        old_generation_id = indexed[0]
        _superseded(session_factory, backend, schema_engine, old_generation_id)

        add_change(db, "q" * 32, number="CHG0009500", title="Arrived after the rollback candidate")
        db.commit()

        builder = GenerationBuilder(session_factory, backend, engine=schema_engine)
        outcome = builder.roll_back()

        assert outcome is not None
        assert outcome.activated
        assert outcome.generation_id == old_generation_id

        with session_factory() as session:
            identities = {
                row.source_identity
                for row in documents_of(session, old_generation_id)
                if row.status == repository.DOC_CURRENT
            }
        assert "q" * 32 in identities, "the rollback put back a generation it had not caught up"


class TestTheCapabilityCannotBeForgedOrRevived:
    """Every route an independent review actually used to manufacture privilege.

    This model has been wrong twice. First it was a module-level singleton - a
    permanent grant to anything that could import it. Then it was an object that
    owned its own lifetime, so a holder could keep it past its guard and call
    ``scope.open()``, and ``copy``, ``deepcopy`` and ``pickle`` all round-tripped
    the grant intact; a minting helper took the status tuple from its caller, so
    importing it was enough to mint whatever privilege one asked for.

    All of those are supported operations on importable names. Underscores are
    not a boundary, so these tests use them deliberately: each one is an exploit
    that worked, kept as a regression.

    What replaces convention is evidence. A capability is an opaque token whose
    liveness lives in a registry it cannot reach, and a cutover token is issued
    only against proof - PostgreSQL confirming that the connection asking for it
    really holds the exclusive activation lock. Forging that means acquiring the
    barrier, which is the legitimate path.
    """

    # -- what the modes are ------------------------------------------------

    def test_the_ordinary_authority_permits_only_the_active_generation(self) -> None:
        assert authority.ORDINARY.statuses == (repository.STATUS_ACTIVE,)
        assert not authority.ORDINARY.privileged
        for status in (
            repository.STATUS_BUILDING,
            repository.STATUS_COMPLETE,
            repository.STATUS_SUPERSEDED,
            repository.STATUS_FAILED,
        ):
            assert not authority.ORDINARY.may_write(status)

    def test_a_build_may_write_only_its_own_private_generation(self) -> None:
        assert authority.BUILD.statuses == (repository.STATUS_BUILDING,)
        assert not authority.BUILD.may_write(repository.STATUS_ACTIVE)
        assert not authority.BUILD.may_write(repository.STATUS_SUPERSEDED)

    def test_no_authority_may_write_a_failed_generation(self, schema_engine: Engine) -> None:
        """Failed means abandoned, and nothing brings one back."""
        coordinator = CutoverCoordinator(schema_engine)
        with coordinator.guard() as cutover, coordinator.preparing() as preparing:
            for capability in (authority.ORDINARY, authority.BUILD, cutover, preparing):
                assert not capability.may_write(repository.STATUS_FAILED)

    def test_there_is_no_importable_privileged_constant(self) -> None:
        import app.services.search.authority as module

        for name in ("_CUTOVER", "CUTOVER", "PRIVILEGED"):
            assert not hasattr(module, name)
        constants = [
            value
            for value in vars(module).values()
            if isinstance(value, authority.WriteAuthority) and value.privileged
        ]
        assert constants == [], "a privileged capability is reachable as a module constant"

    # -- A. direct minting -------------------------------------------------

    def test_a_hand_built_capability_is_dead_on_arrival(self) -> None:
        """Exploit A, with every internal symbol available.

        The mint sentinel is importable, so the object can be constructed. It
        still confers nothing: the token it carries was issued by no
        coordinator, and the registry is what decides.
        """
        import app.services.search.authority as module

        forged = module.WriteAuthority(
            mode=module.Mode.CUTOVER, _token="a token nobody issued", _mint=module._MINT
        )
        assert not forged.live
        with pytest.raises(authority.ExpiredAuthorityError):
            _ = forged.statuses

    def test_minting_a_cutover_token_requires_holding_the_lock(self, schema_engine: Engine) -> None:
        """The proof, stated directly.

        ``_issue_cutover`` is importable and takes a connection. Handing it one
        that does not hold the exclusive activation lock is refused, so the only
        way through is to have actually taken the barrier.
        """
        import app.services.search.authority as module

        with (
            schema_engine.connect() as bare,
            pytest.raises(module.ForgedAuthorityError, match="does not hold"),
        ):
            module._issue_cutover(bare, key=SEARCH_ACTIVATION_LOCK_KEY)

    def test_a_caller_cannot_choose_the_statuses_it_gets(self) -> None:
        """Exploit H. Modes are fixed by the coordinator, not assembled."""
        import app.services.search.authority as module

        assert module._PERMITTED[module.Mode.PREPARING] == (
            repository.STATUS_BUILDING,
            repository.STATUS_COMPLETE,
            repository.STATUS_SUPERSEDED,
        )
        with pytest.raises(TypeError):
            module.WriteAuthority(
                mode=module.Mode.PREPARING,
                _token="x",
                _mint=module._MINT,
                statuses=(repository.STATUS_ACTIVE,),  # type: ignore[call-arg]
            )

    # -- B. reviving --------------------------------------------------------

    def test_a_capability_works_inside_its_guard_and_never_again(
        self, schema_engine: Engine
    ) -> None:
        coordinator = CutoverCoordinator(schema_engine)
        with coordinator.guard() as granted:
            assert granted.privileged
            assert granted.live
            assert granted.may_write(repository.STATUS_SUPERSEDED)
            escaped = granted

        assert not escaped.live
        with pytest.raises(authority.ExpiredAuthorityError):
            _ = escaped.statuses

    def test_there_is_nothing_on_a_capability_to_reopen(self, schema_engine: Engine) -> None:
        """Exploit B. The old design exposed ``authority._scope.open()``."""
        coordinator = CutoverCoordinator(schema_engine)
        with coordinator.guard() as granted:
            escaped = granted

        assert not hasattr(escaped, "_scope")
        for name in ("open", "reopen", "revive", "renew"):
            assert not hasattr(escaped, name)
        assert not escaped.live

    def test_re_registering_the_same_token_is_not_something_a_holder_can_do(
        self, schema_engine: Engine
    ) -> None:
        """The registry is not reachable from the capability.

        A holder has a token string. Nothing on the object leads to the entry
        that governs it, so there is no ``authority.<something>`` chain that
        puts it back.
        """
        coordinator = CutoverCoordinator(schema_engine)
        with coordinator.guard() as granted:
            escaped = granted
        import dataclasses

        # Inspect the fields rather than reading attributes: the properties are
        # supposed to raise once expired, and walking them would be testing the
        # error path rather than the object's shape.
        reachable = {
            type(getattr(escaped, field.name)).__name__ for field in dataclasses.fields(escaped)
        }
        assert "_Registry" not in reachable
        assert reachable <= {"Mode", "str", "NoneType", "object"}

    # -- C, D. copying ------------------------------------------------------

    def test_a_copy_dies_with_the_original(self, schema_engine: Engine) -> None:
        """Exploit C. A copy is the same capability, not a second one."""
        coordinator = CutoverCoordinator(schema_engine)
        with coordinator.guard() as granted:
            shallow = copy.copy(granted)
            assert shallow.live
            escaped = granted

        assert not escaped.live
        assert not shallow.live
        with pytest.raises(authority.ExpiredAuthorityError):
            _ = shallow.statuses

    def test_a_deep_copy_dies_with_the_original(self, schema_engine: Engine) -> None:
        """Exploit D."""
        coordinator = CutoverCoordinator(schema_engine)
        with coordinator.guard() as granted:
            deep = copy.deepcopy(granted)
            assert deep.live

        assert not deep.live
        with pytest.raises(authority.ExpiredAuthorityError):
            _ = deep.statuses

    # -- E. pickle ----------------------------------------------------------

    def test_a_capability_refuses_to_be_serialised(self, schema_engine: Engine) -> None:
        """Exploit E. A pickled grant would be a capability with no scope at all."""
        coordinator = CutoverCoordinator(schema_engine)
        with coordinator.guard() as granted, pytest.raises(TypeError, match="cannot be serialised"):
            pickle.dumps(granted)

    # -- F. threads ---------------------------------------------------------

    def test_an_expired_capability_cannot_be_used_from_another_thread(
        self, schema_engine: Engine
    ) -> None:
        """Exploit F."""
        coordinator = CutoverCoordinator(schema_engine)
        with coordinator.guard() as granted:
            escaped = granted

        failures: list[BaseException] = []

        def reuse() -> None:
            try:
                _ = escaped.statuses
            except BaseException as exc:  # noqa: BLE001 - reported so the test can see it
                failures.append(exc)

        thread = threading.Thread(target=reuse)
        thread.start()
        thread.join(timeout=10.0)
        assert failures and isinstance(failures[0], authority.ExpiredAuthorityError)

    # -- G. across cutovers -------------------------------------------------

    def test_a_capability_from_one_cutover_is_dead_during_another(
        self, schema_engine: Engine
    ) -> None:
        """Exploit G.

        A live cutover somewhere in the process is not enough. The token has to
        be the one *this* scope issued, so cutover #1's capability is refused
        while cutover #2 is legitimately running.
        """
        coordinator = CutoverCoordinator(schema_engine)
        with coordinator.guard() as first:
            from_first = first
        assert not from_first.live

        with coordinator.guard() as second:
            assert second.live
            assert second._token != from_first._token
            assert not from_first.live, (
                "a capability from an earlier cutover came back during a later one"
            )
            with pytest.raises(authority.ExpiredAuthorityError):
                _ = from_first.statuses

    def test_a_second_coordinator_does_not_honour_the_first_ones_capability(
        self, schema_engine: Engine
    ) -> None:
        first = CutoverCoordinator(schema_engine)
        with first.guard() as granted:
            escaped = granted

        second = CutoverCoordinator(schema_engine)
        with second.guard():
            assert not escaped.live

    # -- guard failure and exceptions ---------------------------------------

    def test_nothing_is_issued_when_the_barrier_cannot_be_acquired(
        self, schema_engine: Engine
    ) -> None:
        """A capability must never exist for a barrier that was not taken."""
        coordinator = CutoverCoordinator(schema_engine, barrier_wait_seconds=0.2)
        with writer_barrier(schema_engine, exclusive=True, component="test") as held:
            assert held
            with pytest.raises(ActivationBusyError), coordinator.guard():
                raise AssertionError("the guard must not have yielded")

    def test_an_exception_inside_the_guard_still_expires_the_capability(
        self, schema_engine: Engine
    ) -> None:
        """Revocation is in ``finally``, and before the barriers release."""
        coordinator = CutoverCoordinator(schema_engine)
        escaped: list[Any] = []
        with pytest.raises(RuntimeError, match="deliberate"), coordinator.guard() as granted:
            escaped.append(granted)
            raise RuntimeError("deliberate")
        assert not escaped[0].live

    # -- PREPARING ----------------------------------------------------------

    def test_a_preparing_capability_can_never_write_the_active_generation(
        self, schema_engine: Engine
    ) -> None:
        coordinator = CutoverCoordinator(schema_engine)
        with coordinator.preparing() as preparing:
            assert preparing.may_write(repository.STATUS_SUPERSEDED)
            assert preparing.may_write(repository.STATUS_BUILDING)
            assert not preparing.may_write(repository.STATUS_ACTIVE)

    def test_a_live_preparing_capability_cannot_follow_a_generation_into_active(
        self,
        db: Session,
        session_factory: sessionmaker[Session],
        backend: DeterministicFakeEmbeddingBackend,
        schema_engine: Engine,
        indexed: tuple[int, ChangeRequest],
    ) -> None:
        """The restriction is on the target's state now, not when it was granted.

        A preparing capability is legitimately catching a candidate up. If that
        candidate becomes the active generation underneath it, the very next
        write must be refused - the capability holds no barrier, which is only
        safe while it cannot reach what queries read.
        """
        generation_id = indexed[0]
        with session_factory() as session:
            document = _document_of(session, generation_id)
            document_id, stored_hash = document.id, document.document_hash

        coordinator = CutoverCoordinator(schema_engine)
        with coordinator.preparing() as preparing:
            assert preparing.live
            with session_factory() as session:
                applied = repository.touch_document(
                    session,
                    document_id,
                    _rebuilt(document, version_shift_hours=30),
                    expected_hash=stored_hash,
                    authority=preparing,
                )
                session.commit()

        assert not applied, "a preparing capability wrote into the active generation"
        with session_factory() as session:
            assert session.get(SearchDocument, document_id).source_version == NOW

    # -- revocation, isolated from the connection check ---------------------

    def test_a_preparing_capability_dies_when_its_block_ends(self, schema_engine: Engine) -> None:
        """Revocation on its own, with nothing else able to mask it.

        A preparing capability holds no barrier and therefore no connection, so
        the registry's connection check cannot apply to it. If revocation stops
        working, this is where it shows: the only thing that can end a preparing
        capability is the registry entry going away.
        """
        coordinator = CutoverCoordinator(schema_engine)
        with coordinator.preparing() as preparing:
            assert preparing.live
            escaped = preparing

        assert not escaped.live
        with pytest.raises(authority.ExpiredAuthorityError):
            _ = escaped.statuses

    def test_revocation_ends_a_capability_immediately_even_mid_cutover(
        self, schema_engine: Engine
    ) -> None:
        """Revocation is authoritative, not a hint that something else enforces.

        Revoked while the barriers are still held and the connection is still
        open, so neither of the other defences can be what refuses it. This
        pins the registry entry itself as the thing that decides.
        """
        import app.services.search.authority as module

        coordinator = CutoverCoordinator(schema_engine)
        with coordinator.guard() as granted:
            assert granted.live
            module._registry.revoke(granted._token)
            assert not granted.live, "revocation did not end the capability"
            with pytest.raises(authority.ExpiredAuthorityError):
                _ = granted.statuses

    def test_a_capability_whose_barrier_connection_closed_is_refused(
        self, schema_engine: Engine
    ) -> None:
        """The other defence, isolated from revocation.

        If a guard ever died without running its ``finally`` - leaving the entry
        in place while the barrier connection went away - the capability must
        still refuse. Constructed directly against the registry because
        production has no path that produces it, which is the point: this is the
        backstop for the path that should not exist.
        """
        import app.services.search.authority as module

        connection = schema_engine.connect()
        token = module._registry._issue(module.Mode.CUTOVER, connection)
        capability = module._capability(token, module.Mode.CUTOVER)
        assert capability.live

        connection.close()
        with pytest.raises(authority.ExpiredAuthorityError, match="no longer holds its barriers"):
            _ = capability.statuses
        # Detecting it also retires the entry, so it stays dead rather than
        # re-reporting the connection every time it is asked.
        assert not capability.live
        with pytest.raises(authority.ExpiredAuthorityError, match="not current"):
            _ = capability.statuses

    def test_the_capability_is_revoked_before_the_barriers_are_released(self) -> None:
        """Ordering, which no behavioural test can observe.

        Between releasing a barrier and revoking the capability there would be
        an instant where a live capability was not backed by the lock it claims.
        Production closes the barrier connection on the way out, so the window
        is not reachable from a test - but it is reachable from a future edit,
        which is what this guards.

        Asserted structurally: the revocation must sit inside the ``with`` that
        holds the barriers, not after it.
        """
        import ast
        import inspect
        import textwrap

        source = textwrap.dedent(inspect.getsource(CutoverCoordinator.guard))
        tree = ast.parse(source)
        withs = [node for node in ast.walk(tree) if isinstance(node, ast.With)]
        assert withs, "the guard no longer takes the barriers with a context manager"

        def mentions_revoke(node: ast.AST) -> bool:
            return any(
                isinstance(inner, ast.Attribute) and inner.attr == "revoke"
                for inner in ast.walk(node)
            )

        inside = [
            handler
            for barrier in withs
            for handler in ast.walk(barrier)
            if isinstance(handler, ast.Try)
            and handler.finalbody
            and any(mentions_revoke(statement) for statement in handler.finalbody)
        ]
        assert inside, (
            "the capability is not revoked in a finally inside the barrier block; "
            "it could outlive the lock it claims"
        )

    # -- I. the indexer -----------------------------------------------------

    def test_an_ordinary_indexer_refuses_every_invalid_capability(
        self,
        session_factory: sessionmaker[Session],
        backend: DeterministicFakeEmbeddingBackend,
        schema_engine: Engine,
    ) -> None:
        """Exploit I, in all four shapes."""
        import app.services.search.authority as module

        coordinator = CutoverCoordinator(schema_engine)
        with coordinator.guard() as granted:
            expired = granted
            copied = copy.deepcopy(granted)
        forged = module.WriteAuthority(
            mode=module.Mode.CUTOVER, _token="nobody issued this", _mint=module._MINT
        )

        indexer = DocumentIndexer(session_factory, backend, engine=schema_engine)
        assert indexer.authority is authority.ORDINARY
        for candidate in (expired, copied, forged, "not an authority at all"):
            with (
                pytest.raises(authority.ExpiredAuthorityError),
                indexer.using(candidate),  # type: ignore[arg-type]
            ):
                pass
            assert indexer.authority is authority.ORDINARY

    def test_the_runtime_service_is_ordinary_and_has_no_way_to_change_that(
        self,
        session_factory: sessionmaker[Session],
        backend: DeterministicFakeEmbeddingBackend,
        schema_engine: Engine,
    ) -> None:
        service = SearchIndexService(session_factory, backend, engine=schema_engine)
        assert service._indexer.authority is authority.ORDINARY

    # -- J and 17. the primitives, against PostgreSQL -----------------------

    def test_no_repository_primitive_accepts_an_expired_capability(
        self,
        db: Session,
        session_factory: sessionmaker[Session],
        backend: DeterministicFakeEmbeddingBackend,
        schema_engine: Engine,
        indexed: tuple[int, ChangeRequest],
    ) -> None:
        """Exploit J, and the persisted-state evidence for it.

        Callers do not have to go through the service, so the repository is
        where this has to hold. Every one of the five primitives is driven
        directly with an expired capability, and the assertion is not merely
        that Python raised - it is that PostgreSQL holds exactly what it held
        before.
        """
        old_generation_id = indexed[0]
        _superseded(session_factory, backend, schema_engine, old_generation_id)

        with session_factory() as session:
            document = _document_of(session, old_generation_id)
            before = (
                document.id,
                document.status,
                document.source_version,
                document.document_hash,
                document.attempts,
                document.failure_reason,
            )
            chunks_before = [
                (row.chunk_index, row.content)
                for row in session.execute(
                    select(SearchChunk)
                    .where(SearchChunk.document_id == document.id)
                    .order_by(SearchChunk.chunk_index)
                ).scalars()
            ]
        assert chunks_before, "the generation must hold vectors for this to prove anything"

        coordinator = CutoverCoordinator(schema_engine)
        with coordinator.guard() as granted:
            expired = granted
        assert not expired.live

        replacement = _rebuilt(document, version_shift_hours=40)
        attempts: list[Any] = [
            lambda session: repository.touch_document(
                session,
                before[0],
                replacement,
                expected_hash=before[3],
                authority=expired,
            ),
            lambda session: repository.reserve_document(
                session, old_generation_id, replacement, authority=expired
            ),
            lambda session: repository.publish_document(
                session,
                old_generation_id,
                replacement,
                chunks=replacement.chunks(),
                vectors=(backend.embed(list(replacement.chunks())).vectors[0],),
                indexed_at=datetime.now(UTC),
                authority=expired,
            ),
            lambda session: repository.record_attempt_failure(
                session,
                before[0],
                "embedding_backend_error",
                retire=True,
                authority=expired,
            ),
            lambda session: repository.retire_missing_source_rows(
                session,
                old_generation_id,
                "change_request",
                ChangeRequest.__table__,
                authority=expired,
            ),
        ]
        for attempt in attempts:
            with (
                pytest.raises(authority.ExpiredAuthorityError),
                session_factory() as session,
            ):
                attempt(session)
                session.commit()

        with session_factory() as session:
            after = session.get(SearchDocument, before[0])
            assert (
                after.id,
                after.status,
                after.source_version,
                after.document_hash,
                after.attempts,
                after.failure_reason,
            ) == before
            chunks_after = [
                (row.chunk_index, row.content)
                for row in session.execute(
                    select(SearchChunk)
                    .where(SearchChunk.document_id == after.id)
                    .order_by(SearchChunk.chunk_index)
                ).scalars()
            ]
        assert chunks_after == chunks_before, "an expired capability changed persisted state"


class TestMutatingPathsRequireACoordinator:
    """``engine=None`` used to mean "pretend the exclusive lock exists".

    That is the shape of the defect: a convenience default that silently
    disables the barriers. An activation without them is indistinguishable from
    one with them until the day an authoritative commit lands in the window, so
    the missing coordinator has to be an error an operator sees.
    """

    def test_a_coordinator_refuses_to_exist_without_an_engine(self) -> None:
        with pytest.raises(CutoverUnavailableError, match="needs a database engine"):
            CutoverCoordinator(None)  # type: ignore[arg-type]

    def test_building_with_activation_refuses(
        self,
        db: Session,
        session_factory: sessionmaker[Session],
        backend: DeterministicFakeEmbeddingBackend,
    ) -> None:
        add_change(db, "u" * 32, number="CHG0009700", title="Never activated")
        db.commit()
        with pytest.raises(CutoverUnavailableError):
            GenerationBuilder(session_factory, backend).build()

    def test_promotion_refuses(
        self, session_factory: sessionmaker[Session], backend: DeterministicFakeEmbeddingBackend
    ) -> None:
        with pytest.raises(CutoverUnavailableError):
            GenerationBuilder(session_factory, backend).promote(1)

    def test_rollback_refuses(
        self, session_factory: sessionmaker[Session], backend: DeterministicFakeEmbeddingBackend
    ) -> None:
        with pytest.raises(CutoverUnavailableError):
            GenerationBuilder(session_factory, backend).roll_back()

    def test_the_refusal_comes_before_any_embedding(
        self,
        db: Session,
        session_factory: sessionmaker[Session],
    ) -> None:
        """Fail fast, because the alternative costs money.

        A build that embedded for two hours and only then discovered it could
        not activate would have paid the model for nothing.
        """
        add_change(db, "v" * 32, number="CHG0009800", title="Never embedded")
        db.commit()

        class ExplodingBackend(DeterministicFakeEmbeddingBackend):
            def embed(self, texts):  # type: ignore[no-untyped-def]
                raise AssertionError("a build that cannot activate must not embed")

        with pytest.raises(CutoverUnavailableError):
            GenerationBuilder(session_factory, ExplodingBackend()).build()

    def test_a_dry_run_needs_no_coordinator(
        self, session_factory: sessionmaker[Session], backend: DeterministicFakeEmbeddingBackend
    ) -> None:
        """It writes nothing and activates nothing, so it needs no barriers."""
        outcome = GenerationBuilder(session_factory, backend).build(dry_run=True)
        assert outcome.dry_run
        assert outcome.generation_id is None
