"""The runtime UI-config surface.

This endpoint exists so the browser can learn the application timezone rather
than assuming its own. That makes it small, and small is the entire safety
argument: `Settings` carries the database DSN, the ServiceNow password, the
Grafana token and the AI gateway key, and anything that serialised it wholesale
would publish all four.

So the tests below check the *allow-list property* rather than a list of
forbidden words. A response built by excluding known-bad names leaks whichever
credential is added next; a response built by naming its two fields cannot.
"""

from __future__ import annotations

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.core.config import Settings
from app.schemas.ui_config import UiConfigResponse

UI_CONFIG_PATH = "/api/ui-config"

#: Substrings that would mean a deployment secret escaped into the browser.
#: Fields allowed past the marker check, each for a stated reason.
#:
#: One entry. `servicenow_base_url` trips the `base_url` marker, which exists
#: for `ai_llm_base_url` - an internal gateway address that must never reach a
#: browser. The ServiceNow instance is the opposite case: it is where the user
#: already has a session, and the dashboard links them into it.
DELIBERATE_EXCEPTIONS = {"servicenow_base_url"}

FORBIDDEN_MARKERS = (
    "password",
    "secret",
    "token",
    "api_key",
    "apikey",
    "credential",
    "dsn",
    "database_url",
    "username",
    "base_url",
    "allowlist",
    "gateway",
)


class TestResponse:
    def test_it_reports_the_configured_timezone(self, healthy_client: TestClient) -> None:
        response = healthy_client.get(UI_CONFIG_PATH)

        assert response.status_code == 200
        assert response.json()["timezone"] == Settings().app_timezone

    def test_the_timezone_is_a_real_zone(self, healthy_client: TestClient) -> None:
        """A value the frontend cannot resolve would break every preset."""
        from zoneinfo import ZoneInfo

        ZoneInfo(healthy_client.get(UI_CONFIG_PATH).json()["timezone"])

    def test_the_body_carries_exactly_the_allow_listed_field(
        self, healthy_client: TestClient
    ) -> None:
        """One field, named deliberately.

        Asserting equality rather than a subset is the point, in both
        directions: a field added without thought fails here, and so does a
        field kept around that nothing consumes. `environment` was removed for
        exactly that reason - the frontend never rendered it.
        """
        assert set(healthy_client.get(UI_CONFIG_PATH).json()) == {
            "timezone",
            "servicenow_base_url",
        }


class TestNoSecretsEscape:
    def test_the_schema_declares_no_credential_shaped_field(self) -> None:
        for field in UiConfigResponse.model_fields:
            if field in DELIBERATE_EXCEPTIONS:
                continue
            assert not any(marker in field.lower() for marker in FORBIDDEN_MARKERS), field

    def test_the_only_exception_is_the_public_instance_address(self) -> None:
        """The exception list is one field, and it is checked rather than trusted.

        `base_url` is a forbidden marker because of `ai_llm_base_url`: on a
        closed network the AI gateway's address is infrastructure a browser has
        no business knowing. The ServiceNow instance is a different kind of
        thing - it is the site the user logs into, and the dashboard links them
        to a filtered list in their own session there.

        Narrow on purpose. A second entry here should be an argument somebody
        has to make, not a line somebody can add.
        """
        assert {"servicenow_base_url"} == DELIBERATE_EXCEPTIONS
        assert set(DELIBERATE_EXCEPTIONS) <= set(UiConfigResponse.model_fields)

    def test_the_exposed_address_is_only_a_host(self) -> None:
        """No path, no query, and above all no embedded credential.

        `ServiceNowConfig` may be configured with a URL carrying any of those;
        what reaches the browser is rebuilt from the scheme and hostname alone.
        """
        from app.core.config import Settings

        exposed = Settings(
            database_url="postgresql+psycopg://u:p@127.0.0.1:5432/db",
            servicenow_url="https://user:secret@instance.example.com/nav_to.do?uri=x",
        ).servicenow_public_base_url

        assert exposed == "https://instance.example.com"
        assert "secret" not in (exposed or "")
        assert "user" not in (exposed or "")

    def test_the_documented_schema_declares_no_credential_shaped_property(
        self, app: FastAPI
    ) -> None:
        """The OpenAPI document is what a client generator reads."""
        schema = app.openapi()["components"]["schemas"]["UiConfigResponse"]
        for prop in schema.get("properties", {}):
            if prop in DELIBERATE_EXCEPTIONS:
                continue
            assert not any(marker in prop.lower() for marker in FORBIDDEN_MARKERS), prop

    def test_the_response_body_contains_no_configured_secret(
        self, healthy_client: TestClient
    ) -> None:
        """Belt and braces: check the rendered body against real values.

        The settings under test carry placeholder credentials, and none of them
        may appear anywhere in the payload - not as a field, not embedded in a
        string.
        """
        settings = Settings()
        body = healthy_client.get(UI_CONFIG_PATH).text

        secrets = [
            settings.database_url.get_secret_value(),
            settings.servicenow_password.get_secret_value() if settings.servicenow_password else "",
            settings.servicenow_username.get_secret_value() if settings.servicenow_username else "",
            settings.ai_llm_api_key.get_secret_value() if settings.ai_llm_api_key else "",
            settings.ai_llm_base_url or "",
            settings.ai_internal_host_allowlist,
        ]
        for secret in secrets:
            if secret:
                assert secret not in body, "a configured secret appeared in the UI config"

    def test_it_exposes_far_less_than_the_log_summary(self) -> None:
        """`safe_summary()` is for operators; this is for a browser.

        Both are allow-lists and this is deliberately the smaller. The two use
        different key names on purpose - the API speaks in product terms
        (`timezone`) while the log speaks in settings terms (`app_timezone`) -
        so the comparison is of size and subject, not of literal keys.
        """
        summary = Settings().safe_summary()
        assert len(UiConfigResponse.model_fields) < len(summary)
        # Nothing about the AI gateway, the database or the source systems -
        # all of which the operator-facing summary legitimately mentions.
        for field in UiConfigResponse.model_fields:
            if field in DELIBERATE_EXCEPTIONS:
                continue
            assert not field.startswith(("ai_", "database", "servicenow", "embedding"))


class TestIndependenceFromTheDatabase:
    def test_it_answers_without_a_database_session(self, app: FastAPI) -> None:
        """Configuration is in memory, so this must not need PostgreSQL.

        The shell should still render its dates correctly while the health
        endpoint is reporting a degraded database - a UI that cannot decide
        what "today" means because a database is down would be a needless
        second outage.
        """
        from app.db.session import get_db

        def explode() -> None:
            raise AssertionError("the UI config endpoint must not open a database session")

        app.dependency_overrides[get_db] = explode
        try:
            with TestClient(app) as client:
                response = client.get(UI_CONFIG_PATH)
        finally:
            app.dependency_overrides.clear()

        assert response.status_code == 200
        assert response.json()["timezone"]


class TestSurface:
    def test_it_is_reachable_only_by_get(self, app: FastAPI) -> None:
        assert set(app.openapi()["paths"][UI_CONFIG_PATH]) == {"get"}

    @pytest.mark.parametrize("method", ["POST", "PUT", "PATCH", "DELETE"])
    def test_it_cannot_be_written_to(self, healthy_client: TestClient, method: str) -> None:
        """Configuration is set by deployment, never over HTTP."""
        response = healthy_client.request(method, UI_CONFIG_PATH)
        assert response.status_code == 405
