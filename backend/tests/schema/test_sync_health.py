"""The page notice behind "the system is not synchronised" (the owner, 2026-11-07).

A system that stopped for a while and came back must say so, on every page, until the first round
after the gap has been read - and say where it will read from. The verdict is built from what is
stored (``sync_state`` and ``sync_runs``), never from the instance, so it is available exactly when
the instance or the scheduler is not. Real PostgreSQL; ServiceNow is never contacted.

What is pinned: a current mirror says nothing; a missed round is *delayed* and several are *out of
sync*, with how long, how many rounds and the position the catch-up reads from; one source behind is
enough; a failed run says why; the activity cycle counts; a deployment without ServiceNow has
nothing to be behind; and the first success after the gap clears it.
"""

from __future__ import annotations

from collections.abc import Iterator
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import Engine, text
from sqlalchemy.orm import Session, sessionmaker

from app.api.deps import get_db
from app.core.config import Settings, get_settings
from app.main import create_app
from app.models.sync import SyncRun
from app.services.activity_children.mapping import SOURCE_NAME as CHILDREN
from app.services.servicenow.models import LogicalDataset
from app.services.sync import audit, health

from .test_sync_status_api import TABLES, WEEKLY, record_cycle, seed

pytestmark = pytest.mark.integration

PATH = "/api/sync/health"
SOURCE_TABLES = {
    LogicalDataset.PROBLEMS: "problem",
    LogicalDataset.CHANGES: "change_request",
    LogicalDataset.INCIDENTS: "incident",
    LogicalDataset.REQUEST_ITEMS: "sc_req_item",
    LogicalDataset.SERVICES: "cmdb_ci_service",
    LogicalDataset.USER_GROUPS: "sys_user_group",
}


@pytest.fixture
def session_factory(schema_engine: Engine) -> Iterator[sessionmaker[Session]]:
    yield sessionmaker(bind=schema_engine, expire_on_commit=False)


@pytest.fixture(autouse=True)
def clean_tables(schema_engine: Engine) -> Iterator[None]:
    def wipe() -> None:
        with schema_engine.begin() as connection:
            connection.execute(text("DELETE FROM sync_state"))
            connection.execute(text("DELETE FROM sync_runs"))
            connection.execute(text("DELETE FROM servicenow_general_syncs"))

    wipe()
    yield
    wipe()


def verdict(session_factory: sessionmaker[Session]) -> health.SyncHealth:
    settings = Settings(servicenow_url="https://x.service-now.test")  # type: ignore[arg-type]
    with session_factory() as session:
        return health.build_sync_health(
            session,
            settings,
            now=datetime.now(tz=UTC),
            source_tables=SOURCE_TABLES,
            next_round_at=None,
        )


class TestACurrentMirrorSaysNothing:
    def test_every_table_a_few_minutes_old_is_ok(
        self, session_factory: sessionmaker[Session]
    ) -> None:
        seed(session_factory, lag=timedelta(minutes=5))

        found = verdict(session_factory)

        assert found.state == health.STATE_OK
        assert found.problems == []
        assert found.missed_rounds == 0
        assert found.behind_minutes is not None and found.behind_minutes < 10

    def test_a_round_that_is_a_little_late_is_still_ok(
        self, session_factory: sessionmaker[Session]
    ) -> None:
        seed(session_factory, lag=timedelta(minutes=75))

        assert verdict(session_factory).state == health.STATE_OK

    def test_the_service_catalogue_is_not_a_table_to_be_behind(
        self, session_factory: sessionmaker[Session]
    ) -> None:
        """2026-11-09: it is not read at all; its names come with the records."""
        seed(session_factory, lag=timedelta(minutes=5), tables=TABLES)
        seed(session_factory, lag=timedelta(days=30), tables=("cmdb_ci_service",))

        found = verdict(session_factory)

        assert found.state == health.STATE_OK
        assert found.problems == []
        assert found.missed_rounds == 0

    def test_the_group_names_are_not_a_table_to_be_behind(
        self, session_factory: sessionmaker[Session]
    ) -> None:
        seed(session_factory, lag=timedelta(minutes=5))
        seed(session_factory, lag=timedelta(days=30), tables=("sys_user_group",))

        assert verdict(session_factory).state == health.STATE_OK


class TestTheFirstSyncIsALook:
    """2026-11-19: rebuilding the demonstration database showed the page saying "the first sync
    is not complete" for the hour between the general sync and the first hourly round. A table
    the general sync handed over has been looked at, up to the position it was handed over at."""

    HOST = "dev.service-now.test"

    def first_sync(
        self,
        session_factory: sessionmaker[Session],
        *,
        ago: timedelta,
        states: dict[str, str] | None = None,
    ) -> datetime:
        moment = datetime.now(tz=UTC) - ago
        states = states or {table: "handed_over" for table in TABLES}
        with session_factory() as session:
            run_id = session.execute(
                text(
                    "INSERT INTO servicenow_general_syncs "
                    "(source_instance, status, months, window_from, anchor_at, handover_at) "
                    "VALUES (:i, 'succeeded', 12, :f, :a, :a) RETURNING id"
                ),
                {"i": self.HOST, "f": moment - timedelta(days=365), "a": moment},
            ).scalar_one()
            for table, state in states.items():
                session.execute(
                    text(
                        "INSERT INTO servicenow_general_sync_tables "
                        "(run_id, source_table, family, status, date_field) "
                        "VALUES (:r, :t, 'mirror', :s, 'sys_created_on')"
                    ),
                    {"r": run_id, "t": table, "s": state},
                )
            session.commit()
        return moment

    def test_tables_handed_over_five_minutes_ago_are_current_not_never_synced(
        self, session_factory: sessionmaker[Session]
    ) -> None:
        moment = self.first_sync(session_factory, ago=timedelta(minutes=5))

        found = verdict(session_factory)

        assert found.state == health.STATE_OK
        assert found.problems == []
        assert found.last_success_at == moment

    def test_a_first_sync_that_was_never_followed_by_a_round_is_behind_in_time(
        self, session_factory: sessionmaker[Session]
    ) -> None:
        self.first_sync(session_factory, ago=timedelta(hours=5))

        found = verdict(session_factory)

        assert found.state == health.STATE_OUT_OF_SYNC
        assert found.missed_rounds == 4
        assert {p.source for p in found.problems} == set(TABLES)

    def test_a_table_the_first_sync_did_not_hand_over_is_still_never_synced(
        self, session_factory: sessionmaker[Session]
    ) -> None:
        states = {table: "handed_over" for table in TABLES}
        states["incident"] = "failed"
        self.first_sync(session_factory, ago=timedelta(minutes=5), states=states)

        found = verdict(session_factory)

        assert found.state == health.STATE_NEVER
        assert [p.source for p in found.problems] == ["incident"]
        assert found.problems[0].freshness == "never_synced"

    def test_an_hourly_success_newer_than_the_hand_over_is_the_one_that_counts(
        self, session_factory: sessionmaker[Session]
    ) -> None:
        self.first_sync(session_factory, ago=timedelta(hours=5))
        newer = seed(session_factory, lag=timedelta(minutes=5))

        found = verdict(session_factory)

        assert found.state == health.STATE_OK
        assert found.last_success_at == newer


class TestAnOutageIsSaidAndMeasured:
    def test_a_missed_round_is_delayed_and_counts_one(
        self, session_factory: sessionmaker[Session]
    ) -> None:
        moment = seed(session_factory, lag=timedelta(minutes=100))

        found = verdict(session_factory)

        assert found.state == health.STATE_DELAYED
        assert found.missed_rounds == 1
        assert found.last_success_at == moment
        assert {p.source for p in found.problems} == set(TABLES)
        assert all(p.freshness == "delayed" for p in found.problems)

    def test_hours_without_a_round_are_out_of_sync_and_say_where_the_catch_up_reads_from(
        self, session_factory: sessionmaker[Session]
    ) -> None:
        moment = seed(session_factory, lag=timedelta(hours=5))

        found = verdict(session_factory)

        assert found.state == health.STATE_OUT_OF_SYNC
        assert found.missed_rounds == 4
        assert found.behind_minutes is not None and found.behind_minutes >= 300
        # The next read starts from the stored position - not from an hour back from now.
        assert found.resumes_from == moment

    def test_one_source_behind_is_enough_and_is_the_one_named(
        self, session_factory: sessionmaker[Session]
    ) -> None:
        seed(
            session_factory,
            lag=timedelta(minutes=5),
            tables=tuple(t for t in (*TABLES, *WEEKLY) if t != "incident"),
        )
        behind = seed(session_factory, lag=timedelta(hours=4), tables=("incident",))

        found = verdict(session_factory)

        assert found.state == health.STATE_OUT_OF_SYNC
        assert [p.source for p in found.problems] == ["incident"]
        assert found.last_success_at == behind  # current only as far as the weakest source

    def test_a_failed_run_says_why(self, session_factory: sessionmaker[Session]) -> None:
        seed(session_factory, lag=timedelta(hours=4))
        record_cycle(
            session_factory,
            status=audit.STATUS_FAILED,
            source_table="incident",
            error="ServiceNow answered 503",
        )

        found = verdict(session_factory)

        incident = next(p for p in found.problems if p.source == "incident")
        assert incident.last_status == "failed"
        assert incident.last_error == "ServiceNow answered 503"

    def test_a_system_that_never_synchronised_is_said_so(
        self, session_factory: sessionmaker[Session]
    ) -> None:
        found = verdict(session_factory)

        assert found.state == health.STATE_NEVER
        assert found.last_success_at is None and found.resumes_from is None
        assert {p.freshness for p in found.problems} == {"never_synced"}


class TestTheFirstSuccessAfterTheGapClearsIt:
    def test_a_round_that_completes_makes_the_notice_go(
        self, session_factory: sessionmaker[Session]
    ) -> None:
        seed(session_factory, lag=timedelta(hours=5))
        assert verdict(session_factory).state == health.STATE_OUT_OF_SYNC

        seed(session_factory, lag=timedelta(minutes=2))  # the catch-up round, completed

        found = verdict(session_factory)
        assert found.state == health.STATE_OK and found.problems == []


class TestTheActivityCycleCounts:
    def add_cycle(self, session_factory: sessionmaker[Session], *, lag: timedelta) -> None:
        moment = datetime.now(tz=UTC) - lag
        with session_factory() as session, session.begin():
            session.add(
                SyncRun(
                    source_name=CHILDREN,
                    run_type="activity_children_sync",
                    status="succeeded",
                    started_at=moment,
                    finished_at=moment,
                )
            )

    def test_a_cycle_that_stopped_makes_the_system_out_of_sync_though_the_mirror_is_current(
        self, session_factory: sessionmaker[Session]
    ) -> None:
        seed(session_factory, lag=timedelta(minutes=5))
        self.add_cycle(session_factory, lag=timedelta(hours=4))

        found = verdict(session_factory)

        assert found.state == health.STATE_OUT_OF_SYNC
        assert [p.source for p in found.problems] == [health.SOURCE_ACTIVITY_CYCLE]

    def test_a_cycle_that_completes_every_hour_is_ok_whatever_it_skipped(
        self, session_factory: sessionmaker[Session]
    ) -> None:
        """A dependent read that waited on purpose is not a fault: the cycle still completes."""
        seed(session_factory, lag=timedelta(minutes=5))
        self.add_cycle(session_factory, lag=timedelta(minutes=20))

        assert verdict(session_factory).state == health.STATE_OK


@pytest.fixture
def make_client(session_factory: sessionmaker[Session]) -> Iterator[Any]:
    """A client for the app with these settings; the overrides are cleared when the test ends."""
    apps = []

    def build(settings: Settings) -> TestClient:
        app = create_app()
        app.dependency_overrides[get_settings] = lambda: settings

        def _session() -> Iterator[Session]:
            with session_factory() as session:
                yield session

        app.dependency_overrides[get_db] = _session
        apps.append(app)
        return TestClient(app)

    yield build
    for app in apps:
        app.dependency_overrides.clear()


def settings_of(*, configured: bool) -> Settings:
    values: dict[str, Any] = {
        "database_url": "postgresql+psycopg://u:p@127.0.0.1:5432/db",
        "frontend_origin": "http://localhost:5173",
    }
    if configured:
        values |= {
            "servicenow_url": "https://x.service-now.test",
            "servicenow_username": "reader",
            "servicenow_password": "never-shown",
        }
    return Settings(**values)  # type: ignore[arg-type]


class TestTheEndpoint:
    def test_a_deployment_without_servicenow_has_nothing_to_be_behind(
        self, session_factory: sessionmaker[Session], make_client: Any
    ) -> None:
        seed(session_factory, lag=timedelta(hours=5))  # old rows do not make it behind

        body = make_client(settings_of(configured=False)).get(PATH).json()

        assert body["state"] == "not_configured"
        assert body["problems"] == []

    def test_it_answers_with_the_verdict_and_never_contacts_the_instance(
        self,
        session_factory: sessionmaker[Session],
        make_client: Any,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        from app.api.routes import sync as route

        stub = SimpleNamespace(
            tables={
                dataset: SimpleNamespace(internal_name=name)
                for dataset, name in SOURCE_TABLES.items()
            }
        )
        monkeypatch.setattr(route, "load_resolved_schema", lambda: stub)
        seed(session_factory, lag=timedelta(hours=5))

        response = make_client(settings_of(configured=True)).get(PATH)

        assert response.status_code == 200
        body = response.json()
        assert body["state"] == "out_of_sync"
        assert body["missed_rounds"] == 4
        assert body["interval_minutes"] == 60
        assert body["resumes_from"] is not None
        assert {item["source"] for item in body["problems"]} == set(TABLES)
        assert "never-shown" not in response.text and "service-now" not in response.text
