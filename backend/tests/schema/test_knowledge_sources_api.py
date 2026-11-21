"""The knowledge-source endpoint, and the one thing it must never do.

This is the surface a person opens *because* something looks wrong, which makes
it both the most useful status page in the product and the most tempting place
to add "just one more field" while debugging. That field is how a hostname, and
then a credential, reaches a response nobody re-reviewed.

So the tests below assert the shape rather than the docstring: what the schema
can carry, what a rendered response actually contains, and that a deployment
holding real secrets cannot produce a body mentioning any of them.
"""

from __future__ import annotations

import json
from collections.abc import Iterator
from datetime import UTC, datetime

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import Engine, text
from sqlalchemy.orm import Session, sessionmaker

from app.api.deps import get_db
from app.core.config import Settings, get_settings
from app.main import create_app
from app.models.common import SOURCE_SERVICENOW, SOURCE_WHATSAPP
from app.models.sync import SourceImport, SyncRun
from app.models.whatsapp import WhatsAppMessage, WhatsAppMessageOccurrence
from app.schemas.knowledge_sources import KnowledgeSourcesResponse
from app.services.whatsapp.source_key import encode

pytestmark = pytest.mark.integration

PATH = "/api/knowledge/sources"
NOW = datetime(2026, 9, 8, 15, 30, tzinfo=UTC)

#: The secret values a configured deployment holds. Distinctive on purpose:
#: if any of these appears anywhere in the response body, the assertion names
#: which one leaked rather than reporting an anonymous failure.
SERVICENOW_URL = "https://cloudvision-secret-instance.service-now.example"
SERVICENOW_USER = "cv-secret-integration-user"
SERVICENOW_PASSWORD = "cv-secret-password-must-never-appear"
GRAFANA_TOKEN = "cv-secret-grafana-token-must-never-appear"

#: Field names that would mean a deployment detail escaped into the API. The
#: same list the assistant surface is held to.
FORBIDDEN_FIELD_MARKERS = (
    "api_key",
    "apikey",
    "token",
    "secret",
    "password",
    "authorization",
    "auth",
    "base_url",
    "endpoint",
    "url",
    "host",
    "username",
    "credential",
    "header",
)


def configured_settings() -> Settings:
    """A deployment that genuinely holds every secret it could leak."""
    return Settings(  # type: ignore[call-arg]
        database_url="postgresql+psycopg://u:p@127.0.0.1:5432/db",
        frontend_origin="http://localhost:5173",
        servicenow_url=SERVICENOW_URL,
        servicenow_username=SERVICENOW_USER,
        servicenow_password=SERVICENOW_PASSWORD,
        grafana_service_account_token=GRAFANA_TOKEN,
    )


@pytest.fixture
def factory(schema_engine: Engine) -> Iterator[sessionmaker[Session]]:
    maker = sessionmaker(bind=schema_engine, expire_on_commit=False)
    with maker() as session:
        session.execute(text("DELETE FROM whatsapp_message_occurrences"))
        session.execute(text("DELETE FROM whatsapp_messages"))
        session.execute(text("DELETE FROM source_imports"))
        session.execute(text("DELETE FROM sync_runs"))
        session.commit()
    yield maker
    with maker() as session:
        session.execute(text("DELETE FROM whatsapp_message_occurrences"))
        session.execute(text("DELETE FROM whatsapp_messages"))
        session.execute(text("DELETE FROM source_imports"))
        session.execute(text("DELETE FROM sync_runs"))
        session.commit()


@pytest.fixture
def client(factory: sessionmaker[Session]) -> Iterator[TestClient]:
    app = create_app()
    app.dependency_overrides[get_settings] = configured_settings

    def _session() -> Iterator[Session]:
        with factory() as session:
            yield session

    app.dependency_overrides[get_db] = _session
    yield TestClient(app)
    app.dependency_overrides.clear()


def seed_everything(factory: sessionmaker[Session]) -> None:
    """A deployment with data in it, so the response carries real values."""
    with factory() as session:
        record = SourceImport(
            source_name=SOURCE_WHATSAPP,
            source_identifier="chat.txt",
            status="succeeded",
            finished_at=NOW,
        )
        session.add(record)
        session.flush()
        message = WhatsAppMessage(
            source_key=encode(datetime(2026, 9, 8, 14, 46, tzinfo=UTC), 0),
            sender_raw="דנה",
            message_text="שלום",
        )
        session.add(message)
        session.flush()
        session.add(
            WhatsAppMessageOccurrence(
                whatsapp_message_id=message.id,
                source_import_id=record.id,
                source_message_index=0,
            )
        )
        session.add(
            SyncRun(
                source_name=SOURCE_SERVICENOW,
                run_type="incremental_sync",
                status="succeeded",
                finished_at=NOW,
            )
        )
        session.commit()


class TestTheEndpoint:
    def test_it_answers_two_hundred_on_an_empty_deployment(self, client: TestClient) -> None:
        """ "Nothing imported" is an answer, not a fault.

        A 5xx here would make a correctly configured deployment that simply has
        no WhatsApp export look broken to anything watching this path.
        """
        response = client.get(PATH)

        assert response.status_code == 200
        assert response.json()["whatsapp"]["status"] == "empty"

    def test_it_reports_all_three_sources(
        self, client: TestClient, factory: sessionmaker[Session]
    ) -> None:
        seed_everything(factory)

        body = client.get(PATH).json()

        assert set(body) == {"generated_at", "whatsapp", "servicenow", "grafana_dci", "postgres"}
        assert body["whatsapp"]["status"] == "ready"
        assert body["servicenow"]["status"] == "ready"
        assert body["grafana_dci"]["status"] == "not_connected"

    def test_the_database_is_a_source_of_its_own_with_counts_and_a_size(
        self, client: TestClient, factory: sessionmaker[Session]
    ) -> None:
        seed_everything(factory)

        postgres = client.get(PATH).json()["postgres"]

        assert postgres["status"] == "ready"
        assert postgres["database"].endswith("test")
        assert postgres["server_version"].split(".")[0].isdigit()
        assert postgres["tables"] > 20 and postgres["size_bytes"] > 0
        assert postgres["rows_estimate"] >= 0
        assert set(postgres) == {
            "status",
            "database",
            "server_version",
            "size_bytes",
            "tables",
            "rows_estimate",
        }

    def test_grafana_says_whether_it_is_set_up_but_never_how(
        self, client: TestClient, factory: sessionmaker[Session]
    ) -> None:
        seed_everything(factory)

        grafana = client.get(PATH).json()["grafana_dci"]

        # This deployment holds a token and no address: nothing to look at yet.
        assert grafana["configured"] is False
        assert set(grafana) == {"status", "last_successful_sync_at", "configured"}

        def with_an_address() -> Settings:
            return Settings(  # type: ignore[call-arg]
                database_url="postgresql+psycopg://u:p@127.0.0.1:5432/db",
                frontend_origin="http://localhost:5173",
                grafana_url="https://grafana.example.test",
                grafana_service_account_token=GRAFANA_TOKEN,
            )

        client.app.dependency_overrides[get_settings] = with_an_address  # type: ignore[union-attr]
        body = client.get(PATH).json()

        assert body["grafana_dci"]["configured"] is True
        assert GRAFANA_TOKEN not in json.dumps(body)

    def test_whatsapp_carries_both_dates(
        self, client: TestClient, factory: sessionmaker[Session]
    ) -> None:
        seed_everything(factory)

        whatsapp = client.get(PATH).json()["whatsapp"]

        assert whatsapp["export_contains_through"].startswith("2026-09-08T14:46")
        assert whatsapp["imported_at"].startswith("2026-09-08T15:30")

    def test_it_is_reachable_only_by_get(self, client: TestClient) -> None:
        """Read-only. Nothing here triggers, tests or mutates a connection."""
        app: FastAPI = client.app  # type: ignore[assignment]

        assert set(app.openapi()["paths"][PATH]) == {"get"}


class TestItCannotLeakTheDeployment:
    def test_the_schema_has_no_field_that_could_carry_a_secret(self) -> None:
        """Asserted on the schema, so a future field is caught before it ships.

        The response models have nowhere to put a credential - no `detail`, no
        `config`, no `extra` passthrough - and this is what keeps that true
        when somebody adds a field for a hostname next phase.
        """
        schema = json.dumps(KnowledgeSourcesResponse.model_json_schema()).lower()

        leaked = [marker for marker in FORBIDDEN_FIELD_MARKERS if marker in schema]

        assert leaked == [], f"the response schema can carry: {leaked}"

    def test_a_rendered_response_names_no_secret_field(
        self, client: TestClient, factory: sessionmaker[Session]
    ) -> None:
        seed_everything(factory)

        body = json.dumps(client.get(PATH).json()).lower()

        leaked = [marker for marker in FORBIDDEN_FIELD_MARKERS if marker in body]

        assert leaked == [], f"the response body contains: {leaked}"

    @pytest.mark.parametrize(
        ("name", "value"),
        [
            ("servicenow url", SERVICENOW_URL),
            ("servicenow username", SERVICENOW_USER),
            ("servicenow password", SERVICENOW_PASSWORD),
            ("grafana token", GRAFANA_TOKEN),
        ],
    )
    def test_no_configured_secret_reaches_the_body(
        self, client: TestClient, factory: sessionmaker[Session], name: str, value: str
    ) -> None:
        """The deployment holds all of these. None may appear."""
        seed_everything(factory)

        body = json.dumps(client.get(PATH).json())

        assert value not in body, f"{name} leaked into the response"

    def test_an_unconfigured_servicenow_says_so_without_saying_why(
        self, factory: sessionmaker[Session]
    ) -> None:
        """ "Not configured" is the whole message. Which value is missing is not."""
        app = create_app()
        app.dependency_overrides[get_settings] = lambda: Settings(  # type: ignore[call-arg]
            database_url="postgresql+psycopg://u:p@127.0.0.1:5432/db",
            frontend_origin="http://localhost:5173",
        )

        def _session() -> Iterator[Session]:
            with factory() as session:
                yield session

        app.dependency_overrides[get_db] = _session
        with TestClient(app) as client:
            servicenow = client.get(PATH).json()["servicenow"]
        app.dependency_overrides.clear()

        assert servicenow == {"status": "not_configured", "last_successful_sync_at": None}
