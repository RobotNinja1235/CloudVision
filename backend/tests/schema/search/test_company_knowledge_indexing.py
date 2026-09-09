"""A saved edit becomes searchable - and a save is never at the index's mercy.

Phase 15.4 could assume the knowledge corpus changed only when somebody ran a
job. Phase 15.5 puts a form in front of it, so it changes whenever an operator
presses save, and three properties have to hold at once.

**The edit becomes findable**, including in documents the operator did not
touch. Renaming a customer changes every service profile that lists one of its
systems, and refreshing only the row that was written would leave the old name
answering queries.

**A save is final before anything is embedded.** The authoritative write
commits first; indexing runs afterwards, outside that transaction. An embedding
backend that is down leaves index work owed - never a knowledge profile rolled
back.

**Owed work survives.** Nothing is queued in memory: what is outstanding is a
function of what is in the database, so a failed hook, a killed process and a
rebooted machine are the same situation and the next pass resolves all three.

The corpus deletions get their own attention throughout. Removing a service
from a system, deleting a customer, retiring a reference page - each deletes a
row, so no surviving ``updated_at`` moves, and any mechanism built on
timestamps would report nothing owed while the index went on answering from a
document about something that is gone.
"""

from __future__ import annotations

from collections.abc import Iterator
from datetime import UTC, datetime

import pytest
from sqlalchemy import Engine, select, text
from sqlalchemy.orm import Session, sessionmaker

from app.models.knowledge import (
    CloudServiceKnowledge,
    Customer,
    CustomerSystem,
    CustomerSystemService,
)
from app.models.search import SearchDocument
from app.models.servicenow import CmdbCiService
from app.services.company_knowledge import publication
from app.services.search.embedding import DeterministicFakeEmbeddingBackend
from app.services.search.knowledge_builders import (
    CUSTOMER_SYSTEM_TABLE,
    CUSTOMER_TABLE,
    SERVICE_PROFILE_TABLE,
    SOURCE_COMPANY_KNOWLEDGE,
)
from app.services.search.knowledge_refresh import (
    affected_company_documents,
    live_knowledge_keys,
    outstanding_knowledge,
)
from app.services.search.repository import DOC_CURRENT

from .conftest import builder, service


def authoritative(
    session: Session,
    *,
    service_ids: tuple[str, ...] = (),
    customer_ids: tuple[int, ...] = (),
    system_ids: tuple[int, ...] = (),
) -> None:
    """Do what a real write does besides changing the row.

    Every authoritative path advances the revision of the documents its edit can
    change, inside the same transaction. These tests write rows directly to keep
    the arrangement readable, so they have to do that part explicitly - and it is
    not a formality: publication refuses content that changed without the
    revision moving, which is exactly the protection being tested.
    """
    publication.record(
        session,
        publication.closure(
            session,
            service_ids=service_ids,
            customer_ids=customer_ids,
            system_ids=system_ids,
        ),
    )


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
    """The knowledge tables are not in the package's truncation list.

    They hold a catalogue that other suites populate for their own reasons, so
    this file empties exactly what it uses, before and after.
    """

    def clear() -> None:
        with schema_engine.begin() as connection:
            for table in KNOWLEDGE_TABLES:
                connection.execute(text(f"DELETE FROM {table}"))

    clear()
    yield
    clear()


@pytest.fixture
def graph(session_factory: sessionmaker[Session]) -> dict[str, int]:
    """A customer with one system that uses one of two mirrored services."""
    with session_factory() as session:
        session.add_all(
            [
                CmdbCiService(
                    sys_id=PG, sys_updated_on=NOW, name="PostgreSQL", assignment_group="Cloud Data"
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
        session.commit()
        return {"customer": customer.id, "system": system.id}


class Broken(DeterministicFakeEmbeddingBackend):
    """A backend that is down, which is the ordinary way for one to be."""

    def embed(self, texts):  # type: ignore[no-untyped-def]
        raise RuntimeError("embedding backend is unreachable")


def build(session_factory: sessionmaker[Session], backend: DeterministicFakeEmbeddingBackend):
    outcome = builder(session_factory, backend).build()
    assert outcome.activated
    assert outcome.generation_id is not None
    return outcome.generation_id


def documents(db: Session, generation_id: int) -> dict[tuple[str, str], SearchDocument]:
    rows = (
        db.execute(
            select(SearchDocument).where(
                SearchDocument.generation_id == generation_id,
                SearchDocument.source_kind == SOURCE_COMPANY_KNOWLEDGE,
                SearchDocument.status == DOC_CURRENT,
            )
        )
        .scalars()
        .all()
    )
    return {(row.source_table, row.source_identity): row for row in rows}


def chunk_text(db: Session, document_id: int) -> str:
    """Everything the index would actually match on, for one document."""
    return " ".join(
        db.execute(
            text("SELECT content FROM search_chunks WHERE document_id = :id ORDER BY chunk_index"),
            {"id": document_id},
        )
        .scalars()
        .all()
    )


class TestTheClosureOfAnEdit:
    """Which documents an edit actually changed, resolved through the graph."""

    def test_a_customer_edit_reaches_its_systems_and_their_services(
        self, session_factory: sessionmaker[Session], graph: dict[str, int]
    ) -> None:
        """The customer's name is printed in all three kinds of document."""
        with session_factory() as session:
            affected = affected_company_documents(session, customer_ids=[graph["customer"]])

        tables = {document.source_table for document in affected}
        assert tables == {CUSTOMER_TABLE, CUSTOMER_SYSTEM_TABLE, SERVICE_PROFILE_TABLE}

    def test_a_system_edit_reaches_its_customer_and_its_services(
        self, session_factory: sessionmaker[Session], graph: dict[str, int]
    ) -> None:
        with session_factory() as session:
            affected = affected_company_documents(session, system_ids=[graph["system"]])

        identities = {(document.source_table, document.source_identity) for document in affected}
        assert (SERVICE_PROFILE_TABLE, PG) in identities
        assert (CUSTOMER_TABLE, str(graph["customer"])) in identities

    def test_a_service_edit_reaches_the_systems_that_name_it(
        self, session_factory: sessionmaker[Session], graph: dict[str, int]
    ) -> None:
        """The edge Phase 15.5 was missing, and the one a ServiceNow rename travels.

        A service's name is rendered in the "uses cloud services" line of every
        customer system that consumes it. Resolving only the service's own
        profile left those systems describing it under a name it no longer had.
        """
        with session_factory() as session:
            affected = affected_company_documents(session, service_ids=[PG])

        identities = {(document.source_table, document.source_identity) for document in affected}
        assert (SERVICE_PROFILE_TABLE, PG) in identities
        assert (CUSTOMER_SYSTEM_TABLE, str(graph["system"])) in identities

    def test_a_service_edit_stops_at_the_documents_that_name_it(
        self, session_factory: sessionmaker[Session], graph: dict[str, int]
    ) -> None:
        """Wider than one document, still nothing like the corpus.

        Redis is in the catalogue and nobody consumes it, so an edit to
        PostgreSQL has no business rebuilding it.
        """
        with session_factory() as session:
            affected = affected_company_documents(session, service_ids=[PG])

        identities = {(document.source_table, document.source_identity) for document in affected}
        assert (SERVICE_PROFILE_TABLE, REDIS) not in identities

    def test_nothing_asked_for_is_nothing_returned(
        self, session_factory: sessionmaker[Session], graph: dict[str, int]
    ) -> None:
        with session_factory() as session:
            assert affected_company_documents(session) == []


class TestAnEditBecomesSearchable:
    def test_a_new_knowledge_profile_reaches_the_index(
        self,
        session_factory: sessionmaker[Session],
        backend: DeterministicFakeEmbeddingBackend,
        db: Session,
        graph: dict[str, int],
    ) -> None:
        generation_id = build(session_factory, backend)
        before = documents(db, generation_id)[(SERVICE_PROFILE_TABLE, PG)].document_hash

        with session_factory() as session:
            session.add(
                CloudServiceKnowledge(
                    service_id=PG, purpose="The company's managed relational database."
                )
            )
            authoritative(session, service_ids=(PG,))
            session.commit()
        service(session_factory, backend).refresh_company_knowledge(service_ids=[PG])

        db.expire_all()
        assert documents(db, generation_id)[(SERVICE_PROFILE_TABLE, PG)].document_hash != before

    def test_a_renamed_customer_reaches_the_service_profile(
        self,
        session_factory: sessionmaker[Session],
        backend: DeterministicFakeEmbeddingBackend,
        db: Session,
        graph: dict[str, int],
    ) -> None:
        """The document the operator did not edit, and the reason for the closure."""
        generation_id = build(session_factory, backend)

        with session_factory() as session:
            session.get(Customer, graph["customer"]).name = "Acme Industries"
            authoritative(session, customer_ids=(graph["customer"],))
            session.commit()
        service(session_factory, backend).refresh_company_knowledge(
            customer_ids=[graph["customer"]]
        )

        db.expire_all()
        stored = documents(db, generation_id)[(SERVICE_PROFILE_TABLE, PG)]
        assert "Acme Industries" in chunk_text(db, stored.id)

    def test_a_withdrawn_service_link_stops_being_listed(
        self,
        session_factory: sessionmaker[Session],
        backend: DeterministicFakeEmbeddingBackend,
        db: Session,
        graph: dict[str, int],
    ) -> None:
        """The deletion case, end to end. No row's timestamp moves here."""
        generation_id = build(session_factory, backend)

        with session_factory() as session:
            # Resolved before the delete, as the real path does: afterwards the
            # link is gone and the service is no longer reachable from the system.
            authoritative(session, service_ids=(PG,), system_ids=(graph["system"],))
            session.execute(
                text("DELETE FROM customer_system_services WHERE system_id = :id"),
                {"id": graph["system"]},
            )
            session.commit()
        service(session_factory, backend).refresh_company_knowledge(
            service_ids=[PG], system_ids=[graph["system"]]
        )

        db.expire_all()
        stored = documents(db, generation_id)[(SERVICE_PROFILE_TABLE, PG)]
        assert "Billing" not in chunk_text(db, stored.id)

    def test_an_unchanged_document_is_not_re_embedded(
        self,
        session_factory: sessionmaker[Session],
        backend: DeterministicFakeEmbeddingBackend,
        graph: dict[str, int],
    ) -> None:
        """The hash still gates the model, exactly as it does for the mirror."""
        build(session_factory, backend)
        calls = backend.calls

        service(session_factory, backend).refresh_company_knowledge(service_ids=[PG])

        assert backend.calls == calls


class TestOneEditIsNotARebuild:
    def test_only_the_affected_documents_are_touched(
        self,
        session_factory: sessionmaker[Session],
        backend: DeterministicFakeEmbeddingBackend,
        graph: dict[str, int],
    ) -> None:
        """A save must not cost the corpus.

        Two services exist and one knowledge profile changes. The closure covers
        the documents that quote PostgreSQL - its profile, the system that uses
        it, that system's customer - and stops there. Redis is untouched, and
        only the one document whose text actually moved is embedded.
        """
        build(session_factory, backend)

        with session_factory() as session:
            session.add(CloudServiceKnowledge(service_id=PG, purpose="Datastore"))
            authoritative(session, service_ids=(PG,))
            session.commit()
        counters = service(session_factory, backend).refresh_company_knowledge(service_ids=[PG])

        # Three looked at, one re-embedded: the other two were rebuilt, hashed
        # and found identical.
        assert counters.scanned == 3
        assert counters.embedded == 1
        assert counters.skipped_unchanged + counters.touched == 2

    def test_the_generation_is_not_replaced(
        self,
        session_factory: sessionmaker[Session],
        backend: DeterministicFakeEmbeddingBackend,
        db: Session,
        graph: dict[str, int],
    ) -> None:
        """A save publishes into the active generation, it does not cut over."""
        generation_id = build(session_factory, backend)

        with session_factory() as session:
            session.add(CloudServiceKnowledge(service_id=PG, purpose="Datastore"))
            authoritative(session, service_ids=(PG,))
            session.commit()
        service(session_factory, backend).refresh_company_knowledge(service_ids=[PG])

        active = db.execute(
            text("SELECT id FROM search_index_generations WHERE status = 'active'")
        ).scalar_one()
        assert active == generation_id


class TestIndexingCannotUndoASave:
    def test_a_failing_backend_leaves_the_row_committed(
        self,
        session_factory: sessionmaker[Session],
        backend: DeterministicFakeEmbeddingBackend,
        db: Session,
        graph: dict[str, int],
    ) -> None:
        """The property the whole ordering exists for.

        The operator's twenty minutes of writing must not be lost to a model
        endpoint they have never heard of.
        """
        build(session_factory, backend)

        with session_factory() as session:
            session.add(CloudServiceKnowledge(service_id=PG, purpose="Written by a human"))
            authoritative(session, service_ids=(PG,))
            session.commit()

        counters = service(session_factory, Broken()).refresh_company_knowledge(service_ids=[PG])

        # The outage is absorbed per document rather than raised: the pass
        # records a failure and moves on, which is what keeps one broken record
        # from stopping the rest.
        assert counters.failed == 1
        assert counters.embedded == 0

        db.expire_all()
        stored = db.execute(
            select(CloudServiceKnowledge).where(CloudServiceKnowledge.service_id == PG)
        ).scalar_one()
        assert stored.purpose == "Written by a human"

    def test_the_active_generation_still_answers(
        self,
        session_factory: sessionmaker[Session],
        backend: DeterministicFakeEmbeddingBackend,
        db: Session,
        graph: dict[str, int],
    ) -> None:
        """Fail-closed: a failed refresh degrades freshness, never availability."""
        generation_id = build(session_factory, backend)

        with session_factory() as session:
            session.add(CloudServiceKnowledge(service_id=PG, purpose="New"))
            authoritative(session, service_ids=(PG,))
            session.commit()

        service(session_factory, Broken()).refresh_company_knowledge(service_ids=[PG])

        db.expire_all()
        assert (
            db.execute(
                text("SELECT status FROM search_index_generations WHERE id = :id"),
                {"id": generation_id},
            ).scalar_one()
            == "active"
        )

    def test_the_work_is_still_owed_afterwards(
        self,
        session_factory: sessionmaker[Session],
        backend: DeterministicFakeEmbeddingBackend,
        db: Session,
        graph: dict[str, int],
    ) -> None:
        """Restart-safe by construction: outstanding work is read, not remembered.

        Nothing was queued, so nothing was lost. The next pass asks the database
        the same question and gets the same answer.
        """
        generation_id = build(session_factory, backend)

        with session_factory() as session:
            session.add(CloudServiceKnowledge(service_id=PG, purpose="Never indexed"))
            authoritative(session, service_ids=(PG,))
            session.commit()

        with session_factory() as session:
            owed = outstanding_knowledge(session, generation_id)

        assert owed.get(SERVICE_PROFILE_TABLE) == 1

    def test_a_later_pass_repairs_it(
        self,
        session_factory: sessionmaker[Session],
        backend: DeterministicFakeEmbeddingBackend,
        graph: dict[str, int],
    ) -> None:
        generation_id = build(session_factory, backend)
        with session_factory() as session:
            session.add(
                CloudServiceKnowledge(service_id=PG, purpose="Written while indexing was down")
            )
            authoritative(session, service_ids=(PG,))
            session.commit()

        service(session_factory, backend).refresh()

        with session_factory() as session:
            assert outstanding_knowledge(session, generation_id) == {}


class TestDeletionRetires:
    def test_a_deleted_customer_stops_being_eligible(
        self,
        session_factory: sessionmaker[Session],
        backend: DeterministicFakeEmbeddingBackend,
        graph: dict[str, int],
    ) -> None:
        build(session_factory, backend)

        with session_factory() as session:
            session.delete(session.get(Customer, graph["customer"]))
            session.commit()
            live = live_knowledge_keys(session)

        assert (CUSTOMER_TABLE, str(graph["customer"])) not in live
        assert (CUSTOMER_SYSTEM_TABLE, str(graph["system"])) not in live

    def test_retirement_removes_its_representation(
        self,
        session_factory: sessionmaker[Session],
        backend: DeterministicFakeEmbeddingBackend,
        db: Session,
        graph: dict[str, int],
    ) -> None:
        """Otherwise the index answers from a document about a deleted customer."""
        generation_id = build(session_factory, backend)
        assert (CUSTOMER_SYSTEM_TABLE, str(graph["system"])) in documents(db, generation_id)

        with session_factory() as session:
            session.delete(session.get(Customer, graph["customer"]))
            session.commit()
        retired = service(session_factory, backend).retire_company_knowledge()

        assert retired >= 1
        db.expire_all()
        remaining = documents(db, generation_id)
        assert (CUSTOMER_SYSTEM_TABLE, str(graph["system"])) not in remaining

    def test_the_surviving_service_profile_is_kept(
        self,
        session_factory: sessionmaker[Session],
        backend: DeterministicFakeEmbeddingBackend,
        db: Session,
        graph: dict[str, int],
    ) -> None:
        """Retirement removes what is gone and nothing else."""
        generation_id = build(session_factory, backend)

        with session_factory() as session:
            session.delete(session.get(Customer, graph["customer"]))
            session.commit()
        service(session_factory, backend).retire_company_knowledge()

        db.expire_all()
        assert (SERVICE_PROFILE_TABLE, PG) in documents(db, generation_id)
