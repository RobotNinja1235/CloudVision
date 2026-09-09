"""The knowledge-management API against real PostgreSQL.

Two things are being proved here, and only one of them is CRUD.

The first is that the editable half behaves: customers and systems can be
created, found, corrected and removed; the uniqueness rules the schema declares
come back as sentences an operator can act on rather than integrity errors; and
a system's services are chosen from the catalogue rather than typed.

The second is the boundary. ``cmdb_ci_service`` is ServiceNow's, and the proof
that CloudVision cannot write it is not a comment - it is that the route table
contains no verb that could, and that every attempt to reach one answers 405.
A "create service" endpoint would be the first step towards a second catalogue
beside the authoritative one, at which point "which services does this company
run" would have two answers that drift apart.

Real PostgreSQL because the rules being tested are PostgreSQL's: a unique
constraint on ``customer_key``, a composite unique on name-within-customer, a
check refusing a self-dependency, and cascades that decide what a delete takes
with it. SQLite would pass without exercising any of them.
"""

from __future__ import annotations

from collections.abc import Iterator
from datetime import UTC, datetime

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import Engine, text
from sqlalchemy.orm import Session, sessionmaker

from app.api.deps import SessionDep  # noqa: F401  - imported for the override's type
from app.core.config import Settings
from app.db.session import get_db
from app.main import create_app
from app.models.offline_knowledge import (
    KNOWLEDGE_IMPORT_SUCCEEDED,
    KnowledgeDocument,
    KnowledgeImport,
)
from app.models.servicenow import CmdbCiService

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

PG = "p" * 32
REDIS = "r" * 32
SSO = "s" * 32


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


@pytest.fixture
def catalogue(factory: sessionmaker[Session]) -> None:
    """Three mirrored services. Written directly, the way a sync would."""
    with factory() as session:
        session.add_all(
            [
                CmdbCiService(
                    sys_id=PG,
                    sys_updated_on=NOW,
                    name="PostgreSQL",
                    number="BSN0001051",
                    short_description="Managed relational database",
                    operational_status=1,
                    assignment_group="Cloud Data",
                ),
                CmdbCiService(
                    sys_id=REDIS,
                    sys_updated_on=NOW,
                    name="Redis",
                    number="BSN0001052",
                    operational_status=1,
                    assignment_group="Cloud Platform",
                ),
                CmdbCiService(
                    sys_id=SSO,
                    sys_updated_on=NOW,
                    name="SSO",
                    number="BSN0001053",
                    operational_status=6,
                    assignment_group="Cloud Security",
                ),
            ]
        )
        session.commit()


@pytest.fixture
def library_rows(factory: sessionmaker[Session]) -> None:
    """One imported reference document, with the import that brought it in."""
    with factory() as session:
        record = KnowledgeImport(
            pack_id="cloud-technologies",
            pack_version="2026.09.1",
            manifest_hash="a" * 64,
            status=KNOWLEDGE_IMPORT_SUCCEEDED,
            imported_at=NOW,
        )
        session.add(record)
        session.flush()
        session.add(
            KnowledgeDocument(
                canonical_key="postgresql/overview",
                version=1,
                title="PostgreSQL",
                topic="cloud-platform",
                technology="PostgreSQL",
                body="# PostgreSQL\n\nA relational database.\n",
                content_hash="d" * 64,
                source_title="CloudVision curated technical reference",
                author="CloudVision",
                organization="CloudVision",
                license="CC0-1.0",
                is_current=True,
                import_id=record.id,
            )
        )
        session.commit()


@pytest.fixture
def client(factory: sessionmaker[Session]) -> Iterator[TestClient]:
    """The application, talking to the test database.

    ``get_db`` is overridden rather than the engine reconfigured, because the
    routes commit and the commit boundary is part of what is being tested: the
    write is durable before the index refresh runs. Each request gets its own
    session and its own real transaction; the fixture empties the tables
    instead of wrapping everything in one rollback.
    """
    application = create_app(Settings())

    def session_override() -> Iterator[Session]:
        session = factory()
        try:
            yield session
        finally:
            session.close()

    application.dependency_overrides[get_db] = session_override
    with TestClient(application) as test_client:
        yield test_client
    application.dependency_overrides.clear()


def make_customer(client: TestClient, key: str = "acme", name: str = "Acme") -> dict:
    response = client.post("/api/knowledge/customers", json={"customer_key": key, "name": name})
    assert response.status_code == 201, response.text
    return response.json()


def make_system(client: TestClient, customer_id: int, name: str = "Billing") -> dict:
    response = client.post(
        "/api/knowledge/systems", json={"customer_id": customer_id, "name": name}
    )
    assert response.status_code == 201, response.text
    return response.json()


class TestCustomers:
    def test_a_new_customer_is_listed(self, client: TestClient) -> None:
        make_customer(client)

        listed = client.get("/api/knowledge/customers").json()

        assert listed["total"] == 1
        assert listed["customers"][0]["name"] == "Acme"

    def test_the_key_must_be_unique(self, client: TestClient) -> None:
        """The operator gets a sentence, not a constraint name."""
        make_customer(client, key="acme")

        response = client.post(
            "/api/knowledge/customers", json={"customer_key": "acme", "name": "Acme Again"}
        )

        assert response.status_code == 409
        assert "acme" in response.json()["detail"]

    def test_a_blank_name_is_refused(self, client: TestClient) -> None:
        response = client.post(
            "/api/knowledge/customers", json={"customer_key": "k", "name": "   "}
        )

        assert response.status_code == 422

    def test_search_matches_name_key_and_description(self, client: TestClient) -> None:
        make_customer(client, key="acme", name="Acme Industries")
        make_customer(client, key="globex", name="Globex")

        assert client.get("/api/knowledge/customers?q=indus").json()["total"] == 1
        assert client.get("/api/knowledge/customers?q=globex").json()["total"] == 1
        assert client.get("/api/knowledge/customers?q=zzz").json()["total"] == 0

    def test_an_edit_changes_only_what_it_names(self, client: TestClient) -> None:
        customer = make_customer(client)

        updated = client.patch(
            f"/api/knowledge/customers/{customer['id']}", json={"name": "Acme Ltd"}
        ).json()

        assert updated["name"] == "Acme Ltd"
        assert updated["customer_key"] == "acme"

    def test_a_description_can_be_cleared(self, client: TestClient) -> None:
        """A convention with no way to say "remove this" leaves stale text."""
        customer = client.post(
            "/api/knowledge/customers",
            json={"customer_key": "acme", "name": "Acme", "description": "old"},
        ).json()

        updated = client.patch(
            f"/api/knowledge/customers/{customer['id']}", json={"description": ""}
        ).json()

        assert updated["description"] is None

    def test_the_system_count_comes_back_with_the_list(self, client: TestClient) -> None:
        """One grouped join, not one query per customer."""
        customer = make_customer(client)
        make_system(client, customer["id"], "Billing")
        make_system(client, customer["id"], "Portal")

        listed = client.get("/api/knowledge/customers").json()

        assert listed["customers"][0]["system_count"] == 2

    def test_deleting_takes_its_systems(self, client: TestClient) -> None:
        """The Phase 15.3 cascade: a system has no meaning without its owner."""
        customer = make_customer(client)
        make_system(client, customer["id"])

        assert client.delete(f"/api/knowledge/customers/{customer['id']}").status_code == 204
        assert client.get("/api/knowledge/systems").json()["systems"] == []

    def test_an_unknown_customer_is_404(self, client: TestClient) -> None:
        assert client.get("/api/knowledge/customers/9999").status_code == 404
        assert client.delete("/api/knowledge/customers/9999").status_code == 404


class TestCustomerSystems:
    def test_a_system_requires_a_customer_that_exists(self, client: TestClient) -> None:
        response = client.post(
            "/api/knowledge/systems", json={"customer_id": 9999, "name": "Orphan"}
        )

        assert response.status_code == 404

    def test_names_are_unique_within_one_customer(self, client: TestClient) -> None:
        customer = make_customer(client)
        make_system(client, customer["id"], "Billing")

        response = client.post(
            "/api/knowledge/systems", json={"customer_id": customer["id"], "name": "Billing"}
        )

        assert response.status_code == 409

    def test_two_customers_may_both_have_a_billing_system(self, client: TestClient) -> None:
        """Ordinary, and refusing it would be the bug."""
        first = make_customer(client, key="acme", name="Acme")
        second = make_customer(client, key="globex", name="Globex")

        make_system(client, first["id"], "Billing")
        make_system(client, second["id"], "Billing")

        assert len(client.get("/api/knowledge/systems").json()["systems"]) == 2

    def test_systems_can_be_filtered_by_customer(self, client: TestClient) -> None:
        first = make_customer(client, key="acme", name="Acme")
        second = make_customer(client, key="globex", name="Globex")
        make_system(client, first["id"], "Billing")
        make_system(client, second["id"], "Portal")

        scoped = client.get(f"/api/knowledge/systems?customer_id={first['id']}").json()

        assert [system["name"] for system in scoped["systems"]] == ["Billing"]

    def test_a_system_can_move_to_another_customer(self, client: TestClient) -> None:
        first = make_customer(client, key="acme", name="Acme")
        second = make_customer(client, key="globex", name="Globex")
        system = make_system(client, first["id"], "Billing")

        moved = client.patch(
            f"/api/knowledge/systems/{system['id']}", json={"customer_id": second["id"]}
        ).json()

        assert moved["customer_id"] == second["id"]
        assert moved["customer_name"] == "Globex"

    def test_deleting_a_system_leaves_its_customer(self, client: TestClient) -> None:
        customer = make_customer(client)
        system = make_system(client, customer["id"])

        assert client.delete(f"/api/knowledge/systems/{system['id']}").status_code == 204
        assert client.get(f"/api/knowledge/customers/{customer['id']}").status_code == 200


class TestServiceUsage:
    def test_a_system_can_declare_a_service(self, client: TestClient, catalogue: None) -> None:
        customer = make_customer(client)
        system = make_system(client, customer["id"])

        response = client.post(
            f"/api/knowledge/systems/{system['id']}/services",
            json={"service_id": PG, "usage_note": "primary datastore"},
        )

        assert response.status_code == 201
        services = response.json()["services"]
        assert [service["service_name"] for service in services] == ["PostgreSQL"]
        assert services[0]["usage_note"] == "primary datastore"

    def test_a_service_that_is_not_in_the_catalogue_is_refused(
        self, client: TestClient, catalogue: None
    ) -> None:
        """The rule the whole selector rests on: a service is chosen, not typed."""
        customer = make_customer(client)
        system = make_system(client, customer["id"])

        response = client.post(
            f"/api/knowledge/systems/{system['id']}/services", json={"service_id": "z" * 32}
        )

        assert response.status_code == 404

    def test_the_same_service_cannot_be_declared_twice(
        self, client: TestClient, catalogue: None
    ) -> None:
        customer = make_customer(client)
        system = make_system(client, customer["id"])
        client.post(f"/api/knowledge/systems/{system['id']}/services", json={"service_id": PG})

        response = client.post(
            f"/api/knowledge/systems/{system['id']}/services", json={"service_id": PG}
        )

        assert response.status_code == 409

    def test_a_usage_note_can_be_corrected(self, client: TestClient, catalogue: None) -> None:
        customer = make_customer(client)
        system = make_system(client, customer["id"])
        client.post(f"/api/knowledge/systems/{system['id']}/services", json={"service_id": PG})

        updated = client.patch(
            f"/api/knowledge/systems/{system['id']}/services/{PG}",
            json={"usage_note": "session cache"},
        ).json()

        assert updated["services"][0]["usage_note"] == "session cache"

    def test_a_link_can_be_withdrawn(self, client: TestClient, catalogue: None) -> None:
        customer = make_customer(client)
        system = make_system(client, customer["id"])
        client.post(f"/api/knowledge/systems/{system['id']}/services", json={"service_id": PG})

        assert (
            client.delete(f"/api/knowledge/systems/{system['id']}/services/{PG}").status_code == 204
        )
        assert client.get(f"/api/knowledge/systems/{system['id']}").json()["services"] == []

    def test_removing_a_link_leaves_the_service_alone(
        self, client: TestClient, catalogue: None
    ) -> None:
        """CloudVision never deletes a source row, directly or as a side effect."""
        customer = make_customer(client)
        system = make_system(client, customer["id"])
        client.post(f"/api/knowledge/systems/{system['id']}/services", json={"service_id": PG})

        client.delete(f"/api/knowledge/systems/{system['id']}/services/{PG}")

        assert client.get(f"/api/knowledge/services/{PG}").status_code == 200


class TestTheCatalogueIsReadOnly:
    def test_services_can_be_browsed(self, client: TestClient, catalogue: None) -> None:
        listed = client.get("/api/knowledge/services").json()

        assert listed["total"] == 3
        assert [service["name"] for service in listed["services"]] == [
            "PostgreSQL",
            "Redis",
            "SSO",
        ]

    def test_search_covers_name_number_and_description(
        self, client: TestClient, catalogue: None
    ) -> None:
        assert client.get("/api/knowledge/services?q=postgre").json()["total"] == 1
        assert client.get("/api/knowledge/services?q=BSN0001052").json()["total"] == 1
        assert client.get("/api/knowledge/services?q=relational").json()["total"] == 1

    def test_source_facts_are_labelled_as_such(self, client: TestClient, catalogue: None) -> None:
        """The client should not have to know which fields happen to be source."""
        service = client.get(f"/api/knowledge/services/{PG}").json()["service"]

        assert service["source"] == "servicenow"
        assert service["editable"] is False

    def test_the_status_code_is_rendered_and_kept(
        self, client: TestClient, catalogue: None
    ) -> None:
        """Labels change; codes do not. Both travel."""
        service = client.get(f"/api/knowledge/services/{SSO}").json()["service"]

        assert service["operational_status"] == 6
        assert service["operational_status_label"] == "Retired"

    def test_there_is_no_route_that_creates_a_service(
        self, client: TestClient, catalogue: None
    ) -> None:
        assert client.post("/api/knowledge/services", json={"name": "Invented"}).status_code == 405

    @pytest.mark.parametrize("method", ["put", "patch", "delete"])
    def test_no_verb_can_change_a_mirrored_service(
        self, client: TestClient, catalogue: None, method: str
    ) -> None:
        """405, because the route does not exist - not 403 from a guard.

        A guard is something somebody can be persuaded to relax. An absent
        route cannot be.
        """
        response = getattr(client, method)(f"/api/knowledge/services/{PG}")

        assert response.status_code == 405

    def test_the_consuming_systems_come_with_the_service(
        self, client: TestClient, catalogue: None
    ) -> None:
        customer = make_customer(client)
        system = make_system(client, customer["id"])
        client.post(
            f"/api/knowledge/systems/{system['id']}/services",
            json={"service_id": PG, "usage_note": "primary datastore"},
        )

        consumers = client.get(f"/api/knowledge/services/{PG}").json()["consumers"]

        assert [consumer["system_name"] for consumer in consumers] == ["Billing"]
        assert consumers[0]["customer_name"] == "Acme"
        assert consumers[0]["usage_note"] == "primary datastore"


class TestDependencies:
    def test_a_dependency_is_declared_in_one_direction(
        self, client: TestClient, catalogue: None
    ) -> None:
        response = client.post(
            f"/api/knowledge/services/{SSO}/dependencies", json={"required_service_id": PG}
        )

        assert response.status_code == 201
        assert [edge["service_name"] for edge in response.json()["requires"]] == ["PostgreSQL"]

    def test_the_reverse_direction_is_readable_and_not_invented(
        self, client: TestClient, catalogue: None
    ) -> None:
        """SSO needing PostgreSQL says nothing about PostgreSQL needing SSO."""
        client.post(f"/api/knowledge/services/{SSO}/dependencies", json={"required_service_id": PG})

        postgres = client.get(f"/api/knowledge/services/{PG}").json()

        assert [edge["service_name"] for edge in postgres["required_by"]] == ["SSO"]
        assert postgres["requires"] == []

    def test_a_service_cannot_depend_on_itself(self, client: TestClient, catalogue: None) -> None:
        response = client.post(
            f"/api/knowledge/services/{PG}/dependencies", json={"required_service_id": PG}
        )

        assert response.status_code == 422
        assert "itself" in response.json()["detail"]

    def test_the_same_edge_cannot_be_declared_twice(
        self, client: TestClient, catalogue: None
    ) -> None:
        client.post(f"/api/knowledge/services/{SSO}/dependencies", json={"required_service_id": PG})

        response = client.post(
            f"/api/knowledge/services/{SSO}/dependencies", json={"required_service_id": PG}
        )

        assert response.status_code == 409

    def test_both_endpoints_must_exist(self, client: TestClient, catalogue: None) -> None:
        response = client.post(
            f"/api/knowledge/services/{SSO}/dependencies", json={"required_service_id": "z" * 32}
        )

        assert response.status_code == 404

    def test_an_edge_can_be_removed(self, client: TestClient, catalogue: None) -> None:
        client.post(f"/api/knowledge/services/{SSO}/dependencies", json={"required_service_id": PG})

        removed = client.delete(f"/api/knowledge/services/{SSO}/dependencies/{PG}")

        assert removed.status_code == 204
        assert client.get(f"/api/knowledge/services/{SSO}").json()["requires"] == []

    def test_removing_an_undeclared_edge_is_404(self, client: TestClient, catalogue: None) -> None:
        assert client.delete(f"/api/knowledge/services/{SSO}/dependencies/{PG}").status_code == 404


class TestServiceKnowledge:
    def test_a_profile_is_created_on_first_write(self, client: TestClient, catalogue: None) -> None:
        response = client.put(
            f"/api/knowledge/services/{PG}/knowledge",
            json={"purpose": "The company's managed relational database."},
        )

        assert response.status_code == 201
        assert response.json()["purpose"] == "The company's managed relational database."

    def test_writing_again_updates_the_same_profile(
        self, client: TestClient, catalogue: None
    ) -> None:
        """One profile per service: two answers to "what is this here" is none."""
        client.put(f"/api/knowledge/services/{PG}/knowledge", json={"purpose": "First"})

        second = client.put(
            f"/api/knowledge/services/{PG}/knowledge", json={"purpose": "Corrected"}
        )

        assert second.status_code == 200
        assert second.json()["purpose"] == "Corrected"

    def test_the_fields_stay_separate(self, client: TestClient, catalogue: None) -> None:
        """Not one blob. Each answers a different question and is asked separately."""
        response = client.put(
            f"/api/knowledge/services/{PG}/knowledge",
            json={
                "purpose": "Relational database",
                "operational_notes": "Backups nightly",
                "architecture_notes": "Primary with two replicas",
                "support_context": "Cloud Data team",
            },
        ).json()

        assert response["purpose"] == "Relational database"
        assert response["operational_notes"] == "Backups nightly"
        assert response["architecture_notes"] == "Primary with two replicas"
        assert response["support_context"] == "Cloud Data team"

    def test_a_partial_profile_is_allowed(self, client: TestClient, catalogue: None) -> None:
        """Requiring all seven fields would mean nobody starts one."""
        response = client.put(
            f"/api/knowledge/services/{PG}/knowledge", json={"purpose": "Just this for now"}
        )

        assert response.status_code == 201
        assert response.json()["internal_description"] is None

    def test_it_is_marked_as_company_knowledge(self, client: TestClient, catalogue: None) -> None:
        response = client.put(
            f"/api/knowledge/services/{PG}/knowledge", json={"purpose": "x"}
        ).json()

        assert response["knowledge_scope"] == "company_internal"

    def test_the_service_row_is_untouched(self, client: TestClient, catalogue: None) -> None:
        """Writing knowledge is not writing the catalogue."""
        before = client.get(f"/api/knowledge/services/{PG}").json()["service"]

        client.put(f"/api/knowledge/services/{PG}/knowledge", json={"purpose": "x"})
        after = client.get(f"/api/knowledge/services/{PG}").json()["service"]

        assert before == after

    def test_a_profile_for_an_unknown_service_is_refused(self, client: TestClient) -> None:
        response = client.put(
            f"/api/knowledge/services/{'z' * 32}/knowledge", json={"purpose": "x"}
        )

        assert response.status_code == 404

    def test_the_profile_comes_back_with_the_service(
        self, client: TestClient, catalogue: None
    ) -> None:
        client.put(f"/api/knowledge/services/{PG}/knowledge", json={"purpose": "Datastore"})

        detail = client.get(f"/api/knowledge/services/{PG}").json()

        assert detail["knowledge"]["purpose"] == "Datastore"


class TestTheReferenceLibrary:
    """General knowledge is visible, attributable, and not editable here.

    An editor over these rows would quietly turn general knowledge into company
    truth: somebody corrects a reference page to match how this company runs the
    technology, the row still says `general_knowledge`, and the assistant's
    precedence rule ends up resting on a distinction that stopped being true.
    """

    def test_documents_are_listed_with_their_provenance(
        self, client: TestClient, library_rows: None
    ) -> None:
        listed = client.get("/api/knowledge/documents").json()

        assert listed["total"] == 1
        document = listed["documents"][0]
        assert document["title"] == "PostgreSQL"
        assert document["license"] == "CC0-1.0"
        assert document["organization"] == "CloudVision"
        assert document["technology"] == "PostgreSQL"

    def test_a_listing_carries_no_bodies(self, client: TestClient, library_rows: None) -> None:
        """Forty pages of prose to render forty titles is a cost with no reader."""
        listed = client.get("/api/knowledge/documents").json()

        assert "body" not in listed["documents"][0]

    def test_the_body_arrives_only_on_the_detail_read(
        self, client: TestClient, library_rows: None
    ) -> None:
        document_id = client.get("/api/knowledge/documents").json()["documents"][0]["id"]

        detail = client.get(f"/api/knowledge/documents/{document_id}").json()

        assert "A relational database" in detail["body"]

    def test_every_document_is_labelled_general_knowledge(
        self, client: TestClient, library_rows: None
    ) -> None:
        """The label a reader needs, carried as a constant rather than inferred."""
        document = client.get("/api/knowledge/documents").json()["documents"][0]

        assert document["knowledge_type"] == "general_knowledge"
        assert document["editable"] is False

    def test_current_superseded_and_retired_are_distinguishable(
        self, client: TestClient, library_rows: None, factory: sessionmaker[Session]
    ) -> None:
        """Three columns, one word. The word is what an operator reads."""
        with factory() as session:
            import_id = session.execute(text("SELECT id FROM knowledge_imports")).scalar_one()
            session.add_all(
                [
                    KnowledgeDocument(
                        canonical_key="redis/overview",
                        version=1,
                        title="Redis v1",
                        body="Old text",
                        content_hash="b" * 64,
                        is_current=False,
                        superseded_at=NOW,
                        import_id=import_id,
                    ),
                    KnowledgeDocument(
                        canonical_key="memcached/overview",
                        version=1,
                        title="Memcached",
                        body="Withdrawn text",
                        content_hash="c" * 64,
                        is_current=False,
                        retired_at=NOW,
                        import_id=import_id,
                    ),
                ]
            )
            session.commit()

        everything = client.get("/api/knowledge/documents?current_only=false").json()
        states = {item["title"]: item["state"] for item in everything["documents"]}

        assert states == {
            "PostgreSQL": "current",
            "Redis v1": "superseded",
            "Memcached": "retired",
        }

    def test_the_library_shows_what_is_current_by_default(
        self, client: TestClient, library_rows: None, factory: sessionmaker[Session]
    ) -> None:
        with factory() as session:
            import_id = session.execute(text("SELECT id FROM knowledge_imports")).scalar_one()
            session.add(
                KnowledgeDocument(
                    canonical_key="redis/overview",
                    version=1,
                    title="Redis v1",
                    body="Old text",
                    content_hash="b" * 64,
                    is_current=False,
                    superseded_at=NOW,
                    import_id=import_id,
                )
            )
            session.commit()

        assert client.get("/api/knowledge/documents").json()["total"] == 1

    def test_search_covers_title_technology_and_key(
        self, client: TestClient, library_rows: None
    ) -> None:
        assert client.get("/api/knowledge/documents?q=postgre").json()["total"] == 1
        assert client.get("/api/knowledge/documents?q=overview").json()["total"] == 1
        assert client.get("/api/knowledge/documents?q=kafka").json()["total"] == 0

    @pytest.mark.parametrize("method", ["post", "put", "patch", "delete"])
    def test_no_verb_can_edit_the_library(
        self, client: TestClient, library_rows: None, method: str
    ) -> None:
        document_id = client.get("/api/knowledge/documents").json()["documents"][0]["id"]

        response = getattr(client, method)(f"/api/knowledge/documents/{document_id}")

        assert response.status_code == 405

    def test_there_is_no_route_that_creates_a_document(
        self, client: TestClient, library_rows: None
    ) -> None:
        assert client.post("/api/knowledge/documents", json={"title": "Mine"}).status_code == 405

    def test_an_unknown_document_is_404(self, client: TestClient) -> None:
        assert client.get("/api/knowledge/documents/9999").status_code == 404
