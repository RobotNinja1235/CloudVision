"""DCI behaviour that only shows across separate connections and real commits.

The `db` fixture wraps each test in one rolled-back transaction - one
connection, one snapshot. Those are exactly the conditions under which a
response straddling two publications, or a run record left `running`, cannot be
seen. These tests commit for real, read back from fresh connections, interleave
a writer between a reader's queries, and clean up after themselves.
"""

from __future__ import annotations

from collections.abc import Callable, Iterator
from contextlib import nullcontext
from datetime import UTC, datetime, timedelta
from typing import Any

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import Engine, text
from sqlalchemy.orm import Session, sessionmaker

from app.core.config import Settings, get_settings
from app.db.session import get_snapshot_db, open_snapshot_session
from app.services.dci import contract, identity, read
from app.services.dci import ingest as ingest_module
from app.services.dci.ingest import OUTCOME_PUBLISHED, DciIngestionService, IngestionOutcome
from app.services.dci.source import SourceInventory
from tests.services.dci.builders import NORTH, SOUTH, WEST, inventory, make_config, sparse_rows
from tests.services.dci.fakes import FakeGrafana, answering
from tests.services.dci.fakes import read as read_fake

pytestmark = pytest.mark.integration

NS = identity.pair_id(NORTH, SOUTH)

_WIPE = (
    "DELETE FROM dci_observations",
    "DELETE FROM dci_links",
    "DELETE FROM dci_sites",
    "DELETE FROM sync_state WHERE source_name = 'grafana'",
    "DELETE FROM sync_runs WHERE source_name = 'grafana'",
)


def _wipe(engine: Engine) -> None:
    with engine.begin() as connection:
        for statement in _WIPE:
            connection.execute(text(statement))


@pytest.fixture
def factory(schema_engine: Engine) -> Iterator[sessionmaker[Session]]:
    _wipe(schema_engine)
    try:
        yield sessionmaker(bind=schema_engine, expire_on_commit=False)
    finally:
        _wipe(schema_engine)


def service(
    factory: sessionmaker[Session], read_source: Callable[[], SourceInventory]
) -> DciIngestionService:
    return DciIngestionService(
        config=make_config(),
        read=read_source,
        sessions=factory,
        lock=lambda: nullcontext(True),
    )


def ingest(
    factory: sessionmaker[Session], rows: list[dict[str, Any]], queried_at: datetime
) -> IngestionOutcome:
    snapshot = inventory(rows, queried_at=queried_at)
    return service(factory, lambda: snapshot).run(trigger="test")


def fresh(engine: Engine, statement: str, **params: Any) -> list[tuple[Any, ...]]:
    """Read through a brand-new connection: only committed state is visible."""
    with engine.connect() as connection:
        return [tuple(row) for row in connection.execute(text(statement), params).all()]


def renamed_west() -> list[dict[str, Any]]:
    """The same inventory with one site renamed - new site key, new circuits."""

    def swap(value: str) -> str:
        return "west renamed" if value == WEST else value

    return [{**row, "dc": swap(row["dc"]), "peer": swap(row["peer"])} for row in sparse_rows()]


def snapshot_dependency(factory: sessionmaker[Session]) -> Callable[[], Iterator[Session]]:
    """`get_snapshot_db`, on the test database: the same options code, another engine."""

    def dependency() -> Iterator[Session]:
        session = open_snapshot_session(factory)
        try:
            yield session
        finally:
            session.close()

    return dependency


@pytest.fixture
def api(app: FastAPI, factory: sessionmaker[Session]) -> Iterator[TestClient]:
    app.dependency_overrides[get_snapshot_db] = snapshot_dependency(factory)
    app.dependency_overrides[get_settings] = lambda: Settings()
    with TestClient(app) as client:
        yield client
    app.dependency_overrides.clear()


class TestTheSnapshotSession:
    def test_it_is_repeatable_read_and_read_only_and_leaves_the_pool_clean(
        self, factory: sessionmaker[Session]
    ) -> None:
        session = open_snapshot_session(factory)
        try:
            assert session.execute(text("SHOW transaction_isolation")).scalar() == (
                "repeatable read"
            )
            assert session.execute(text("SHOW transaction_read_only")).scalar() == "on"
        finally:
            session.close()

        after = factory()
        try:
            assert after.execute(text("SHOW transaction_isolation")).scalar() == "read committed"
            assert after.execute(text("SHOW transaction_read_only")).scalar() == "off"
        finally:
            after.close()

    def test_it_cannot_write(self, factory: sessionmaker[Session]) -> None:
        session = open_snapshot_session(factory)
        try:
            with pytest.raises(Exception, match="read-only transaction"):
                session.execute(text("DELETE FROM dci_sites WHERE false"))
        finally:
            session.close()


class TestOneResponseOneSnapshot:
    """CV-19-002: a publication committing mid-response must not split it."""

    def test_the_topology_cannot_straddle_two_publications(
        self,
        api: TestClient,
        factory: sessionmaker[Session],
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        now = datetime.now(UTC)
        first = ingest(factory, sparse_rows(), now - timedelta(minutes=2))
        original = read._current_lines
        interleaved: list[IngestionOutcome] = []

        def publish_in_between(session: Session, **kwargs: Any) -> Any:
            if not interleaved:
                interleaved.append(ingest(factory, renamed_west(), now - timedelta(minutes=1)))
            return original(session, **kwargs)

        monkeypatch.setattr(read, "_current_lines", publish_in_between)
        body = api.get("/api/dci/topology").json()

        assert interleaved[0].outcome == OUTCOME_PUBLISHED  # it really committed
        sites = {site["key"] for site in body["sites"]}
        assert all({pair["site_a"], pair["site_b"]} <= sites for pair in body["pairs"])
        assert body["source"]["published_run_id"] == first.run_id

    def test_the_same_interleave_without_the_snapshot_does_split_it(
        self, factory: sessionmaker[Session], monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """The control: proves the test above can see the failure it guards."""
        now = datetime.now(UTC)
        ingest(factory, sparse_rows(), now - timedelta(minutes=2))
        original = read._current_lines
        interleaved: list[IngestionOutcome] = []

        def publish_in_between(session: Session, **kwargs: Any) -> Any:
            if not interleaved:
                interleaved.append(ingest(factory, renamed_west(), now - timedelta(minutes=1)))
            return original(session, **kwargs)

        monkeypatch.setattr(read, "_current_lines", publish_in_between)
        session = factory()  # READ COMMITTED: a new snapshot per statement
        try:
            result = read.topology(
                session, now=now, freshness_seconds=900, expected_site_count=4, configured=True
            )
        finally:
            session.close()

        sites = {site.key for site in result.sites}
        assert not all({pair.site_a, pair.site_b} <= sites for pair in result.pairs)

    def test_a_pair_detail_cannot_mix_two_publications(
        self,
        api: TestClient,
        factory: sessionmaker[Session],
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        now = datetime.now(UTC)
        first = ingest(factory, sparse_rows(), now - timedelta(minutes=2))
        original = read._last_changes
        interleaved: list[IngestionOutcome] = []

        def publish_in_between(session: Session, link_ids: list[int]) -> Any:
            if not interleaved:
                interleaved.append(
                    ingest(factory, sparse_rows(down={"D-1"}), now - timedelta(minutes=1))
                )
            return original(session, link_ids)

        monkeypatch.setattr(read, "_last_changes", publish_in_between)
        body = api.get(f"/api/dci/pairs/{NS}").json()

        assert interleaved[0].outcome == OUTCOME_PUBLISHED
        assert body["source"]["published_run_id"] == first.run_id
        d1 = next(line for line in body["lines"] if line["display_name"] == "D-1")
        # The line and its last change come from the same publication.
        assert (d1["state"], d1["last_change"]) == ("UP", None)


class TestEveryRunEnds:
    """CV-19-007, observed the way the status page observes it."""

    def run_row(self, engine: Engine, run_id: int | None) -> tuple[Any, ...]:
        [row] = fresh(
            engine,
            "SELECT status, finished_at IS NOT NULL, metadata->>'error_kind' "
            "FROM sync_runs WHERE id = :id",
            id=run_id,
        )
        return row

    def test_a_malformed_source_response(
        self, factory: sessionmaker[Session], schema_engine: Engine
    ) -> None:
        broken = FakeGrafana(
            query=answering({"schema": {"fields": ["dc"]}, "data": {"values": [None]}})
        )
        outcome = service(factory, lambda: read_fake(broken)).run(trigger="test")

        assert self.run_row(schema_engine, outcome.run_id) == (
            "failed",
            True,
            contract.ERROR_RESPONSE_MALFORMED,
        )

    def test_an_error_nobody_anticipated(
        self, factory: sessionmaker[Session], schema_engine: Engine
    ) -> None:
        def exploding() -> SourceInventory:
            raise RuntimeError("unanticipated")

        outcome = service(factory, exploding).run(trigger="test")

        assert self.run_row(schema_engine, outcome.run_id) == (
            "failed",
            True,
            contract.ERROR_INTERNAL,
        )

    def test_a_failure_inside_publication_publishes_nothing(
        self,
        factory: sessionmaker[Session],
        schema_engine: Engine,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        now = datetime.now(UTC)
        good = ingest(factory, sparse_rows(), now - timedelta(minutes=5))

        def failing_publish(*args: Any, **kwargs: Any) -> Any:
            raise ValueError("half-way through")

        monkeypatch.setattr(ingest_module, "publish", failing_publish)
        outcome = ingest(factory, sparse_rows(down={"D-1"}), now)

        assert self.run_row(schema_engine, outcome.run_id) == (
            "failed",
            True,
            contract.ERROR_INTERNAL,
        )
        assert fresh(
            schema_engine,
            "SELECT last_successful_run_id FROM sync_state WHERE source_name = 'grafana'",
        ) == [(good.run_id,)]

    def test_a_run_its_process_abandoned_is_closed_by_the_next_run(
        self, factory: sessionmaker[Session], schema_engine: Engine
    ) -> None:
        # A process that died mid-run left this behind, committed.
        with schema_engine.begin() as connection:
            orphan = connection.execute(
                text(
                    "INSERT INTO sync_runs (source_name, source_table, run_type, status) "
                    "VALUES ('grafana', 'dci', 'grafana_sync', 'running') RETURNING id"
                )
            ).scalar_one()

        outcome = ingest(factory, sparse_rows(), datetime.now(UTC))

        assert self.run_row(schema_engine, orphan) == ("failed", True, contract.ERROR_ABANDONED)
        assert self.run_row(schema_engine, outcome.run_id)[0] == "succeeded"
