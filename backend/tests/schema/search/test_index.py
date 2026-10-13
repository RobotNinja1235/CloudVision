"""The search index against real PostgreSQL and pgvector.

Scenarios A-T of the phase contract plus the Phase 24 mechanics: initial build,
incremental freshness, failure isolation, dimension safety, embedding
compatibility, generation lifecycle, WhatsApp projection handling, concurrency
and retrieval scoping.

Fixtures and source helpers live in conftest.py.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy import Engine, func, select, text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session, sessionmaker

from app.models.search import SearchChunk, SearchDocument, SearchIndexGeneration
from app.models.servicenow import CHANGE_TABLE, INCIDENT_TABLE, ChangeRequest
from app.models.whatsapp import ConversationGroup, ConversationGroupMessage
from app.services.ai.embedding_types import EmbeddingResult
from app.services.search import repository, retrieval
from app.services.search.builders import INDEX_DOCUMENT_VERSION
from app.services.search.documents import CHUNK_VERSION
from app.services.search.embedding import DeterministicFakeEmbeddingBackend, compatibility_key
from app.services.search.exceptions import (
    EmbeddingBackendError,
    GenerationStateError,
    IncompatibleGenerationError,
    NoActiveGenerationError,
)
from app.services.search.generations import activate
from app.services.search.locks import SEARCH_REFRESH_LOCK_KEY
from app.services.search.service import SearchIndexService
from app.services.search.sources import capture_boundary
from app.services.search.status import index_status
from app.services.sync.locking import advisory_lock
from app.services.whatsapp_correlation.types import GROUP_TYPE, GROUPING_VERSION
from tests.schema.search.conftest import (
    NOW,
    add_change,
    add_incident,
    add_whatsapp_projection,
    builder,
    chunk_texts,
    documents_of,
    service,
)

pytestmark = pytest.mark.integration


# -- A, S, T ----------------------------------------------------------------


class TestInitialBuild:
    def test_existing_rows_are_indexed_exactly_once_and_retrievable(
        self, db: Session, session_factory: sessionmaker[Session], backend
    ) -> None:
        add_change(db, "a" * 32, number="CHG0000001")
        add_change(db, "b" * 32, number="CHG0000002", title="Rotate the TLS certificate")
        db.commit()

        outcome = builder(session_factory, backend).build()

        assert outcome.activated
        assert outcome.status == repository.STATUS_ACTIVE
        assert outcome.completeness is not None
        assert outcome.completeness.is_complete

        rows = documents_of(db, outcome.generation_id)
        assert len(rows) == 2
        assert {row.status for row in rows} == {repository.DOC_CURRENT}
        assert all(len(chunk_texts(db, row.id)) == 1 for row in rows)

        results = retrieval.search(session_factory, backend, "payments database", limit=5)
        assert {result.source_reference for result in results} == {
            "CHG0000001",
            "CHG0000002",
        }

    def test_a_result_carries_table_identity_and_number(
        self, db: Session, session_factory: sessionmaker[Session], backend
    ) -> None:
        """Provenance, not an opaque vector-row id.

        Phase 11 has to be able to cite CHG0000001; a document id would be
        useless to a reader and untraceable back to ServiceNow.
        """
        add_change(db, "c" * 32, number="CHG0000003")
        db.commit()
        builder(session_factory, backend).build()

        result = retrieval.search(session_factory, backend, "payments", limit=1)[0]
        assert result.source_kind == "servicenow"
        assert result.source_table == CHANGE_TABLE
        assert result.source_identity == "c" * 32
        assert result.source_reference == "CHG0000003"
        assert result.metric == retrieval.METRIC

    def test_building_modifies_no_source_row(
        self, db: Session, session_factory: sessionmaker[Session], backend
    ) -> None:
        """Phase 10 introduces no ServiceNow write path, local or remote."""
        row = add_change(db, "d" * 32, number="CHG0000004")
        db.commit()
        before = (row.short_description, row.sys_updated_on, row.u_state)

        builder(session_factory, backend).build()

        db.expire(row)
        assert (row.short_description, row.sys_updated_on, row.u_state) == before


# -- B, C, D, G, H ----------------------------------------------------------


class TestIncrementalFreshness:
    def build_one(self, db: Session, session_factory, backend):  # type: ignore[no-untyped-def]
        add_change(db, "a" * 32, number="CHG0000001")
        db.commit()
        return builder(session_factory, backend).build()

    def test_a_new_record_becomes_searchable_after_refresh(
        self, db: Session, session_factory: sessionmaker[Session], backend
    ) -> None:
        outcome = self.build_one(db, session_factory, backend)
        add_change(db, "n" * 32, number="CHG0000099", title="Replace the load balancer")
        db.commit()

        counters = service(session_factory, backend).refresh().counters

        assert counters.indexed == 1
        results = retrieval.search(session_factory, backend, "load balancer", limit=10)
        assert "CHG0000099" in {result.source_reference for result in results}
        assert len(documents_of(db, outcome.generation_id)) == 2

    def test_a_searchable_change_replaces_the_previous_representation(
        self, db: Session, session_factory: sessionmaker[Session], backend
    ) -> None:
        outcome = self.build_one(db, session_factory, backend)
        row = db.get(ChangeRequest, "a" * 32)
        assert row is not None
        row.short_description = "Decommission the legacy cluster"
        row.sys_updated_on = NOW + timedelta(hours=1)
        db.commit()

        counters = service(session_factory, backend).refresh().counters

        assert counters.replaced == 1
        documents = documents_of(db, outcome.generation_id)
        assert len(documents) == 1
        chunks = chunk_texts(db, documents[0].id)
        assert len(chunks) == 1
        assert "Decommission the legacy cluster" in chunks[0]
        assert "Migrate the payments database" not in chunks[0]

    def test_a_non_semantic_update_calls_no_embedding_backend(
        self, db: Session, session_factory: sessionmaker[Session], backend
    ) -> None:
        """The invariant the 30-minute cycle depends on.

        `sys_updated_on` moved and nothing searchable did. The record must be
        re-examined and its version recorded, and the model must not be
        called - otherwise every touched record costs an embedding forever.
        """
        outcome = self.build_one(db, session_factory, backend)
        calls_after_build = backend.calls

        row = db.get(ChangeRequest, "a" * 32)
        assert row is not None
        row.state = 4
        row.assignment_group = "another-team"
        row.assigned_to = "somebody-else"
        row.sys_updated_on = NOW + timedelta(hours=2)
        db.commit()

        counters = service(session_factory, backend).refresh().counters

        assert backend.calls == calls_after_build
        assert counters.touched == 1
        assert counters.embedded == 0

        document = documents_of(db, outcome.generation_id)[0]
        db.refresh(document)
        assert document.source_version == NOW + timedelta(hours=2)

    def test_the_recorded_version_stops_the_record_being_re_examined(
        self, db: Session, session_factory: sessionmaker[Session], backend
    ) -> None:
        """A touch must actually settle the record, not defer the question."""
        self.build_one(db, session_factory, backend)
        row = db.get(ChangeRequest, "a" * 32)
        assert row is not None
        row.assignment_group = "another-team"
        row.sys_updated_on = NOW + timedelta(hours=2)
        db.commit()

        search = service(session_factory, backend)
        search.refresh()
        second = search.refresh().counters

        assert second.scanned == 0
        assert second.touched == 0

    def test_an_old_record_nobody_indexed_is_found_by_reconciliation(
        self, db: Session, session_factory: sessionmaker[Session], backend
    ) -> None:
        """Creation date is provenance; index state is the question.

        This row predates the index by two years and no sync will ever mention
        it again. Only a query about *index state* finds it.
        """
        outcome = self.build_one(db, session_factory, backend)
        add_change(
            db,
            "o" * 32,
            number="CHG0000007",
            title="Historic firewall change",
            updated=datetime(2024, 1, 1, tzinfo=UTC),
            created=datetime(2024, 1, 1, tzinfo=UTC),
        )
        db.commit()

        counters = service(session_factory, backend).reconcile().counters

        assert counters.indexed == 1
        identities = {row.source_identity for row in documents_of(db, outcome.generation_id)}
        assert "o" * 32 in identities

    def test_running_the_same_refresh_twice_creates_no_duplicates(
        self, db: Session, session_factory: sessionmaker[Session], backend
    ) -> None:
        outcome = self.build_one(db, session_factory, backend)
        add_change(db, "n" * 32, number="CHG0000099")
        db.commit()

        search = service(session_factory, backend)
        search.refresh()
        second = search.refresh().counters

        assert second.embedded == 0
        documents = documents_of(db, outcome.generation_id)
        assert len(documents) == 2
        assert repository.chunk_count(db, outcome.generation_id) == 2


# -- E, F -------------------------------------------------------------------


class FailingBackend(DeterministicFakeEmbeddingBackend):
    """A backend that refuses some texts. Used to isolate failure."""

    def __init__(self, *, fail_on: str | None = None, **kwargs: object) -> None:
        super().__init__(**kwargs)  # type: ignore[arg-type]
        self.fail_on = fail_on

    def embed(self, texts):  # type: ignore[no-untyped-def]
        if self.fail_on is None or any(self.fail_on in text for text in texts):
            raise EmbeddingBackendError("the embedding backend is unavailable")
        return super().embed(texts)


class TestFailureIsolation:
    def test_a_failed_embedding_leaves_the_source_committed_and_retries(
        self, db: Session, session_factory: sessionmaker[Session], backend
    ) -> None:
        add_change(db, "a" * 32, number="CHG0000001")
        db.commit()
        outcome = builder(session_factory, backend).build()

        add_change(db, "f" * 32, number="CHG0000042", title="Upgrade the message broker")
        db.commit()

        broken = FailingBackend()
        broken._model_id = backend.model_id  # type: ignore[attr-defined]
        counters = SearchIndexService(session_factory, broken).refresh().counters

        assert counters.failed == 1
        # The source row is untouched and still current.
        assert db.get(ChangeRequest, "f" * 32) is not None
        failed = next(
            row
            for row in documents_of(db, outcome.generation_id)
            if row.source_identity == "f" * 32
        )
        assert failed.status == repository.DOC_FAILED
        assert failed.failure_reason == "embedding_backend_error"
        assert chunk_texts(db, failed.id) == []

        # And a later run repairs it without any manual intervention.
        repaired = service(session_factory, backend).refresh().counters
        assert repaired.indexed == 1
        db.refresh(failed)
        assert failed.status == repository.DOC_CURRENT

    def test_one_failing_table_does_not_mark_another_current(
        self, db: Session, session_factory: sessionmaker[Session], backend
    ) -> None:
        """Phase 05 isolates tables; Phase 10 must not undo that.

        The incident fails and the change succeeds in the same pass. Nothing
        about the change's success may be read as evidence about the incident.
        """
        add_change(db, "a" * 32, number="CHG0000001")
        db.commit()
        outcome = builder(session_factory, backend).build()

        add_incident(db, "i" * 32, number="INC0000001")
        add_change(db, "g" * 32, number="CHG0000055", title="Resize the cache tier")
        db.commit()

        broken = FailingBackend(fail_on="Checkout returns 500")
        broken._model_id = backend.model_id  # type: ignore[attr-defined]
        SearchIndexService(session_factory, broken).refresh()

        by_identity = {row.source_identity: row for row in documents_of(db, outcome.generation_id)}
        assert by_identity["g" * 32].status == repository.DOC_CURRENT
        assert by_identity["i" * 32].status == repository.DOC_FAILED

    def test_a_failure_never_advances_the_recorded_source_version(
        self, db: Session, session_factory: sessionmaker[Session], backend
    ) -> None:
        """Otherwise the record looks up to date and is never retried again.

        A current representation exists here, so it stays current and keeps
        answering - but the version it records must remain the version its
        vectors actually reflect.
        """
        add_change(db, "a" * 32, number="CHG0000001")
        db.commit()
        outcome = builder(session_factory, backend).build()
        document = documents_of(db, outcome.generation_id)[0]
        original_version = document.source_version
        original_hash = document.document_hash

        row = db.get(ChangeRequest, "a" * 32)
        assert row is not None
        row.short_description = "Something entirely different"
        row.sys_updated_on = NOW + timedelta(hours=3)
        db.commit()

        broken = FailingBackend()
        broken._model_id = backend.model_id  # type: ignore[attr-defined]
        SearchIndexService(session_factory, broken).refresh()

        db.refresh(document)
        assert document.status == repository.DOC_CURRENT
        assert document.source_version == original_version
        assert document.document_hash == original_hash
        assert document.failure_reason == "embedding_backend_error"
        assert document.attempts >= 1
        # The old representation is still answering, which is the point.
        assert "Migrate the payments database" in chunk_texts(db, document.id)[0]

        # And the record is still owed work.
        repaired = service(session_factory, backend).refresh().counters
        assert repaired.replaced == 1


# -- K, and §34 multi-chunk ------------------------------------------------


class WidthChangingBackend(DeterministicFakeEmbeddingBackend):
    """A backend that quietly starts returning a different width."""

    def embed(self, texts):  # type: ignore[no-untyped-def]
        answer = super().embed(texts)
        return EmbeddingResult(
            vectors=tuple(vector[:8] for vector in answer.vectors),
            model_id=answer.model_id,
            model_version=answer.model_version,
            dimension=8,
        )


class PartiallyRaggedBackend(DeterministicFakeEmbeddingBackend):
    """Correct header, one short vector. The case metadata checks miss."""

    def embed(self, texts):  # type: ignore[no-untyped-def]
        answer = super().embed(texts)
        vectors = list(answer.vectors)
        vectors[-1] = vectors[-1][:-1]
        return EmbeddingResult(
            vectors=tuple(vectors),
            model_id=answer.model_id,
            model_version=answer.model_version,
            dimension=answer.dimension,
        )


class TestDimensionSafety:
    def test_a_narrower_vector_never_reaches_the_column(
        self, db: Session, session_factory: sessionmaker[Session], backend
    ) -> None:
        """Persisted behaviour, not a mocked metadata check.

        The column has no typmod, so PostgreSQL would accept an 8-wide vector
        into a 16-wide space without complaint and every later similarity
        score in that generation would be nonsense.
        """
        add_change(db, "a" * 32, number="CHG0000001")
        db.commit()
        outcome = builder(session_factory, backend).build()

        add_change(db, "k" * 32, number="CHG0000123", title="Rebuild the search index")
        db.commit()

        narrow = WidthChangingBackend()
        narrow._model_id = backend.model_id  # type: ignore[attr-defined]
        counters = SearchIndexService(session_factory, narrow).refresh().counters

        assert counters.failed == 1
        widths = {
            row[0]
            for row in db.execute(
                select(func.vector_dims(SearchChunk.embedding))
                .join(SearchDocument, SearchDocument.id == SearchChunk.document_id)
                .where(SearchDocument.generation_id == outcome.generation_id)
            ).all()
        }
        assert widths == {16}

        rejected = next(
            row
            for row in documents_of(db, outcome.generation_id)
            if row.source_identity == "k" * 32
        )
        assert rejected.status == repository.DOC_FAILED
        assert rejected.failure_reason == "embedding_contract_error"

    def test_a_ragged_batch_is_refused_before_anything_is_stored(
        self, db: Session, session_factory: sessionmaker[Session], backend
    ) -> None:
        add_change(db, "a" * 32, number="CHG0000001")
        db.commit()
        outcome = builder(session_factory, backend).build()

        add_change(db, "r" * 32, number="CHG0000200", title="Ragged batch")
        db.commit()

        ragged = PartiallyRaggedBackend()
        ragged._model_id = backend.model_id  # type: ignore[attr-defined]
        SearchIndexService(session_factory, ragged).refresh()

        widths = {
            row[0]
            for row in db.execute(
                select(func.vector_dims(SearchChunk.embedding))
                .join(SearchDocument, SearchDocument.id == SearchChunk.document_id)
                .where(SearchDocument.generation_id == outcome.generation_id)
            ).all()
        }
        assert widths == {16}

    def test_a_failed_multi_chunk_replacement_leaves_the_old_one_intact(
        self, db: Session, session_factory: sessionmaker[Session], backend
    ) -> None:
        """No mix of old and new chunks, and no gap in between.

        A long description makes the record multi-chunk, so a half-applied
        replacement would be visible if one were possible.
        """
        long_text = "\n".join(f"Paragraph {i}: {'x' * 300}" for i in range(20))
        add_change(db, "m" * 32, number="CHG0000300", description=long_text)
        db.commit()
        outcome = builder(session_factory, backend).build()
        document = documents_of(db, outcome.generation_id)[0]
        original = chunk_texts(db, document.id)
        assert len(original) > 1

        row = db.get(ChangeRequest, "m" * 32)
        assert row is not None
        row.description = "\n".join(f"Rewritten {i}: {'y' * 300}" for i in range(20))
        row.sys_updated_on = NOW + timedelta(hours=1)
        db.commit()

        ragged = PartiallyRaggedBackend()
        ragged._model_id = backend.model_id  # type: ignore[attr-defined]
        SearchIndexService(session_factory, ragged).refresh()

        db.refresh(document)
        assert chunk_texts(db, document.id) == original
        assert document.status == repository.DOC_CURRENT


# -- J, R -------------------------------------------------------------------


class TestCompatibility:
    def test_a_model_change_makes_the_active_generation_unusable(
        self, db: Session, session_factory: sessionmaker[Session], backend
    ) -> None:
        add_change(db, "a" * 32, number="CHG0000001")
        db.commit()
        builder(session_factory, backend).build()

        upgraded = DeterministicFakeEmbeddingBackend(model_version="2")

        with pytest.raises(IncompatibleGenerationError):
            SearchIndexService(session_factory, upgraded).refresh()
        with pytest.raises(IncompatibleGenerationError):
            retrieval.search(session_factory, upgraded, "payments")

    def test_a_rebuild_under_a_new_model_keeps_the_spaces_apart(
        self, db: Session, session_factory: sessionmaker[Session], backend
    ) -> None:
        add_change(db, "a" * 32, number="CHG0000001")
        db.commit()
        first = builder(session_factory, backend).build()

        upgraded = DeterministicFakeEmbeddingBackend(model_version="2")
        second = builder(session_factory, upgraded).build()

        assert second.generation_id != first.generation_id
        assert second.activated
        old = db.get(SearchIndexGeneration, first.generation_id)
        assert old is not None
        assert old.status == repository.STATUS_SUPERSEDED
        assert old.compatibility_key != second.compatibility_key

        # The old vectors still exist, and are not reachable from a query.
        results = retrieval.search(session_factory, upgraded, "payments", limit=10)
        assert {result.generation_id for result in results} == {second.generation_id}

    def test_the_stored_compatibility_key_is_the_one_the_backend_produces(
        self, db: Session, session_factory: sessionmaker[Session], backend
    ) -> None:
        """A chunking-semantics change lands here too, and forces a rebuild."""
        add_change(db, "a" * 32, number="CHG0000001")
        db.commit()
        outcome = builder(session_factory, backend).build()

        generation = db.get(SearchIndexGeneration, outcome.generation_id)
        assert generation is not None
        assert generation.compatibility_key == compatibility_key(
            backend, INDEX_DOCUMENT_VERSION, CHUNK_VERSION
        )
        # Any other chunk or document version is a different key. Derived from the live
        # constants, so bumping either one for real cannot turn this into a comparison
        # of a value with itself.
        assert generation.compatibility_key != compatibility_key(
            backend, INDEX_DOCUMENT_VERSION, f"{CHUNK_VERSION}-next"
        )
        assert generation.compatibility_key != compatibility_key(
            backend, f"{INDEX_DOCUMENT_VERSION}-next", CHUNK_VERSION
        )
        assert generation.document_version == INDEX_DOCUMENT_VERSION


# -- L, M, N, O and §34 activation ------------------------------------------


class TestGenerationLifecycle:
    def test_retrieval_keeps_using_the_active_generation_while_another_builds(
        self, db: Session, session_factory: sessionmaker[Session], backend
    ) -> None:
        add_change(db, "a" * 32, number="CHG0000001")
        db.commit()
        first = builder(session_factory, backend).build()

        building = repository.create_generation(
            db,
            compatibility_key=compatibility_key(backend, INDEX_DOCUMENT_VERSION, CHUNK_VERSION),
            embedding_backend=backend.backend_type,
            embedding_model=backend.model_id,
            embedding_model_version=backend.model_version,
            dimension=backend.dimension,
            document_version=INDEX_DOCUMENT_VERSION,
            source_boundary={},
        )
        db.commit()

        results = retrieval.search(session_factory, backend, "payments", limit=10)
        assert {result.generation_id for result in results} == {first.generation_id}
        assert building.status == repository.STATUS_BUILDING

    def test_an_incomplete_generation_cannot_be_activated(
        self, db: Session, session_factory: sessionmaker[Session], backend
    ) -> None:
        generation = repository.create_generation(
            db,
            compatibility_key="anything",
            embedding_backend=backend.backend_type,
            embedding_model=backend.model_id,
            embedding_model_version=backend.model_version,
            dimension=backend.dimension,
            document_version=INDEX_DOCUMENT_VERSION,
            source_boundary={},
        )
        db.commit()

        with pytest.raises(GenerationStateError, match="complete before activation"):
            activate(db, generation.id)

    def test_a_record_arriving_during_the_build_is_covered_before_activation(
        self, db: Session, session_factory: sessionmaker[Session], backend
    ) -> None:
        """A row committed mid-build is caught up, not shrugged off.

        The replayed-import case: a record appears after the enumeration walked
        past its table. Proving once and failing would make every build a race
        against the 30-minute cycle, so the build repairs and re-proves - and
        only activates once the anti-join actually comes back empty.
        """
        add_change(db, "a" * 32, number="CHG0000001")
        db.commit()
        builder(session_factory, backend).build()

        late_builder = builder(session_factory, backend)
        original_fill = late_builder._fill  # type: ignore[attr-defined]

        def fill_then_backdate(generation_id: int, boundary, outcome) -> None:  # type: ignore[no-untyped-def]
            original_fill(generation_id, boundary, outcome)
            with session_factory() as session:
                session.add(
                    ChangeRequest(
                        sys_id="z" * 32,
                        number="CHG0000999",
                        short_description="Backdated arrival",
                        sys_updated_on=NOW - timedelta(days=1),
                        sys_created_on=NOW - timedelta(days=1),
                    )
                )
                session.commit()

        late_builder._fill = fill_then_backdate  # type: ignore[attr-defined]
        outcome = late_builder.build()

        assert outcome.activated
        assert outcome.completeness is not None
        assert outcome.completeness.is_complete
        identities = {row.source_identity for row in documents_of(db, outcome.generation_id)}
        assert identities == {"a" * 32, "z" * 32}

    def test_a_record_updated_during_the_build_cannot_escape_the_proof(
        self, db: Session, session_factory: sessionmaker[Session], backend
    ) -> None:
        """The defect a timestamp boundary hid, and why identity replaced it.

        The record exists when the boundary is captured and is updated before
        the enumeration reaches it - an ordinary sync cycle. Under a
        ``sys_updated_on <= boundary`` filter its timestamp rose above the
        boundary, so it fell out of the enumeration *and* out of the proof, and
        the generation activated holding nothing for it. Nothing about that was
        detectable from the index: the anti-join agreed it was complete.
        """
        add_change(db, "a" * 32, number="CHG0000001")
        add_change(db, "u" * 32, number="CHG0000002", title="Updated mid-build")
        db.commit()
        builder(session_factory, backend).build()

        racing = builder(session_factory, backend)
        original_fill = racing._fill  # type: ignore[attr-defined]

        def bump_then_fill(generation_id: int, boundary, outcome) -> None:  # type: ignore[no-untyped-def]
            with session_factory() as session:
                row = session.get(ChangeRequest, "u" * 32)
                assert row is not None
                # Above every captured maximum, exactly as a live sync would.
                row.sys_updated_on = NOW + timedelta(days=1)
                row.short_description = "Updated after the boundary was captured"
                session.commit()
            original_fill(generation_id, boundary, outcome)

        racing._fill = bump_then_fill  # type: ignore[attr-defined]
        outcome = racing.build()

        assert outcome.activated
        assert outcome.completeness is not None
        assert outcome.completeness.is_complete

        identities = {row.source_identity for row in documents_of(db, outcome.generation_id)}
        assert "u" * 32 in identities

        results = retrieval.search(session_factory, backend, "updated after the boundary", limit=5)
        assert "u" * 32 in {result.source_identity for result in results}

    def test_a_record_updated_after_enumeration_is_not_activated_stale(
        self, db: Session, session_factory: sessionmaker[Session], backend
    ) -> None:
        """Completeness must mean "owes no work", not "some row exists".

        The record is enumerated and indexed at one version, and the sync moves
        it a moment later - before the proof runs. A proof that only asked
        whether *a* current document existed said yes, so the generation
        activated holding text the mirror had already moved past. Nothing about
        that was visible: the anti-join agreed it was complete, and the sync
        hook could not repair it because the hook targets the *active*
        generation, which during a build is still the old one.
        """
        add_change(db, "a" * 32, number="CHG0000001")
        add_change(db, "u" * 32, number="CHG0000002", title="Original text")
        db.commit()
        builder(session_factory, backend).build()

        racing = builder(session_factory, backend)
        original_fill = racing._fill  # type: ignore[attr-defined]

        def fill_then_update(generation_id: int, boundary, outcome) -> None:  # type: ignore[no-untyped-def]
            original_fill(generation_id, boundary, outcome)
            # Enumeration has finished; the proof has not started.
            with session_factory() as session:
                row = session.get(ChangeRequest, "u" * 32)
                assert row is not None
                row.short_description = "Text the mirror moved on to"
                row.sys_updated_on = NOW + timedelta(hours=6)
                session.commit()

        racing._fill = fill_then_update  # type: ignore[attr-defined]
        outcome = racing.build()

        assert outcome.activated
        document = next(
            row
            for row in documents_of(db, outcome.generation_id)
            if row.source_identity == "u" * 32
        )
        db.refresh(document)
        assert document.source_version == NOW + timedelta(hours=6)
        assert "Text the mirror moved on to" in chunk_texts(db, document.id)[0]
        assert "Original text" not in chunk_texts(db, document.id)[0]

        results = retrieval.search(session_factory, backend, "mirror moved on", limit=5)
        assert "u" * 32 in {result.source_identity for result in results}

    def test_a_conversation_without_a_key_does_not_block_every_build(
        self, db: Session, session_factory: sessionmaker[Session], backend
    ) -> None:
        """A malformed Phase 09 group must not be an unfixable build failure.

        Enumeration skips a group with no conversation key - there is no
        identity to index it under - so counting it as missing would mean one
        legacy row made every future build fail with nothing able to repair it.
        It is reported instead, because a conversation that silently cannot be
        searched is exactly the kind of gap this phase exists to surface.
        """
        record, group = add_whatsapp_projection(
            db, identifier_suffix="mixed", bodies=["The payments migration is starting"]
        )
        db.add(
            ConversationGroup(
                group_type=GROUP_TYPE,
                algorithm_version=GROUPING_VERSION,
                source_import_id=record.id,
                effective_gap_seconds=1800,
                # Inside the published projection - one below the real group's
                # start - but with no conversation key. That is the malformation
                # worth surfacing: a conversation the projection claims and the
                # index cannot represent. A group *outside* the boundary is not
                # part of the projection at all and is nobody's gap.
                start_source_key=group.start_source_key - 1,
                start_source_message_index=9,
                end_source_message_index=9,
                started_at=NOW,
                ended_at=NOW,
                extra={},
            )
        )
        db.commit()

        outcome = builder(session_factory, backend).build()

        assert outcome.activated
        assert outcome.completeness is not None
        assert outcome.completeness.is_complete
        assert outcome.completeness.unrepresentable == 1

        whatsapp = [
            row for row in documents_of(db, outcome.generation_id) if row.source_kind == "whatsapp"
        ]
        assert len(whatsapp) == 1

    def test_a_keyless_conversation_does_not_become_an_eternal_candidate(
        self, db: Session, session_factory: sessionmaker[Session], backend
    ) -> None:
        """It cannot be indexed, so it must not be offered as work forever."""
        record, _group = add_whatsapp_projection(
            db, identifier_suffix="mixed", bodies=["The payments migration is starting"]
        )
        db.add(
            ConversationGroup(
                group_type=GROUP_TYPE,
                algorithm_version=GROUPING_VERSION,
                source_import_id=record.id,
                effective_gap_seconds=1800,
                start_source_message_index=9,
                end_source_message_index=9,
                started_at=NOW,
                ended_at=NOW,
                extra={},
            )
        )
        db.commit()
        builder(session_factory, backend).build()

        outcome = service(session_factory, backend).refresh(dry_run=True)

        assert outcome.pending_work.get("whatsapp", 0) == 0

    def test_a_generation_that_cannot_be_completed_fails_instead_of_activating(
        self, db: Session, session_factory: sessionmaker[Session], backend
    ) -> None:
        """The catch-up loop is bounded; it does not paper over a real gap.

        Here every repair attempt fails too, because the backend is down for
        that record. The generation must never activate, and the one already
        answering must keep answering.
        """
        add_change(db, "a" * 32, number="CHG0000001")
        db.commit()
        first = builder(session_factory, backend).build()

        add_change(db, "p" * 32, number="CHG0000002", title="Will fail")
        db.commit()

        broken = FailingBackend(fail_on="Will fail")
        broken._model_id = backend.model_id  # type: ignore[attr-defined]
        outcome = builder(session_factory, broken).build()

        assert not outcome.activated
        assert outcome.status == repository.STATUS_FAILED
        assert outcome.failure_reason == "boundary_not_covered"

        active = repository.active_generation(db)
        assert active is not None
        assert active.id == first.generation_id

    def test_a_pending_document_blocks_completeness(
        self, db: Session, session_factory: sessionmaker[Session], backend
    ) -> None:
        """Owed work is not rounded down to "complete"."""
        add_change(db, "a" * 32, number="CHG0000001")
        add_change(db, "p" * 32, number="CHG0000002", title="Will fail")
        db.commit()

        broken = FailingBackend(fail_on="Will fail")
        broken._model_id = backend.model_id  # type: ignore[attr-defined]
        outcome = builder(session_factory, broken).build()

        assert not outcome.activated
        assert outcome.completeness is not None
        assert outcome.completeness.unfinished == 1

    def test_two_active_generations_are_impossible(
        self, db: Session, session_factory: sessionmaker[Session], backend
    ) -> None:
        """The database is the final layer, not the application.

        Two activations racing must produce an integrity error rather than two
        retrieval namespaces nobody chose.
        """
        add_change(db, "a" * 32, number="CHG0000001")
        db.commit()
        builder(session_factory, backend).build()

        second = repository.create_generation(
            db,
            compatibility_key="other",
            embedding_backend=backend.backend_type,
            embedding_model=backend.model_id,
            embedding_model_version=backend.model_version,
            dimension=backend.dimension,
            document_version=INDEX_DOCUMENT_VERSION,
            source_boundary={},
        )
        second.status = repository.STATUS_ACTIVE

        with pytest.raises(IntegrityError):
            db.flush()

    def test_activation_supersedes_the_previous_generation(
        self, db: Session, session_factory: sessionmaker[Session], backend
    ) -> None:
        add_change(db, "a" * 32, number="CHG0000001")
        db.commit()
        first = builder(session_factory, backend).build()
        second = builder(session_factory, backend).build()

        assert second.superseded_generation_id == first.generation_id
        assert (
            db.get(SearchIndexGeneration, first.generation_id).status  # type: ignore[union-attr]
            == repository.STATUS_SUPERSEDED
        )
        results = retrieval.search(session_factory, backend, "payments", limit=10)
        assert {result.generation_id for result in results} == {second.generation_id}

    def test_rollback_returns_to_the_previous_compatible_generation(
        self, db: Session, session_factory: sessionmaker[Session], backend
    ) -> None:
        add_change(db, "a" * 32, number="CHG0000001")
        db.commit()
        first = builder(session_factory, backend).build()
        second = builder(session_factory, backend).build()

        outcome = builder(session_factory, backend).roll_back()

        assert outcome is not None
        assert outcome.activated
        assert outcome.generation_id == first.generation_id
        assert (
            db.get(SearchIndexGeneration, second.generation_id).status  # type: ignore[union-attr]
            == repository.STATUS_SUPERSEDED
        )
        results = retrieval.search(session_factory, backend, "payments", limit=10)
        assert {result.generation_id for result in results} == {first.generation_id}

    def test_rollback_catches_the_candidate_up_before_promoting_it(
        self, db: Session, session_factory: sessionmaker[Session], backend
    ) -> None:
        """A superseded generation is stale by design, not by accident.

        It receives no incremental work - that is what superseded means - so by
        the time anyone wants it back, it is behind by everything that happened
        since. Promoting it as-is would answer today's questions from an index
        that stopped being updated, and report success while doing it.
        """
        add_change(db, "a" * 32, number="CHG0000001")
        db.commit()
        first = builder(session_factory, backend).build()
        builder(session_factory, backend).build()

        # The world moves on while `first` is superseded.
        add_change(db, "n" * 32, number="CHG0000777", title="Arrived after the supersede")
        db.commit()

        outcome = builder(session_factory, backend).roll_back()

        assert outcome is not None
        assert outcome.activated
        assert outcome.generation_id == first.generation_id
        identities = {row.source_identity for row in documents_of(db, first.generation_id)}
        assert "n" * 32 in identities, "the rollback candidate was promoted stale"

        results = retrieval.search(session_factory, backend, "arrived after", limit=10)
        assert "n" * 32 in {result.source_identity for result in results}

    def test_rollback_refuses_when_the_backend_cannot_catch_it_up(
        self, db: Session, session_factory: sessionmaker[Session], backend
    ) -> None:
        """No compatible backend means no safe catch-up, so no promotion.

        Rolling back would need vectors this backend cannot produce, and the
        alternative - promoting without catching up - is exactly the stale
        activation this path exists to prevent.
        """
        add_change(db, "a" * 32, number="CHG0000001")
        db.commit()
        builder(session_factory, backend).build()
        builder(session_factory, backend).build()

        upgraded = DeterministicFakeEmbeddingBackend(model_version="2")
        active_before = repository.active_generation(db)
        assert active_before is not None

        with pytest.raises(IncompatibleGenerationError):
            builder(session_factory, upgraded).roll_back()

        db.expire_all()
        active_after = repository.active_generation(db)
        assert active_after is not None
        assert active_after.id == active_before.id

    def test_rollback_refuses_to_cross_embedding_spaces(
        self, db: Session, session_factory: sessionmaker[Session], backend
    ) -> None:
        """The worst failure mode: numbers that rank and mean nothing."""
        add_change(db, "a" * 32, number="CHG0000001")
        db.commit()
        builder(session_factory, backend).build()
        upgraded = DeterministicFakeEmbeddingBackend(model_version="2")
        builder(session_factory, upgraded).build()

        # The only superseded generation belongs to the other embedding space.
        assert builder(session_factory, upgraded).roll_back() is None


class TestManualActivation:
    def test_a_stale_complete_generation_is_caught_up_before_promotion(
        self, db: Session, session_factory: sessionmaker[Session], backend
    ) -> None:
        """`complete` is a record of the past, never proof of the present.

        The generation was complete when it was built. Every ServiceNow commit
        since has made that less true, so promoting on the strength of the
        status alone puts a stale index in front of users with a success
        message attached.
        """
        add_change(db, "a" * 32, number="CHG0000001")
        db.commit()
        first = builder(session_factory, backend).build()
        candidate = builder(session_factory, backend).build(activate=False)
        assert candidate.generation_id is not None
        assert not candidate.activated

        # The source moves while the candidate sits there, complete and stale.
        add_change(db, "n" * 32, number="CHG0000888", title="Arrived after the build")
        db.commit()

        outcome = builder(session_factory, backend).promote(candidate.generation_id)

        assert outcome.activated
        identities = {row.source_identity for row in documents_of(db, candidate.generation_id)}
        assert "n" * 32 in identities, "a stale generation was promoted"

        results = retrieval.search(session_factory, backend, "arrived after", limit=10)
        assert "n" * 32 in {result.source_identity for result in results}
        assert {result.generation_id for result in results} == {candidate.generation_id}
        assert (
            db.get(SearchIndexGeneration, first.generation_id).status  # type: ignore[union-attr]
            == repository.STATUS_SUPERSEDED
        )

    def test_promotion_refuses_an_incompatible_generation(
        self, db: Session, session_factory: sessionmaker[Session], backend
    ) -> None:
        add_change(db, "a" * 32, number="CHG0000001")
        db.commit()
        candidate = builder(session_factory, backend).build(activate=False)
        assert candidate.generation_id is not None

        upgraded = DeterministicFakeEmbeddingBackend(model_version="2")
        with pytest.raises(IncompatibleGenerationError):
            builder(session_factory, upgraded).promote(candidate.generation_id)

    def test_promotion_refuses_a_failed_generation(
        self, db: Session, session_factory: sessionmaker[Session], backend
    ) -> None:
        add_change(db, "a" * 32, number="CHG0000001")
        add_change(db, "p" * 32, number="CHG0000002", title="Will fail")
        db.commit()

        broken = FailingBackend(fail_on="Will fail")
        broken._model_id = backend.model_id  # type: ignore[attr-defined]
        failed = builder(session_factory, broken).build()
        assert failed.status == repository.STATUS_FAILED
        assert failed.generation_id is not None

        with pytest.raises(GenerationStateError, match="failed"):
            builder(session_factory, backend).promote(failed.generation_id)

    def test_promoting_the_active_generation_is_a_no_op(
        self, db: Session, session_factory: sessionmaker[Session], backend
    ) -> None:
        add_change(db, "a" * 32, number="CHG0000001")
        db.commit()
        first = builder(session_factory, backend).build()
        assert first.generation_id is not None

        outcome = builder(session_factory, backend).promote(first.generation_id)

        assert outcome.activated
        active = repository.active_generation(db)
        assert active is not None
        assert active.id == first.generation_id


# -- P, Q and eligibility loss ---------------------------------------------


class TestWhatsAppProjection:
    def test_only_the_selected_projection_is_indexed(
        self, db: Session, session_factory: sessionmaker[Session], backend
    ) -> None:
        """Exports overlap by design; indexing all of them triples a result."""
        add_whatsapp_projection(
            db,
            identifier_suffix="older",
            bodies=["The payments migration is starting"],
            finished_at=NOW - timedelta(days=1),
        )
        _, current = add_whatsapp_projection(
            db,
            supersede=True,
            identifier_suffix="newer",
            bodies=["The payments migration is starting", "and it finished cleanly"],
            finished_at=NOW,
        )
        db.commit()

        outcome = builder(session_factory, backend).build()

        whatsapp = [
            row for row in documents_of(db, outcome.generation_id) if row.source_kind == "whatsapp"
        ]
        assert len(whatsapp) == 1
        assert whatsapp[0].source_identity == current.extra["conversation_key"]

    def test_a_new_projection_makes_the_previous_one_unretrievable(
        self, db: Session, session_factory: sessionmaker[Session], backend
    ) -> None:
        """Direction B, and the reason an index cannot be append-only.

        Nothing about the new export mentions the old conversations. Only a
        pass that asks "what do I hold that is no longer eligible" finds them.
        """
        _, first = add_whatsapp_projection(
            db,
            identifier_suffix="first",
            bodies=["The payments migration is starting"],
            finished_at=NOW - timedelta(days=1),
        )
        db.commit()
        outcome = builder(session_factory, backend).build()
        assert retrieval.search(
            session_factory, backend, "payments migration", source_kinds=("whatsapp",)
        )

        add_whatsapp_projection(
            db,
            supersede=True,
            identifier_suffix="second",
            bodies=["A completely different afternoon"],
            finished_at=NOW,
        )
        db.commit()

        counters = service(session_factory, backend).reconcile()

        assert counters.reconciliation is not None
        assert counters.reconciliation.retired == 1
        retired = next(
            row
            for row in documents_of(db, outcome.generation_id)
            if row.source_identity == first.extra["conversation_key"]
        )
        assert retired.status == repository.DOC_STALE
        assert chunk_texts(db, retired.id) == []

        results = retrieval.search(session_factory, backend, "payments migration", limit=10)
        assert first.extra["conversation_key"] not in {result.source_identity for result in results}

    def test_eligibility_loss_is_found_without_any_source_version_moving(
        self, db: Session, session_factory: sessionmaker[Session], backend
    ) -> None:
        """Membership reconciliation, not `sys_updated_on`.

        The mirror row is deleted directly. Nothing advances a timestamp,
        nothing appears in a sync page, and the representation still has to
        stop being retrievable.
        """
        add_change(db, "a" * 32, number="CHG0000001")
        add_change(db, "e" * 32, number="CHG0000002", title="Will lose eligibility")
        db.commit()
        outcome = builder(session_factory, backend).build()

        db.execute(text("DELETE FROM change_request WHERE sys_id = :sys_id"), {"sys_id": "e" * 32})
        db.commit()

        counters = service(session_factory, backend).reconcile()

        assert counters.reconciliation is not None
        assert counters.reconciliation.retired == 1
        gone = next(
            row
            for row in documents_of(db, outcome.generation_id)
            if row.source_identity == "e" * 32
        )
        assert gone.status == repository.DOC_STALE
        results = retrieval.search(session_factory, backend, "eligibility", limit=10)
        assert "e" * 32 not in {result.source_identity for result in results}

    def test_a_correlation_rerun_does_not_re_embed_the_projection(
        self, db: Session, session_factory: sessionmaker[Session], backend
    ) -> None:
        """Identity is the conversation key, so rewritten group rows are free."""
        record, group = add_whatsapp_projection(
            db, identifier_suffix="stable", bodies=["The payments migration is starting"]
        )
        db.commit()
        builder(session_factory, backend).build()
        calls = backend.calls

        # Phase 09 deletes and rewrites its groups; the key is deterministic.
        key = group.extra["conversation_key"]
        start_key = group.start_source_key
        message_ids = [
            row[0]
            for row in db.execute(
                select(ConversationGroupMessage.whatsapp_message_id).where(
                    ConversationGroupMessage.conversation_group_id == group.id
                )
            ).all()
        ]
        db.delete(group)
        db.flush()
        rebuilt = ConversationGroup(
            group_type=GROUP_TYPE,
            algorithm_version=GROUPING_VERSION,
            source_import_id=record.id,
            effective_gap_seconds=1800,
            # The same conversation, so the same identity - which is the whole
            # point being tested, and is now a column rather than only a string
            # in the metadata.
            start_source_key=start_key,
            start_source_message_index=0,
            end_source_message_index=0,
            started_at=NOW,
            ended_at=NOW,
            extra={"conversation_key": key},
        )
        db.add(rebuilt)
        db.flush()
        for position, message_id in enumerate(message_ids):
            db.add(
                ConversationGroupMessage(
                    conversation_group_id=rebuilt.id,
                    whatsapp_message_id=message_id,
                    position=position,
                )
            )
        db.commit()

        outcome = service(session_factory, backend).reconcile()

        assert backend.calls == calls
        assert outcome.counters.embedded == 0
        assert outcome.reconciliation is not None
        assert outcome.reconciliation.retired == 0


# -- I, and retrieval scoping ----------------------------------------------


class TestConcurrencyAndScoping:
    def test_a_second_refresh_cannot_take_the_lock(self, schema_engine: Engine) -> None:
        """Cross-process, not a Python flag.

        The scheduler, a manual run and a second machine all reach the same
        database, so the lock has to live there.
        """
        with advisory_lock(schema_engine, SEARCH_REFRESH_LOCK_KEY, component="test") as first:
            assert first
            with advisory_lock(schema_engine, SEARCH_REFRESH_LOCK_KEY, component="test") as second:
                assert not second

    def test_the_lock_is_released_when_the_session_ends(self, schema_engine: Engine) -> None:
        with advisory_lock(schema_engine, SEARCH_REFRESH_LOCK_KEY, component="test") as held:
            assert held
        with advisory_lock(schema_engine, SEARCH_REFRESH_LOCK_KEY, component="test") as again:
            assert again

    def test_retrieval_scopes_to_the_generation_before_comparing(
        self, db: Session, session_factory: sessionmaker[Session], backend
    ) -> None:
        """Never a cross-generation similarity query.

        pgvector compares any two vectors of equal width quite happily, so
        relying on it to reject a foreign generation would produce a ranked
        list that looks entirely normal and means nothing.
        """
        add_change(db, "a" * 32, number="CHG0000001")
        db.commit()
        first = builder(session_factory, backend).build()
        second = builder(session_factory, backend).build()

        statement = retrieval.build_query(
            second.generation_id, second.compatibility_key, [0.0] * 16, limit=5
        )
        compiled = str(statement.compile(compile_kwargs={"literal_binds": True}))
        assert "generation_id" in compiled

        results = retrieval.search(session_factory, backend, "payments", limit=10)
        assert {result.generation_id for result in results} == {second.generation_id}
        assert first.generation_id != second.generation_id

    def test_stale_documents_are_excluded_from_results(
        self, db: Session, session_factory: sessionmaker[Session], backend
    ) -> None:
        add_change(db, "a" * 32, number="CHG0000001")
        db.commit()
        outcome = builder(session_factory, backend).build()
        document = documents_of(db, outcome.generation_id)[0]

        document.status = repository.DOC_STALE
        db.commit()

        assert retrieval.search(session_factory, backend, "payments", limit=10) == []

    def test_ordering_is_deterministic_when_scores_tie(
        self, db: Session, session_factory: sessionmaker[Session], backend
    ) -> None:
        """Identical descriptions produce identical vectors. Ties are real."""
        add_change(db, "a" * 32, number="CHG0000001", title="Identical title")
        add_change(db, "b" * 32, number="CHG0000002", title="Identical title")
        db.commit()
        builder(session_factory, backend).build()

        first = retrieval.search(session_factory, backend, "identical", limit=5)
        second = retrieval.search(session_factory, backend, "identical", limit=5)
        assert [r.document_id for r in first] == [r.document_id for r in second]

    def test_querying_without_an_index_says_so_plainly(
        self, session_factory: sessionmaker[Session], backend
    ) -> None:
        with pytest.raises(NoActiveGenerationError):
            retrieval.search(session_factory, backend, "anything")


# -- observability ----------------------------------------------------------


class TestStatus:
    def test_status_reports_counters_and_provenance_only(
        self, db: Session, session_factory: sessionmaker[Session], backend
    ) -> None:
        add_change(db, "a" * 32, number="CHG0000001")
        db.commit()
        outcome = builder(session_factory, backend).build()

        status = index_status(db)

        assert status.is_queryable
        assert status.active is not None
        assert status.active.generation_id == outcome.generation_id
        assert status.active.documents_current == 1
        assert status.active.chunks == 1
        assert status.active.dimension == 16
        rendered = status.as_dict()
        assert "Migrate the payments database" not in str(rendered)

    def test_the_frozen_boundary_is_recorded_on_the_generation(
        self, db: Session, session_factory: sessionmaker[Session], backend
    ) -> None:
        add_change(db, "a" * 32, number="CHG0000001")
        db.commit()
        boundary = capture_boundary(db)
        outcome = builder(session_factory, backend).build()

        generation = db.get(SearchIndexGeneration, outcome.generation_id)
        assert generation is not None
        assert generation.source_boundary["servicenow"][CHANGE_TABLE]
        assert boundary.servicenow[CHANGE_TABLE] == NOW
        assert generation.source_boundary["servicenow"][INCIDENT_TABLE] is None
