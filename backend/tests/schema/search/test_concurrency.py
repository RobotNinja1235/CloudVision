"""Two workers over one record, and what a touch is allowed to change.

Both families of test here exist because of a Codex review finding, and both
describe races that no amount of later reconciliation makes acceptable: while
the index is wrong, it is answering queries wrongly.

**Stale publication.** Planning and embedding both happen before a document is
written, so two workers can be in flight over one record at different source
versions. Whoever finished *last* used to win, which meant the slowest worker
decided what the index said.

**Touch provenance.** When the searchable text is unchanged the vectors must
not be rebuilt - but the state, the priority and the conversation group id
around them are still live facts. Advancing only the version left a document
looking current while a filter matched the wrong state.
"""

from __future__ import annotations

from collections.abc import Callable
from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy import Engine, select, text
from sqlalchemy.orm import Session, sessionmaker

from app.models.search import SearchChunk
from app.models.servicenow import CHANGE_TABLE, ChangeRequest
from app.models.whatsapp import ConversationGroup, ConversationGroupMessage
from app.services.search import authority, reconciliation, repository, retrieval
from app.services.search.embedding import DeterministicFakeEmbeddingBackend
from app.services.search.exceptions import (
    EmbeddingBackendError,
    IncompatibleGenerationError,
    SearchIndexError,
)
from app.services.search.generations import GenerationBuilder
from app.services.search.locks import writer_barrier
from app.services.search.service import SearchIndexService
from app.services.whatsapp_correlation.types import GROUP_TYPE, GROUPING_VERSION
from tests.schema.search.conftest import (
    NOW,
    add_change,
    add_whatsapp_projection,
    builder,
    chunk_texts,
    documents_of,
)

pytestmark = pytest.mark.integration


class SlowBackend(DeterministicFakeEmbeddingBackend):
    """A worker that is overtaken mid-flight.

    The callback fires once, *after* this worker has planned and while it is
    embedding - exactly the window a faster worker slips through. Deterministic
    where threads would not be: the interleaving under test is a specific one,
    not whichever one the scheduler happens to produce.
    """

    def __init__(self, overtake: Callable[[], None], **kwargs: object) -> None:
        super().__init__(**kwargs)  # type: ignore[arg-type]
        self._overtake: Callable[[], None] | None = overtake

    def embed(self, texts):  # type: ignore[no-untyped-def]
        answer = super().embed(texts)
        if self._overtake is not None:  # noqa: SIM102 - kept explicit for the retry path
            overtake, self._overtake = self._overtake, None
            overtake()
        return answer


class TestStalePublicationIsRefused:
    def test_a_slow_worker_cannot_regress_a_newer_representation(
        self,
        db: Session,
        session_factory: sessionmaker[Session],
        backend: DeterministicFakeEmbeddingBackend,
        indexed: tuple[int, ChangeRequest],
    ) -> None:
        """The race, end to end, through the real refresh path.

        1. the source moves to V1 and a slow worker plans and starts embedding
        2. the source moves again to V2
        3. a second worker embeds and publishes V2 first
        4. the slow worker finishes and tries to publish V1

        V1 must be refused. No reconciliation run is permitted to be what
        repairs this - the index has to be right the moment step 4 returns.
        """
        generation_id, row = indexed

        row.short_description = "V1 intermediate title"
        row.sys_updated_on = NOW + timedelta(hours=1)
        db.commit()

        def overtake() -> None:
            with session_factory() as session:
                later = session.get(ChangeRequest, "a" * 32)
                assert later is not None
                later.short_description = "V2 winning title"
                later.sys_updated_on = NOW + timedelta(hours=2)
                session.commit()
            SearchIndexService(session_factory, backend).refresh()

        slow = SlowBackend(overtake, model_id=backend.model_id)
        counters = SearchIndexService(session_factory, slow).refresh().counters

        assert counters.superseded == 1
        assert counters.replaced == 0

        document = documents_of(db, generation_id)[0]
        db.refresh(document)
        assert document.source_version == NOW + timedelta(hours=2)
        assert "V2 winning title" in chunk_texts(db, document.id)[0]
        assert "V1 intermediate title" not in chunk_texts(db, document.id)[0]

        results = retrieval.search(session_factory, backend, "winning title", limit=5)
        assert len(results) == 1
        assert "V2 winning title" in results[0].content

    def test_the_stale_publisher_writes_no_chunk_at_all(
        self,
        db: Session,
        session_factory: sessionmaker[Session],
        backend: DeterministicFakeEmbeddingBackend,
        indexed: tuple[int, ChangeRequest],
    ) -> None:
        """Chunk atomicity: refused means it never reaches the chunk table.

        A guard that only protected the document row would still let an older
        worker delete the newer chunks and insert its own.
        """
        generation_id, row = indexed
        document = documents_of(db, generation_id)[0]

        stored = repository.publish_document(
            db,
            generation_id,
            _document_at(db, NOW + timedelta(hours=3), "V3 newest"),
            chunks=("V3 newest",),
            vectors=(backend.embed(["V3 newest"]).vectors[0],),
            indexed_at=datetime.now(UTC),
            authority=authority.ORDINARY,
        )
        db.commit()
        assert stored == document.id
        after = {row_.id for row_ in db.execute(select(SearchChunk)).scalars()}

        refused = repository.publish_document(
            db,
            generation_id,
            _document_at(db, NOW + timedelta(hours=1), "V1 older"),
            chunks=("V1 older",),
            vectors=(backend.embed(["V1 older"]).vectors[0],),
            indexed_at=datetime.now(UTC),
            authority=authority.ORDINARY,
        )
        db.commit()

        assert refused is None
        assert {row_.id for row_ in db.execute(select(SearchChunk)).scalars()} == after
        assert chunk_texts(db, document.id) == ["V3 newest"]

    def test_an_equal_version_publication_is_idempotent(
        self,
        db: Session,
        session_factory: sessionmaker[Session],
        backend: DeterministicFakeEmbeddingBackend,
        indexed: tuple[int, ChangeRequest],
    ) -> None:
        """A retry at the same version converges instead of being stuck.

        Two workers at one source version build byte-identical documents, so
        refusing equality would leave a retried record permanently unable to
        finish.
        """
        generation_id, _row = indexed
        document = _document_at(db, NOW + timedelta(hours=1), "same text")
        vectors = (backend.embed(["same text"]).vectors[0],)

        first = repository.publish_document(
            db,
            generation_id,
            document,
            chunks=("same text",),
            vectors=vectors,
            indexed_at=datetime.now(UTC),
            authority=authority.ORDINARY,
        )
        db.commit()
        second = repository.publish_document(
            db,
            generation_id,
            document,
            chunks=("same text",),
            vectors=vectors,
            indexed_at=datetime.now(UTC),
            authority=authority.ORDINARY,
        )
        db.commit()

        assert first == second
        assert chunk_texts(db, first) == ["same text"]
        assert db.execute(select(SearchChunk)).scalars().all().__len__() == 1

    def test_a_publication_with_no_version_cannot_overwrite_a_versioned_one(
        self,
        db: Session,
        session_factory: sessionmaker[Session],
        backend: DeterministicFakeEmbeddingBackend,
        indexed: tuple[int, ChangeRequest],
    ) -> None:
        """Null and a timestamp cannot be ordered, so the write is refused.

        Inventing an ordering - treating null as oldest, or as newest - would
        be a guess, and the whole point of the guard is to never guess which
        of two representations is more recent.
        """
        generation_id, _row = indexed
        refused = repository.publish_document(
            db,
            generation_id,
            _document_at(db, None, "unversioned"),
            chunks=("unversioned",),
            vectors=(backend.embed(["unversioned"]).vectors[0],),
            indexed_at=datetime.now(UTC),
            authority=authority.ORDINARY,
        )
        db.commit()
        assert refused is None


class TestTouchCarriesProvenance:
    def test_a_metadata_only_update_moves_metadata_without_embedding(
        self,
        db: Session,
        session_factory: sessionmaker[Session],
        backend: DeterministicFakeEmbeddingBackend,
        indexed: tuple[int, ChangeRequest],
    ) -> None:
        """State changed, text did not.

        The vectors must not be rebuilt and the metadata must not stay stale -
        a filter on state would otherwise match the wrong records for as long
        as the record's text happened not to change.
        """
        generation_id, row = indexed
        document = documents_of(db, generation_id)[0]
        assert document.extra["u_state"] == 3
        calls = backend.calls
        chunks_before = chunk_texts(db, document.id)

        row.u_state = 4
        row.assignment_group = "another-team"
        row.sys_updated_on = NOW + timedelta(hours=1)
        db.commit()

        counters = SearchIndexService(session_factory, backend).refresh().counters

        assert backend.calls == calls
        assert counters.touched == 1
        assert counters.embedded == 0

        db.refresh(document)
        assert document.source_version == NOW + timedelta(hours=1)
        assert document.extra["u_state"] == 4
        assert chunk_texts(db, document.id) == chunks_before

        result = retrieval.search(session_factory, backend, "original title", limit=1)[0]
        assert result.metadata["u_state"] == 4

    def test_an_older_touch_cannot_regress_newer_metadata(
        self,
        db: Session,
        session_factory: sessionmaker[Session],
        backend: DeterministicFakeEmbeddingBackend,
        indexed: tuple[int, ChangeRequest],
    ) -> None:
        generation_id, _row = indexed
        document = documents_of(db, generation_id)[0]

        newer = _document_at(db, NOW + timedelta(hours=5), "V0 original title", u_state=7)
        assert repository.touch_document(
            db,
            document.id,
            newer,
            expected_hash=document.document_hash,
            authority=authority.ORDINARY,
        )
        db.commit()

        older = _document_at(db, NOW + timedelta(hours=2), "V0 original title", u_state=1)
        assert not repository.touch_document(
            db,
            document.id,
            older,
            expected_hash=document.document_hash,
            authority=authority.ORDINARY,
        )
        db.commit()

        db.refresh(document)
        assert document.source_version == NOW + timedelta(hours=5)
        assert document.extra["u_state"] == 7

    def test_a_touch_cannot_attach_itself_to_a_different_representation(
        self,
        db: Session,
        session_factory: sessionmaker[Session],
        backend: DeterministicFakeEmbeddingBackend,
        indexed: tuple[int, ChangeRequest],
    ) -> None:
        """The hash guard.

        This worker compared against one representation. If another replaced
        the text meanwhile, stamping a newer source version onto *that* text
        would claim it reflects a version it was never built from - and the
        freshness rule would then stop re-examining it.
        """
        generation_id, _row = indexed
        document = documents_of(db, generation_id)[0]

        applied = repository.touch_document(
            db,
            document.id,
            _document_at(db, NOW + timedelta(hours=9), "V0 original title"),
            expected_hash="a hash this document never had",
            authority=authority.ORDINARY,
        )
        db.commit()

        assert not applied
        db.refresh(document)
        assert document.source_version == NOW


class TestWhatsAppProjectionReferenceConverges:
    def test_a_regrouped_conversation_updates_its_reference_without_embedding(
        self,
        db: Session,
        session_factory: sessionmaker[Session],
        backend: DeterministicFakeEmbeddingBackend,
    ) -> None:
        """Phase 09 rewrites its group rows; the conversation key does not move.

        Identity is stable, so the text and hash are unchanged and no embedding
        call is owed. The *reference* is not stable - the old group row is
        deleted - so a result citing it would point at nothing.
        """
        record, group = add_whatsapp_projection(
            db, identifier_suffix="stable", bodies=["The payments migration is starting"]
        )
        db.commit()
        outcome = builder(session_factory, backend).build()
        calls = backend.calls

        key = group.extra["conversation_key"]
        start_key = group.start_source_key
        original_group_id = group.id
        document = next(
            row for row in documents_of(db, outcome.generation_id) if row.source_kind == "whatsapp"
        )
        assert document.source_reference == str(original_group_id)
        chunks_before = chunk_texts(db, document.id)

        message_ids = [
            row[0]
            for row in db.execute(
                select(ConversationGroupMessage.whatsapp_message_id).where(
                    ConversationGroupMessage.conversation_group_id == original_group_id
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
            # Same conversation, same identity. That is what the test is about,
            # and it is now a real column rather than only a metadata string -
            # which is what lets a later run find this group and extend it in
            # place instead of deleting and recreating it.
            start_source_key=start_key,
            start_source_message_index=0,
            end_source_message_index=0,
            started_at=NOW,
            ended_at=NOW,
            extra={"conversation_key": key},
        )
        db.add(rebuilt)
        db.flush()
        # The same messages, in the same order. Phase 09 rewrites the rows; it
        # does not change what the conversation says, which is exactly why no
        # embedding call is owed.
        for position, message_id in enumerate(message_ids):
            db.add(
                ConversationGroupMessage(
                    conversation_group_id=rebuilt.id,
                    whatsapp_message_id=message_id,
                    position=position,
                )
            )
        db.commit()

        counters = SearchIndexService(session_factory, backend).refresh().counters

        assert backend.calls == calls
        assert counters.embedded == 0
        assert counters.touched == 1

        db.refresh(document)
        assert document.source_identity == key
        assert document.source_reference == str(rebuilt.id)
        assert document.extra["conversation_group_id"] == rebuilt.id
        assert document.source_reference != str(original_group_id)
        assert chunk_texts(db, document.id) == chunks_before

        result = retrieval.search(
            session_factory, backend, "payments migration", source_kinds=("whatsapp",), limit=1
        )[0]
        assert result.source_reference == str(rebuilt.id)
        assert result.metadata["conversation_group_id"] == rebuilt.id


class OvertakenFailingBackend(DeterministicFakeEmbeddingBackend):
    """A worker that is overtaken and *then* fails.

    The worst ordering for bookkeeping: by the time this worker records its
    failure, somebody else has already published a good representation for the
    same record. Whatever it writes must not touch that.
    """

    def __init__(self, overtake: Callable[[], None], **kwargs: object) -> None:
        super().__init__(**kwargs)  # type: ignore[arg-type]
        self._overtake: Callable[[], None] | None = overtake

    def embed(self, texts):  # type: ignore[no-untyped-def]
        if self._overtake is not None:
            overtake, self._overtake = self._overtake, None
            overtake()
        raise EmbeddingBackendError("the embedding backend is unavailable")


class TestFailureBookkeepingCannotDamageAWinner:
    def test_a_pending_claim_cannot_overwrite_a_current_representation(
        self,
        db: Session,
        session_factory: sessionmaker[Session],
        backend: DeterministicFakeEmbeddingBackend,
        indexed: tuple[int, ChangeRequest],
    ) -> None:
        """Claiming pending is for identities with nothing retrievable.

        Between planning and claiming, another worker can publish. Turning that
        row back into `pending` would take a working answer out of retrieval in
        order to describe work this worker has not done - and it would delete
        nothing, so the chunks would still be there, orphaned behind a
        non-current row.
        """
        generation_id, _row = indexed
        document = documents_of(db, generation_id)[0]
        assert document.status == repository.DOC_CURRENT

        claimed = repository.reserve_document(
            db,
            generation_id,
            _document_at(db, NOW + timedelta(hours=4), "a newer title nobody published"),
            authority=authority.ORDINARY,
        )
        db.commit()

        assert claimed is None
        db.refresh(document)
        assert document.status == repository.DOC_CURRENT
        assert document.source_version == NOW
        assert len(chunk_texts(db, document.id)) == 1
        assert "V0 original title" in chunk_texts(db, document.id)[0]
        assert retrieval.search(session_factory, backend, "original title", limit=1)

    def test_a_failure_marker_cannot_be_attached_to_another_representation(
        self,
        db: Session,
        session_factory: sessionmaker[Session],
        backend: DeterministicFakeEmbeddingBackend,
        indexed: tuple[int, ChangeRequest],
    ) -> None:
        """A note about one attempt belongs to the text it was attempted on."""
        generation_id, _row = indexed
        document = documents_of(db, generation_id)[0]

        repository.record_attempt_failure(
            db,
            document.id,
            "embedding_backend_error",
            retire=False,
            expected_hash="a hash this document never had",
            authority=authority.ORDINARY,
        )
        db.commit()
        db.refresh(document)
        assert document.failure_reason is None

        repository.record_attempt_failure(
            db,
            document.id,
            "embedding_backend_error",
            retire=False,
            expected_hash=document.document_hash,
            authority=authority.ORDINARY,
        )
        db.commit()
        db.refresh(document)
        assert document.failure_reason == "embedding_backend_error"

    def test_a_losing_worker_does_not_mark_the_winners_representation_failed(
        self,
        db: Session,
        session_factory: sessionmaker[Session],
        backend: DeterministicFakeEmbeddingBackend,
        indexed: tuple[int, ChangeRequest],
    ) -> None:
        """A failure note must land on the text it was attempted against.

        This worker planned against V0, was overtaken by a worker that
        published V2, and only then failed. Writing its failure now would put
        `failure_reason` on a representation that succeeded - a healthy record
        reported as broken, and an operator sent to investigate an outage that
        did not affect it.
        """
        generation_id, row = indexed
        document = documents_of(db, generation_id)[0]

        row.short_description = "V1 intermediate title"
        row.sys_updated_on = NOW + timedelta(hours=1)
        db.commit()

        def overtake() -> None:
            with session_factory() as session:
                later = session.get(ChangeRequest, "a" * 32)
                assert later is not None
                later.short_description = "V2 winning title"
                later.sys_updated_on = NOW + timedelta(hours=2)
                session.commit()
            SearchIndexService(session_factory, backend).refresh()

        losing = OvertakenFailingBackend(overtake, model_id=backend.model_id)
        counters = SearchIndexService(session_factory, losing).refresh().counters

        assert counters.failed == 1

        db.refresh(document)
        assert document.status == repository.DOC_CURRENT
        assert document.source_version == NOW + timedelta(hours=2)
        assert "V2 winning title" in chunk_texts(db, document.id)[0]
        assert document.failure_reason is None

    def test_a_losing_worker_does_not_retire_the_winners_representation(
        self,
        db: Session,
        session_factory: sessionmaker[Session],
        backend: DeterministicFakeEmbeddingBackend,
    ) -> None:
        """The full interleaving, through the real refresh path.

        A brand-new record, so the losing worker has no representation to
        protect and would ordinarily retire its row as failed. By the time it
        gets there another worker has published successfully - and marking that
        `failed` would delete a working answer because of somebody else's
        outage.
        """
        add_change(db, "a" * 32, number="CHG0000001", title="V0 original title")
        db.commit()
        outcome = builder(session_factory, backend).build()
        assert outcome.activated

        add_change(db, "n" * 32, number="CHG0000500", title="Brand new record")
        db.commit()

        def overtake() -> None:
            SearchIndexService(session_factory, backend).refresh()

        losing = OvertakenFailingBackend(overtake, model_id=backend.model_id)
        counters = SearchIndexService(session_factory, losing).refresh().counters

        assert counters.failed == 1

        published = next(
            row
            for row in documents_of(db, outcome.generation_id)
            if row.source_identity == "n" * 32
        )
        db.refresh(published)
        assert published.status == repository.DOC_CURRENT
        assert "Brand new record" in chunk_texts(db, published.id)[0]

        results = retrieval.search(session_factory, backend, "brand new", limit=5)
        assert "n" * 32 in {result.source_identity for result in results}


class TestCutoverIsSerialised:
    def test_a_promotion_cannot_cut_over_while_the_barrier_is_held(
        self,
        db: Session,
        session_factory: sessionmaker[Session],
        backend: DeterministicFakeEmbeddingBackend,
        schema_engine: Engine,
        indexed: tuple[int, ChangeRequest],
    ) -> None:
        """Every cutover takes the barrier, including a build's own.

        The build path used to hold only the rebuild lock, so it could cut over
        underneath a manual activation. The unique index still prevented two
        active rows, but the loser got an IntegrityError from inside a CLI that
        was not expecting one - and the lock did not provide the serialisation
        it was named for.

        The generation is built first, with the barrier free, because building
        publishes and publishers take the *shared* side. Only the cutover
        contends here, which is the thing under test.
        """
        add_change(db, "n" * 32, number="CHG0000500", title="Second generation")
        db.commit()
        outcome = GenerationBuilder(session_factory, backend, engine=schema_engine).build(
            activate=False
        )
        assert outcome.generation_id is not None

        with writer_barrier(schema_engine, exclusive=True, component="test") as acquired:
            assert acquired
            refused = GenerationBuilder(
                session_factory,
                backend,
                engine=schema_engine,
                barrier_wait_seconds=0.2,
            ).promote(outcome.generation_id)

        # A lost cutover is reported, never raised past the operator: the
        # generation is still perfectly good, it simply is not the active one.
        assert not refused.activated
        assert refused.failure_reason == "activation_lost_race"

        # The generation that was answering still is.
        active = repository.active_generation(db)
        assert active is not None
        assert active.id == indexed[0]

    def test_the_refused_generation_stays_promotable(
        self,
        db: Session,
        session_factory: sessionmaker[Session],
        backend: DeterministicFakeEmbeddingBackend,
        schema_engine: Engine,
        indexed: tuple[int, ChangeRequest],
    ) -> None:
        """Losing the race is not a failure - the work is still good."""
        outcome = GenerationBuilder(session_factory, backend, engine=schema_engine).build(
            activate=False
        )
        assert outcome.generation_id is not None

        with writer_barrier(schema_engine, exclusive=True, component="test") as held:
            assert held
            refused = GenerationBuilder(
                session_factory,
                backend,
                engine=schema_engine,
                barrier_wait_seconds=0.2,
            ).promote(outcome.generation_id)
        assert not refused.activated

        promoted = GenerationBuilder(session_factory, backend, engine=schema_engine).promote(
            outcome.generation_id
        )

        assert promoted.activated
        active = repository.active_generation(db)
        assert active is not None
        assert active.id == outcome.generation_id

    def test_a_publisher_waits_for_the_exclusive_barrier(
        self,
        db: Session,
        session_factory: sessionmaker[Session],
        backend: DeterministicFakeEmbeddingBackend,
        schema_engine: Engine,
        indexed: tuple[int, ChangeRequest],
    ) -> None:
        """Publishers take the shared side, so a retirement can wait for them.

        Held exclusively for longer than the publisher is willing to wait, the
        publication gives up rather than proceeding unguarded - and gives up
        without touching anything, so the next pass repeats it.
        """
        add_change(db, "n" * 32, number="CHG0000500", title="Needs indexing")
        db.commit()

        with writer_barrier(schema_engine, exclusive=True, component="test") as held:
            assert held
            with pytest.raises(SearchIndexError, match="writer barrier"):
                SearchIndexService(
                    session_factory,
                    backend,
                    engine=schema_engine,
                    barrier_wait_seconds=0.2,
                ).refresh()

        # Nothing was published, and the record is still owed work.
        identities = {row.source_identity for row in documents_of(db, indexed[0])}
        assert "n" * 32 not in identities

        SearchIndexService(session_factory, backend, engine=schema_engine).refresh()
        identities = {row.source_identity for row in documents_of(db, indexed[0])}
        assert "n" * 32 in identities

    def test_a_rollback_reports_a_busy_barrier_rather_than_raising(
        self,
        db: Session,
        session_factory: sessionmaker[Session],
        backend: DeterministicFakeEmbeddingBackend,
        schema_engine: Engine,
        indexed: tuple[int, ChangeRequest],
    ) -> None:
        GenerationBuilder(session_factory, backend, engine=schema_engine).build()
        with writer_barrier(schema_engine, exclusive=True, component="test") as held:
            assert held
            refused = GenerationBuilder(
                session_factory,
                backend,
                engine=schema_engine,
                barrier_wait_seconds=0.2,
            ).roll_back()

        assert refused is not None
        assert not refused.activated
        assert refused.failure_reason == "activation_lost_race"


class TestReverseReconciliationRace:
    def test_a_freshly_published_representation_is_not_retired(
        self,
        db: Session,
        session_factory: sessionmaker[Session],
        backend: DeterministicFakeEmbeddingBackend,
        schema_engine: Engine,
        indexed: tuple[int, ChangeRequest],
    ) -> None:
        """The orphan decision and the retirement must be one statement.

        A record is genuinely orphaned when reconciliation looks. Before the
        retirement lands, the sync re-inserts the mirror row and a publisher
        puts a current representation back. Retirement authorised by the
        earlier snapshot would delete it, and the record would answer nothing
        until some later reconciliation happened to look - which is a window,
        not a mechanism.

        Driven through the real reconciliation path, with the re-insertion
        happening between candidate discovery and retirement.
        """
        generation_id, _row = indexed
        add_change(db, "g" * 32, number="CHG0000700", title="Goes away and comes back")
        db.commit()
        SearchIndexService(session_factory, backend, engine=schema_engine).refresh()

        db.execute(text("DELETE FROM change_request WHERE sys_id = :sys_id"), {"sys_id": "g" * 32})
        db.commit()

        service = SearchIndexService(session_factory, backend, engine=schema_engine)
        original_retire = repository._retire
        fired: list[int] = []

        def republish_then_retire(session, *conditions):  # type: ignore[no-untyped-def]
            # The window, at its narrowest: the source comes back and a
            # publisher republishes *between* choosing what to retire and
            # writing the retirement. Hooked here rather than around the whole
            # pass because that is the only place the two designs differ - a
            # find-then-retire pass has already captured its ids by now and
            # would delete the freshly published representation anyway.
            #
            # The racing publisher deliberately does not take the writer
            # barrier (`engine=None`): the barrier would simply make it wait,
            # and the eligibility re-check would never be exercised. Defence in
            # depth only counts if each layer is tested on its own.
            if not fired:
                fired.append(1)
                with session_factory() as other:
                    # A re-synchronised row carries a newer sys_updated_on;
                    # reusing the old one would leave nothing owed and the
                    # republish would quietly do nothing.
                    add_change(
                        other,
                        "g" * 32,
                        number="CHG0000700",
                        title="Back again, current",
                        updated=NOW + timedelta(hours=1),
                    )
                    other.commit()
                SearchIndexService(session_factory, backend).refresh()
            return original_retire(session, *conditions)

        repository._retire = republish_then_retire  # type: ignore[assignment]
        try:
            service.reconcile()
        finally:
            repository._retire = original_retire  # type: ignore[assignment]

        assert fired, "the test must have republished during retirement"

        document = next(
            row for row in documents_of(db, generation_id) if row.source_identity == "g" * 32
        )
        db.refresh(document)
        assert document.status == repository.DOC_CURRENT
        assert "Back again, current" in chunk_texts(db, document.id)[0]

        results = retrieval.search(session_factory, backend, "back again", limit=5)
        assert "g" * 32 in {result.source_identity for result in results}

    def test_retirement_actually_holds_the_exclusive_barrier(
        self,
        db: Session,
        session_factory: sessionmaker[Session],
        backend: DeterministicFakeEmbeddingBackend,
        schema_engine: Engine,
        indexed: tuple[int, ChangeRequest],
    ) -> None:
        """Serialisation is the outer layer, and it has to be real.

        The re-check makes retirement safe on its own, which is exactly why
        this needs its own test: without one, removing the barrier changes no
        observable behaviour and the outer layer could quietly rot away.

        Asked from inside the retirement itself - if the barrier is held
        exclusively at that moment, no publisher can take the shared side.
        """
        observed: list[bool] = []
        original_reverse = reconciliation._reverse

        def watch(session, generation, whatsapp_boundary, **kwargs):  # type: ignore[no-untyped-def]
            with writer_barrier(
                schema_engine, exclusive=False, component="test", wait_seconds=0.2
            ) as acquired:
                observed.append(acquired)
            return original_reverse(session, generation, whatsapp_boundary, **kwargs)

        reconciliation._reverse = watch  # type: ignore[assignment]
        try:
            SearchIndexService(session_factory, backend, engine=schema_engine).reconcile()
        finally:
            reconciliation._reverse = original_reverse  # type: ignore[assignment]

        assert observed == [False], "retirement ran without the exclusive writer barrier"

    def test_a_genuinely_orphaned_representation_is_still_retired(
        self,
        db: Session,
        session_factory: sessionmaker[Session],
        backend: DeterministicFakeEmbeddingBackend,
        schema_engine: Engine,
        indexed: tuple[int, ChangeRequest],
    ) -> None:
        """The recheck must not turn retirement into a no-op."""
        generation_id, _row = indexed
        add_change(db, "g" * 32, number="CHG0000700", title="Really gone")
        db.commit()
        SearchIndexService(session_factory, backend, engine=schema_engine).refresh()

        db.execute(text("DELETE FROM change_request WHERE sys_id = :sys_id"), {"sys_id": "g" * 32})
        db.commit()

        outcome = SearchIndexService(session_factory, backend, engine=schema_engine).reconcile()

        assert outcome.reconciliation is not None
        assert outcome.reconciliation.retired == 1
        gone = next(
            row for row in documents_of(db, generation_id) if row.source_identity == "g" * 32
        )
        assert gone.status == repository.DOC_STALE
        assert chunk_texts(db, gone.id) == []


class TestCutoverHandoff:
    def test_a_source_commit_during_the_handoff_is_not_lost(
        self,
        db: Session,
        session_factory: sessionmaker[Session],
        backend: DeterministicFakeEmbeddingBackend,
        schema_engine: Engine,
        indexed: tuple[int, ChangeRequest],
    ) -> None:
        """No commit may fall between the final proof and the switch.

        Generation B passes its proof; a ServiceNow commit lands; B activates.
        The post-sync hook indexes into whichever generation is active when it
        runs, which for that commit was still A - so B would go live missing
        the record, with nothing scheduled to notice.

        The commit is injected between the in-barrier proof and the activation,
        which is exactly the window. B must not end up active without it.
        """
        add_change(db, "v" * 32, number="CHG0000800", title="V1 before the cutover")
        db.commit()

        builder = GenerationBuilder(session_factory, backend, engine=schema_engine)
        original_settle = builder._settle  # type: ignore[attr-defined]
        commits: list[int] = []

        def settle_then_commit(generation_id, boundary, outcome, *, passes=3):  # type: ignore[no-untyped-def]
            report = original_settle(generation_id, boundary, outcome, passes=passes)
            # Only during the cutover's own bounded passes, and only once.
            if passes == 1 and not commits:
                commits.append(1)
                with session_factory() as other:
                    row = other.get(ChangeRequest, "v" * 32)
                    assert row is not None
                    row.short_description = "V2 committed during the handoff"
                    row.sys_updated_on = NOW + timedelta(hours=4)
                    other.commit()
            return report

        builder._settle = settle_then_commit  # type: ignore[attr-defined]
        outcome = builder.build()

        assert commits, "the test must have committed during the cutover"

        active = repository.active_generation(db)
        assert active is not None

        if outcome.activated:
            # V2 was absorbed before the barrier was released.
            assert active.id == outcome.generation_id
            document = next(
                row
                for row in documents_of(db, outcome.generation_id)
                if row.source_identity == "v" * 32
            )
            db.refresh(document)
            assert document.source_version == NOW + timedelta(hours=4)
            assert "V2 committed during the handoff" in chunk_texts(db, document.id)[0]
            results = retrieval.search(
                session_factory, backend, "committed during the handoff", limit=5
            )
            assert "v" * 32 in {result.source_identity for result in results}
        else:
            # Or the cutover refused, and the previous generation still answers.
            assert active.id == indexed[0]
            assert outcome.failure_reason == "source_changed_during_cutover"

    def test_the_cutover_actually_holds_the_exclusive_barrier(
        self,
        db: Session,
        session_factory: sessionmaker[Session],
        backend: DeterministicFakeEmbeddingBackend,
        schema_engine: Engine,
        indexed: tuple[int, ChangeRequest],
    ) -> None:
        """The proof-to-activation window must be exclusive, not merely correct.

        The post-activation re-proof makes the handoff correct even without the
        barrier, which is why this is asserted separately: otherwise dropping
        the barrier would change nothing a test could see, and the guarantee
        would erode to whatever the repair pass happens to catch.
        """
        observed: list[bool] = []
        builder = GenerationBuilder(session_factory, backend, engine=schema_engine)
        original_settle = builder._settle  # type: ignore[attr-defined]

        def watch(generation_id, boundary, outcome, *, passes=3):  # type: ignore[no-untyped-def]
            if passes == 1:
                with writer_barrier(
                    schema_engine, exclusive=False, component="test", wait_seconds=0.2
                ) as acquired:
                    observed.append(acquired)
            return original_settle(generation_id, boundary, outcome, passes=passes)

        builder._settle = watch  # type: ignore[attr-defined]
        outcome = builder.build()

        assert outcome.activated
        assert observed, "the cutover must have run its bounded passes"
        assert not any(observed), "the cutover ran without the exclusive writer barrier"

    def test_a_commit_after_activation_reaches_the_new_generation(
        self,
        db: Session,
        session_factory: sessionmaker[Session],
        backend: DeterministicFakeEmbeddingBackend,
        schema_engine: Engine,
        indexed: tuple[int, ChangeRequest],
    ) -> None:
        """The other side of the window: ordinary work after the switch."""
        outcome = builder(session_factory, backend).build()
        assert outcome.activated

        add_change(db, "w" * 32, number="CHG0000900", title="After the cutover")
        db.commit()
        SearchIndexService(session_factory, backend, engine=schema_engine).refresh()

        identities = {row.source_identity for row in documents_of(db, outcome.generation_id)}
        assert "w" * 32 in identities
        results = retrieval.search(session_factory, backend, "after the cutover", limit=5)
        assert "w" * 32 in {result.source_identity for result in results}

    def test_a_publisher_cannot_write_into_a_superseded_generation(
        self,
        db: Session,
        session_factory: sessionmaker[Session],
        backend: DeterministicFakeEmbeddingBackend,
        schema_engine: Engine,
        indexed: tuple[int, ChangeRequest],
    ) -> None:
        """Lock ordering: the generation is re-read at publication time.

        A publisher that resolved generation A, then waited, then published
        would file its work where nobody reads it while the record stayed
        missing from the generation that is actually answering.
        """
        old_generation_id = indexed[0]
        second = GenerationBuilder(session_factory, backend, engine=schema_engine).build()
        assert second.activated

        document = _document_at(db, NOW + timedelta(hours=2), "Written into the old space")
        refused = repository.publish_document(
            db,
            old_generation_id,
            document,
            chunks=("Written into the old space",),
            vectors=(backend.embed(["Written into the old space"]).vectors[0],),
            indexed_at=datetime.now(UTC),
            authority=authority.ORDINARY,
        )
        db.commit()

        assert refused is None


class TestNoOpenTransactionAcrossEmbedding:
    def test_the_backend_is_never_called_with_a_source_read_open(
        self,
        db: Session,
        session_factory: sessionmaker[Session],
        schema_engine: Engine,
    ) -> None:
        """Embedding must not run behind an idle-in-transaction connection.

        A rebuild is the longest-running thing in the system. Holding a source
        read open for its duration pins a connection and holds back vacuum, and
        it contradicts the rule that model calls happen outside every
        transaction - which is the same rule that keeps an embedding outage
        from rolling back a ServiceNow commit.

        Asked of PostgreSQL rather than of the code: `pg_stat_activity` knows
        what the connections are actually doing.
        """
        for index in range(3):
            add_change(db, f"{index:032d}", number=f"CHG000000{index}", title=f"Record {index}")
        db.commit()
        # Release this session's own transaction, so anything the watcher sees
        # belongs to the build rather than to the test.
        db.rollback()

        observed: list[int] = []

        class WatchingBackend(DeterministicFakeEmbeddingBackend):
            def embed(self, texts):  # type: ignore[no-untyped-def]
                with schema_engine.connect() as watcher:
                    idle = watcher.execute(
                        text(
                            "SELECT count(*) FROM pg_stat_activity "
                            "WHERE datname = current_database() "
                            "AND state = 'idle in transaction' "
                            "AND pid <> pg_backend_pid()"
                        )
                    ).scalar_one()
                observed.append(int(idle))
                return super().embed(texts)

        GenerationBuilder(
            session_factory, WatchingBackend(), batch_size=1, engine=schema_engine
        ).build()

        assert observed, "the build must have embedded something"
        assert observed == [0] * len(observed), (
            "a source read transaction was open while the backend was embedding"
        )


class TestCandidateEnumerationIsPagedAndShortLived:
    def test_no_candidate_read_is_open_while_the_backend_is_blocked(
        self,
        db: Session,
        session_factory: sessionmaker[Session],
        schema_engine: Engine,
        indexed: tuple[int, ChangeRequest],
    ) -> None:
        """The candidate query owns a transaction too, not just the row loader.

        Documents were already read in short sessions, but the query deciding
        *which* documents ran on the caller's session - so that transaction sat
        open for the whole pass, embedding included. Asked of PostgreSQL rather
        than of the code: `pg_stat_activity` knows what the connections are
        really doing.
        """
        for index in range(6):
            add_change(db, f"{index:032d}", number=f"CHG000010{index}", title=f"Record {index}")
        db.commit()
        # Release this session's own transaction so anything the watcher sees
        # belongs to reconciliation rather than to the test.
        db.rollback()

        observed: list[int] = []

        class BlockingBackend(DeterministicFakeEmbeddingBackend):
            def embed(self, texts):  # type: ignore[no-untyped-def]
                with schema_engine.connect() as watcher:
                    idle = watcher.execute(
                        text(
                            "SELECT count(*) FROM pg_stat_activity "
                            "WHERE datname = current_database() "
                            "AND state = 'idle in transaction' "
                            "AND pid <> pg_backend_pid()"
                        )
                    ).scalar_one()
                observed.append(int(idle))
                return super().embed(texts)

        outcome = SearchIndexService(
            session_factory, BlockingBackend(), batch_size=2, engine=schema_engine
        ).reconcile()

        assert observed, "reconciliation must have embedded something"
        assert observed == [0] * len(observed), (
            "a candidate or source read transaction was open while embedding"
        )
        assert outcome.counters.indexed == 6

    def test_a_backlog_larger_than_one_page_converges_without_loading_it_all(
        self,
        db: Session,
        session_factory: sessionmaker[Session],
        backend: DeterministicFakeEmbeddingBackend,
        schema_engine: Engine,
        indexed: tuple[int, ChangeRequest],
    ) -> None:
        """Several bounded pages, every candidate exactly once.

        The counted queries are the point: `.all()` over the whole candidate
        set would be one query per table regardless of backlog size, and the
        page bound would be a Python slice rather than a database limit.
        """
        total = 7
        page_size = 2
        for index in range(total):
            add_change(db, f"{index:032d}", number=f"CHG000020{index}", title=f"Record {index}")
        db.commit()

        pages: list[list[str]] = []
        original = reconciliation.servicenow_candidates

        def counting(generation_id, table, *, after=None, limit=None):  # type: ignore[no-untyped-def]
            statement = original(generation_id, table, after=after, limit=limit)
            if table == CHANGE_TABLE and limit is not None:
                pages.append([after or "", str(limit)])
            return statement

        reconciliation.servicenow_candidates = counting  # type: ignore[assignment]
        try:
            outcome = SearchIndexService(
                session_factory, backend, batch_size=page_size, engine=schema_engine
            ).reconcile(page_size=page_size)
        finally:
            reconciliation.servicenow_candidates = original  # type: ignore[assignment]

        # 7 new records plus the one the fixture indexed, in pages of two, and
        # a final empty page to learn the walk is finished.
        assert len(pages) >= (total + 1) // page_size
        assert all(bound == str(page_size) for _cursor, bound in pages), (
            "every candidate query must carry a database-side limit"
        )
        assert [cursor for cursor, _ in pages] == sorted(cursor for cursor, _ in pages), (
            "the keyset cursor must advance monotonically"
        )

        assert outcome.counters.indexed == total
        identities = {
            row.source_identity
            for row in documents_of(db, indexed[0])
            if row.status == repository.DOC_CURRENT
        }
        assert len([row for row in documents_of(db, indexed[0])]) == total + 1
        for index in range(total):
            assert f"{index:032d}" in identities

    def test_a_second_pass_has_nothing_left_to_do(
        self,
        db: Session,
        session_factory: sessionmaker[Session],
        backend: DeterministicFakeEmbeddingBackend,
        schema_engine: Engine,
        indexed: tuple[int, ChangeRequest],
    ) -> None:
        """No candidate is skipped, and none is offered twice."""
        for index in range(5):
            add_change(db, f"{index:032d}", number=f"CHG000030{index}", title=f"Record {index}")
        db.commit()

        service = SearchIndexService(session_factory, backend, batch_size=2, engine=schema_engine)
        first = service.reconcile(page_size=2)
        calls = backend.calls
        second = service.reconcile(page_size=2)

        assert first.counters.indexed == 5
        assert second.counters.indexed == 0
        assert second.counters.scanned == 0
        assert backend.calls == calls

    def test_a_skipped_source_row_still_advances_the_cursor(
        self,
        db: Session,
        session_factory: sessionmaker[Session],
        backend: DeterministicFakeEmbeddingBackend,
        schema_engine: Engine,
        indexed: tuple[int, ChangeRequest],
    ) -> None:
        """The cursor comes from rows read, never from documents produced.

        A keyless Phase 09 group is read and skipped - there is no identity to
        index it under - so a page can legitimately yield no documents at all.
        A cursor derived from the surviving documents has nothing to advance
        past, and the walk either stalls on that page or stops early; here it
        would stop, leaving every later conversation unindexed.

        The keyless group is given the *lowest* id on purpose, so it is read
        first and everything real sorts after it.
        """
        record, _group = add_whatsapp_projection(
            db, identifier_suffix="ordered", bodies=["The payments migration is starting"]
        )
        db.commit()

        # A keyless group ahead of the real one in id order.
        keyless = ConversationGroup(
            group_type=GROUP_TYPE,
            algorithm_version=GROUPING_VERSION,
            source_import_id=record.id,
            effective_gap_seconds=1800,
            start_source_message_index=99,
            end_source_message_index=99,
            started_at=NOW,
            ended_at=NOW,
            extra={},
        )
        db.add(keyless)
        db.flush()
        real_ids = [
            row[0]
            for row in db.execute(
                select(ConversationGroup.id).where(ConversationGroup.id != keyless.id)
            ).all()
        ]
        db.execute(
            text("UPDATE conversation_groups SET id = :low WHERE id = :current"),
            {"low": min(real_ids) - 1, "current": keyless.id},
        )
        db.commit()

        outcome = SearchIndexService(
            session_factory, backend, batch_size=1, engine=schema_engine
        ).reconcile(page_size=1)

        # The real conversation is past the skipped group, so it is only
        # reached if the cursor advanced over a page that produced nothing.
        whatsapp = [
            row
            for row in documents_of(db, indexed[0])
            if row.source_kind == "whatsapp" and row.status == repository.DOC_CURRENT
        ]
        assert len(whatsapp) == 1
        assert outcome.counters.indexed >= 1


class TestOneWritePath:
    def test_every_writer_publishes_through_the_guarded_repository_call(self) -> None:
        """No alternate path may bypass the version guard.

        Incremental refresh, the post-sync hook, reconciliation, retries and
        the initial build all reach the database through `DocumentIndexer`.
        This asserts the indexer itself has exactly one publication call, so a
        second one cannot be added without this failing.
        """
        import ast
        import inspect

        from app.services.search import indexing

        tree = ast.parse(inspect.getsource(indexing))
        calls = [
            node
            for node in ast.walk(tree)
            if isinstance(node, ast.Call) and ast.unparse(node.func).endswith("replace_chunks")
        ]
        assert calls == [], "chunks may only be written through publish_document"

        publishes = [
            node
            for node in ast.walk(tree)
            if isinstance(node, ast.Call) and ast.unparse(node.func).endswith("publish_document")
        ]
        assert len(publishes) == 1

    def test_no_service_writes_documents_outside_the_indexer(self) -> None:
        import ast
        import inspect

        from app.services.search import generations, reconciliation, service

        for module in (service, reconciliation, generations):
            source = ast.unparse(ast.parse(inspect.getsource(module)))
            for forbidden in ("publish_document", "replace_chunks", "touch_document"):
                assert forbidden not in source, f"{module.__name__} writes documents directly"


class TestRetrievalIsCutoverSafe:
    def test_no_transaction_is_open_while_the_query_is_embedded(
        self,
        db: Session,
        session_factory: sessionmaker[Session],
        schema_engine: Engine,
        indexed: tuple[int, ChangeRequest],
    ) -> None:
        """A search embeds with no database transaction behind it.

        Resolving the active generation is a read, and holding that read open
        across the query embedding would pin a connection for the duration of
        every search - the same rule the indexing path follows, applied to the
        read path.
        """
        db.rollback()
        observed: list[int] = []

        class WatchingBackend(DeterministicFakeEmbeddingBackend):
            def embed(self, texts):  # type: ignore[no-untyped-def]
                with schema_engine.connect() as watcher:
                    idle = watcher.execute(
                        text(
                            "SELECT count(*) FROM pg_stat_activity "
                            "WHERE datname = current_database() "
                            "AND state = 'idle in transaction' "
                            "AND pid <> pg_backend_pid()"
                        )
                    ).scalar_one()
                observed.append(int(idle))
                return super().embed(texts)

        results = retrieval.search(session_factory, WatchingBackend(), "payments", limit=5)

        assert observed, "the query must have been embedded"
        assert observed == [0] * len(observed), (
            "a read transaction was open while the query was being embedded"
        )
        assert results

    def test_a_cutover_during_query_embedding_causes_a_retry(
        self,
        db: Session,
        session_factory: sessionmaker[Session],
        backend: DeterministicFakeEmbeddingBackend,
        schema_engine: Engine,
        indexed: tuple[int, ChangeRequest],
    ) -> None:
        """The vector belongs to the generation that was resolved for it.

        A rebuild can activate while a query is being embedded. Searching the
        newly active generation with a vector produced for the old one compares
        against whichever space won the race - a ranked list that looks
        entirely normal and means nothing. So the query resolves again and
        re-embeds instead.
        """
        add_change(db, "n" * 32, number="CHG0000600", title="Only in the second generation")
        db.commit()

        cutovers: list[int] = []

        class CuttingOverBackend(DeterministicFakeEmbeddingBackend):
            def embed(self, texts):  # type: ignore[no-untyped-def]
                answer = super().embed(texts)
                if not cutovers:
                    cutovers.append(1)
                    second = GenerationBuilder(
                        session_factory, backend, engine=schema_engine
                    ).build()
                    assert second.activated
                return answer

        cutting = CuttingOverBackend(model_id=backend.model_id)
        results = retrieval.search(session_factory, cutting, "second generation", limit=5)

        assert cutovers, "the test must have cut over mid-query"
        active = repository.active_generation(db)
        assert active is not None
        assert active.id != indexed[0]
        # The answer comes from the generation that is actually active, and it
        # contains the record only that generation holds.
        assert {result.generation_id for result in results} == {active.id}
        assert "n" * 32 in {result.source_identity for result in results}

    def test_endless_cutover_churn_fails_rather_than_looping(
        self,
        db: Session,
        session_factory: sessionmaker[Session],
        backend: DeterministicFakeEmbeddingBackend,
        schema_engine: Engine,
        indexed: tuple[int, ChangeRequest],
    ) -> None:
        """Retries are bounded, so pathological churn is visible not silent."""

        class AlwaysCuttingOverBackend(DeterministicFakeEmbeddingBackend):
            def embed(self, texts):  # type: ignore[no-untyped-def]
                answer = super().embed(texts)
                GenerationBuilder(session_factory, backend, engine=schema_engine).build()
                return answer

        cutting = AlwaysCuttingOverBackend(model_id=backend.model_id)
        with pytest.raises(
            IncompatibleGenerationError, match="changed while every query embedding"
        ):
            retrieval.search(session_factory, cutting, "payments", limit=5)


def _document_at(db: Session, version: datetime | None, title: str, *, u_state: int = 3):  # type: ignore[no-untyped-def]
    """A change document at an explicit source version, without a mirror row.

    Built through the real builder so the hash and metadata are exactly what
    the indexer would produce.
    """
    from types import SimpleNamespace

    from app.services.search.builders import build_change_document

    return build_change_document(
        SimpleNamespace(
            sys_id="a" * 32,
            number="CHG0000001",
            short_description=title,
            description="Move the primary to the new cluster.",
            db_change_type=None,
            u_state=u_state,
            u_type=0,
            assignment_group="Network",
            business_service="Outlook Web Access (OWA)",
            start_date=None,
            end_date=None,
            sys_updated_on=version,
        )
    )
