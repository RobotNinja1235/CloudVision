"""The Big Project API surface.

Contract level, with the session and settings substituted: what is pinned here
is the shape of the endpoints and the states they can be in, not the SQL -
which is executed against PostgreSQL in `tests/schema/`.

Three states of "empty" exist on this page and they are opposite facts:

* no configured term - nobody has told CloudVision what the project is called;
* no imported export - there is no WhatsApp projection to read;
* a configured project that genuinely has no activity yet.

A page that rendered all three as an empty list would be lying about two of
them, so the response distinguishes all three and these assert it does.
"""

from __future__ import annotations

from typing import Any

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.core.config import Settings, get_settings
from app.db.session import get_db
from app.schemas.big_project import ActivitiesResponse, TimelineResponse
from app.services.big_project import membership

PREFIX = "/api/big-project"


class _StubSession:
    """Stands in for a database the contract tests never reach.

    Every service call is patched out in these tests; anything that slipped
    through and tried to execute would raise here rather than silently
    returning a default that made an assertion pass.
    """

    def execute(self, *args: Any, **kwargs: Any) -> Any:  # pragma: no cover - guard
        raise AssertionError("a contract test reached the database")


@pytest.fixture
def configured_app(app: FastAPI, monkeypatch: pytest.MonkeyPatch) -> FastAPI:
    """An application whose project terms are configured and whose data is stubbed."""
    settings = Settings(big_project_terms="Big Project,Project Atlas")
    app.dependency_overrides[get_settings] = lambda: settings
    app.dependency_overrides[get_db] = lambda: _StubSession()
    return app


@pytest.fixture
def unconfigured_app(app: FastAPI) -> FastAPI:
    settings = Settings(big_project_terms="")
    app.dependency_overrides[get_settings] = lambda: settings
    app.dependency_overrides[get_db] = lambda: _StubSession()
    return app


def _no_projection(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(
        "app.api.routes.big_project.current_whatsapp_boundary", lambda _session: None
    )


def _empty_services(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(membership, "activity_sys_ids", lambda *a, **k: set())
    monkeypatch.setattr(membership, "list_activities", lambda *a, **k: ([], 0))
    monkeypatch.setattr(membership, "list_dimensions", lambda *a, **k: ([], []))
    monkeypatch.setattr(
        "app.api.routes.big_project.timeline_rules.build_timeline", lambda *a, **k: []
    )


class TestTheEndpointsExist:
    def test_the_timeline_is_served(
        self, configured_app: FastAPI, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        _no_projection(monkeypatch)
        _empty_services(monkeypatch)

        with TestClient(configured_app) as client:
            response = client.get(f"{PREFIX}/timeline")

        assert response.status_code == 200
        TimelineResponse.model_validate(response.json())

    def test_the_activity_list_is_served(
        self, configured_app: FastAPI, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        _empty_services(monkeypatch)

        with TestClient(configured_app) as client:
            response = client.get(f"{PREFIX}/activities")

        assert response.status_code == 200
        ActivitiesResponse.model_validate(response.json())

    def test_both_are_registered_in_the_schema(self, app: FastAPI) -> None:
        paths = app.openapi()["paths"]

        assert f"{PREFIX}/timeline" in paths
        assert f"{PREFIX}/activities" in paths

    def test_neither_accepts_a_write(self, configured_app: FastAPI) -> None:
        with TestClient(configured_app) as client:
            for path in (f"{PREFIX}/timeline", f"{PREFIX}/activities"):
                for verb in ("post", "put", "patch", "delete"):
                    assert getattr(client, verb)(path).status_code == 405


class TestNoConfiguredTerm:
    def test_the_timeline_says_so_rather_than_returning_an_empty_project(
        self, unconfigured_app: FastAPI, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        _no_projection(monkeypatch)

        with TestClient(unconfigured_app) as client:
            body = client.get(f"{PREFIX}/timeline").json()

        assert body["configuration"]["configured"] is False
        assert body["configuration"]["terms"] == []
        assert body["items"] == []
        assert body["total"] == 0

    def test_the_activity_list_says_so_too(self, unconfigured_app: FastAPI) -> None:
        with TestClient(unconfigured_app) as client:
            body = client.get(f"{PREFIX}/activities").json()

        assert body["configuration"]["configured"] is False
        assert body["items"] == []
        assert body["total"] == 0

    def test_nothing_is_selected_rather_than_everything(
        self, unconfigured_app: FastAPI, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """The failure this prevents is the whole mirror rendered as a project.

        `_StubSession` raises on any query, so this passes only because the
        route returns before asking the database anything at all.
        """
        _no_projection(monkeypatch)

        with TestClient(unconfigured_app) as client:
            assert client.get(f"{PREFIX}/timeline").status_code == 200
            assert client.get(f"{PREFIX}/activities").status_code == 200


class TestTheConfiguredTermsAreReported:
    def test_the_terms_are_returned_so_the_page_can_explain_itself(
        self, configured_app: FastAPI, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        _empty_services(monkeypatch)

        with TestClient(configured_app) as client:
            body = client.get(f"{PREFIX}/activities").json()

        assert body["configuration"]["configured"] is True
        assert body["configuration"]["terms"] == ["Big Project", "Project Atlas"]

    def test_no_other_setting_is_exposed(
        self, configured_app: FastAPI, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        # The configuration block is the project terms and a flag. A response
        # that serialised `Settings` would publish the database DSN and the
        # ServiceNow password with it.
        _empty_services(monkeypatch)

        with TestClient(configured_app) as client:
            body = client.get(f"{PREFIX}/activities").json()

        assert set(body["configuration"]) == {"configured", "terms"}


class TestProjectionAvailability:
    def test_an_absent_projection_is_distinguishable_from_an_empty_one(
        self, configured_app: FastAPI, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        _no_projection(monkeypatch)
        _empty_services(monkeypatch)

        with TestClient(configured_app) as client:
            body = client.get(f"{PREFIX}/timeline").json()

        assert body["projection_available"] is False
        assert body["configuration"]["configured"] is True

    def test_a_present_projection_with_no_events_is_a_different_answer(
        self, configured_app: FastAPI, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setattr(
            "app.api.routes.big_project.current_whatsapp_boundary",
            lambda _session: object(),
        )
        _empty_services(monkeypatch)

        with TestClient(configured_app) as client:
            body = client.get(f"{PREFIX}/timeline").json()

        assert body["projection_available"] is True
        assert body["items"] == []


class TestValidation:
    @pytest.mark.parametrize(
        ("query", "reason"),
        [
            ("limit=0", "below the minimum"),
            (f"limit={membership.MAX_PAGE_SIZE + 1}", "above the cap"),
            ("offset=-1", "a negative offset"),
        ],
    )
    def test_an_out_of_range_page_is_rejected(
        self, configured_app: FastAPI, query: str, reason: str
    ) -> None:
        with TestClient(configured_app) as client:
            response = client.get(f"{PREFIX}/activities?{query}")

        assert response.status_code == 422, reason

    def test_the_cap_is_enforced_by_the_boundary_not_only_by_the_service(
        self, configured_app: FastAPI
    ) -> None:
        # A caller asking for more than the cap is refused rather than quietly
        # served a smaller page, so the limit is visible instead of surprising.
        with TestClient(configured_app) as client:
            assert client.get(f"{PREFIX}/activities?limit=100000").status_code == 422

    def test_a_search_term_longer_than_the_bound_is_rejected(self, configured_app: FastAPI) -> None:
        with TestClient(configured_app) as client:
            response = client.get(f"{PREFIX}/activities?search={'x' * 500}")

        assert response.status_code == 422

    def test_the_defaults_are_the_documented_page(
        self, configured_app: FastAPI, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        _empty_services(monkeypatch)

        with TestClient(configured_app) as client:
            body = client.get(f"{PREFIX}/activities").json()

        assert body["limit"] == membership.DEFAULT_PAGE_SIZE
        assert body["offset"] == 0


class TestNoTimeContractIsInvented:
    def test_neither_endpoint_declares_a_range_parameter(self, app: FastAPI) -> None:
        """The Big Project route is not opted into the shared dashboard filter.

        Adding `from`/`to` here because every other statistics page has them
        would give this page a second time contract, over two sections whose
        natural clocks are different: a discussion happens when it is written,
        and a Change is planned for a window that may be months away.
        """
        paths = app.openapi()["paths"]
        for path in (f"{PREFIX}/timeline", f"{PREFIX}/activities"):
            declared = {parameter["name"] for parameter in paths[path]["get"].get("parameters", [])}
            assert not ({"from", "to", "timezone"} & declared)
