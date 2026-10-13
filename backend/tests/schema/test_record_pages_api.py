"""Paging through the table of an answer: what the endpoint returns, and what it refuses.

The page is never asked for by what it contains. The request names an answer and the evidence that
listed the records; the query is the one stored with that evidence, run again at another offset.
So the tests are about the seam: a stored listing pages in order and without repeats, the total is
the population's now, and everything that is not such a listing is the same 404.
"""

from __future__ import annotations

from collections.abc import Iterator
from datetime import timedelta

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import Engine, text
from sqlalchemy.orm import Session, sessionmaker

from app.api.deps import get_db
from app.main import create_app
from app.models.servicenow import Incident
from app.services.assistant import conversations
from app.services.assistant.evidence import EvidencePackage
from app.services.assistant.plans import (
    PlanFilters,
    StructuredOperation,
    StructuredRequest,
    TimeRange,
)
from app.services.assistant.structured_queries import StructuredFact, execute
from tests.schema.search.conftest import NOW

pytestmark = pytest.mark.integration

PAGE_PATH = "/api/ai/sessions/{conversation}/messages/{message}/sources/{evidence}/rows"


@pytest.fixture
def factory(schema_engine: Engine) -> Iterator[sessionmaker[Session]]:
    maker = sessionmaker(bind=schema_engine, expire_on_commit=False)

    def clean() -> None:
        with maker() as session:
            session.execute(text("DELETE FROM ai_conversations"))
            session.execute(text("DELETE FROM incident"))
            session.commit()

    clean()
    yield maker
    clean()


@pytest.fixture
def client(factory: sessionmaker[Session]) -> Iterator[TestClient]:
    app: FastAPI = create_app()

    def _session() -> Iterator[Session]:
        with factory() as session:
            yield session

    app.dependency_overrides[get_db] = _session
    yield TestClient(app)
    app.dependency_overrides.clear()


def _incidents(factory: sessionmaker[Session], total: int) -> None:
    """``total`` incidents, one minute apart, the highest number the newest."""
    with factory() as session:
        for index in range(total):
            opened = NOW - timedelta(minutes=total - index)
            session.add(
                Incident(
                    sys_id=f"{index:032d}",
                    number=f"INC{index:07d}",
                    short_description=f"d{index}",
                    sys_updated_on=opened,
                    sys_created_on=opened,
                    opened_at=opened,
                    state=1 if index % 2 == 0 else 6,
                )
            )
        session.commit()


def _answer(
    factory: sessionmaker[Session], *, evidence_ids: tuple[str, ...] = ("Q1",)
) -> tuple[int, int]:
    """A stored answer that cited a listing of every incident, as the live turn stores it."""
    with factory() as session:
        fact = execute(
            session,
            StructuredRequest(
                operation=StructuredOperation.LIST_RECORDS, table="incident", limit=10, offset=0
            ),
            filters=PlanFilters(),
            time_range=None,
        )
        counted = execute(
            session,
            StructuredRequest(operation=StructuredOperation.COUNT_RECORDS, table="incident"),
            filters=PlanFilters(),
            time_range=None,
            evidence_id="Q2",
        )
        package = EvidencePackage()
        package.facts.extend([fact, counted])
        conversation = conversations.ensure(session, None, "אילו טיקטים?")
        conversations.append_turn(
            session,
            conversation.id,
            question="אילו טיקטים?",
            answer="נמצאו טיקטים:",
            route="structured",
            status="answered",
            package=package,
            cited=list(evidence_ids),
            model_id=None,
            latency_ms=1,
            insufficient_evidence=False,
            timings={},
        )
        message_id = conversations.last_assistant_message_id(session, conversation.id)
        session.commit()
        return conversation.id, message_id


def _page(client: TestClient, ids: tuple[int, int], offset: int, evidence: str = "Q1"):
    return client.get(
        PAGE_PATH.format(conversation=ids[0], message=ids[1], evidence=evidence),
        params={"offset": offset},
    )


class TestPagingAStoredListing:
    def test_the_first_page_is_the_ten_newest(
        self, client: TestClient, factory: sessionmaker[Session]
    ) -> None:
        _incidents(factory, 25)
        ids = _answer(factory)

        body = _page(client, ids, 0).json()

        assert body["total"] == 25
        assert body["page_size"] == 10
        assert body["offset"] == 0
        assert [row["number"] for row in body["rows"]] == [f"INC{n:07d}" for n in range(24, 14, -1)]

    def test_the_next_pages_continue_without_a_repeat_or_a_gap(
        self, client: TestClient, factory: sessionmaker[Session]
    ) -> None:
        _incidents(factory, 25)
        ids = _answer(factory)

        seen = [
            row["number"]
            for offset in (0, 10, 20)
            for row in _page(client, ids, offset).json()["rows"]
        ]

        assert seen == [f"INC{n:07d}" for n in range(24, -1, -1)]

    def test_the_last_page_is_short_and_a_page_past_the_end_is_empty(
        self, client: TestClient, factory: sessionmaker[Session]
    ) -> None:
        _incidents(factory, 25)
        ids = _answer(factory)

        assert len(_page(client, ids, 20).json()["rows"]) == 5
        beyond = _page(client, ids, 30)
        assert beyond.status_code == 200
        assert beyond.json()["rows"] == []
        assert beyond.json()["total"] == 25

    def test_every_row_carries_its_status_in_the_dashboards_words(
        self, client: TestClient, factory: sessionmaker[Session]
    ) -> None:
        _incidents(factory, 3)
        ids = _answer(factory)

        rows = _page(client, ids, 0).json()["rows"]

        assert {(row["state"], row["state_label"]) for row in rows} == {(1, "חדש"), (6, "נפתר")}

    def test_the_total_is_the_population_now(
        self, client: TestClient, factory: sessionmaker[Session]
    ) -> None:
        _incidents(factory, 12)
        ids = _answer(factory)
        with factory() as session:
            session.add(
                Incident(
                    sys_id="f" * 32,
                    number="INC9999999",
                    short_description="late",
                    sys_updated_on=NOW,
                    sys_created_on=NOW,
                    opened_at=NOW,
                    state=1,
                )
            )
            session.commit()

        assert _page(client, ids, 0).json()["total"] == 13

    def test_the_window_stored_with_the_listing_still_applies(
        self, client: TestClient, factory: sessionmaker[Session]
    ) -> None:
        _incidents(factory, 25)
        window = TimeRange(NOW - timedelta(minutes=5), NOW, label="7 הימים האחרונים")
        with factory() as session:
            fact = execute(
                session,
                StructuredRequest(
                    operation=StructuredOperation.LIST_RECORDS,
                    table="incident",
                    limit=10,
                    offset=0,
                ),
                filters=PlanFilters(),
                time_range=window,
            )
            package = EvidencePackage()
            package.facts.append(fact)
            conversation = conversations.ensure(session, None, "אילו טיקטים בשבוע האחרון?")
            conversations.append_turn(
                session,
                conversation.id,
                question="אילו טיקטים בשבוע האחרון?",
                answer="נמצאו טיקטים:",
                route="structured",
                status="answered",
                package=package,
                cited=["Q1"],
                model_id=None,
                latency_ms=1,
                insufficient_evidence=False,
                timings={},
            )
            message_id = conversations.last_assistant_message_id(session, conversation.id)
            ids = (conversation.id, message_id)
            session.commit()

        body = _page(client, ids, 0).json()

        assert body["total"] == 5
        assert len(body["rows"]) == 5


class TestReopeningAnOlderAnswer:
    def test_rows_stored_before_the_status_column_get_the_dashboards_word(
        self, client: TestClient, factory: sessionmaker[Session]
    ) -> None:
        """The word is read from the ladder when the answer is read, not stored beside the row."""
        with factory() as session:
            conversation = conversations.ensure(session, None, "אילו טיקטים?")
            package = EvidencePackage()
            package.facts.append(
                StructuredFact(
                    evidence_id="Q1",
                    operation=StructuredOperation.LIST_RECORDS,
                    table="incident",
                    value=[
                        {"number": "INC0000001", "state": 1},
                        {"number": "INC0000002", "state": 6},
                        {"number": "INC0000003", "state": 99},
                        {"number": "INC0000004", "state": 7, "state_label": "כבר כתוב"},
                    ],
                    unit="records",
                    contributing_count=4,
                )
            )
            conversations.append_turn(
                session,
                conversation.id,
                question="אילו טיקטים?",
                answer="נמצאו 4 טיקטים:",
                route="structured",
                status="answered",
                package=package,
                cited=["Q1"],
                model_id=None,
                latency_ms=1,
                insufficient_evidence=False,
                timings={},
            )
            conversation_id = conversation.id
            session.commit()

        body = client.get(f"/api/ai/conversations/{conversation_id}").json()

        rows = body["messages"][-1]["sources"][0]["value"]
        assert [(row["state"], row["state_label"]) for row in rows] == [
            (1, "חדש"),
            (6, "נפתר"),
            (99, None),
            (7, "כבר כתוב"),
        ]


class TestWhatIsRefused:
    def test_evidence_that_is_not_a_listing_is_not_found(
        self, client: TestClient, factory: sessionmaker[Session]
    ) -> None:
        _incidents(factory, 12)
        ids = _answer(factory)

        assert _page(client, ids, 0, evidence="Q2").status_code == 404

    def test_evidence_the_answer_never_had_is_not_found(
        self, client: TestClient, factory: sessionmaker[Session]
    ) -> None:
        _incidents(factory, 12)
        ids = _answer(factory)

        assert _page(client, ids, 0, evidence="Q9").status_code == 404

    def test_an_answer_of_another_conversation_is_not_found(
        self, client: TestClient, factory: sessionmaker[Session]
    ) -> None:
        _incidents(factory, 12)
        conversation, message = _answer(factory)

        assert _page(client, (conversation + 1, message), 0).status_code == 404

    def test_a_hidden_conversation_is_not_found(
        self, client: TestClient, factory: sessionmaker[Session]
    ) -> None:
        _incidents(factory, 12)
        ids = _answer(factory)
        assert client.delete(f"/api/ai/sessions/{ids[0]}").status_code == 204

        assert _page(client, ids, 0).status_code == 404

    @pytest.mark.parametrize("offset", [-1, 100_001])
    def test_an_offset_outside_the_bounds_is_rejected(
        self, client: TestClient, factory: sessionmaker[Session], offset: int
    ) -> None:
        _incidents(factory, 12)
        ids = _answer(factory)

        assert _page(client, ids, offset).status_code == 422
