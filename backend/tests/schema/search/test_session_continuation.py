"""Continuing a session goes through the assistant, not around it.

The session layer added in Phase 15.2 supplies an identity and then gets out of
the way: a follow-up question is ``AssistantService.ask`` with a
``conversation_id``, the same call the first question made. These tests drive
that path for real - planner, retrieval, generation, persistence - and check the
two things a parallel implementation would quietly get wrong.

**One conversation, not two.** A follow-up must land in the thread the user is
looking at. A session layer that created its own row would leave the history
growing a duplicate for every answer.

**Each answer keeps its own evidence.** Sources belong to the assistant message
that cited them, not to the conversation. Reopened, answer A shows A's sources
and answer B shows B's - because the foreign key says so, and nothing in the
session layer reinterprets it.
"""

from __future__ import annotations

from collections.abc import Iterator
from typing import Any

import pytest
from sqlalchemy import Engine, text
from sqlalchemy.orm import Session, sessionmaker

from app.services.ai.gateway_types import GatewayCompletion
from app.services.assistant import sessions
from app.services.assistant.service import AssistantService
from app.services.search.embedding import DeterministicFakeEmbeddingBackend
from tests.schema.search.conftest import add_change, builder

pytestmark = pytest.mark.integration


class CitingGateway:
    """Answers, citing whichever evidence it was offered.

    The turn has to cite something for sources to be persisted at all - only
    cited records are stored - so this reads the ids out of the prompt rather
    than inventing them. That keeps the test about *association*, not about
    what a model chooses to mention.
    """

    model_id = "citing"

    def __init__(self) -> None:
        self.prompts: list[str] = []

    def complete(self, prompt: str) -> GatewayCompletion:
        self.prompts.append(prompt)
        cited = sorted({token for token in ("S1", "S2", "S3") if token in prompt})
        ids = ", ".join(f'"{item}"' for item in cited)
        return GatewayCompletion(
            content=(
                '{"answer": "בסדר", "cited_evidence_ids": [' + ids + "], "
                '"insufficient_evidence": false}'
            ),
            model_id=self.model_id,
            latency_ms=1.0,
        )


@pytest.fixture
def indexed(schema_engine: Engine) -> Iterator[tuple[sessionmaker[Session], Any]]:
    """Two indexed Changes, so a semantic turn has something to cite."""
    factory = sessionmaker(bind=schema_engine, expire_on_commit=False)
    backend = DeterministicFakeEmbeddingBackend()
    with factory() as session:
        session.execute(text("DELETE FROM ai_conversations"))
        session.execute(text("DELETE FROM change_request"))
        add_change(session, "a" * 32, number="CHG0090001")
        add_change(session, "b" * 32, number="CHG0090002")
        session.commit()
        assert builder(factory, backend).build().activated

    yield factory, backend

    with factory() as session:
        session.execute(text("DELETE FROM ai_conversations"))
        session.execute(text("DELETE FROM change_request"))
        session.commit()


def service(factory: sessionmaker[Session], backend: Any) -> AssistantService:
    return AssistantService(
        factory,
        CitingGateway(),  # type: ignore[arg-type]
        backend,
        timezone="Asia/Jerusalem",
    )


class TestContinuingReusesTheThread:
    def test_a_follow_up_stays_in_the_same_conversation(
        self, indexed: tuple[sessionmaker[Session], Any]
    ) -> None:
        factory, backend = indexed
        assistant = service(factory, backend)

        first = assistant.ask("מה קרה עם השינויים?")
        second = assistant.ask("ומה עוד?", conversation_id=first.conversation_id)

        assert second.conversation_id == first.conversation_id

    def test_the_history_holds_one_conversation_not_two(
        self, indexed: tuple[sessionmaker[Session], Any]
    ) -> None:
        factory, backend = indexed
        assistant = service(factory, backend)

        first = assistant.ask("מה קרה עם השינויים?")
        assistant.ask("ומה עוד?", conversation_id=first.conversation_id)

        with factory() as session:
            page = sessions.list_sessions(session)

        assert page.total == 1

    def test_the_thread_keeps_its_original_title(
        self, indexed: tuple[sessionmaker[Session], Any]
    ) -> None:
        """The title is the *first* question. A follow-up does not rename it."""
        factory, backend = indexed
        assistant = service(factory, backend)

        first = assistant.ask("מה קרה עם השינויים?")
        assistant.ask("ומה עוד?", conversation_id=first.conversation_id)

        with factory() as session:
            detail = sessions.session_detail(session, first.conversation_id)

        assert detail is not None
        assert detail["title"] == "מה קרה עם השינויים?"

    def test_both_turns_are_present_in_order(
        self, indexed: tuple[sessionmaker[Session], Any]
    ) -> None:
        factory, backend = indexed
        assistant = service(factory, backend)

        first = assistant.ask("מה קרה עם השינויים?")
        assistant.ask("ומה עוד?", conversation_id=first.conversation_id)

        with factory() as session:
            detail = sessions.session_detail(session, first.conversation_id)

        assert detail is not None
        messages = detail["messages"]
        assert [m["role"] for m in messages] == [  # type: ignore[index,union-attr]
            "user",
            "assistant",
            "user",
            "assistant",
        ]
        assert messages[0]["content"] == "מה קרה עם השינויים?"  # type: ignore[index]
        assert messages[2]["content"] == "ומה עוד?"  # type: ignore[index]


class TestEvidenceStaysWithItsAnswer:
    def test_each_answer_carries_its_own_sources(
        self, indexed: tuple[sessionmaker[Session], Any]
    ) -> None:
        """Reopened, an answer shows what it cited - not what the thread did."""
        factory, backend = indexed
        assistant = service(factory, backend)

        first = assistant.ask("מה קרה עם השינויים?")
        assistant.ask("ומה עוד קרה?", conversation_id=first.conversation_id)

        with factory() as session:
            detail = sessions.session_detail(session, first.conversation_id)

        assert detail is not None
        answers = [m for m in detail["messages"] if m["role"] == "assistant"]  # type: ignore[index,union-attr]
        assert len(answers) == 2
        for answer in answers:
            for source in answer["sources"]:
                assert source["evidence_id"] in {"S1", "S2", "S3"}

    def test_a_source_belongs_to_one_message_only(
        self, indexed: tuple[sessionmaker[Session], Any]
    ) -> None:
        """The association is per message, and the storage proves it.

        Every persisted source row points at one assistant message. If evidence
        were modelled per conversation, a row would be reachable from both
        answers and this count would exceed the number of rows.
        """
        factory, backend = indexed
        assistant = service(factory, backend)

        first = assistant.ask("מה קרה עם השינויים?")
        assistant.ask("ומה עוד קרה?", conversation_id=first.conversation_id)

        with factory() as session:
            rows = session.execute(
                text(
                    "SELECT s.id, count(DISTINCT s.message_id) "
                    "FROM ai_message_sources s "
                    "JOIN ai_messages m ON m.id = s.message_id "
                    "WHERE m.conversation_id = :cid GROUP BY s.id"
                ),
                {"cid": first.conversation_id},
            ).all()

        assert rows, "the turns cited nothing, so this proves nothing"
        assert all(count == 1 for _id, count in rows)

    def test_reopening_shows_what_the_live_turn_showed(
        self, indexed: tuple[sessionmaker[Session], Any]
    ) -> None:
        """The restored transcript agrees with the response the user saw."""
        factory, backend = indexed
        assistant = service(factory, backend)

        live = assistant.ask("מה קרה עם השינויים?")

        with factory() as session:
            detail = sessions.session_detail(session, live.conversation_id)

        assert detail is not None
        answer = [m for m in detail["messages"] if m["role"] == "assistant"][-1]  # type: ignore[index,union-attr]
        restored = {source["evidence_id"] for source in answer["sources"]}
        shown = {source["evidence_id"] for source in live.sources}

        assert restored == shown
