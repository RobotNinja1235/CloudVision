"""The three defects the Phase 15.5 checkpoint found, against real PostgreSQL.

All three were one thing wearing three faces: a company-knowledge document had
no authoritative version of its own. It borrowed ``cmdb_ci_service.sys_updated_on``,
a timestamp that does not move when somebody writes a knowledge profile, renames
a customer, links a system or declares a dependency - and that does not exist at
all for the edits that *delete* a row.

``CV-15.5-001``
    Two refresh workers holding different content compared equal, so the one
    that finished last decided what the index said.

``CV-15.5-002``
    Company writes did not take the source-publication barrier, so one could
    commit between a cutover's final proof and its activation and be in neither
    generation.

``CV-15.5-003``
    ``cmdb_ci_service`` is a source table whose document is something else, so
    the sync hook skipped it and a renamed service kept its old name in the
    index.

The fix is one persisted monotonic revision per document identity, advanced in
the same transaction as the write it describes. These tests exercise it through
the paths that actually run: real transactions, real advisory locks, real
threads.
"""

from __future__ import annotations

import threading
from collections.abc import Iterator
from datetime import UTC, datetime

import pytest
from sqlalchemy import Engine, select, text
from sqlalchemy.orm import Session, sessionmaker

from app.models.company_revision import CompanySearchRevision
from app.models.knowledge import (
    CloudServiceKnowledge,
    Customer,
    CustomerSystem,
    CustomerSystemService,
)
from app.models.search import SearchDocument, SearchIndexGeneration
from app.models.servicenow import SERVICE_TABLE, CmdbCiService
from app.services.company_knowledge import catalog, customers, publication, systems
from app.services.search import company_revision
from app.services.search.company_revision import COMPANY_REVISION_KEY
from app.services.search.embedding import DeterministicFakeEmbeddingBackend
from app.services.search.knowledge_builders import (
    SERVICE_PROFILE_TABLE,
    SOURCE_COMPANY_KNOWLEDGE,
)
from app.services.search.knowledge_refresh import knowledge_documents, outstanding_knowledge
from app.services.search.repository import DOC_CURRENT
from app.services.source_publication import (
    SourcePublicationBusyError,
    source_publication_barrier,
)

from .conftest import builder, service

pytestmark = pytest.mark.integration

NOW = datetime(2026, 9, 9, 12, 0, tzinfo=UTC)

PG = "p" * 32
REDIS = "r" * 32

KNOWLEDGE_TABLES = (
    "company_search_revisions",
    "cloud_service_knowledge",
    "cloud_service_dependencies",
    "customer_system_services",
    "customer_systems",
    "customers",
    "cmdb_ci_service",
)


@pytest.fixture(autouse=True)
def _clear_knowledge(schema_engine: Engine) -> Iterator[None]:
    def clear() -> None:
        with schema_engine.begin() as connection:
            for table in KNOWLEDGE_TABLES:
                connection.execute(text(f"DELETE FROM {table}"))

    clear()
    yield
    clear()


@pytest.fixture
def graph(session_factory: sessionmaker[Session]) -> dict[str, int]:
    """One customer, one system, and two mirrored services - one of them used."""
    with session_factory() as session:
        session.add_all(
            [
                CmdbCiService(
                    sys_id=PG,
                    sys_updated_on=NOW,
                    name="PostgreSQL",
                    number="BSN0001051",
                    assignment_group="Cloud Data",
                ),
                CmdbCiService(sys_id=REDIS, sys_updated_on=NOW, name="Redis"),
            ]
        )
        customer = Customer(customer_key="acme", name="Acme")
        session.add(customer)
        session.flush()
        system = CustomerSystem(customer_id=customer.id, name="Billing")
        session.add(system)
        session.flush()
        session.add(CustomerSystemService(system_id=system.id, service_id=PG))
        publication.record(session, publication.closure(session, system_ids=[system.id]))
        session.commit()
        return {"customer": customer.id, "system": system.id}


def build(session_factory: sessionmaker[Session], backend: DeterministicFakeEmbeddingBackend):
    outcome = builder(session_factory, backend).build()
    assert outcome.activated
    assert outcome.generation_id is not None
    return outcome.generation_id


def stored(db: Session, generation_id: int, identity: str = PG) -> SearchDocument:
    return db.execute(
        select(SearchDocument).where(
            SearchDocument.generation_id == generation_id,
            SearchDocument.source_kind == SOURCE_COMPANY_KNOWLEDGE,
            SearchDocument.source_table == SERVICE_PROFILE_TABLE,
            SearchDocument.source_identity == identity,
        )
    ).scalar_one()


def chunk_text(db: Session, document_id: int) -> str:
    return " ".join(
        db.execute(
            text("SELECT content FROM search_chunks WHERE document_id = :id ORDER BY chunk_index"),
            {"id": document_id},
        )
        .scalars()
        .all()
    )


def profile_document(session: Session, identity: str = PG):
    """The service-profile document as the loaders build it right now."""
    for document in knowledge_documents(session):
        if document.source_table == SERVICE_PROFILE_TABLE and document.source_identity == identity:
            return document
    raise AssertionError(f"no service profile for {identity}")


# ---------------------------------------------------------------------------
# CV-15.5-001 - a stale publisher cannot overwrite newer content
# ---------------------------------------------------------------------------


class TestTheRevisionIsAuthoritative:
    def test_a_company_write_advances_it(
        self, session_factory: sessionmaker[Session], graph: dict[str, int]
    ) -> None:
        with session_factory() as session:
            before = company_revision.current(session)[(SERVICE_PROFILE_TABLE, PG)]
            catalog.upsert_knowledge(session, PG, {"purpose": "Datastore"})
            session.commit()
            after = company_revision.current(session)[(SERVICE_PROFILE_TABLE, PG)]

        assert after > before

    def test_it_advances_when_servicenow_never_moved(
        self, session_factory: sessionmaker[Session], graph: dict[str, int]
    ) -> None:
        """The defect, stated directly.

        Writing an internal knowledge profile changes what the document says and
        leaves `cmdb_ci_service.sys_updated_on` exactly where it was.
        """
        with session_factory() as session:
            timestamp_before = session.get(CmdbCiService, PG).sys_updated_on
            catalog.upsert_knowledge(session, PG, {"purpose": "Datastore"})
            session.commit()

        with session_factory() as session:
            assert session.get(CmdbCiService, PG).sys_updated_on == timestamp_before
            assert company_revision.current(session)[(SERVICE_PROFILE_TABLE, PG)] > 1

    def test_it_survives_a_restart(
        self, session_factory: sessionmaker[Session], schema_engine: Engine, graph: dict[str, int]
    ) -> None:
        """Persisted, so a new process asks the database and gets the same answer."""
        with session_factory() as session:
            catalog.upsert_knowledge(session, PG, {"purpose": "Datastore"})
            session.commit()
            expected = company_revision.current(session)[(SERVICE_PROFILE_TABLE, PG)]

        fresh = sessionmaker(bind=schema_engine, expire_on_commit=False)
        with fresh() as session:
            assert company_revision.current(session)[(SERVICE_PROFILE_TABLE, PG)] == expected

    def test_concurrent_writers_do_not_collide(
        self, schema_engine: Engine, session_factory: sessionmaker[Session], graph: dict[str, int]
    ) -> None:
        """Monotonic under real concurrency, from the row lock rather than a clock.

        Ten writers on ten connections. If the counter were read-then-written in
        Python, or derived from a timestamp at second resolution, some of these
        would land on the same number.
        """
        maker = sessionmaker(bind=schema_engine, expire_on_commit=False)
        observed: list[int] = []
        lock = threading.Lock()

        def writer() -> None:
            with maker() as session:
                company_revision.bump(session, [(SERVICE_PROFILE_TABLE, PG)])
                session.commit()
                value = company_revision.current(session)[(SERVICE_PROFILE_TABLE, PG)]
            with lock:
                observed.append(value)

        threads = [threading.Thread(target=writer) for _ in range(10)]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join()

        with session_factory() as session:
            final = company_revision.current(session)[(SERVICE_PROFILE_TABLE, PG)]
        assert final == 11  # one from the fixture, ten from the writers
        assert len(observed) == 10


class TestAStalePublisherCannotRegress:
    def test_the_late_worker_is_refused(
        self,
        session_factory: sessionmaker[Session],
        backend: DeterministicFakeEmbeddingBackend,
        db: Session,
        graph: dict[str, int],
    ) -> None:
        """The A-late / B-new race, driven through the real publication path.

        A resolves its content at revision N. B commits revision N+1 and
        publishes. A, which has been embedding all this time, arrives last -
        and must not be allowed to put its older text back.
        """
        generation_id = build(session_factory, backend)
        indexer = service(session_factory, backend)._indexer
        with session_factory() as session:
            generation = session.get(SearchIndexGeneration, generation_id)
            # Worker A: content and revision captured now.
            stale_document = profile_document(session, PG)

        # Worker B commits a newer fact and publishes it.
        with session_factory() as session:
            catalog.upsert_knowledge(session, PG, {"purpose": "The newer answer"})
            session.commit()
        service(session_factory, backend).refresh_company_knowledge(service_ids=[PG])

        db.expire_all()
        after_b = chunk_text(db, stored(db, generation_id).id)
        assert "The newer answer" in after_b

        # Worker A arrives late with what it built before any of that.
        indexer.index(generation, [stale_document])

        db.expire_all()
        assert chunk_text(db, stored(db, generation_id).id) == after_b

    def test_the_refusal_is_counted_not_silent(
        self,
        session_factory: sessionmaker[Session],
        backend: DeterministicFakeEmbeddingBackend,
        graph: dict[str, int],
    ) -> None:
        """A rejected publication is reported, so a wedge is visible."""
        generation_id = build(session_factory, backend)
        indexer = service(session_factory, backend)._indexer

        with session_factory() as session:
            generation = session.get(SearchIndexGeneration, generation_id)
            stale_document = profile_document(session, PG)

        with session_factory() as session:
            catalog.upsert_knowledge(session, PG, {"purpose": "The newer answer"})
            session.commit()
        service(session_factory, backend).refresh_company_knowledge(service_ids=[PG])

        counters = indexer.index(generation, [stale_document])

        assert counters.superseded == 1
        assert counters.replaced == 0

    def test_equal_revision_with_different_content_cannot_regress(
        self,
        session_factory: sessionmaker[Session],
        backend: DeterministicFakeEmbeddingBackend,
        db: Session,
        graph: dict[str, int],
    ) -> None:
        """The case the classification rule would have let through.

        Equality publishes for a ServiceNow document, because two workers at one
        `sys_updated_on` build byte-identical text. A company document is not
        like that: revisions are read *before* content is built, so a stored
        document is always at least as new as the revision it claims, and a
        newcomer at the same revision holding different text is holding older
        text.
        """
        generation_id = build(session_factory, backend)

        with session_factory() as session:
            generation = session.get(SearchIndexGeneration, generation_id)

        # Content changed with no revision advance: an out-of-band row edit.
        with session_factory() as session:
            session.add(CloudServiceKnowledge(service_id=PG, purpose="Edited behind the API"))
            session.commit()

        with session_factory() as session:
            document = profile_document(session, PG)
        before = chunk_text(db, stored(db, generation_id).id)

        counters = service(session_factory, backend)._indexer.index(generation, [document])

        db.expire_all()
        assert counters.superseded == 1
        assert chunk_text(db, stored(db, generation_id).id) == before

    def test_an_equal_revision_and_identical_content_is_a_no_op(
        self,
        session_factory: sessionmaker[Session],
        backend: DeterministicFakeEmbeddingBackend,
        graph: dict[str, int],
    ) -> None:
        """Idempotent, so a retry converges instead of being stuck forever."""
        build(session_factory, backend)
        calls = backend.calls

        counters = service(session_factory, backend).refresh_company_knowledge(service_ids=[PG])

        assert counters.failed == 0
        assert counters.superseded == 0
        assert backend.calls == calls

    def test_the_revision_travels_with_the_document(
        self,
        session_factory: sessionmaker[Session],
        backend: DeterministicFakeEmbeddingBackend,
        db: Session,
        graph: dict[str, int],
    ) -> None:
        generation_id = build(session_factory, backend)

        with session_factory() as session:
            authoritative = company_revision.current(session)[(SERVICE_PROFILE_TABLE, PG)]

        assert stored(db, generation_id).extra[COMPANY_REVISION_KEY] == authoritative


# ---------------------------------------------------------------------------
# CV-15.5-002 - company writes join the source-publication barrier
# ---------------------------------------------------------------------------


class TestCompanyWritesJoinTheBarrier:
    @pytest.mark.parametrize(
        "write",
        [
            pytest.param(
                lambda session, graph: customers.create_customer(
                    session, customer_key="new", name="New"
                ),
                id="create_customer",
            ),
            pytest.param(
                lambda session, graph: customers.update_customer(
                    session, graph["customer"], name="Renamed"
                ),
                id="update_customer",
            ),
            pytest.param(
                lambda session, graph: customers.delete_customer(session, graph["customer"]),
                id="delete_customer",
            ),
            pytest.param(
                lambda session, graph: systems.create_system(
                    session, customer_id=graph["customer"], name="Portal"
                ),
                id="create_system",
            ),
            pytest.param(
                lambda session, graph: systems.update_system(
                    session, graph["system"], name="Renamed"
                ),
                id="update_system",
            ),
            pytest.param(
                lambda session, graph: systems.delete_system(session, graph["system"]),
                id="delete_system",
            ),
            pytest.param(
                lambda session, graph: systems.add_service(
                    session, system_id=graph["system"], service_id=REDIS
                ),
                id="add_service_link",
            ),
            pytest.param(
                lambda session, graph: systems.update_service_note(
                    session, system_id=graph["system"], service_id=PG, usage_note="primary"
                ),
                id="update_usage_note",
            ),
            pytest.param(
                lambda session, graph: systems.remove_service(
                    session, system_id=graph["system"], service_id=PG
                ),
                id="remove_service_link",
            ),
            pytest.param(
                lambda session, graph: catalog.add_dependency(
                    session, dependent_service_id=PG, required_service_id=REDIS
                ),
                id="add_dependency",
            ),
            pytest.param(
                lambda session, graph: catalog.upsert_knowledge(
                    session, PG, {"purpose": "Datastore"}
                ),
                id="write_service_knowledge",
            ),
        ],
    )
    def test_every_write_waits_for_an_exclusive_cutover(
        self,
        schema_engine: Engine,
        session_factory: sessionmaker[Session],
        graph: dict[str, int],
        write,
    ) -> None:
        """Enrolment proven per endpoint, against the real advisory lock.

        A write that did not take the barrier would sail through while a cutover
        held it exclusively - and that is precisely the window in which a commit
        lands in neither the outgoing generation nor the incoming one. Every
        write that can change searchable company knowledge is listed here, so a
        new one added without enrolment fails this test rather than a review.
        """
        maker = sessionmaker(bind=schema_engine, expire_on_commit=False)

        with (
            source_publication_barrier(schema_engine, wait_seconds=30.0),
            maker() as session,
            pytest.raises(SourcePublicationBusyError),
        ):
            write(session, graph)
            session.commit()

    def test_the_same_write_succeeds_once_the_cutover_releases(
        self, schema_engine: Engine, session_factory: sessionmaker[Session], graph: dict[str, int]
    ) -> None:
        """The barrier is a wait, not a refusal of ordinary work."""
        with source_publication_barrier(schema_engine, wait_seconds=5.0):
            pass

        with session_factory() as session:
            catalog.upsert_knowledge(session, PG, {"purpose": "Datastore"})
            session.commit()

        with session_factory() as session:
            assert (
                session.execute(select(CloudServiceKnowledge)).scalar_one().purpose == "Datastore"
            )

    def test_a_write_cannot_land_between_the_final_proof_and_activation(
        self,
        schema_engine: Engine,
        session_factory: sessionmaker[Session],
        backend: DeterministicFakeEmbeddingBackend,
        db: Session,
        graph: dict[str, int],
    ) -> None:
        """The race the finding is about, run for real.

        A cutover holds the barrier across its final catch-up, proof and
        activation. A company write starts in the middle of that window on
        another connection and another thread. It must block until the
        activation is done - and then be owed to the generation that is now
        active, which is the only other place it can be.
        """
        maker = sessionmaker(bind=schema_engine, expire_on_commit=False)
        committed = threading.Event()
        started = threading.Event()

        def company_write() -> None:
            started.set()
            with maker() as session:
                catalog.upsert_knowledge(session, PG, {"purpose": "Written during a cutover"})
                session.commit()
            committed.set()

        with source_publication_barrier(schema_engine, wait_seconds=30.0):
            worker = threading.Thread(target=company_write)
            worker.start()
            started.wait(timeout=5)
            # The write is blocked on the barrier: it cannot have committed
            # inside the window the cutover owns.
            assert not committed.wait(timeout=1.5)

        worker.join(timeout=30)
        assert committed.is_set()

        # Committed after the window, so it is owed rather than lost - and the
        # database, not a process, is what says so.
        generation_id = build(session_factory, backend)
        with session_factory() as session:
            assert outstanding_knowledge(session, generation_id) == {}
            catalog.upsert_knowledge(session, PG, {"purpose": "One more"})
            session.commit()
        with session_factory() as session:
            assert outstanding_knowledge(session, generation_id).get(SERVICE_PROFILE_TABLE) == 1

    def test_the_barrier_is_the_shared_one(self) -> None:
        """One lock, not a second one the cutover has never heard of."""
        import inspect

        from app.services import source_publication

        source = inspect.getsource(publication)
        assert "join_source_publication" in source
        assert source_publication.SOURCE_PUBLICATION_LOCK_NAME == "cloudvision:source:publication"


# ---------------------------------------------------------------------------
# CV-15.5-003 - a mirrored service change reaches its derived profile
# ---------------------------------------------------------------------------


class TestServiceNowChangesReachTheProfile:
    def test_marking_advances_the_profile_revision(
        self, session_factory: sessionmaker[Session], graph: dict[str, int]
    ) -> None:
        """What the sync page does inside its own transaction."""
        with session_factory() as session:
            before = company_revision.current(session)[(SERVICE_PROFILE_TABLE, PG)]
            session.get(CmdbCiService, PG).name = "PostgreSQL (managed)"
            publication.record(session, publication.closure(session, service_ids=[PG]))
            session.commit()
            after = company_revision.current(session)[(SERVICE_PROFILE_TABLE, PG)]

        assert after > before

    def test_a_renamed_service_becomes_owed(
        self,
        session_factory: sessionmaker[Session],
        backend: DeterministicFakeEmbeddingBackend,
        graph: dict[str, int],
    ) -> None:
        generation_id = build(session_factory, backend)

        with session_factory() as session:
            session.get(CmdbCiService, PG).name = "PostgreSQL (managed)"
            publication.record(session, publication.closure(session, service_ids=[PG]))
            session.commit()

        with session_factory() as session:
            owed = outstanding_knowledge(session, generation_id)

        assert owed.get(SERVICE_PROFILE_TABLE) == 1

    def test_the_refresh_publishes_the_new_name(
        self,
        session_factory: sessionmaker[Session],
        backend: DeterministicFakeEmbeddingBackend,
        db: Session,
        graph: dict[str, int],
    ) -> None:
        generation_id = build(session_factory, backend)

        with session_factory() as session:
            session.get(CmdbCiService, PG).name = "PostgreSQL (managed)"
            publication.record(session, publication.closure(session, service_ids=[PG]))
            session.commit()
        service(session_factory, backend).refresh_company_knowledge(service_ids=[PG])

        db.expire_all()
        assert "PostgreSQL (managed)" in chunk_text(db, stored(db, generation_id).id)

    def test_the_consuming_system_stops_naming_the_old_service(
        self,
        session_factory: sessionmaker[Session],
        backend: DeterministicFakeEmbeddingBackend,
        db: Session,
        graph: dict[str, int],
    ) -> None:
        """The second half of the same finding.

        A system's document renders the *names* of the services it uses, so a
        rename in ServiceNow leaves that document wrong too. Resolving only the
        service's own profile was the gap.
        """
        generation_id = build(session_factory, backend)

        with session_factory() as session:
            session.get(CmdbCiService, PG).name = "PostgreSQL (managed)"
            publication.record(session, publication.closure(session, service_ids=[PG]))
            session.commit()
        service(session_factory, backend).refresh_company_knowledge(service_ids=[PG])

        db.expire_all()
        system_document = db.execute(
            select(SearchDocument).where(
                SearchDocument.generation_id == generation_id,
                SearchDocument.source_table == "customer_system_profile",
                SearchDocument.source_identity == str(graph["system"]),
            )
        ).scalar_one()
        assert "PostgreSQL (managed)" in chunk_text(db, system_document.id)

    def test_only_the_affected_profile_is_refreshed(
        self,
        session_factory: sessionmaker[Session],
        backend: DeterministicFakeEmbeddingBackend,
        graph: dict[str, int],
    ) -> None:
        """A catalogue page must not cost the corpus."""
        build(session_factory, backend)

        with session_factory() as session:
            session.get(CmdbCiService, PG).name = "PostgreSQL (managed)"
            publication.record(session, publication.closure(session, service_ids=[PG]))
            session.commit()
        counters = service(session_factory, backend).refresh_company_knowledge(service_ids=[PG])

        # PostgreSQL's profile, the system that names it, that system's
        # customer. Redis is untouched.
        assert counters.scanned == 3
        assert counters.embedded == 2

    def test_no_direct_servicenow_document_is_created_for_the_catalogue(
        self,
        session_factory: sessionmaker[Session],
        backend: DeterministicFakeEmbeddingBackend,
        db: Session,
        graph: dict[str, int],
    ) -> None:
        """The catalogue stays a source table; the document stays the profile.

        Adding `cmdb_ci_service` to the indexed tables would have made the
        refresh happen, and would have put a bare catalogue row into retrieval
        beside the assembled profile that already describes it.
        """
        generation_id = build(session_factory, backend)

        rows = db.execute(
            select(SearchDocument.source_kind, SearchDocument.source_table).where(
                SearchDocument.generation_id == generation_id
            )
        ).all()

        assert (("servicenow", SERVICE_TABLE)) not in rows
        assert (SOURCE_COMPANY_KNOWLEDGE, SERVICE_PROFILE_TABLE) in rows

    def test_the_sync_hook_still_ignores_the_catalogue(
        self, session_factory: sessionmaker[Session], backend: DeterministicFakeEmbeddingBackend
    ) -> None:
        """`refresh_targets` is for direct documents, and the catalogue has none."""
        counters = service(session_factory, backend).refresh_targets(SERVICE_TABLE, [PG])

        assert counters.scanned == 0
        assert counters.embedded == 0


# ---------------------------------------------------------------------------
# Restart, rollback and delete: owed work read from the database
# ---------------------------------------------------------------------------


class TestOwedWorkSurvivesAMissedHook:
    def test_a_commit_with_no_refresh_is_still_owed(
        self,
        session_factory: sessionmaker[Session],
        backend: DeterministicFakeEmbeddingBackend,
        graph: dict[str, int],
    ) -> None:
        """The hook is an accelerator; the revision is the record."""
        generation_id = build(session_factory, backend)

        with session_factory() as session:
            catalog.upsert_knowledge(session, PG, {"purpose": "Never indexed"})
            session.commit()

        with session_factory() as session:
            assert outstanding_knowledge(session, generation_id).get(SERVICE_PROFILE_TABLE) == 1

    def test_a_fresh_process_finds_and_repairs_it(
        self,
        schema_engine: Engine,
        session_factory: sessionmaker[Session],
        backend: DeterministicFakeEmbeddingBackend,
        graph: dict[str, int],
    ) -> None:
        """Nothing was queued, so nothing was lost with the process that died."""
        generation_id = build(session_factory, backend)
        with session_factory() as session:
            catalog.upsert_knowledge(session, PG, {"purpose": "Written while indexing was down"})
            session.commit()

        # A new factory and a new service: no shared state with the writer.
        restarted = sessionmaker(bind=schema_engine, expire_on_commit=False)
        service(restarted, DeterministicFakeEmbeddingBackend()).refresh()

        with restarted() as session:
            assert outstanding_knowledge(session, generation_id) == {}


class TestRollbackExposesStaleness:
    def test_an_older_generation_is_owed_the_newer_revision(
        self,
        session_factory: sessionmaker[Session],
        backend: DeterministicFakeEmbeddingBackend,
        db: Session,
        graph: dict[str, int],
    ) -> None:
        """Rolling back changes which generation answers, not what is true.

        The older generation's documents carry the revision they were built
        with. The authoritative table has moved past it, and that difference is
        readable from persisted state rather than inferred from a status flip.
        """
        first = build(session_factory, backend)

        with session_factory() as session:
            catalog.upsert_knowledge(session, PG, {"purpose": "Written after the first build"})
            session.commit()
        second = build(session_factory, backend)
        assert second != first

        # Roll back to the older generation.
        with session_factory() as session:
            session.execute(
                text("UPDATE search_index_generations SET status = 'superseded' WHERE id = :id"),
                {"id": second},
            )
            session.execute(
                text("UPDATE search_index_generations SET status = 'active' WHERE id = :id"),
                {"id": first},
            )
            session.commit()

        with session_factory() as session:
            authoritative = company_revision.current(session)[(SERVICE_PROFILE_TABLE, PG)]
            owed = outstanding_knowledge(session, first)

        indexed = stored(db, first).extra.get(COMPANY_REVISION_KEY, 0)
        assert authoritative > indexed
        assert owed.get(SERVICE_PROFILE_TABLE) == 1

    def test_reconciliation_repairs_the_rolled_back_generation(
        self,
        session_factory: sessionmaker[Session],
        backend: DeterministicFakeEmbeddingBackend,
        db: Session,
        graph: dict[str, int],
    ) -> None:
        first = build(session_factory, backend)
        with session_factory() as session:
            catalog.upsert_knowledge(session, PG, {"purpose": "Written after the first build"})
            session.commit()
        second = build(session_factory, backend)

        with session_factory() as session:
            session.execute(
                text("UPDATE search_index_generations SET status = 'superseded' WHERE id = :id"),
                {"id": second},
            )
            session.execute(
                text("UPDATE search_index_generations SET status = 'active' WHERE id = :id"),
                {"id": first},
            )
            session.commit()

        service(session_factory, backend).refresh()

        db.expire_all()
        assert "Written after the first build" in chunk_text(db, stored(db, first).id)
        with session_factory() as session:
            assert outstanding_knowledge(session, first) == {}


class TestDeleteRemainsRepairable:
    def test_a_deleted_customer_needs_no_revision_row(
        self, session_factory: sessionmaker[Session], graph: dict[str, int]
    ) -> None:
        """Retirement does not depend on a counter for something that is gone."""
        with session_factory() as session:
            customers.delete_customer(session, graph["customer"])
            session.commit()

        with session_factory() as session:
            remaining = company_revision.current(session)

        assert (SERVICE_PROFILE_TABLE, PG) in remaining
        assert ("customer_profile", str(graph["customer"])) not in remaining
        assert ("customer_system_profile", str(graph["system"])) not in remaining

    def test_a_crash_before_the_hook_still_retires(
        self,
        schema_engine: Engine,
        session_factory: sessionmaker[Session],
        backend: DeterministicFakeEmbeddingBackend,
        db: Session,
        graph: dict[str, int],
    ) -> None:
        """Commit, no hook, new process, reconciliation cleans up."""
        generation_id = build(session_factory, backend)

        with session_factory() as session:
            customers.delete_customer(session, graph["customer"])
            session.commit()

        restarted = sessionmaker(bind=schema_engine, expire_on_commit=False)
        service(restarted, DeterministicFakeEmbeddingBackend()).reconcile()

        db.expire_all()
        surviving = {
            (row.source_table, row.source_identity)
            for row in db.execute(
                select(SearchDocument).where(
                    SearchDocument.generation_id == generation_id,
                    SearchDocument.status == DOC_CURRENT,
                    SearchDocument.source_kind == SOURCE_COMPANY_KNOWLEDGE,
                )
            ).scalars()
        }
        assert ("customer_system_profile", str(graph["system"])) not in surviving
        assert (SERVICE_PROFILE_TABLE, PG) in surviving

    def test_the_surviving_profile_is_repaired_too(
        self,
        schema_engine: Engine,
        session_factory: sessionmaker[Session],
        backend: DeterministicFakeEmbeddingBackend,
        db: Session,
        graph: dict[str, int],
    ) -> None:
        """The service no longer has that consumer, and its document says so."""
        generation_id = build(session_factory, backend)
        assert "Billing" in chunk_text(db, stored(db, generation_id).id)

        with session_factory() as session:
            customers.delete_customer(session, graph["customer"])
            session.commit()

        restarted = sessionmaker(bind=schema_engine, expire_on_commit=False)
        service(restarted, DeterministicFakeEmbeddingBackend()).reconcile()

        db.expire_all()
        assert "Billing" not in chunk_text(db, stored(db, generation_id).id)


class TestTheRevisionTableIsBookkeepingOnly:
    def test_it_holds_no_content(self, session_factory: sessionmaker[Session], graph) -> None:
        """Counters and identities. Nothing a reader could mistake for a fact."""
        with session_factory() as session:
            row = session.execute(select(CompanySearchRevision)).scalars().first()

        assert row is not None
        assert set(CompanySearchRevision.__table__.columns.keys()) == {
            "source_table",
            "source_identity",
            "revision",
            "created_at",
            "updated_at",
        }
