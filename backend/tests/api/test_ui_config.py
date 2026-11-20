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

    def test_the_body_carries_exactly_the_allow_listed_fields(
        self, healthy_client: TestClient
    ) -> None:
        """The fields, named deliberately.

        Asserting equality rather than a subset is the point, in both
        directions: a field added without thought fails here, and so does a
        field kept around that nothing consumes. `environment` was removed for
        exactly that reason - the frontend never rendered it.

        `grafana_dashboard_url` is the third, added so the Knowledge Sources
        card can link a person to the DCI dashboard the way the ServiceNow card
        links them to the instance. It is a link, not a connection. `sights_url`
        is the fourth: where the header's "Sights" link goes, kept in the
        environment so the owner can change it without a rebuild - and out of the
        frontend's source, which the offline gate keeps free of outside addresses.
        """
        assert set(healthy_client.get(UI_CONFIG_PATH).json()) == {
            "timezone",
            "servicenow_base_url",
            "grafana_dashboard_url",
            "sights_url",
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

    @pytest.mark.parametrize(
        ("url", "uid", "expected"),
        [
            ("https://org.grafana.net", "han62lx", "https://org.grafana.net/d/han62lx"),
            # A trailing slash is not part of the address.
            ("https://org.grafana.net/", "han62lx", "https://org.grafana.net/d/han62lx"),
            # A sub-path is: Grafana is commonly served under one.
            ("https://host.example/grafana/", "abc", "https://host.example/grafana/d/abc"),
            # So is a port, which is not a credential.
            ("http://10.0.0.5:3000", "abc", "http://10.0.0.5:3000/d/abc"),
            # No scheme is read as https, as the ServiceNow address is.
            ("org.grafana.net", "abc", "https://org.grafana.net/d/abc"),
        ],
    )
    def test_the_dashboard_link_is_the_instance_plus_the_dashboard(
        self, url: str, uid: str, expected: str
    ) -> None:
        settings = Settings(
            database_url="postgresql+psycopg://u:p@127.0.0.1:5432/db",
            grafana_url=url,
            grafana_dci_dashboard_uid=uid,
        )

        assert settings.grafana_dashboard_url == expected

    def test_the_dashboard_link_carries_no_credential_query_or_fragment(self) -> None:
        """Whatever the configured value holds, only the address reaches the browser.

        The instance URL may be configured with userinfo, a query string or a
        fragment, and none of it belongs in a link handed to a page.
        """
        exposed = Settings(
            database_url="postgresql+psycopg://u:p@127.0.0.1:5432/db",
            grafana_url="https://svc:glsa_hunter2@org.grafana.net/?orgId=1&auth=tok#frag",
            grafana_dci_dashboard_uid="han62lx",
            grafana_service_account_token="the-real-token-value",
        ).grafana_dashboard_url

        assert exposed == "https://org.grafana.net/d/han62lx"
        for leaked in ("svc", "hunter2", "glsa_", "orgId", "auth", "tok", "frag", "real-token"):
            assert leaked not in (exposed or "")

    def test_the_dashboard_uid_cannot_escape_its_path_segment(self) -> None:
        exposed = Settings(
            database_url="postgresql+psycopg://u:p@127.0.0.1:5432/db",
            grafana_url="https://org.grafana.net",
            grafana_dci_dashboard_uid="a/b?c=d#e",
        ).grafana_dashboard_url

        assert exposed == "https://org.grafana.net/d/a%2Fb%3Fc%3Dd%23e"

    @pytest.mark.parametrize(
        ("url", "uid"),
        [
            (None, "han62lx"),
            ("", "han62lx"),
            ("https://org.grafana.net", None),
            ("https://org.grafana.net", "  "),
            # Not a web address: nothing to link to.
            ("ftp://org.grafana.net", "han62lx"),
            ("javascript:alert(1)", "han62lx"),
        ],
    )
    def test_there_is_no_link_to_offer_without_an_instance_and_a_dashboard(
        self, url: str | None, uid: str | None
    ) -> None:
        """A link to nowhere looks like it should work, which is worse than none."""
        settings = Settings(
            database_url="postgresql+psycopg://u:p@127.0.0.1:5432/db",
            grafana_url=url,
            grafana_dci_dashboard_uid=uid,
        )

        assert settings.grafana_dashboard_url is None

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


class TestTheSightsLink:
    """The header's "Sights" link: an address for a person to open, from the environment."""

    def test_it_is_the_placeholder_until_the_owner_changes_it(self) -> None:
        settings = Settings(database_url="postgresql+psycopg://u:p@127.0.0.1:5432/db")

        assert settings.sights_link == "https://www.youtube.com"

    def test_the_response_carries_it(self, healthy_client: TestClient) -> None:
        body = healthy_client.get(UI_CONFIG_PATH).json()

        assert body["sights_url"] == Settings().sights_link

    @pytest.mark.parametrize(
        ("configured", "served"),
        [
            ("https://example.com/watch?v=abc#t=5", "https://example.com/watch?v=abc#t=5"),
            ("example.com/page", "https://example.com/page"),
            ("http://intranet:8080/sights", "http://intranet:8080/sights"),
            ("https://user:secret@example.com/x", "https://example.com/x"),
            ("  https://example.com  ", "https://example.com"),
        ],
    )
    def test_an_address_is_served_without_any_credential(
        self, configured: str, served: str
    ) -> None:
        settings = Settings(
            database_url="postgresql+psycopg://u:p@127.0.0.1:5432/db", sights_url=configured
        )

        assert settings.sights_link == served

    @pytest.mark.parametrize(
        "configured",
        ["", "   ", "javascript:alert(1)", "ftp://example.com", "https://", "file:///etc/passwd"],
    )
    def test_anything_that_is_not_a_web_address_hides_the_link(self, configured: str) -> None:
        settings = Settings(
            database_url="postgresql+psycopg://u:p@127.0.0.1:5432/db", sights_url=configured
        )

        assert settings.sights_link is None

    def test_the_link_is_hidden_when_it_is_not_configured(self) -> None:
        settings = Settings(
            database_url="postgresql+psycopg://u:p@127.0.0.1:5432/db", sights_url=None
        )

        assert settings.sights_link is None
