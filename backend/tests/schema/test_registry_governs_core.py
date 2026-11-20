"""A field the registry stops showing is not shown by any part of the dialog (X14).

The registry says: "REMOVING one: ``fetch = false`` (and ``show = false``); nothing is dropped from
PostgreSQL, and the old value is no longer shown or exposed." For the registry's *open-ended* fields
that held from the start. The dialog also carries a few fields in code - the description, the
project - that the registry declares as well; a registry that hides one of them must hide it in the
dialog's fixed part too, or "removed" means "removed from one place".

Real PostgreSQL and the real routes.
"""

from __future__ import annotations

import dataclasses
from collections.abc import Iterator
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import Engine, text
from sqlalchemy.orm import Session, sessionmaker

from app.api.deps import get_db
from app.main import create_app
from app.services.servicenow import registry
from tests.schema.test_record_dialog import incident, problem, request

pytestmark = pytest.mark.integration


@pytest.fixture(autouse=True)
def _clean(schema_engine: Engine) -> Iterator[None]:
    def empty() -> None:
        with schema_engine.begin() as connection:
            database = connection.execute(text("SELECT current_database()")).scalar_one()
            if "test" not in database.lower():
                raise RuntimeError(f"refusing to truncate {database!r}")
            connection.execute(
                text(
                    "TRUNCATE incident, problem, sc_req_item, request_variables, "
                    "incident_first_responses, record_classifications RESTART IDENTITY CASCADE"
                )
            )

    empty()
    yield
    empty()


@pytest.fixture
def factory(schema_engine: Engine) -> sessionmaker[Session]:
    return sessionmaker(schema_engine, expire_on_commit=False)


@pytest.fixture
def client(factory: sessionmaker[Session]) -> Iterator[TestClient]:
    session = factory()
    app = create_app()
    app.dependency_overrides[get_db] = lambda: session
    with TestClient(app) as test_client:
        yield test_client
    app.dependency_overrides.clear()
    session.close()


@pytest.fixture(autouse=True)
def company() -> Iterator[None]:
    with registry.use_registry(registry.load_registry(profile=registry.PROFILE_COMPANY)):
        yield


def hidden(source_key: str, *keys: str) -> registry.SourceDef:
    source = registry.get_registry().source(source_key)
    return dataclasses.replace(
        source,
        fields=tuple(
            dataclasses.replace(item, show=False, fetch=False) if item.key in keys else item
            for item in source.fields
        ),
    )


def opened(client: TestClient, kind: str, identity: str) -> dict[str, Any]:
    response = client.get(f"/api/analytics/{kind}/record/{identity}")
    assert response.status_code == 200
    return response.json()


class TestAHiddenFieldIsHiddenEverywhereInTheDialog:
    def test_the_project_of_a_ticket(
        self, client: TestClient, factory: sessionmaker[Session]
    ) -> None:
        identity = incident(factory, u_project="p" * 32, u_project_name="Apollo")
        assert opened(client, "incidents", identity)["project"] == "Apollo"

        with registry.use_registry(incident=hidden("incident", "u_project")):
            body = opened(client, "incidents", identity)

        assert body["project"] is None and body["project_id"] is None

    def test_the_description_of_a_ticket(
        self, client: TestClient, factory: sessionmaker[Session]
    ) -> None:
        identity = incident(factory, description="The cluster is slow")
        # A ticket's text is its description and what follows it (the business impact here).
        assert (
            opened(client, "incidents", identity)["description"]
            == "The cluster is slow\n\ncustomers cannot log in"
        )

        with registry.use_registry(incident=hidden("incident", "description")):
            only_the_rest = opened(client, "incidents", identity)
        with registry.use_registry(incident=hidden("incident", "description", "business_impact")):
            nothing = opened(client, "incidents", identity)

        assert only_the_rest["description"] == "customers cannot log in"
        assert nothing["description"] is None

    def test_the_project_and_description_of_a_request(
        self, client: TestClient, factory: sessionmaker[Session]
    ) -> None:
        identity = request(
            factory, u_project="p" * 32, u_project_name="Apollo", description="Please add CPU"
        )
        before = opened(client, "requests", identity)
        assert (before["project"], before["description"]) == ("Apollo", "Please add CPU")

        with registry.use_registry(request_item=hidden("request_item", "u_project", "description")):
            body = opened(client, "requests", identity)

        assert body["project"] is None and body["description"] is None

    def test_the_text_of_a_problem(
        self, client: TestClient, factory: sessionmaker[Session]
    ) -> None:
        identity = problem(factory)
        assert opened(client, "problems", identity)["description"]

        with registry.use_registry(problem=hidden("problem", "problem_description")):
            body = opened(client, "problems", identity)

        assert body["description"] is None

    def test_a_field_the_registry_does_not_declare_is_left_to_the_code(
        self, client: TestClient, factory: sessionmaker[Session]
    ) -> None:
        """Nothing is hidden by the absence of an entry: only a declared, hidden field is."""
        identity = incident(factory)

        body = opened(client, "incidents", identity)

        assert body["number"] and body["short_description"]
