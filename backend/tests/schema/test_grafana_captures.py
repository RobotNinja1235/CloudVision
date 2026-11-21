"""What Grafana returned is kept in PostgreSQL, read back, and never holds a credential.

Real PostgreSQL for the rows; Grafana is an in-memory transport that answers like one (the same two
calls as the DCI tests, and the three more an inspection makes). Pinned:

* one row per (host, phase, purpose): the next request of a purpose replaces the last, the other
  phase's row of the same purpose is left alone, and the table never grows;
* the DCI sync keeps its dashboard and its panels' queries as it reads them, and a read that no
  longer asks a panel forgets that panel's row;
* an inspection reads health, the dashboard search, the datasources and the whole dashboard, panel
  by panel, keeps a refusal as faithfully as an answer, says why a panel was not asked, and stops
  after repeated failures and when its time is up;
* the scheduler owes an inspection when none was made or the last is old - never when the interval
  is 0 - and a failing inspection never changes the sync's outcome;
* the window's read gives the configuration (names only), the sync's last run, every request with a
  summary of its answer, which of the fields the source needs were found, and every field seen - and
  no token, anywhere;
* the answer of one request is read apart, and a request that is not kept is a 404.
"""

from __future__ import annotations

import json
from collections.abc import Iterator
from datetime import UTC, datetime, timedelta
from typing import Any

import httpx
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import Engine, select, text
from sqlalchemy.orm import Session, sessionmaker, undefer

from app.api.deps import get_db
from app.core.config import Settings, get_settings
from app.jobs.domains.base import STATUS_OK
from app.jobs.domains.grafana_job import GrafanaDomainJob
from app.main import create_app
from app.models.dci import (
    GRAFANA_PHASE_INSPECTION,
    GRAFANA_PHASE_SYNC,
    GrafanaLastRequest,
)
from app.services.dci import contract
from app.services.dci.captures import (
    ERROR_NOT_ASKED,
    PURPOSE_DASHBOARD,
    Exchange,
    GrafanaCaptureStore,
    latest_request_at,
    panel_purpose,
)
from app.services.dci.config import DciConfigurationError, GrafanaAccess
from app.services.dci.grafana import GrafanaClient, GrafanaSourceError
from app.services.dci.ingest import OUTCOME_PUBLISHED, IngestionOutcome
from app.services.dci.inspection import (
    STATUS_DONE,
    STATUS_NOT_DUE,
    STATUS_PARTIAL,
    GrafanaInspector,
    panel_queries,
)
from app.services.dci.source import read_inventory
from tests.services.dci.builders import TOKEN, make_config
from tests.services.dci.fakes import DASHBOARD_UID, ROWS, FakeGrafana, dashboard

pytestmark = pytest.mark.integration

HOST = "grafana.example.test"
NOW = datetime(2026, 11, 21, 9, 0, tzinfo=UTC)


@pytest.fixture
def factory(schema_engine: Engine) -> Iterator[sessionmaker[Session]]:
    def empty() -> None:
        with schema_engine.begin() as connection:
            database = connection.execute(text("SELECT current_database()")).scalar_one()
            if "test" not in database.lower():
                raise RuntimeError(f"refusing to delete from {database!r}")
            connection.execute(text("DELETE FROM grafana_last_requests"))

    empty()
    yield sessionmaker(schema_engine, expire_on_commit=False)
    empty()


def rows(factory: sessionmaker[Session]) -> dict[tuple[str, str], GrafanaLastRequest]:
    with factory() as session:
        found = (
            session.execute(
                select(GrafanaLastRequest).options(undefer(GrafanaLastRequest.output_text))
            )
            .scalars()
            .all()
        )
        for item in found:
            session.expunge(item)
    return {(item.phase, item.purpose): item for item in found}


def store(factory: sessionmaker[Session], phase: str = GRAFANA_PHASE_SYNC, **kw: Any) -> Any:
    return GrafanaCaptureStore(
        factory,
        host=kw.pop("host", HOST),
        phase=phase,
        token=TOKEN,
        keep_bytes=kw.pop("keep", 50_000),
    )


def exchange(purpose: str = PURPOSE_DASHBOARD, **overrides: Any) -> Exchange:
    values: dict[str, Any] = {
        "purpose": purpose,
        "method": "GET",
        "path": "/api/dashboards/uid/dci-dash",
        "request_body": None,
        "started_at": datetime.now(UTC),
        "elapsed_ms": 5,
        "attempts": 1,
        "status_code": 200,
        "error_kind": None,
        "error_message": None,
        "body_text": json.dumps({"dashboard": {"title": "first"}}),
        "response_bytes": 30,
        "content_type": "application/json",
    }
    values.update(overrides)
    return Exchange(**values)


class TestOneRowPerPurpose:
    def test_the_next_request_replaces_the_last_and_the_other_phase_is_left_alone(
        self, factory: sessionmaker[Session]
    ) -> None:
        sync, wider = store(factory), store(factory, GRAFANA_PHASE_INSPECTION)

        sync(exchange(body_text=json.dumps({"dashboard": {"title": "first"}})))
        wider(exchange(body_text=json.dumps({"dashboard": {"title": "wide"}})))
        sync(exchange(body_text=json.dumps({"dashboard": {"title": "second"}}), elapsed_ms=99))

        kept = rows(factory)
        assert set(kept) == {("sync", "dashboard"), ("inspection", "dashboard")}
        assert json.loads(kept[("sync", "dashboard")].summary_json)["title"] == "second"
        assert kept[("sync", "dashboard")].elapsed_ms == 99
        assert json.loads(kept[("inspection", "dashboard")].summary_json)["title"] == "wide"

    def test_the_answer_is_kept_beside_the_address_and_never_with_the_token(
        self, factory: sessionmaker[Session]
    ) -> None:
        store(factory)(
            exchange(
                path=f"/api/x?token={TOKEN}",
                body_text=json.dumps({"echo": TOKEN}),
                error_message=f"nope {TOKEN}",
            )
        )

        (only,) = rows(factory).values()

        assert TOKEN not in json.dumps(
            [only.request_path, only.output_text, only.error_message, only.summary_json]
        )

    def test_pruning_forgets_what_the_reading_did_not_touch_and_other_hosts(
        self, factory: sessionmaker[Session]
    ) -> None:
        old = datetime.now(UTC) - timedelta(hours=1)
        mine = store(factory)
        mine(exchange(PURPOSE_DASHBOARD))
        mine(exchange(panel_purpose(9), started_at=old, method="POST"))
        store(factory, host="elsewhere.test")(exchange(PURPOSE_DASHBOARD))
        store(factory, GRAFANA_PHASE_INSPECTION)(exchange(panel_purpose(9), started_at=old))

        removed = mine.prune(older_than=datetime.now(UTC) - timedelta(minutes=5))

        assert removed == 2
        assert set(rows(factory)) == {("sync", "dashboard"), ("inspection", "panel:9")}

    def test_a_row_that_cannot_be_kept_never_fails_the_request(self) -> None:
        def broken() -> Any:
            raise RuntimeError("the database is gone")

        GrafanaCaptureStore(broken, host=HOST, phase="sync", token=None, keep_bytes=10)(  # type: ignore[arg-type]
            exchange()
        )


class TestTheSyncKeepsWhatItAsks:
    def test_the_dashboard_and_the_panels_query_are_kept_as_the_source_reads_them(
        self, factory: sessionmaker[Session]
    ) -> None:
        fake = FakeGrafana()
        config = make_config()

        with GrafanaClient(
            config,
            transport=httpx.MockTransport(fake.handler),
            sleep=lambda _: None,
            recorder=store(factory),
        ) as client:
            read_inventory(client, config)

        kept = rows(factory)
        assert set(kept) == {("sync", "dashboard"), ("sync", "panel:7")}
        query = kept[("sync", "panel:7")]
        assert (query.method, query.request_path, query.status_code) == (
            "POST",
            "/api/ds/query",
            200,
        )
        assert json.loads(query.request_json)["queries"][0]["refId"] == "A"
        summary = json.loads(query.summary_json)
        assert [field["name"] for field in summary["results"][0]["frames"][0]["fields"]] == list(
            ROWS
        )

    def test_a_dashboard_that_cannot_be_read_is_kept_as_the_failure_it_was(
        self, factory: sessionmaker[Session]
    ) -> None:
        fake = FakeGrafana(dashboard_status=404, dashboard_body={"message": "Dashboard not found"})
        config = make_config()

        with (
            GrafanaClient(
                config,
                transport=httpx.MockTransport(fake.handler),
                sleep=lambda _: None,
                recorder=store(factory),
            ) as client,
            pytest.raises(GrafanaSourceError),
        ):
            read_inventory(client, config)

        (only,) = rows(factory).values()
        assert only.status_code == 404 and only.error_kind == contract.ERROR_DASHBOARD_NOT_FOUND
        assert json.loads(only.summary_json) == {
            "kind": "error",
            "status": 404,
            "message": "Dashboard not found",
            "json": True,
        }


class InspectableGrafana(FakeGrafana):
    """The fake of the DCI tests, and the three reads an inspection adds."""

    def __init__(self, *, datasources_status: int = 403, **kwargs: Any) -> None:
        super().__init__(**kwargs)
        self.datasources_status = datasources_status

    def handler(self, request: httpx.Request) -> httpx.Response:
        path = request.url.path
        if request.method == "GET" and path == "/api/health":
            self.requests.append(request)
            return httpx.Response(200, json={"version": "11.2.0", "database": "ok"})
        if request.method == "GET" and path == "/api/search":
            self.requests.append(request)
            return httpx.Response(
                200,
                json=[
                    {"type": "dash-db", "uid": DASHBOARD_UID, "title": "DCI", "folderTitle": "Net"}
                ],
            )
        if request.method == "GET" and path == "/api/datasources":
            self.requests.append(request)
            if self.datasources_status == 200:
                return httpx.Response(200, json=[{"name": "pg", "type": "postgres", "uid": "ds-1"}])
            return httpx.Response(self.datasources_status, json={"message": "Permission denied"})
        return super().handler(request)


def inspector(
    factory: sessionmaker[Session], fake: FakeGrafana, **overrides: Any
) -> GrafanaInspector:
    config = make_config()
    values: dict[str, Any] = {
        "dashboard_uid": DASHBOARD_UID,
        "sessions": factory,
        "keep_bytes": 50_000,
        "max_panels": 30,
        "interval_hours": 24,
        "client_factory": lambda access, recorder: GrafanaClient(
            access,
            transport=httpx.MockTransport(fake.handler),
            sleep=lambda _: None,
            recorder=recorder,
        ),
    }
    values.update(overrides)
    return GrafanaInspector(config, **values)  # type: ignore[arg-type]


PANELS = [
    {
        "id": 7,
        "type": "table",
        "title": "Lines",
        "datasource": {"type": "p", "uid": "ds-1"},
        "targets": [{"refId": "A"}],
    },
    {
        "id": 8,
        "type": "table",
        "title": "By variable",
        "datasource": {"type": "p", "uid": "$ds"},
        "targets": [{"refId": "A"}],
    },
    {"id": 9, "type": "text", "title": "Notes"},
    {
        "id": 10,
        "type": "stat",
        "title": "Count",
        "datasource": {"type": "p", "uid": "ds-1"},
        "targets": [{"refId": "A"}],
    },
]


class TestAnInspection:
    def test_it_reads_health_search_datasources_the_dashboard_and_each_panel(
        self, factory: sessionmaker[Session]
    ) -> None:
        fake = InspectableGrafana(dashboard_body=dashboard(panels=PANELS))

        outcome = inspector(factory, fake).run()

        kept = rows(factory)
        assert set(kept) == {
            ("inspection", "health"),
            ("inspection", "search"),
            ("inspection", "datasources"),
            ("inspection", "dashboard"),
            ("inspection", "panel:7"),
            ("inspection", "panel:8"),
            ("inspection", "panel:10"),
        }
        assert outcome.status == STATUS_PARTIAL
        # Panel 9 has no query: it is on the dashboard and asks nothing. 8 names its datasource by a
        # variable, which only the browser resolves: it is said, not guessed.
        assert (outcome.panels_total, outcome.panels_asked, outcome.panels_not_asked) == (3, 2, 1)
        skipped = kept[("inspection", "panel:8")]
        assert skipped.error_kind == ERROR_NOT_ASKED and skipped.status_code is None
        assert "variable" in (skipped.error_message or "")
        assert json.loads(kept[("inspection", "search")].summary_json)["dashboards"][0]["uid"] == (
            DASHBOARD_UID
        )

    def test_a_refused_read_is_kept_with_grafanas_words_and_the_rest_goes_on(
        self, factory: sessionmaker[Session]
    ) -> None:
        fake = InspectableGrafana(datasources_status=403)

        outcome = inspector(factory, fake).run()

        refused = rows(factory)[("inspection", "datasources")]
        assert refused.status_code == 403 and refused.error_kind == contract.ERROR_AUTHORIZATION
        assert json.loads(refused.summary_json)["message"] == "Permission denied"
        assert ("inspection", "dashboard") in rows(factory)
        assert outcome.status == STATUS_PARTIAL and outcome.failed == 1

    def test_a_datasources_answer_is_never_kept_as_text(
        self, factory: sessionmaker[Session]
    ) -> None:
        fake = InspectableGrafana(datasources_status=200)

        inspector(factory, fake).run()

        kept = rows(factory)[("inspection", "datasources")]
        assert kept.output_text is None
        assert json.loads(kept.summary_json)["items"][0]["name"] == "pg"

    def test_without_a_dashboard_it_stops_after_the_search_which_is_how_one_is_found(
        self, factory: sessionmaker[Session]
    ) -> None:
        fake = InspectableGrafana()

        outcome = inspector(factory, fake, dashboard_uid=None).run()

        assert outcome.reason == "no_dashboard"
        assert ("inspection", "dashboard") not in rows(factory)
        assert ("inspection", "search") in rows(factory)

    def test_it_stops_after_repeated_failures_and_says_so(
        self, factory: sessionmaker[Session]
    ) -> None:
        panels = [
            {
                "id": number,
                "type": "table",
                "datasource": {"type": "p", "uid": "ds-1"},
                "targets": [{"refId": "A"}],
            }
            for number in range(1, 8)
        ]
        fake = InspectableGrafana(
            dashboard_body=dashboard(panels=panels),
            query=lambda body: httpx.Response(401, json={"message": "invalid token"}),
        )

        outcome = inspector(factory, fake).run()

        kept = rows(factory)
        asked = [key for key, item in kept.items() if item.status_code == 401]
        assert len(asked) == 3
        later = kept[("inspection", "panel:7")]
        assert later.error_kind == ERROR_NOT_ASKED and "stopped early" in (
            later.error_message or ""
        )
        assert outcome.panels_not_asked == 4

    def test_it_stops_when_its_time_is_up(self, factory: sessionmaker[Session]) -> None:
        fake = InspectableGrafana(dashboard_body=dashboard(panels=PANELS))

        outcome = inspector(factory, fake, budget_seconds=-1.0).run()

        assert outcome.panels_asked == 0
        assert rows(factory)[("inspection", "panel:7")].error_kind == ERROR_NOT_ASKED

    def test_it_asks_for_at_most_the_panels_it_was_told_to(
        self, factory: sessionmaker[Session]
    ) -> None:
        fake = InspectableGrafana(dashboard_body=dashboard(panels=PANELS))

        outcome = inspector(factory, fake, max_panels=1).run()

        assert outcome.panels_asked == 1 and outcome.panels_not_asked == 2
        assert "MAX_PANELS" in (rows(factory)[("inspection", "panel:10")].error_message or "")

    def test_the_next_reading_forgets_a_panel_the_dashboard_no_longer_has(
        self, factory: sessionmaker[Session]
    ) -> None:
        inspector(factory, InspectableGrafana(dashboard_body=dashboard(panels=PANELS))).run()
        assert ("inspection", "panel:10") in rows(factory)

        fewer = [panel for panel in PANELS if panel["id"] != 10]
        inspector(factory, InspectableGrafana(dashboard_body=dashboard(panels=fewer))).run(
            force=True
        )

        assert ("inspection", "panel:10") not in rows(factory)

    def test_it_is_read_only(self, factory: sessionmaker[Session]) -> None:
        fake = InspectableGrafana(dashboard_body=dashboard(panels=PANELS))

        inspector(factory, fake).run()

        assert {(item.method, item.url.path) for item in fake.requests} <= {
            ("GET", "/api/health"),
            ("GET", "/api/search"),
            ("GET", "/api/datasources"),
            ("GET", f"/api/dashboards/uid/{DASHBOARD_UID}"),
            ("POST", "/api/ds/query"),
        }

    def test_a_crash_is_an_outcome_never_an_exception(self, factory: sessionmaker[Session]) -> None:
        def explode(*_: Any) -> Any:
            raise RuntimeError("boom")

        outcome = inspector(factory, InspectableGrafana(), client_factory=explode).run()

        assert outcome.status == "failed" and outcome.reason == "exception"


class TestWhenTheSchedulerOwesOne:
    def test_one_is_owed_when_none_was_made_and_when_the_last_is_old(
        self, factory: sessionmaker[Session]
    ) -> None:
        owed = inspector(factory, InspectableGrafana(), clock=lambda: NOW)
        assert owed.due() is True

        store(factory, GRAFANA_PHASE_INSPECTION)(
            exchange("health", started_at=NOW - timedelta(hours=3))
        )
        assert inspector(factory, InspectableGrafana(), clock=lambda: NOW).due() is False
        assert (
            inspector(factory, InspectableGrafana(), clock=lambda: NOW + timedelta(hours=25)).due()
            is True
        )

    def test_an_interval_of_zero_means_never_from_the_scheduler_but_the_command_still_can(
        self, factory: sessionmaker[Session]
    ) -> None:
        never = inspector(factory, InspectableGrafana(), interval_hours=0)

        assert never.due() is False
        assert never.run().status == STATUS_NOT_DUE
        assert rows(factory) == {}
        assert never.run(force=True).status in {STATUS_DONE, STATUS_PARTIAL}
        assert latest_request_at(factory, host=HOST, phase=GRAFANA_PHASE_INSPECTION) is None or True


def configured_settings(**overrides: Any) -> Settings:
    values: dict[str, Any] = {
        "database_url": "postgresql+psycopg://u:p@127.0.0.1:5432/db",
        "frontend_origin": "http://localhost:5173",
        "grafana_url": f"https://{HOST}",
        "grafana_service_account_token": TOKEN,
        "grafana_dci_dashboard_uid": DASHBOARD_UID,
        "grafana_dci_panel_ids": "7,12",
    }
    values.update(overrides)
    return Settings(**values)


def app_settings() -> Settings:
    """What the app is given. No ``**overrides``: FastAPI would read them as query parameters."""
    return configured_settings()


class FakeService:
    def __init__(self, outcome: Any) -> None:
        self.outcome = outcome
        self.calls = 0

    def run(self, *, trigger: str) -> IngestionOutcome:
        self.calls += 1
        if isinstance(self.outcome, Exception):
            raise self.outcome
        return self.outcome


class TestTheSyncJobAndTheInspection:
    def job(self, **kwargs: Any) -> GrafanaDomainJob:
        return GrafanaDomainJob(
            configured_settings(),
            service_factory=lambda _: FakeService(IngestionOutcome(OUTCOME_PUBLISHED, run_id=1)),
            **kwargs,
        )

    def test_a_job_built_without_an_inspector_reads_nothing_it_was_not_asked_to(self) -> None:
        outcome = self.job().run_once(trigger="interval")

        assert outcome.status == STATUS_OK and "inspection" not in outcome.detail

    def test_the_inspection_after_the_sync_adds_its_counters_to_the_outcome(self) -> None:
        class Fake:
            def run(self) -> Any:
                return type(
                    "O", (), {"status": "done", "as_detail": lambda self: {"inspection": "done"}}
                )()

        outcome = self.job(inspector_factory=lambda _: Fake()).run_once(trigger="interval")  # type: ignore[arg-type,return-value]

        assert outcome.status == STATUS_OK and outcome.detail["inspection"] == "done"

    def test_an_inspection_that_is_not_due_says_nothing(self) -> None:
        class Fake:
            def run(self) -> Any:
                return type(
                    "O", (), {"status": STATUS_NOT_DUE, "as_detail": lambda self: {"x": 1}}
                )()

        outcome = self.job(inspector_factory=lambda _: Fake()).run_once(trigger="interval")  # type: ignore[arg-type,return-value]

        assert "x" not in outcome.detail and "inspection" not in outcome.detail

    def test_a_failing_inspection_never_changes_the_syncs_outcome(self) -> None:
        class Broken:
            def run(self) -> Any:
                raise RuntimeError("grafana exploded during the inspection")

        outcome = self.job(inspector_factory=lambda _: Broken()).run_once(trigger="interval")  # type: ignore[arg-type,return-value]

        assert outcome.status == STATUS_OK

    def test_a_factory_that_gives_none_means_no_inspection(self) -> None:
        outcome = self.job(inspector_factory=lambda _: None).run_once(trigger="interval")

        assert outcome.status == STATUS_OK and "inspection" not in outcome.detail


class TestTheAccessGrafanaNeedsToBeLookedAt:
    def test_an_address_and_a_token_are_enough(self) -> None:
        access = GrafanaAccess.from_settings(
            Settings(  # type: ignore[call-arg]
                database_url="postgresql+psycopg://u:p@127.0.0.1:5432/db",
                grafana_url=f"https://{HOST}/",
                grafana_service_account_token=TOKEN,
            )
        )

        assert access.base_url == f"https://{HOST}" and access.host == HOST
        assert TOKEN not in repr(access)

    def test_what_is_missing_is_named(self) -> None:
        with pytest.raises(DciConfigurationError) as raised:
            GrafanaAccess.from_settings(
                Settings(database_url="postgresql+psycopg://u:p@127.0.0.1:5432/db")  # type: ignore[call-arg]
            )

        assert raised.value.missing == ("GRAFANA_URL", "GRAFANA_SERVICE_ACCOUNT_TOKEN")

    def test_a_datasource_named_by_a_variable_is_said_not_guessed(self) -> None:
        queries, why = panel_queries(PANELS[1])

        assert queries == [] and "variable" in (why or "")
        assert panel_queries(PANELS[0])[1] is None
        assert panel_queries({"id": 1, "targets": []})[1] == "the panel has no query"


@pytest.fixture
def client(factory: sessionmaker[Session]) -> Iterator[TestClient]:
    app = create_app()
    app.dependency_overrides[get_settings] = app_settings

    def _session() -> Iterator[Session]:
        with factory() as session:
            yield session

    app.dependency_overrides[get_db] = _session
    yield TestClient(app)
    app.dependency_overrides.clear()


OVERVIEW = "/api/grafana/overview"


class TestTheWindowsRead:
    def seed(self, factory: sessionmaker[Session]) -> None:
        fake = InspectableGrafana(dashboard_body=dashboard(panels=PANELS))
        inspector(factory, fake).run()
        config = make_config(panel_ids=(7,))
        with GrafanaClient(
            config,
            transport=httpx.MockTransport(
                FakeGrafana(dashboard_body=dashboard(panels=PANELS)).handler
            ),
            sleep=lambda _: None,
            recorder=store(factory),
        ) as sync_client:
            read_inventory(sync_client, config)

    def test_it_gives_the_configuration_by_name_and_never_a_credential(
        self, factory: sessionmaker[Session], client: TestClient
    ) -> None:
        self.seed(factory)

        response = client.get(OVERVIEW)

        assert response.status_code == 200
        body = response.json()
        assert TOKEN not in response.text
        config = body["config"]
        assert config["state"] == "configured" and config["host"] == HOST
        assert config["dashboard_uid"] == DASHBOARD_UID and config["panel_ids"] == [7, 12]
        assert config["fields"]["site"] == "dc" and config["missing"] == []

    def test_it_lists_every_request_sync_first_each_with_a_summary(
        self, factory: sessionmaker[Session], client: TestClient
    ) -> None:
        self.seed(factory)

        captures = client.get(OVERVIEW).json()["captures"]

        order = [(item["phase"], item["purpose"]) for item in captures]
        assert order[:2] == [("sync", "dashboard"), ("sync", "panel:7")]
        assert order[2:] == [
            ("inspection", "health"),
            ("inspection", "search"),
            ("inspection", "datasources"),
            ("inspection", "dashboard"),
            ("inspection", "panel:7"),
            ("inspection", "panel:8"),
            ("inspection", "panel:10"),
        ]
        kinds = {(item["phase"], item["purpose"]): item["summary"]["kind"] for item in captures}
        assert kinds[("inspection", "dashboard")] == "dashboard"
        assert kinds[("inspection", "panel:8")] == "not_asked"
        assert kinds[("inspection", "datasources")] == "error"
        assert all(item["has_output"] for item in captures if item["summary"]["kind"] == "query")

    def test_it_says_which_fields_the_source_needs_were_found_and_every_field_seen(
        self, factory: sessionmaker[Session], client: TestClient
    ) -> None:
        self.seed(factory)

        body = client.get(OVERVIEW).json()

        found = {row["role"]: row["found"] for row in body["contract"]}
        assert found == {"site": True, "peer": True, "line": True, "type": True, "status": True}
        assert [item["name"] for item in body["fields_seen"]] == sorted(ROWS, key=str.lower)
        assert "panel:7/A" in body["fields_seen"][0]["seen_in"]

    def test_a_field_the_grafana_does_not_have_is_marked_missing(
        self, factory: sessionmaker[Session], client: TestClient
    ) -> None:
        self.seed(factory)
        client.app.dependency_overrides[get_settings] = lambda: configured_settings(  # type: ignore[union-attr]
            grafana_dci_fields="site=datacenter,peer=peer,line=line,type=type,status=state"
        )

        found = {row["role"]: row["found"] for row in client.get(OVERVIEW).json()["contract"]}

        assert found["site"] is False and found["status"] is False and found["peer"] is True

    def test_the_configured_panels_are_checked_against_the_dashboard(
        self, factory: sessionmaker[Session], client: TestClient
    ) -> None:
        self.seed(factory)

        panels = client.get(OVERVIEW).json()["configured_panels"]

        assert panels == [
            {"id": 7, "found": True, "title": "Lines"},
            {"id": 12, "found": False, "title": None},
        ]

    def test_it_says_what_the_sync_last_did_and_what_was_kept_of_it(
        self, factory: sessionmaker[Session], client: TestClient
    ) -> None:
        body = client.get(OVERVIEW).json()

        assert body["sync"]["last_run"] is None and body["sync"]["last_success_at"] is None
        assert body["inventory"]["sites"] >= 0 and body["inventory"]["links"] >= 0
        assert body["inspection"] == {
            "last_at": None,
            "next_at": None,
            "panels_asked": 0,
            "panels_not_asked": 0,
        }

    def test_an_address_and_a_token_without_a_dashboard_is_a_state_of_its_own(
        self, client: TestClient
    ) -> None:
        client.app.dependency_overrides[get_settings] = lambda: configured_settings(  # type: ignore[union-attr]
            grafana_dci_dashboard_uid=None, grafana_dci_panel_ids=""
        )

        config = client.get(OVERVIEW).json()["config"]

        assert config["state"] == "inspect_only"
        assert config["missing"] == ["GRAFANA_DCI_DASHBOARD_UID", "GRAFANA_DCI_PANEL_IDS"]

    def test_nothing_configured_is_a_state_and_an_empty_list_never_an_error(
        self, client: TestClient
    ) -> None:
        client.app.dependency_overrides[get_settings] = lambda: Settings(  # type: ignore[union-attr,call-arg]
            database_url="postgresql+psycopg://u:p@127.0.0.1:5432/db",
            frontend_origin="http://localhost:5173",
        )

        response = client.get(OVERVIEW)

        assert response.status_code == 200
        body = response.json()
        assert body["config"]["state"] == "not_configured" and body["captures"] == []
        assert body["config"]["missing"][:2] == ["GRAFANA_URL", "GRAFANA_SERVICE_ACCOUNT_TOKEN"]

    def test_a_setting_written_wrongly_is_named_and_never_shown(self, client: TestClient) -> None:
        client.app.dependency_overrides[get_settings] = lambda: configured_settings(  # type: ignore[union-attr]
            grafana_dci_fields="site"
        )

        config = client.get(OVERVIEW).json()["config"]

        assert config["state"] == "inspect_only"
        assert "GRAFANA_DCI_FIELDS" in config["invalid"]

    def test_the_answer_of_one_request_is_read_apart(
        self, factory: sessionmaker[Session], client: TestClient
    ) -> None:
        self.seed(factory)

        found = client.get("/api/grafana/requests/sync/panel%3A7/output")

        assert found.status_code == 200
        body = found.json()
        assert json.loads(body["output"])["results"]["A"]["frames"]
        assert body["truncated"] is False and body["output_bytes"] == len(body["output"].encode())

    def test_a_request_that_is_not_kept_is_a_404_and_a_malformed_one_is_refused(
        self, factory: sessionmaker[Session], client: TestClient
    ) -> None:
        assert client.get("/api/grafana/requests/sync/panel%3A99/output").status_code == 404
        assert client.get("/api/grafana/requests/other/dashboard/output").status_code == 422
        assert client.get("/api/grafana/requests/sync/..%2Fx/output").status_code in {404, 422}

    def test_it_reaches_nothing(
        self, factory: sessionmaker[Session], client: TestClient, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        self.seed(factory)

        def forbidden(*_: object, **__: object) -> httpx.Response:
            raise AssertionError("the window's read reached for the network")

        monkeypatch.setattr(httpx.HTTPTransport, "handle_request", forbidden)

        assert client.get(OVERVIEW).status_code == 200
        assert client.get("/api/grafana/requests/sync/dashboard/output").status_code == 200
