"""The synchronisation status endpoint against real data.

The payload is assembled entirely from ``sync_state`` and ``sync_runs``, so
these run against real PostgreSQL. ServiceNow is never contacted - that is the
point: the endpoint has to stay answerable precisely when the source is down.
"""

from __future__ import annotations

from collections.abc import Iterator
from datetime import UTC, datetime, timedelta
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import Engine, text
from sqlalchemy.orm import Session, sessionmaker

from app.api.deps import get_db
from app.core.config import get_settings
from app.main import create_app
from app.services.sync import audit
from app.services.sync.servicenow_sync import RUN_TYPE_INCREMENTAL
from app.services.sync.watermark import set_watermark

pytestmark = pytest.mark.integration

STATUS_PATH = "/api/sync/servicenow/status"
#: Every table one synchronisation cycle covers.  joined in
#: Phase 15.3: the service catalogue is mirrored on the same cadence as the four
#: event tables, so the status endpoint reports its freshness too. A table
#: missing here would be one the endpoint claims is stale forever.
#: `sys_user_group` joined in Phase 17.1 on the same terms: it is synchronised
#: by the same cycle, so the endpoint reports its freshness too.
#: ``sys_user_group`` is not here since 2026-11-07: the registry does not read it (the names come
#: with the records), so the status does not list it; nor ``cmdb_ci_service`` since 2026-11-09 (its
#: names come with the records, its teams from a weekly read of ``kb_category``). ``WEEKLY`` is
#: empty: no mirror table has a weekly rhythm now, and the status code for one is kept (tested
#: with a table the registry would declare so).
TABLES = (
    "problem",
    "change_request",
    "incident",
    "sc_req_item",
)
WEEKLY: tuple[str, ...] = ()


@pytest.fixture
def session_factory(schema_engine: Engine) -> Iterator[sessionmaker[Session]]:
    yield sessionmaker(bind=schema_engine, expire_on_commit=False)


@pytest.fixture(autouse=True)
def clean_tables(schema_engine: Engine) -> Iterator[None]:
    def wipe() -> None:
        with schema_engine.begin() as connection:
            connection.execute(text("DELETE FROM sync_state"))
            connection.execute(text("DELETE FROM sync_runs"))

    wipe()
    yield
    wipe()


@pytest.fixture
def client(session_factory: sessionmaker[Session]) -> Iterator[TestClient]:
    app = create_app(get_settings())

    def override() -> Iterator[Session]:
        session = session_factory()
        try:
            yield session
        finally:
            session.close()

    app.dependency_overrides[get_db] = override
    with TestClient(app) as test_client:
        yield test_client
    app.dependency_overrides.clear()


def seed(
    session_factory: sessionmaker[Session],
    *,
    lag: timedelta = timedelta(minutes=5),
    tables: tuple[str, ...] = (*TABLES, *WEEKLY),
    runs: bool = True,
) -> datetime:
    """Leave the mirror as a cycle that finished ``lag`` ago would leave it.

    Two rows per table, because Phase 15.7 pulled apart two things that used to
    be one number. The watermark is a position in ServiceNow - the last source
    row committed. The succeeded run is when CloudVision last looked. Freshness
    is measured from the second, so a fixture writing only the first would be
    describing a mirror that had never synchronised at all, and every assertion
    about lag below would be measuring the wrong quantity.
    """
    moment = datetime.now(tz=UTC) - lag
    with session_factory() as session:
        for table in tables:
            set_watermark(session, source_table=table, watermark=moment)
            if not runs:
                continue
            run = audit.start_run(
                session,
                run_type=RUN_TYPE_INCREMENTAL,
                source_table=table,
                watermark_to=moment,
            )
            audit.finish_run(run, audit.STATUS_SUCCEEDED)
            # `audit` stamps the clock, and the clock says now. This fixture is
            # describing a cycle that finished in the past.
            run.started_at = moment
            run.finished_at = moment
        session.commit()
    return moment


def record_cycle(
    session_factory: sessionmaker[Session],
    *,
    status: str = audit.STATUS_SUCCEEDED,
    source_table: str | None = None,
    error: str | None = None,
) -> int:
    with session_factory() as session:
        run = audit.start_run(
            session,
            run_type=RUN_TYPE_INCREMENTAL,
            source_table=source_table,
            watermark_to=datetime.now(tz=UTC),
        )
        audit.update_run_counts(run, seen=7, inserted=2, updated=3, unchanged=2)
        audit.finish_run(run, status, error_summary=error)
        session.commit()
        return run.id


class TestPayload:
    def test_a_current_mirror_reports_every_table_fresh(
        self, client: TestClient, session_factory: sessionmaker[Session]
    ) -> None:
        seed(session_factory)

        payload = client.get(STATUS_PATH).json()

        assert payload["source"] == "servicenow"
        assert payload["overall"] == "ok"
        assert {table["source_table"] for table in payload["tables"]} == {*TABLES, *WEEKLY}
        assert all(table["freshness"] == "fresh" for table in payload["tables"])

    def test_lag_is_reported_per_table(
        self, client: TestClient, session_factory: sessionmaker[Session]
    ) -> None:
        seed(session_factory, lag=timedelta(minutes=10))

        payload = client.get(STATUS_PATH).json()

        for table in payload["tables"]:
            assert 590 <= table["lag_seconds"] <= 640

    def test_one_lagging_table_degrades_the_whole_source(
        self, client: TestClient, session_factory: sessionmaker[Session]
    ) -> None:
        # A reader looking at changes does not care that incidents are current.
        # The lagging table is seeded first: set_watermark never moves a
        # watermark backwards, which is the behaviour the sync relies on.
        seed(session_factory, lag=timedelta(minutes=120), tables=("change_request",))
        seed(
            session_factory,
            tables=("incident", "problem", "sc_req_item"),
        )

        payload = client.get(STATUS_PATH).json()

        assert payload["overall"] == "degraded"
        by_table = {table["source_table"]: table for table in payload["tables"]}
        assert by_table["change_request"]["freshness"] == "delayed"
        assert by_table["incident"]["freshness"] == "fresh"

    def test_a_badly_lagging_table_makes_the_source_stale(
        self, client: TestClient, session_factory: sessionmaker[Session]
    ) -> None:
        seed(session_factory, lag=timedelta(hours=4), tables=("incident",))
        seed(session_factory, tables=("change_request", "problem", "sc_req_item"))

        payload = client.get(STATUS_PATH).json()

        assert payload["overall"] == "stale"

    def test_a_table_that_was_never_imported_is_distinguishable(
        self, client: TestClient, session_factory: sessionmaker[Session]
    ) -> None:
        """It needs the historical import, not the scheduler."""
        seed(session_factory, tables=("change_request", "incident", "problem"))

        payload = client.get(STATUS_PATH).json()

        by_table = {table["source_table"]: table for table in payload["tables"]}
        assert by_table["sc_req_item"]["freshness"] == "never_synced"
        assert by_table["sc_req_item"]["last_successful_watermark"] is None
        assert by_table["sc_req_item"]["lag_seconds"] is None
        assert payload["overall"] == "stale"

    def test_a_quiet_dataset_is_not_a_stale_one(
        self, client: TestClient, session_factory: sessionmaker[Session]
    ) -> None:
        """The two readings the endpoint now carries, pulled apart.

        Phase 15.7 made the watermark a position in ServiceNow rather than the
        cycle's clock reading. A table nobody has touched for a week therefore
        has a week-old watermark however diligently it is synchronised, and
        measuring freshness from it would report a perfectly healthy mirror as
        stale and send an operator hunting a failure that is not there.
        """
        quiet = datetime.now(tz=UTC) - timedelta(days=7)
        seed(session_factory)
        with session_factory() as session:
            session.execute(
                text(
                    "UPDATE sync_state SET last_successful_watermark = :quiet "
                    "WHERE source_table = 'incident'"
                ),
                {"quiet": quiet},
            )
            session.commit()

        by_table = {
            table["source_table"]: table for table in client.get(STATUS_PATH).json()["tables"]
        }

        assert by_table["incident"]["freshness"] == "fresh"
        assert by_table["incident"]["last_successful_watermark"].startswith(
            quiet.strftime("%Y-%m-%d")
        )
        assert by_table["incident"]["lag_seconds"] < 3600

    def test_both_readings_are_published_not_just_the_verdict(
        self, client: TestClient, session_factory: sessionmaker[Session]
    ) -> None:
        """An operator needs to see which of the two a number came from."""
        seed(session_factory)

        table = client.get(STATUS_PATH).json()["tables"][0]

        assert table["last_successful_watermark"] is not None
        assert table["last_successful_sync_at"] is not None

    def test_the_configured_thresholds_are_reported_alongside_the_verdict(
        self, client: TestClient, session_factory: sessionmaker[Session]
    ) -> None:
        # Without them a reader cannot tell what "delayed" was measured against.
        seed(session_factory)
        settings = get_settings()

        payload = client.get(STATUS_PATH).json()

        assert payload["interval_minutes"] == settings.servicenow_sync_interval_minutes
        assert payload["overlap_seconds"] == settings.servicenow_sync_overlap_seconds
        assert payload["delayed_after_minutes"] == settings.servicenow_sync_delayed_after_minutes
        assert payload["stale_after_minutes"] == settings.servicenow_sync_stale_after_minutes


class TestTheServiceCatalogueIsNotRead:
    """2026-11-09: ``cmdb_ci_service`` is not read, so it is never behind - however old its last
    mirror row is."""

    def test_it_is_absent_from_the_list_and_cannot_make_the_source_stale(
        self, client: TestClient, session_factory: sessionmaker[Session]
    ) -> None:
        seed(session_factory)
        seed(session_factory, lag=timedelta(days=30), tables=("cmdb_ci_service",))

        payload = client.get(STATUS_PATH).json()

        assert "cmdb_ci_service" not in {table["source_table"] for table in payload["tables"]}
        assert payload["overall"] == "ok"


class TestATableTheRegistryDoesNotReadIsNotListed:
    """The group names come with the records (2026-11-07): nobody asks for the table, so it is
    never behind - however old its last mirror row is."""

    def test_it_is_absent_from_the_list_and_cannot_make_the_source_stale(
        self, client: TestClient, session_factory: sessionmaker[Session]
    ) -> None:
        seed(session_factory)
        seed(session_factory, lag=timedelta(days=30), tables=("sys_user_group",))

        payload = client.get(STATUS_PATH).json()

        assert "sys_user_group" not in {table["source_table"] for table in payload["tables"]}
        assert payload["overall"] == "ok"


class TestRunReporting:
    def test_the_last_cycle_is_summarised(
        self, client: TestClient, session_factory: sessionmaker[Session]
    ) -> None:
        seed(session_factory)
        run_id = record_cycle(session_factory)

        payload = client.get(STATUS_PATH).json()

        assert payload["last_cycle"]["run_id"] == run_id
        assert payload["last_cycle"]["status"] == "succeeded"
        assert payload["last_cycle"]["records_seen"] == 7

    def test_a_failure_surfaces_with_its_summary(
        self, client: TestClient, session_factory: sessionmaker[Session]
    ) -> None:
        seed(session_factory)
        record_cycle(
            session_factory,
            source_table="change_request",
            status=audit.STATUS_FAILED,
            error="the instance returned 503",
        )

        payload = client.get(STATUS_PATH).json()

        by_table = {table["source_table"]: table for table in payload["tables"]}
        assert by_table["change_request"]["last_run"]["status"] == "failed"
        assert by_table["change_request"]["last_run"]["error_summary"] == (
            "the instance returned 503"
        )

    def test_only_the_most_recent_run_per_table_is_shown(
        self, client: TestClient, session_factory: sessionmaker[Session]
    ) -> None:
        seed(session_factory)
        record_cycle(session_factory, source_table="incident", status=audit.STATUS_FAILED)
        latest = record_cycle(session_factory, source_table="incident")

        payload = client.get(STATUS_PATH).json()

        by_table = {table["source_table"]: table for table in payload["tables"]}
        assert by_table["incident"]["last_run"]["run_id"] == latest
        assert by_table["incident"]["last_run"]["status"] == "succeeded"

    def test_a_table_run_is_never_mistaken_for_the_cycle(
        self, client: TestClient, session_factory: sessionmaker[Session]
    ) -> None:
        seed(session_factory)
        record_cycle(session_factory, source_table="incident")

        payload = client.get(STATUS_PATH).json()

        assert payload["last_cycle"] is None

    def test_nothing_recorded_yet_is_not_an_error(
        self, client: TestClient, session_factory: sessionmaker[Session]
    ) -> None:
        """A mirror carrying watermarks but no run history still renders."""
        seed(session_factory, runs=False)

        response = client.get(STATUS_PATH)

        assert response.status_code == 200
        assert response.json()["last_cycle"] is None
        assert all(table["last_run"] is None for table in response.json()["tables"])


class TestIsolationFromTheSource:
    def test_the_endpoint_never_contacts_servicenow(
        self,
        client: TestClient,
        session_factory: sessionmaker[Session],
        monkeypatch: Any,
    ) -> None:
        """Otherwise it would be unavailable exactly when it is needed.

        The real network transport is broken, not ``httpx.Client``: the test
        client is itself an httpx client, so patching that would only break
        the request under test.
        """
        import httpx

        def explode(*_args: Any, **_kwargs: Any) -> None:
            raise AssertionError("the status endpoint must not open an HTTP connection")

        monkeypatch.setattr(httpx.HTTPTransport, "handle_request", explode)
        seed(session_factory)

        assert client.get(STATUS_PATH).status_code == 200
