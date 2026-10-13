"""Whether a browser has CloudVision open, against real PostgreSQL and the real route."""

from __future__ import annotations

from collections.abc import Iterator
from datetime import UTC, datetime, timedelta

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import Engine, text
from sqlalchemy.orm import Session, sessionmaker

from app.api.deps import get_db
from app.main import create_app
from app.services import presence

pytestmark = pytest.mark.integration

NOW = datetime(2026, 10, 8, 12, 0, tzinfo=UTC)


@pytest.fixture
def session_factory(schema_engine: Engine) -> Iterator[sessionmaker[Session]]:
    with schema_engine.begin() as connection:
        connection.execute(text("DELETE FROM client_presence"))
    yield sessionmaker(bind=schema_engine, expire_on_commit=False)
    with schema_engine.begin() as connection:
        connection.execute(text("DELETE FROM client_presence"))


def seen(session_factory: sessionmaker[Session], at: datetime) -> None:
    with session_factory() as session:
        presence.touch(session, now=at)
        session.commit()


class TestWhoIsLooking:
    def test_nobody_has_been_seen_yet(self, session_factory: sessionmaker[Session]) -> None:
        assert presence.browser_open(session_factory, grace_seconds=180, now=NOW) is False

    def test_a_browser_seen_a_moment_ago_is_open(
        self, session_factory: sessionmaker[Session]
    ) -> None:
        seen(session_factory, NOW - timedelta(seconds=60))

        assert presence.browser_open(session_factory, grace_seconds=180, now=NOW) is True

    def test_it_is_still_open_at_the_edge_of_the_grace_and_closed_a_second_past_it(
        self, session_factory: sessionmaker[Session]
    ) -> None:
        seen(session_factory, NOW - timedelta(seconds=180))
        assert presence.browser_open(session_factory, grace_seconds=180, now=NOW) is True

        assert (
            presence.browser_open(
                session_factory, grace_seconds=180, now=NOW + timedelta(seconds=1)
            )
            is False
        )

    def test_seeing_it_again_is_one_row_that_moves_on(
        self, session_factory: sessionmaker[Session]
    ) -> None:
        seen(session_factory, NOW - timedelta(minutes=30))
        seen(session_factory, NOW)

        with session_factory() as session:
            rows = session.execute(text("SELECT count(*) FROM client_presence")).scalar_one()
            session.commit()
        assert rows == 1
        assert presence.browser_open(session_factory, grace_seconds=60, now=NOW) is True


class TestTheRoute:
    def client(self, session_factory: sessionmaker[Session]) -> TestClient:
        app = create_app()

        def db() -> Iterator[Session]:
            with session_factory() as session:
                yield session

        app.dependency_overrides[get_db] = db
        return TestClient(app)

    def test_a_post_says_a_browser_is_open_and_returns_nothing(
        self, session_factory: sessionmaker[Session]
    ) -> None:
        response = self.client(session_factory).post("/api/presence")

        assert response.status_code == 204 and response.content == b""
        assert presence.browser_open(session_factory, grace_seconds=60) is True

    def test_it_takes_nothing_from_the_browser(
        self, session_factory: sessionmaker[Session]
    ) -> None:
        response = self.client(session_factory).post("/api/presence", json={"user": "x", "t": 1})

        assert response.status_code == 204

    def test_it_is_a_post_only(self, session_factory: sessionmaker[Session]) -> None:
        assert self.client(session_factory).get("/api/presence").status_code == 405

    def test_it_never_reaches_servicenow(
        self, session_factory: sessionmaker[Session], monkeypatch: pytest.MonkeyPatch
    ) -> None:
        # The HTTP layer is refused any ServiceNow request; this would raise if one were made.
        from app.services.servicenow import client as sn

        def forbidden(*_a: object, **_k: object) -> None:
            raise AssertionError("a presence beat contacted ServiceNow")

        monkeypatch.setattr(sn.ServiceNowClient, "_get", forbidden)

        assert self.client(session_factory).post("/api/presence").status_code == 204
