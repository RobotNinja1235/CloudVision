"""Company knowledge and general reference in the corpus, and which one wins.

The question this file exists for is "who owns PostgreSQL". The company knows;
a reference page about PostgreSQL does not, however confidently it describes
replication. Both are now in the index, both are retrievable, and the whole
point of Phase 15.4 is that nothing downstream can confuse them.

So: the two live under distinct ``source_kind`` values, a service profile is
assembled from the mirror and the Phase 15.3 relations rather than duplicating
either, and evidence ordering puts company facts ahead of reference material
before the model ever sees them.
"""

from __future__ import annotations

from collections.abc import Iterator
from datetime import UTC, datetime

import pytest
from sqlalchemy import Engine, text
from sqlalchemy.orm import Session, sessionmaker

from app.models.knowledge import (
    CloudServiceDependency,
    CloudServiceKnowledge,
    Customer,
    CustomerSystem,
    CustomerSystemService,
)
from app.models.offline_knowledge import KnowledgeDocument
from app.models.search import SOURCE_KINDS
from app.models.servicenow import CmdbCiService
from app.services.assistant.evidence import from_results
from app.services.search.knowledge_builders import (
    SOURCE_COMPANY_KNOWLEDGE,
    SOURCE_GENERAL_KNOWLEDGE,
)
from app.services.search.knowledge_sources import (
    count_company_knowledge,
    count_general_knowledge,
    load_company_knowledge_documents,
    load_general_knowledge_documents,
)

pytestmark = pytest.mark.integration

NOW = datetime(2026, 9, 9, 12, 0, tzinfo=UTC)

TABLES = (
    "knowledge_documents",
    "knowledge_imports",
    "cloud_service_knowledge",
    "cloud_service_dependencies",
    "customer_system_services",
    "customer_systems",
    "customers",
    "cmdb_ci_service",
)


@pytest.fixture
def factory(schema_engine: Engine) -> Iterator[sessionmaker[Session]]:
    maker = sessionmaker(bind=schema_engine, expire_on_commit=False)

    def clear() -> None:
        with maker() as session:
            for table in TABLES:
                session.execute(text(f"DELETE FROM {table}"))
            session.commit()

    clear()
    yield maker
    clear()


def service(session: Session, key: str, **overrides: object) -> CmdbCiService:
    row = CmdbCiService(
        sys_id=key.ljust(32, "0")[:32],
        sys_updated_on=NOW,
        name=overrides.pop("name", key.title()),
        **overrides,  # type: ignore[arg-type]
    )
    session.add(row)
    session.flush()
    return row


def general_document(session: Session, key: str, body: str, **overrides: object):
    record = session.execute(
        text(
            "INSERT INTO knowledge_imports (pack_id, pack_version, manifest_hash, status) "
            "VALUES ('p', '1', :h, 'succeeded') RETURNING id"
        ),
        {"h": key.ljust(64, "0")[:64]},
    ).scalar_one()
    document = KnowledgeDocument(
        canonical_key=key,
        version=1,
        title=overrides.pop("title", key.title()),  # type: ignore[arg-type]
        body=body,
        content_hash=key.ljust(64, "f")[:64],
        import_id=record,
        **overrides,  # type: ignore[arg-type]
    )
    session.add(document)
    session.flush()
    return document


class TestTheCorpusDistinguishesFourKinds:
    def test_all_four_are_permitted(self) -> None:
        assert set(SOURCE_KINDS) == {
            "servicenow",
            "whatsapp",
            "company_knowledge",
            "general_knowledge",
        }

    def test_the_database_refuses_a_fifth(self, factory: sessionmaker[Session]) -> None:
        """The CHECK is what keeps a new document kind from arriving unnoticed."""
        from sqlalchemy.exc import IntegrityError

        with factory() as session, pytest.raises(IntegrityError):
            session.execute(
                text(
                    "INSERT INTO search_documents "
                    "(generation_id, source_kind, source_table, source_identity, "
                    " document_hash, document_version, status) "
                    "VALUES (1, 'guesswork', 't', 'i', 'h', 'v', 'pending')"
                )
            )
            session.commit()


class TestAServiceProfileIsAssembled:
    def test_it_carries_the_source_facts(self, factory: sessionmaker[Session]) -> None:
        with factory() as session:
            service(
                session,
                "postgresql",
                assignment_group="Data",
                number="BSN0001056",
                short_description="בסיס נתונים יחסי",
                operational_status=1,
            )
            session.commit()
            documents = load_company_knowledge_documents(session)

        assert len(documents) == 1
        text_body = documents[0].text
        assert "Postgresql" in text_body
        assert "Data" in text_body
        assert "BSN0001056" in text_body
        assert "Operational" in text_body

    def test_ownership_comes_from_the_mirror(self, factory: sessionmaker[Session]) -> None:
        """`assignment_group` is a ServiceNow fact, and the document says so."""
        with factory() as session:
            service(session, "postgresql", assignment_group="Data")
            session.commit()
            document = load_company_knowledge_documents(session)[0]

        assert document.metadata["assignment_group"] == "Data"
        assert document.source_kind == SOURCE_COMPANY_KNOWLEDGE

    def test_the_identity_is_the_services_sys_id(self, factory: sessionmaker[Session]) -> None:
        """No local surrogate. `cmdb_ci_service` remains authoritative."""
        with factory() as session:
            created = service(session, "postgresql")
            session.commit()
            document = load_company_knowledge_documents(session)[0]

        assert document.source_identity == created.sys_id

    def test_internal_knowledge_joins_the_same_document(
        self, factory: sessionmaker[Session]
    ) -> None:
        """One question, one document.

        "What is PostgreSQL here" answered from four documents each holding a
        quarter is how retrieval returns a fragment that is true and useless.
        """
        with factory() as session:
            created = service(session, "postgresql", assignment_group="Data")
            session.add(
                CloudServiceKnowledge(
                    service_id=created.sys_id,
                    purpose="בסיס הנתונים היחסי של הענן",
                    operational_notes="גיבוי יומי",
                )
            )
            session.commit()
            document = load_company_knowledge_documents(session)[0]

        assert "בסיס הנתונים היחסי" in document.text
        assert "גיבוי יומי" in document.text
        assert document.metadata["has_internal_knowledge"] is True

    def test_customer_systems_appear_on_the_service(self, factory: sessionmaker[Session]) -> None:
        """The blast-radius direction, answerable from one retrieved chunk."""
        with factory() as session:
            used = service(session, "postgresql")
            customer = Customer(customer_key="acme", name="Acme")
            session.add(customer)
            session.flush()
            system = CustomerSystem(customer_id=customer.id, name="Billing")
            session.add(system)
            session.flush()
            session.add(
                CustomerSystemService(
                    system_id=system.id, service_id=used.sys_id, usage_note="primary datastore"
                )
            )
            session.commit()
            profile = next(
                document
                for document in load_company_knowledge_documents(session)
                if document.source_identity == used.sys_id
            )

        assert "Billing" in profile.text
        assert "Acme" in profile.text
        assert "primary datastore" in profile.text
        assert profile.metadata["consumer_count"] == 1

    def test_dependencies_appear_in_both_directions(self, factory: sessionmaker[Session]) -> None:
        with factory() as session:
            sso = service(session, "sso")
            postgres = service(session, "postgresql")
            session.add(
                CloudServiceDependency(
                    dependent_service_id=sso.sys_id,
                    required_service_id=postgres.sys_id,
                    description="session store",
                )
            )
            session.commit()
            documents = {
                document.source_identity: document
                for document in load_company_knowledge_documents(session)
            }

        assert "Postgresql" in documents[sso.sys_id].text
        assert "Sso" in documents[postgres.sys_id].text
        assert documents[sso.sys_id].metadata["depends_on_count"] == 1
        assert documents[postgres.sys_id].metadata["required_by_count"] == 1


class TestNoEmptyDocuments:
    def test_a_customer_with_no_systems_is_not_indexed(
        self, factory: sessionmaker[Session]
    ) -> None:
        """A name with nothing attached answers no question anybody asks."""
        with factory() as session:
            session.add(Customer(customer_key="empty", name="Empty"))
            session.commit()
            documents = load_company_knowledge_documents(session)

        assert documents == []

    def test_a_customer_with_systems_is_indexed(self, factory: sessionmaker[Session]) -> None:
        with factory() as session:
            customer = Customer(customer_key="acme", name="Acme")
            session.add(customer)
            session.flush()
            session.add(CustomerSystem(customer_id=customer.id, name="Billing"))
            session.commit()
            kinds = {
                document.source_table for document in load_company_knowledge_documents(session)
            }

        assert "customer_profile" in kinds
        assert "customer_system_profile" in kinds

    def test_a_service_with_nothing_attached_is_still_indexed(
        self, factory: sessionmaker[Session]
    ) -> None:
        """A name and an owning team is a real answer to a real question."""
        with factory() as session:
            service(session, "kafka", assignment_group="Data")
            session.commit()

            assert len(load_company_knowledge_documents(session)) == 1


class TestGeneralKnowledgeIsLabelled:
    def test_it_carries_the_general_source_kind(self, factory: sessionmaker[Session]) -> None:
        with factory() as session:
            general_document(session, "postgresql/overview", "# PostgreSQL\n\nA database.")
            session.commit()
            document = load_general_knowledge_documents(session)[0]

        assert document.source_kind == SOURCE_GENERAL_KNOWLEDGE

    def test_the_text_says_it_is_not_company_specific(self, factory: sessionmaker[Session]) -> None:
        """A chunk travels without its row.

        Whoever reads a retrieved fragment should be able to tell it describes
        the technology rather than this deployment.
        """
        with factory() as session:
            general_document(session, "redis/overview", "# Redis\n\nA cache.")
            session.commit()
            document = load_general_knowledge_documents(session)[0]

        assert "not company-specific" in document.text

    def test_only_the_current_version_is_indexed(self, factory: sessionmaker[Session]) -> None:
        """An answer citing a page the operator already replaced would be wrong."""
        with factory() as session:
            old = general_document(session, "kafka/overview", "# Kafka\n\nOld text.")
            old.is_current = False
            general_document(session, "kafka/current", "# Kafka\n\nCurrent text.")
            session.commit()
            documents = load_general_knowledge_documents(session)

        assert [document.source_identity for document in documents] == ["kafka/current"]


class TestCountsMatchTheLoaders:
    def test_the_company_count_agrees_with_what_is_built(
        self, factory: sessionmaker[Session]
    ) -> None:
        """A proof that counts differently from the fill proves nothing."""
        with factory() as session:
            service(session, "postgresql")
            customer = Customer(customer_key="acme", name="Acme")
            session.add(customer)
            session.flush()
            session.add(CustomerSystem(customer_id=customer.id, name="Billing"))
            # A second customer with nothing attached: counted by neither.
            session.add(Customer(customer_key="empty", name="Empty"))
            session.commit()

            assert count_company_knowledge(session) == len(
                load_company_knowledge_documents(session)
            )

    def test_the_general_count_agrees(self, factory: sessionmaker[Session]) -> None:
        with factory() as session:
            general_document(session, "a", "# A\n\nOne.")
            general_document(session, "b", "# B\n\nTwo.")
            session.commit()

            assert count_general_knowledge(session) == len(
                load_general_knowledge_documents(session)
            )


class TestCompanyEvidenceOutranksGeneralReference:
    """The precedence rule, applied where it survives: the ordering."""

    def result(self, kind: str, identity: str, distance: float):
        from app.services.search.retrieval import SearchResult

        return SearchResult(
            source_kind=kind,
            source_table="t",
            source_identity=identity,
            source_reference=identity,
            chunk_index=0,
            content=f"content for {identity}",
            distance=distance,
            metric="cosine",
            generation_id=5,
            document_id=1,
            metadata={},
        )

    def test_general_reference_is_numbered_after_company_evidence(self) -> None:
        """Even when it ranked closer.

        A reference page about replication can embed nearer to "how is
        PostgreSQL replicated here" than the company's own profile does. If it
        arrives as S1 it is the first thing the model reads and the most likely
        to be quoted.
        """
        evidence = from_results(
            [
                self.result(SOURCE_GENERAL_KNOWLEDGE, "general/postgres", 0.05),
                self.result(SOURCE_COMPANY_KNOWLEDGE, "company/postgres", 0.30),
            ]
        )

        assert [item.source_identity for item in evidence] == [
            "company/postgres",
            "general/postgres",
        ]
        assert evidence[0].evidence_id == "S1"

    def test_nothing_is_dropped(self) -> None:
        """Reference material is offered second, not withheld."""
        evidence = from_results(
            [
                self.result(SOURCE_GENERAL_KNOWLEDGE, "general/postgres", 0.05),
                self.result(SOURCE_COMPANY_KNOWLEDGE, "company/postgres", 0.30),
            ]
        )

        assert len(evidence) == 2
        assert evidence[1].source_kind == SOURCE_GENERAL_KNOWLEDGE

    def test_ranking_is_preserved_inside_each_group(self) -> None:
        evidence = from_results(
            [
                self.result("servicenow", "change/2", 0.20),
                self.result(SOURCE_GENERAL_KNOWLEDGE, "general/b", 0.05),
                self.result(SOURCE_COMPANY_KNOWLEDGE, "company/a", 0.10),
                self.result(SOURCE_GENERAL_KNOWLEDGE, "general/a", 0.01),
            ]
        )

        assert [item.source_identity for item in evidence] == [
            "change/2",
            "company/a",
            "general/b",
            "general/a",
        ]

    def test_an_all_company_result_is_untouched(self) -> None:
        evidence = from_results(
            [
                self.result("servicenow", "change/1", 0.10),
                self.result("whatsapp", "conversation/1", 0.20),
            ]
        )

        assert [item.source_identity for item in evidence] == ["change/1", "conversation/1"]
