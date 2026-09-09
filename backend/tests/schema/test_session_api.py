"""The session endpoints over HTTP: what they return, and what they refuse.

The service tests cover the lifecycle. These cover the seam a browser actually
talks to - status codes, pagination shape, and the two behaviours that are
easiest to get wrong at the boundary rather than in the query: a hidden
conversation must be a 404 and not an empty 200, and a rename must not be able
to store a name that renders as an empty row.
"""

from __future__ import annotations

from collections.abc import Iterator

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import Engine, text
from sqlalchemy.orm import Session, sessionmaker

from app.api.deps import get_db
from app.main import create_app
from app.services.assistant import conversations
from app.services.assistant.evidence import EvidencePackage

pytestmark = pytest.mark.integration

LIST_PATH = "/api/ai/sessions"
ONE_PATH = "/api/ai/sessions/{id}"


@pytest.fixture
def factory(schema_engine: Engine) -> Iterator[sessionmaker[Session]]:
    maker = sessionmaker(bind=schema_engine, expire_on_commit=False)
    with maker() as session:
        session.execute(text("DELETE FROM ai_conversations"))
        session.commit()
    yield maker
    with maker() as session:
        session.execute(text("DELETE FROM ai_conversations"))
        session.commit()


@pytest.fixture
def client(factory: sessionmaker[Session]) -> Iterator[TestClient]:
    app = create_app()

    def _session() -> Iterator[Session]:
        with factory() as session:
            yield session

    app.dependency_overrides[get_db] = _session
    yield TestClient(app)
    app.dependency_overrides.clear()


def start(factory: sessionmaker[Session], question: str) -> int:
    with factory() as session:
        conversation = conversations.ensure(session, None, question)
        conversation_id = conversation.id
        conversations.append_turn(
            session,
            conversation_id,
            question=question,
            answer="בסדר",
            route="semantic",
            status="answered",
            package=EvidencePackage(),
            cited=[],
            model_id="test",
            latency_ms=1,
            insufficient_evidence=False,
            timings={},
        )
        session.commit()
    return conversation_id


class TestListing:
    def test_an_empty_history_is_an_empty_list_not_an_error(self, client: TestClient) -> None:
        response = client.get(LIST_PATH)

        assert response.status_code == 200
        assert response.json() == {
            "sessions": [],
            "total": 0,
            "limit": 30,
            "offset": 0,
            "has_more": False,
        }

    def test_it_lists_persisted_conversations(
        self, client: TestClient, factory: sessionmaker[Session]
    ) -> None:
        start(factory, "שאלה ראשונה")
        start(factory, "שאלה שנייה")

        body = client.get(LIST_PATH).json()

        assert body["total"] == 2
        assert {item["title"] for item in body["sessions"]} == {"שאלה ראשונה", "שאלה שנייה"}

    def test_a_summary_carries_no_message_bodies(
        self, client: TestClient, factory: sessionmaker[Session]
    ) -> None:
        start(factory, "שאלה")

        summary = client.get(LIST_PATH).json()["sessions"][0]

        assert set(summary) == {
            "id",
            "title",
            "created_at",
            "updated_at",
            "last_message_at",
            "message_count",
        }

    def test_search_narrows_the_list(
        self, client: TestClient, factory: sessionmaker[Session]
    ) -> None:
        start(factory, "מה מצב שירות PostgreSQL")
        start(factory, "תקלות אצל לקוחות")

        body = client.get(LIST_PATH, params={"q": "שירות"}).json()

        assert body["total"] == 1
        assert body["sessions"][0]["title"] == "מה מצב שירות PostgreSQL"

    def test_pagination_is_reported(
        self, client: TestClient, factory: sessionmaker[Session]
    ) -> None:
        for index in range(3):
            start(factory, f"שאלה {index}")

        body = client.get(LIST_PATH, params={"limit": 2}).json()

        assert len(body["sessions"]) == 2
        assert body["total"] == 3
        assert body["has_more"] is True

    def test_an_out_of_range_limit_is_rejected(self, client: TestClient) -> None:
        """Bounded at the boundary, so the service never sees a scrape."""
        assert client.get(LIST_PATH, params={"limit": 5000}).status_code == 422
        assert client.get(LIST_PATH, params={"limit": 0}).status_code == 422
        assert client.get(LIST_PATH, params={"offset": -1}).status_code == 422


class TestReading:
    def test_it_returns_the_turns_in_order(
        self, client: TestClient, factory: sessionmaker[Session]
    ) -> None:
        conversation_id = start(factory, "מה קרה?")

        body = client.get(ONE_PATH.format(id=conversation_id)).json()

        assert body["id"] == conversation_id
        assert [message["role"] for message in body["messages"]] == ["user", "assistant"]
        assert body["messages"][0]["content"] == "מה קרה?"

    def test_an_unknown_session_is_a_404(self, client: TestClient) -> None:
        assert client.get(ONE_PATH.format(id=10_000_000)).status_code == 404

    def test_reading_twice_creates_nothing(
        self, client: TestClient, factory: sessionmaker[Session]
    ) -> None:
        """Reopening history is reading. It must not fork a copy."""
        conversation_id = start(factory, "שאלה")

        client.get(ONE_PATH.format(id=conversation_id))
        client.get(ONE_PATH.format(id=conversation_id))

        assert client.get(LIST_PATH).json()["total"] == 1


class TestRenaming:
    def test_it_changes_the_title(self, client: TestClient, factory: sessionmaker[Session]) -> None:
        conversation_id = start(factory, "שם ישן")

        response = client.patch(ONE_PATH.format(id=conversation_id), json={"title": "שם חדש"})

        assert response.status_code == 200
        assert response.json()["title"] == "שם חדש"
        assert client.get(LIST_PATH).json()["sessions"][0]["title"] == "שם חדש"

    def test_the_messages_are_untouched(
        self, client: TestClient, factory: sessionmaker[Session]
    ) -> None:
        conversation_id = start(factory, "מה קרה?")

        client.patch(ONE_PATH.format(id=conversation_id), json={"title": "שם אחר"})
        body = client.get(ONE_PATH.format(id=conversation_id)).json()

        assert body["messages"][0]["content"] == "מה קרה?"

    def test_a_blank_title_is_refused(
        self, client: TestClient, factory: sessionmaker[Session]
    ) -> None:
        """An empty name renders as a row nobody can identify."""
        conversation_id = start(factory, "שם")

        assert (
            client.patch(ONE_PATH.format(id=conversation_id), json={"title": ""}).status_code == 422
        )
        assert (
            client.patch(ONE_PATH.format(id=conversation_id), json={"title": "   "}).status_code
            == 422
        )

    def test_renaming_an_unknown_session_is_a_404(self, client: TestClient) -> None:
        assert client.patch(ONE_PATH.format(id=10_000_000), json={"title": "שם"}).status_code == 404


class TestDeleting:
    def test_it_answers_no_content(
        self, client: TestClient, factory: sessionmaker[Session]
    ) -> None:
        conversation_id = start(factory, "נמחקת")

        assert client.delete(ONE_PATH.format(id=conversation_id)).status_code == 204

    def test_a_deleted_session_leaves_the_list(
        self, client: TestClient, factory: sessionmaker[Session]
    ) -> None:
        kept = start(factory, "נשארת")
        removed = start(factory, "נמחקת")

        client.delete(ONE_PATH.format(id=removed))
        body = client.get(LIST_PATH).json()

        assert [item["id"] for item in body["sessions"]] == [kept]

    def test_a_deleted_session_is_a_404_and_not_an_empty_200(
        self, client: TestClient, factory: sessionmaker[Session]
    ) -> None:
        """The difference matters: an empty 200 reads as "no messages"."""
        removed = start(factory, "נמחקת")

        client.delete(ONE_PATH.format(id=removed))

        assert client.get(ONE_PATH.format(id=removed)).status_code == 404

    def test_deleting_twice_is_a_404(
        self, client: TestClient, factory: sessionmaker[Session]
    ) -> None:
        removed = start(factory, "נמחקת")

        assert client.delete(ONE_PATH.format(id=removed)).status_code == 204
        assert client.delete(ONE_PATH.format(id=removed)).status_code == 404

    def test_there_is_no_way_to_ask_for_deleted_sessions(
        self, client: TestClient, factory: sessionmaker[Session]
    ) -> None:
        """No include-deleted flag on an unauthenticated API.

        A parameter that reveals hidden conversations would make "deleted"
        mean "hidden from people who do not know the parameter".
        """
        removed = start(factory, "נמחקת")
        client.delete(ONE_PATH.format(id=removed))

        for params in ({"include_deleted": "true"}, {"deleted": "true"}, {"all": "true"}):
            body = client.get(LIST_PATH, params=params).json()
            assert body["total"] == 0, params


class TestTheSurface:
    def test_the_session_route_carries_exactly_these_verbs(self, client: TestClient) -> None:
        """No POST. A conversation is created by asking something, not by
        reserving an id - which is what keeps the history free of empty
        threads somebody opened and never used.
        """
        app: FastAPI = client.app  # type: ignore[assignment]
        paths = app.openapi()["paths"]

        assert set(paths[LIST_PATH]) == {"get"}
        assert set(paths["/api/ai/sessions/{conversation_id}"]) == {"get", "patch", "delete"}
