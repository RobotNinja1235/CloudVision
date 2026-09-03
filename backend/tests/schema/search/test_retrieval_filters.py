"""Metadata filters constrain what is ranked, not what survives ranking.

The distinction is not an optimisation. Retrieval takes the *k* nearest chunks;
if the constraint is applied afterwards, "nearest" was computed over records the
question excluded, and the answer is drawn from whatever happened to be left. A
question about one record can then return nothing at all while that record's
evidence sits just outside the cut - indexed, current, and unreachable.

So the predicates live in the same ``WHERE`` as the join, above the
``ORDER BY ... LIMIT``:

    active compatible generation -> metadata eligibility -> ranking -> LIMIT k

``test_a_filtered_record_outside_the_global_top_k_is_still_found`` is the one
that fails if that ever stops being true. The others exist so the extension
cannot quietly change anything Phase 10 already guaranteed.
"""

from __future__ import annotations

from datetime import timedelta

import pytest
from sqlalchemy import Engine, select, text
from sqlalchemy.orm import Session, sessionmaker

from app.models.search import SearchDocument
from app.models.servicenow import ChangeRequest
from app.services.search import repository, retrieval
from app.services.search.embedding import DeterministicFakeEmbeddingBackend
from app.services.search.filters import NO_FILTERS, SearchFilters
from tests.schema.search.conftest import NOW, add_change, add_incident, builder, documents_of

pytestmark = pytest.mark.integration


def _active(session_factory: sessionmaker[Session]) -> tuple[int, str]:
    with session_factory() as session:
        generation = repository.active_generation(session)
        assert generation is not None
        return generation.id, generation.compatibility_key


def _rows(session_factory: sessionmaker[Session], statement):  # type: ignore[no-untyped-def]
    with session_factory() as session:
        return session.execute(statement).all()


class TestTheExtensionChangesNothingByDefault:
    def test_no_filters_is_identical_to_the_previous_signature(
        self,
        db: Session,
        session_factory: sessionmaker[Session],
        backend: DeterministicFakeEmbeddingBackend,
        indexed: tuple[int, ChangeRequest],
    ) -> None:
        """Backwards compatibility, asserted rather than assumed."""
        generation_id, key = _active(session_factory)
        vector = list(backend.embed(["original title"]).vectors[0])

        before = retrieval.build_query(generation_id, key, vector, limit=5)
        after = retrieval.build_query(generation_id, key, vector, limit=5, filters=NO_FILTERS)

        assert str(before.compile(compile_kwargs={"literal_binds": True})) == str(
            after.compile(compile_kwargs={"literal_binds": True})
        )
        assert _rows(session_factory, after)

    def test_an_empty_filter_set_produces_no_predicates(self) -> None:
        assert SearchFilters().is_empty
        assert SearchFilters().predicates() == []

    def test_the_legacy_keyword_arguments_still_work(
        self,
        db: Session,
        session_factory: sessionmaker[Session],
        backend: DeterministicFakeEmbeddingBackend,
        indexed: tuple[int, ChangeRequest],
    ) -> None:
        results = retrieval.search(
            session_factory, backend, "original title", limit=5, source_tables=("change_request",)
        )
        assert results
        assert {result.source_table for result in results} == {"change_request"}

        assert (
            retrieval.search(
                session_factory,
                backend,
                "original title",
                limit=5,
                source_tables=("incident",),
            )
            == []
        )


class TestFilteringHappensBeforeTheLimit:
    def test_a_filtered_record_outside_the_global_top_k_is_still_found(
        self,
        db: Session,
        session_factory: sessionmaker[Session],
        backend: DeterministicFakeEmbeddingBackend,
        schema_engine: Engine,
    ) -> None:
        """The test the whole extension exists for.

        Fifteen similar records crowd one query. The target is chosen *after*
        looking at the unfiltered ranking - whichever eligible record the
        top-k did not reach - rather than assumed in advance, because the
        deterministic test backend produces arbitrary-but-stable distances and
        a hard-coded expectation about which record ranks where would be a
        coin flip dressed up as a precondition.

        Filtering for that record must return it. Under filter-after-limit it
        returns nothing: the k nearest were computed before the constraint was
        known, and none of them is the record asked for.
        """
        identities = [f"{index:032d}" for index in range(15)]
        for index, identity in enumerate(identities):
            add_change(
                db,
                identity,
                number=f"CHG001{index:04d}",
                title="database migration for the payments platform",
            )
        db.commit()
        assert builder(session_factory, backend).build().activated

        query = "database migration for the payments platform"
        limit = 5

        unfiltered = retrieval.search(session_factory, backend, query, limit=limit)
        assert len(unfiltered) == limit
        reached = {result.source_identity for result in unfiltered}

        outside = sorted(set(identities) - reached)
        assert outside, "every record was inside the top-k; nothing is being excluded"
        target = outside[0]

        filtered = retrieval.search(
            session_factory,
            backend,
            query,
            limit=limit,
            filters=SearchFilters(source_identities=(target,)),
        )
        assert filtered, (
            "an eligible record outside the global top-k was not returned; "
            "the filter is being applied after the limit"
        )
        assert {result.source_identity for result in filtered} == {target}

    def test_the_limit_still_bounds_the_filtered_set(
        self,
        db: Session,
        session_factory: sessionmaker[Session],
        backend: DeterministicFakeEmbeddingBackend,
    ) -> None:
        for index in range(6):
            add_change(
                db, f"{index:032d}", number=f"CHG002{index:04d}", title="rotate certificates"
            )
        db.commit()
        assert builder(session_factory, backend).build().activated

        results = retrieval.search(
            session_factory,
            backend,
            "rotate certificates",
            limit=3,
            filters=SearchFilters(source_tables=("change_request",)),
        )
        assert len(results) == 3


class TestEachFilterMatchesRealIndexedMetadata:
    def test_source_identity_selects_one_record(
        self,
        db: Session,
        session_factory: sessionmaker[Session],
        backend: DeterministicFakeEmbeddingBackend,
    ) -> None:
        add_change(db, "a" * 32, number="CHG0003001", title="upgrade the ingress tier")
        add_change(db, "b" * 32, number="CHG0003002", title="upgrade the ingress tier")
        db.commit()
        assert builder(session_factory, backend).build().activated

        results = retrieval.search(
            session_factory,
            backend,
            "upgrade the ingress tier",
            limit=10,
            filters=SearchFilters(source_identities=("b" * 32,)),
        )
        assert {result.source_identity for result in results} == {"b" * 32}

    def test_record_number_selects_one_record(
        self,
        db: Session,
        session_factory: sessionmaker[Session],
        backend: DeterministicFakeEmbeddingBackend,
    ) -> None:
        add_change(db, "a" * 32, number="CHG0004001", title="patch the load balancers")
        add_change(db, "b" * 32, number="CHG0004002", title="patch the load balancers")
        db.commit()
        assert builder(session_factory, backend).build().activated

        results = retrieval.search(
            session_factory,
            backend,
            "patch the load balancers",
            limit=10,
            filters=SearchFilters(record_numbers=("CHG0004002",)),
        )
        assert {result.source_reference for result in results} == {"CHG0004002"}

    def test_a_legacy_change_document_cannot_be_matched_on_the_retired_key(
        self,
        db: Session,
        session_factory: sessionmaker[Session],
        backend: DeterministicFakeEmbeddingBackend,
    ) -> None:
        """CV-CF-SN-002, against a real indexed document.

        A Change built under the previous document version carries ``state``
        and no ``u_state``. The filter used to coalesce, so this document
        answered a question about the company's lifecycle using ServiceNow's
        retired one. Here the metadata is rewritten in place to the legacy
        shape after indexing - which is exactly what an index that has not been
        rebuilt looks like.
        """
        legacy = add_change(db, "9" * 32, number="CHG0009001", title="retire the old racks")
        legacy.u_state = 3
        db.commit()
        assert builder(session_factory, backend).build().activated

        with session_factory() as session:
            session.execute(
                text(
                    "UPDATE search_documents "
                    "SET metadata = (metadata - 'u_state') || jsonb_build_object('state', 3) "
                    "WHERE source_identity = :sys_id"
                ),
                {"sys_id": "9" * 32},
            )
            session.commit()

        results = retrieval.search(
            session_factory,
            backend,
            "retire the old racks",
            limit=10,
            filters=SearchFilters(source_tables=("change_request",), states=(3,)),
        )

        assert {result.source_identity for result in results} == set(), (
            "a retired built-in state answered a u_state filter"
        )

    def test_state_filters_on_the_indexed_metadata_value(
        self,
        db: Session,
        session_factory: sessionmaker[Session],
        backend: DeterministicFakeEmbeddingBackend,
    ) -> None:
        """``state`` is stored in metadata as a number, and compared as one."""
        first = add_change(db, "a" * 32, number="CHG0005001", title="decommission the old racks")
        second = add_change(db, "b" * 32, number="CHG0005002", title="decommission the old racks")
        first.u_state = 3
        second.u_state = 7
        db.commit()
        assert builder(session_factory, backend).build().activated

        results = retrieval.search(
            session_factory,
            backend,
            "decommission the old racks",
            limit=10,
            filters=SearchFilters(states=(7,)),
        )
        assert {result.source_identity for result in results} == {"b" * 32}

    def test_the_updated_window_filters_on_the_indexed_source_version(
        self,
        db: Session,
        session_factory: sessionmaker[Session],
        backend: DeterministicFakeEmbeddingBackend,
    ) -> None:
        add_change(
            db,
            "a" * 32,
            number="CHG0006001",
            title="restore the backup catalogue",
            updated=NOW,
        )
        add_change(
            db,
            "b" * 32,
            number="CHG0006002",
            title="restore the backup catalogue",
            updated=NOW + timedelta(days=30),
        )
        db.commit()
        assert builder(session_factory, backend).build().activated

        results = retrieval.search(
            session_factory,
            backend,
            "restore the backup catalogue",
            limit=10,
            filters=SearchFilters(updated_from=NOW + timedelta(days=1)),
        )
        assert {result.source_identity for result in results} == {"b" * 32}

    def test_filters_compose_rather_than_replace_each_other(
        self,
        db: Session,
        session_factory: sessionmaker[Session],
        backend: DeterministicFakeEmbeddingBackend,
    ) -> None:
        wanted = add_change(db, "a" * 32, number="CHG0007001", title="migrate the object store")
        wrong_state = add_change(
            db, "b" * 32, number="CHG0007002", title="migrate the object store"
        )
        wanted.u_state = 3
        wrong_state.u_state = 7
        add_incident(db, "c" * 32, number="INC0007003")
        db.commit()
        assert builder(session_factory, backend).build().activated

        results = retrieval.search(
            session_factory,
            backend,
            "migrate the object store",
            limit=10,
            filters=SearchFilters(source_tables=("change_request",), states=(3,)),
        )
        assert {result.source_identity for result in results} == {"a" * 32}


class TestFilteringCannotBreakWhatPhase10Guarantees:
    def test_a_filter_cannot_reach_another_generation(
        self,
        db: Session,
        session_factory: sessionmaker[Session],
        backend: DeterministicFakeEmbeddingBackend,
        schema_engine: Engine,
    ) -> None:
        """Scoping is still the guard's, not the filter's.

        The superseded generation holds a document with the same identity and
        the same text. A filter naming that identity must reach only the copy
        belonging to the generation that is actually answering.
        """
        add_change(db, "a" * 32, number="CHG0008001", title="rebuild the search cluster")
        db.commit()
        first = builder(session_factory, backend).build()
        assert first.activated
        second = builder(session_factory, backend).build()
        assert second.activated

        with session_factory() as session:
            superseded_ids = {row.id for row in documents_of(session, first.generation_id)}
        assert superseded_ids

        results = retrieval.search(
            session_factory,
            backend,
            "rebuild the search cluster",
            limit=10,
            filters=SearchFilters(source_identities=("a" * 32,)),
        )
        assert results
        assert {result.generation_id for result in results} == {second.generation_id}
        assert not superseded_ids & {result.document_id for result in results}

    def test_an_empty_filtered_result_is_not_a_generation_change(
        self,
        db: Session,
        session_factory: sessionmaker[Session],
        backend: DeterministicFakeEmbeddingBackend,
        indexed: tuple[int, ChangeRequest],
    ) -> None:
        """The two empty answers stay distinguishable under filtering too.

        A filter that matches nothing is a real, correct empty result. The
        statement must still prove the generation is active - one row, with a
        NULL document id - rather than looking like the cutover case.
        """
        generation_id, key = _active(session_factory)
        vector = list(backend.embed(["original title"]).vectors[0])

        statement = retrieval.build_query(
            generation_id,
            key,
            vector,
            limit=10,
            filters=SearchFilters(record_numbers=("CHG-does-not-exist",)),
        )
        rows = _rows(session_factory, statement)

        assert len(rows) == 1, "a filtered-to-nothing query must still prove the generation active"
        assert rows[0].document_id is None
        assert rows[0].generation_id == generation_id

        assert (
            retrieval.search(
                session_factory,
                backend,
                "original title",
                limit=10,
                filters=SearchFilters(record_numbers=("CHG-does-not-exist",)),
            )
            == []
        )

    def test_filtering_does_not_reach_documents_that_are_not_current(
        self,
        db: Session,
        session_factory: sessionmaker[Session],
        backend: DeterministicFakeEmbeddingBackend,
        indexed: tuple[int, ChangeRequest],
    ) -> None:
        generation_id = indexed[0]
        with session_factory() as session:
            document = documents_of(session, generation_id)[0]
            session.execute(
                select(SearchDocument).where(SearchDocument.id == document.id)
            ).scalar_one()
            document_id, identity = document.id, document.source_identity

        with session_factory() as session:
            stored = session.get(SearchDocument, document_id)
            stored.status = repository.DOC_STALE
            session.commit()

        assert (
            retrieval.search(
                session_factory,
                backend,
                "original title",
                limit=10,
                filters=SearchFilters(source_identities=(identity,)),
            )
            == []
        )
