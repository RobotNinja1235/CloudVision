"""The Big Project API surface.

Contract level, with the session and settings substituted: what is pinned here
is the shape of the endpoints and the states they can be in, not the SQL -
which is executed against PostgreSQL in `tests/schema/`.

Two states of "empty" exist on this page and they are different facts:

* no imported export - there is no WhatsApp projection to read;
* a project that genuinely has no matching activity yet.

A page that rendered both as an empty list would be lying about one of them, so
the response distinguishes them and these assert it does.

The third state this file used to cover - "nobody has told CloudVision what the
project is called" - is gone by product decision. The canonical phrase ships
with the application, so an absent setting is a deployment that never needed an
override rather than one that has disowned the phrase.
"""

from __future__ import annotations

from typing import Any

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.core.config import Settings, get_settings
from app.db.session import get_db
from app.schemas.big_project import ActivitiesResponse, ProjectMessagesResponse
from app.schemas.time_range import OpenWindow
from app.services.big_project import membership
from app.services.big_project.terms import CANONICAL_PHRASE

PREFIX = "/api/big-project"

#: A phrase that is deliberately *not* the canonical one, so an override test
#: cannot pass by accident when the override is ignored.
OVERRIDE_PHRASE = "מיזם התשתיות"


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
    """An application that overrides the phrase, and whose data is stubbed.

    Deliberately not the canonical phrase: these tests assert that whatever the
    effective term set is, it reaches the response and explains the population.
    `default_app` covers the far more common case of no override at all.
    """
    settings = Settings(big_project_terms=f"{OVERRIDE_PHRASE},Project Atlas")
    app.dependency_overrides[get_settings] = lambda: settings
    app.dependency_overrides[get_db] = lambda: _StubSession()
    return app


@pytest.fixture
def default_app(app: FastAPI) -> FastAPI:
    """A deployment that has never set `BIG_PROJECT_TERMS` - the normal case."""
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
        "app.api.routes.big_project.message_rules.list_project_messages", lambda *a, **k: ([], 0)
    )
    # The sender filter's options. Stubbed for the same reason as the rest: this
    # file asserts the route contract without a database, and `_StubSession`
    # raises rather than letting one through unnoticed.
    monkeypatch.setattr("app.api.routes.big_project.message_rules.list_senders", lambda *a, **k: [])


class TestTheEndpointsExist:
    def test_the_message_list_is_served(
        self, configured_app: FastAPI, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        _no_projection(monkeypatch)
        _empty_services(monkeypatch)

        with TestClient(configured_app) as client:
            response = client.get(f"{PREFIX}/messages")

        assert response.status_code == 200
        ProjectMessagesResponse.model_validate(response.json())

    def test_the_superseded_timeline_endpoint_is_gone(self, app: FastAPI) -> None:
        """Removed rather than retained beside its replacement.

        A compatibility route nothing renders is a second, heavier way to ask
        for this data that no test exercises and nobody maintains - and it was
        the one carrying the unbounded materialisation CV-17-004 named.
        """
        assert f"{PREFIX}/timeline" not in app.openapi()["paths"]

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

        assert f"{PREFIX}/messages" in paths
        assert f"{PREFIX}/activities" in paths

    def test_neither_accepts_a_write(self, configured_app: FastAPI) -> None:
        with TestClient(configured_app) as client:
            for path in (f"{PREFIX}/messages", f"{PREFIX}/activities"):
                for verb in ("post", "put", "patch", "delete"):
                    assert getattr(client, verb)(path).status_code == 405


class TestTheCanonicalPhraseIsTheDefault:
    """A deployment with no override still knows what the project is called.

    This replaces a class that asserted the opposite - that an unset
    `BIG_PROJECT_TERMS` left the feature configuration-unavailable. The product
    owner has since named the phrase, so the absent-setting path is now an
    ordinary working deployment rather than a degraded one.
    """

    def test_the_message_list_matches_on_the_canonical_phrase(
        self, default_app: FastAPI, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        _no_projection(monkeypatch)
        _empty_services(monkeypatch)

        with TestClient(default_app) as client:
            body = client.get(f"{PREFIX}/messages").json()

        assert body["configuration"]["terms"] == [CANONICAL_PHRASE]

    def test_the_activity_list_matches_on_it_too(
        self, default_app: FastAPI, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        _empty_services(monkeypatch)

        with TestClient(default_app) as client:
            body = client.get(f"{PREFIX}/activities").json()

        assert body["configuration"]["terms"] == [CANONICAL_PHRASE]

    def test_an_empty_result_is_reported_as_empty_not_as_unconfigured(
        self, default_app: FastAPI, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """The distinction the remediation exists to restore.

        Zero rows is an ordinary answer about the project. It must not be
        reported as, or be indistinguishable from, "CloudVision does not know
        what the project is" - and since the response no longer carries a
        `configured` flag at all, there is nothing left for the page to
        misreport.
        """
        _empty_services(monkeypatch)

        with TestClient(default_app) as client:
            body = client.get(f"{PREFIX}/activities").json()

        assert body["items"] == []
        assert body["total"] == 0
        assert body["configuration"]["terms"] == [CANONICAL_PHRASE]
        assert "configured" not in body["configuration"]

    def test_the_term_set_handed_to_the_service_is_never_empty(
        self, default_app: FastAPI, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """The failure this prevents is the whole mirror rendered as a project.

        An empty term set reaching `matches_any` would raise; an empty set
        reaching a *looser* future predicate would select everything. Capturing
        what the route actually passes down pins the safe half directly.
        """
        seen: list[tuple[str, ...]] = []

        def _capture(_session: object, terms: tuple[str, ...], **_kw: object) -> tuple[list, int]:
            seen.append(terms)
            return ([], 0)

        monkeypatch.setattr(membership, "list_activities", _capture)
        monkeypatch.setattr(membership, "list_dimensions", lambda *a, **k: ([], []))

        with TestClient(default_app) as client:
            assert client.get(f"{PREFIX}/activities").status_code == 200

        assert seen == [(CANONICAL_PHRASE,)]


class TestTheEffectiveTermsAreReported:
    def test_the_terms_are_returned_so_the_page_can_explain_itself(
        self, configured_app: FastAPI, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        _empty_services(monkeypatch)

        with TestClient(configured_app) as client:
            body = client.get(f"{PREFIX}/activities").json()

        assert body["configuration"]["terms"] == [OVERRIDE_PHRASE, "Project Atlas"]

    def test_an_override_replaces_the_canonical_phrase_rather_than_joining_it(
        self, configured_app: FastAPI, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """An override is a replacement, not an addition.

        A deployment that renamed the project would otherwise keep matching the
        old phrase too, quietly widening its own population.
        """
        _empty_services(monkeypatch)

        with TestClient(configured_app) as client:
            body = client.get(f"{PREFIX}/activities").json()

        assert CANONICAL_PHRASE not in body["configuration"]["terms"]

    def test_no_other_setting_is_exposed(
        self, configured_app: FastAPI, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        # The configuration block is the project terms and nothing else. A
        # response that serialised `Settings` would publish the database DSN
        # and the ServiceNow password with it.
        _empty_services(monkeypatch)

        with TestClient(configured_app) as client:
            body = client.get(f"{PREFIX}/activities").json()

        assert set(body["configuration"]) == {"terms"}


class TestProjectionAvailability:
    def test_an_absent_projection_is_distinguishable_from_an_empty_one(
        self, configured_app: FastAPI, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        _no_projection(monkeypatch)
        _empty_services(monkeypatch)

        with TestClient(configured_app) as client:
            body = client.get(f"{PREFIX}/messages").json()

        assert body["projection_available"] is False
        assert body["configuration"]["terms"] == [OVERRIDE_PHRASE, "Project Atlas"]

    def test_a_present_projection_with_no_events_is_a_different_answer(
        self, configured_app: FastAPI, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setattr(
            "app.api.routes.big_project.current_whatsapp_boundary",
            lambda _session: object(),
        )
        _empty_services(monkeypatch)

        with TestClient(configured_app) as client:
            body = client.get(f"{PREFIX}/messages").json()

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

    @pytest.mark.parametrize(
        ("query", "reason"),
        [
            ("limit=0", "below the minimum"),
            (f"limit={membership.MAX_PAGE_SIZE + 1}", "above the cap"),
            ("offset=-1", "a negative offset"),
        ],
    )
    def test_the_message_page_is_bounded_the_same_way(
        self, configured_app: FastAPI, query: str, reason: str
    ) -> None:
        """CV-17-004: the message endpoint accepts and enforces paging.

        Before this endpoint declared `limit`/`offset` parameters at all,
        FastAPI silently ignored them as unknown query strings and returned
        every item regardless - this is the guard that a request shaped like
        a page request is actually treated as one.
        """
        with TestClient(configured_app) as client:
            response = client.get(f"{PREFIX}/messages?{query}")

        assert response.status_code == 422, reason

    def test_the_message_defaults_are_the_documented_page(
        self, configured_app: FastAPI, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        _no_projection(monkeypatch)
        _empty_services(monkeypatch)

        with TestClient(configured_app) as client:
            body = client.get(f"{PREFIX}/messages").json()

        assert body["limit"] == membership.DEFAULT_PAGE_SIZE
        assert body["offset"] == 0

    def test_the_message_limit_and_offset_reach_the_service(
        self, configured_app: FastAPI, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        seen: dict[str, object] = {}

        def _capture(*_a: object, **kwargs: object) -> tuple[list, int]:
            seen.update(kwargs)
            return [], 0

        _no_projection(monkeypatch)
        monkeypatch.setattr(membership, "activity_sys_ids", lambda *a, **k: set())
        monkeypatch.setattr(
            "app.api.routes.big_project.message_rules.list_project_messages", _capture
        )
        monkeypatch.setattr(
            "app.api.routes.big_project.message_rules.list_senders", lambda *a, **k: []
        )

        with TestClient(configured_app) as client:
            client.get(f"{PREFIX}/messages?limit=7&offset=14&sender=%D7%93%D7%A0%D7%94")

        assert seen["limit"] == 7
        assert seen["offset"] == 14
        # The sender reaches the service decoded, not as an escape sequence.
        assert seen["sender"] == "דנה"


class TestEachSectionHasItsOwnDateWindow:
    """Date filters on both sections - and still no shared page-wide range.

    The route is not opted into the shared dashboard toolbar, because one range
    over the page would have to mean both halves at once: a discussion happens
    when it is written, and a Change is planned for a window that may be months
    away. What each endpoint takes instead is its *own* optional `from`/`to`,
    on the shared contract's half-open, timezone-aware instants, meaning that
    endpoint's own clock.
    """

    PATHS = (f"{PREFIX}/messages", f"{PREFIX}/activities")

    def test_both_endpoints_declare_from_and_to_and_no_timezone(self, app: FastAPI) -> None:
        paths = app.openapi()["paths"]
        for path in self.PATHS:
            declared = {parameter["name"] for parameter in paths[path]["get"]["parameters"]}
            assert {"from", "to"} <= declared, path
            # The zone only ever turned a calendar day into an instant, and the
            # page has already done that.
            assert "timezone" not in declared, path

    def test_neither_bound_is_required(
        self, configured_app: FastAPI, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        _no_projection(monkeypatch)
        _empty_services(monkeypatch)

        with TestClient(configured_app) as client:
            for path in self.PATHS:
                assert client.get(path).status_code == 200, path

    def test_the_activity_window_reaches_the_service_as_instants(
        self, configured_app: FastAPI, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        seen: dict[str, object] = {}

        def _capture(*_a: object, **kwargs: object) -> tuple[list, int]:
            seen.update(kwargs)
            return [], 0

        _empty_services(monkeypatch)
        monkeypatch.setattr(membership, "list_activities", _capture)
        monkeypatch.setattr(membership, "count_undated_activities", lambda *a, **k: 0)

        with TestClient(configured_app) as client:
            response = client.get(
                f"{PREFIX}/activities",
                params={"from": "2026-08-10T00:00:00+03:00", "to": "2026-08-13T00:00:00+03:00"},
            )

        assert response.status_code == 200
        window = seen["window"]
        assert isinstance(window, OpenWindow)
        assert window.start_utc is not None and window.start_utc.isoformat() == (
            "2026-08-09T21:00:00+00:00"
        )
        assert window.end_utc is not None and window.end_utc.isoformat() == (
            "2026-08-12T21:00:00+00:00"
        )

    def test_the_message_window_reaches_the_service_too(
        self, configured_app: FastAPI, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        seen: dict[str, object] = {}

        def _capture(*_a: object, **kwargs: object) -> tuple[list, int]:
            seen.update(kwargs)
            return [], 0

        _no_projection(monkeypatch)
        _empty_services(monkeypatch)
        monkeypatch.setattr(
            "app.api.routes.big_project.message_rules.list_project_messages", _capture
        )

        with TestClient(configured_app) as client:
            client.get(f"{PREFIX}/messages", params={"from": "2026-08-10T00:00:00+03:00"})

        window = seen["window"]
        assert isinstance(window, OpenWindow)
        assert window.start is not None
        assert window.end is None

    @pytest.mark.parametrize("path", PATHS)
    @pytest.mark.parametrize(
        ("params", "reason"),
        [
            ({"from": "2026-08-13T00:00:00+03:00", "to": "2026-08-10T00:00:00+03:00"}, "reversed"),
            ({"from": "2026-08-10T00:00:00+03:00", "to": "2026-08-10T00:00:00+03:00"}, "empty"),
            ({"from": "2026-08-10T00:00:00"}, "a naive lower bound"),
            ({"to": "not a date"}, "not a timestamp"),
        ],
    )
    def test_an_invalid_window_is_refused_not_guessed(
        self, configured_app: FastAPI, path: str, params: dict[str, str], reason: str
    ) -> None:
        with TestClient(configured_app) as client:
            assert client.get(path, params=params).status_code == 422, reason

    def test_free_text_reaches_the_message_service(
        self, configured_app: FastAPI, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        seen: dict[str, object] = {}

        def _capture(*_a: object, **kwargs: object) -> tuple[list, int]:
            seen.update(kwargs)
            return [], 0

        _no_projection(monkeypatch)
        _empty_services(monkeypatch)
        monkeypatch.setattr(
            "app.api.routes.big_project.message_rules.list_project_messages", _capture
        )

        with TestClient(configured_app) as client:
            client.get(f"{PREFIX}/messages", params={"search": "גיבוי"})

        assert seen["search"] == "גיבוי"

    def test_a_message_search_is_bounded_like_the_activity_one(
        self, configured_app: FastAPI
    ) -> None:
        with TestClient(configured_app) as client:
            assert client.get(f"{PREFIX}/messages?search={'x' * 500}").status_code == 422

    def test_the_sort_reaches_the_activity_service_and_is_bounded(
        self, configured_app: FastAPI, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        calls: list[dict[str, object]] = []

        def _capture(*_a: object, **kwargs: object) -> tuple[list, int]:
            calls.append(dict(kwargs))
            return [], 0

        _empty_services(monkeypatch)
        monkeypatch.setattr(membership, "list_activities", _capture)

        with TestClient(configured_app) as client:
            assert client.get(f"{PREFIX}/activities").status_code == 200
            assert client.get(f"{PREFIX}/activities?sort=team").status_code == 200
            assert (
                client.get(f"{PREFIX}/activities?sort=planned_end&direction=asc").status_code == 200
            )
            # Only the table's own columns, in either direction - anything else is
            # a 422 rather than a column name handed towards a query.
            assert client.get(f"{PREFIX}/activities?sort=u_state").status_code == 422
            assert client.get(f"{PREFIX}/activities?sort=team;drop").status_code == 422
            assert client.get(f"{PREFIX}/activities?direction=sideways").status_code == 422

        # No sort asked for means the service's own default order, and a header
        # click starts descending: the service is told "descending" either way.
        assert (calls[0]["sort"], calls[0]["descending"]) == (None, True)
        assert (calls[1]["sort"], calls[1]["descending"]) == ("team", True)
        assert (calls[2]["sort"], calls[2]["descending"]) == ("planned_end", False)

    def test_every_sort_key_the_route_accepts_is_one_the_service_knows(self, app: FastAPI) -> None:
        schema = app.openapi()["paths"][f"{PREFIX}/activities"]["get"]["parameters"]
        sort = next(parameter for parameter in schema if parameter["name"] == "sort")
        listed: set[str] = set()
        for option in sort["schema"].get("anyOf", []):
            listed.update(option.get("enum", []))

        # The route spells the keys out as a `Literal` so the documented schema
        # lists them; this is what stops that list drifting from the service's.
        assert listed == set(membership.SORT_KEYS)

    def test_the_state_filter_is_gone(
        self, configured_app: FastAPI, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        seen: dict[str, object] = {}

        def _capture(*_a: object, **kwargs: object) -> tuple[list, int]:
            seen.update(kwargs)
            return [], 0

        _empty_services(monkeypatch)
        monkeypatch.setattr(membership, "list_activities", _capture)

        with TestClient(configured_app) as client:
            body = client.get(f"{PREFIX}/activities?state=3").json()

        # The owner asked for the filter and its logic to be deleted, with the
        # column kept. A leftover `state` parameter is ignored by FastAPI, so what
        # has to hold is that nothing reads it and nothing answers with options.
        assert "state" not in seen
        assert "states" not in body

    def test_nothing_is_counted_as_undated_without_a_window(
        self, configured_app: FastAPI, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        def _must_not_run(*_a: object, **_k: object) -> int:
            raise AssertionError("undated activities were counted without a date window")

        _empty_services(monkeypatch)
        monkeypatch.setattr(membership, "count_undated_activities", _must_not_run)

        with TestClient(configured_app) as client:
            body = client.get(f"{PREFIX}/activities").json()

        assert body["undated_count"] == 0

    def test_the_undated_count_follows_every_other_filter(
        self, configured_app: FastAPI, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        seen: dict[str, object] = {}

        def _count(_session: object, _terms: object, **kwargs: object) -> int:
            seen.update(kwargs)
            return 4

        _empty_services(monkeypatch)
        monkeypatch.setattr(membership, "count_undated_activities", _count)

        with TestClient(configured_app) as client:
            body = client.get(
                f"{PREFIX}/activities",
                params={
                    "from": "2026-08-10T00:00:00+03:00",
                    "search": "storage",
                    "team": "Data",
                    "service": "PostgreSQL",
                },
            ).json()

        assert body["undated_count"] == 4
        # The count describes the same population the list does, minus only the
        # date window - which is the one filter that cannot place these rows.
        assert seen == {"search": "storage", "team": "Data", "service": "PostgreSQL"}
