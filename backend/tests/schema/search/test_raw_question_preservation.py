"""The question the user typed is the question that gets embedded and asked.

The planner collapses whitespace so its matching is stable - a question typed
across two lines should route the same way as one typed on a single line. That
collapsed copy then became the semantic query *and* the question in the prompt,
so a multi-line Hebrew question reached the embedding model reflowed. Nothing
failed: the text was still readable and the answer still plausible, which is
exactly why it survived a review.

These tests run the production path and watch what actually leaves it. A
recording backend captures the string handed to the embedding service; a
recording gateway captures the prompt. Both are checked against the caller's
own bytes, not against a normalized copy of them - a test that compared against
`" ".join(question.split())` would agree with the defect.
"""

from __future__ import annotations

from collections.abc import Iterator
from typing import Any

import pytest
from sqlalchemy import Engine, text
from sqlalchemy.orm import Session, sessionmaker

from app.services.ai.gateway_types import GatewayCompletion
from app.services.assistant import planner
from app.services.assistant.plans import Route
from app.services.assistant.service import AssistantService
from app.services.search import retrieval
from app.services.search.embedding import DeterministicFakeEmbeddingBackend
from app.services.search.query_semantics import (
    RETRIEVAL_QUERY_INSTRUCTION,
    format_retrieval_query,
)
from tests.schema.search.conftest import add_change, builder

pytestmark = pytest.mark.integration

#: Repeated spaces, a blank line, and a tab - the characters a whitespace
#: collapse eats. Hebrew throughout, because that is what the demo asks in.
RAW_QUESTION = "מה קרה  היום?\n\nתן  לי\tפרטים"


class RecordingBackend(DeterministicFakeEmbeddingBackend):
    """The real fake backend, noting both what it was asked and what it sent.

    Two lists, because they answer different questions. ``asked_as_query`` is
    the argument handed to :meth:`embed_query` - proof that retrieval took the
    query side at all. ``sent`` is every batch that reached :meth:`embed`,
    which is what a real service would actually see, wrapper included.
    """

    def __init__(self) -> None:
        super().__init__()
        self.asked_as_query: list[str] = []
        self.sent: list[list[str]] = []

    def embed_query(self, text: str) -> Any:
        self.asked_as_query.append(text)
        return super().embed_query(text)

    def embed(self, texts: Any) -> Any:
        self.sent.append(list(texts))
        return super().embed(texts)


class RecordingGateway:
    """Captures the prompt and answers with something valid."""

    model_id = "recording"

    def __init__(self) -> None:
        self.prompts: list[str] = []

    def complete(self, prompt: str) -> GatewayCompletion:
        self.prompts.append(prompt)
        return GatewayCompletion(
            content='{"answer": "בסדר", "cited_evidence_ids": [], "insufficient_evidence": false}',
            model_id=self.model_id,
            latency_ms=1.0,
        )


@pytest.fixture
def indexed(schema_engine: Engine) -> Iterator[tuple[sessionmaker[Session], RecordingBackend]]:
    """One indexed Change, so a semantic turn has something to search."""
    factory = sessionmaker(bind=schema_engine, expire_on_commit=False)
    backend = RecordingBackend()
    with factory() as session:
        session.execute(text("DELETE FROM change_request"))
        add_change(session, "a" * 32, number="CHG0044444")
        session.commit()
        assert builder(factory, backend).build().activated

    # Only the build's own passages so far; forget them before the turn.
    backend.sent.clear()
    yield factory, backend

    with factory() as session:
        session.execute(text("DELETE FROM change_request"))
        session.commit()


def ask(factory: sessionmaker[Session], backend: RecordingBackend, gateway: RecordingGateway):
    service = AssistantService(factory, gateway, backend, timezone="Asia/Jerusalem")  # type: ignore[arg-type]
    return service.ask(RAW_QUESTION)


class TestThePlannerKeepsBothForms:
    def test_the_plan_carries_the_question_untouched(self, schema_engine: Engine) -> None:
        with Session(schema_engine) as session:
            result = planner.plan(
                session, RAW_QUESTION, planner.PlanningContext(timezone="Asia/Jerusalem")
            )

        assert result.question == RAW_QUESTION

    def test_the_plan_also_carries_a_collapsed_copy(self, schema_engine: Engine) -> None:
        """Still available, and still used - for matching and routing only."""
        with Session(schema_engine) as session:
            result = planner.plan(
                session, RAW_QUESTION, planner.PlanningContext(timezone="Asia/Jerusalem")
            )

        assert result.normalized_question == " ".join(RAW_QUESTION.split())
        assert result.normalized_question != result.question

    def test_parsing_still_works_on_a_multi_line_question(self, schema_engine: Engine) -> None:
        """The reason the collapsed copy exists at all.

        `מה קרה  היום?` carries a window; a planner reading the raw text would
        have to match across a run of spaces.
        """
        with Session(schema_engine) as session:
            result = planner.plan(
                session, RAW_QUESTION, planner.PlanningContext(timezone="Asia/Jerusalem")
            )

        assert result.time_range is not None
        assert result.route is not None


class TestAClarificationKeepsItToo:
    """The route that returns without retrieving anything.

    Worth its own coverage: the planner refuses on several branches, each
    building its own plan, and a branch that forgot the raw question would
    still produce a perfectly sensible clarification. The route is also the
    one that hands the question straight back to the user - so a reflowed
    copy would be visible, in the one place a person is already re-reading
    what they typed.
    """

    #: `אזור` is not a dimension any table has, so this refuses. The
    #: whitespace is the part under test.
    REFUSED = "כמה  שינויים\nלפי\tאזור?"

    def plan(self, engine: Engine):
        with Session(engine) as session:
            return planner.plan(
                session, self.REFUSED, planner.PlanningContext(timezone="Asia/Jerusalem")
            )

    def test_it_is_a_clarification(self, schema_engine: Engine) -> None:
        assert self.plan(schema_engine).route is Route.CLARIFICATION

    def test_the_refusing_plan_still_carries_the_question(self, schema_engine: Engine) -> None:
        assert self.plan(schema_engine).question == self.REFUSED

    def test_it_still_parsed_from_the_collapsed_copy(self, schema_engine: Engine) -> None:
        """Both halves, on the branch that has no retrieval to check them."""
        result = self.plan(schema_engine)

        assert result.normalized_question == " ".join(self.REFUSED.split())
        assert "אזור" in result.clarification_question


class TestTheProductionPathPreservesIt:
    def test_the_embedding_backend_receives_the_raw_question(
        self, indexed: tuple[sessionmaker[Session], RecordingBackend]
    ) -> None:
        factory, backend = indexed

        ask(factory, backend, RecordingGateway())

        assert backend.sent, "no query was embedded"
        assert backend.sent[-1] == [format_retrieval_query(RAW_QUESTION)]

    def test_the_wrapper_is_exactly_the_agreed_one(
        self, indexed: tuple[sessionmaker[Session], RecordingBackend]
    ) -> None:
        factory, backend = indexed

        ask(factory, backend, RecordingGateway())
        (sent,) = backend.sent[-1]

        assert sent == f"Instruct: {RETRIEVAL_QUERY_INSTRUCTION}\nQuery: {RAW_QUESTION}"

    def test_the_raw_question_survives_inside_the_wrapper(
        self, indexed: tuple[sessionmaker[Session], RecordingBackend]
    ) -> None:
        """Byte-for-byte, including the blank line and the tab."""
        factory, backend = indexed

        ask(factory, backend, RecordingGateway())
        _instruct, _, query = backend.sent[-1][0].partition("\nQuery: ")

        assert query == RAW_QUESTION

    def test_there_is_no_second_prefix(
        self, indexed: tuple[sessionmaker[Session], RecordingBackend]
    ) -> None:
        """Wrapping once is the contract; wrapping twice would be a new query."""
        factory, backend = indexed

        ask(factory, backend, RecordingGateway())

        assert backend.sent[-1][0].count("Instruct:") == 1
        assert backend.sent[-1][0].count("Query:") == 1

    def test_generation_is_asked_the_raw_question(
        self, indexed: tuple[sessionmaker[Session], RecordingBackend]
    ) -> None:
        factory, backend = indexed
        gateway = RecordingGateway()

        ask(factory, backend, gateway)

        assert gateway.prompts, "the gateway was never called"
        assert RAW_QUESTION in gateway.prompts[-1]

    def test_the_prompt_carries_no_instruction_wrapper(
        self, indexed: tuple[sessionmaker[Session], RecordingBackend]
    ) -> None:
        """The retrieval instruction is for the embedding model alone."""
        factory, backend = indexed
        gateway = RecordingGateway()

        ask(factory, backend, gateway)

        assert RETRIEVAL_QUERY_INSTRUCTION not in gateway.prompts[-1]

    def test_the_stored_turn_is_the_raw_question(
        self, indexed: tuple[sessionmaker[Session], RecordingBackend]
    ) -> None:
        factory, backend = indexed

        result = ask(factory, backend, RecordingGateway())

        with factory() as session:
            stored = (
                session.execute(
                    text(
                        "SELECT content FROM ai_messages "
                        "WHERE conversation_id = :cid AND role = 'user' ORDER BY id"
                    ),
                    {"cid": result.conversation_id},
                )
                .scalars()
                .all()
            )

        assert stored[-1] == RAW_QUESTION

    def test_a_turn_embeds_one_thing_and_it_is_the_question(
        self, indexed: tuple[sessionmaker[Session], RecordingBackend]
    ) -> None:
        """Passages were embedded at build time; a turn adds only the query."""
        factory, backend = indexed

        ask(factory, backend, RecordingGateway())

        assert backend.sent == [[format_retrieval_query(RAW_QUESTION)]]
        assert backend.asked_as_query == [RAW_QUESTION]


class TestRetrievalUsesTheQuerySide:
    def test_search_calls_embed_query_and_not_embed(
        self, indexed: tuple[sessionmaker[Session], RecordingBackend]
    ) -> None:
        """The production seam, driven directly.

        `embed()` would send the question as a passage - the symmetric
        arrangement E5 was not trained for, and the one that looks fine.
        """
        factory, backend = indexed

        retrieval.search(factory, backend, RAW_QUESTION, limit=3)

        # It took the query side, and it handed it the caller's own bytes.
        assert backend.asked_as_query == [RAW_QUESTION]
        # ...and what left for the service carried the wrapper, once.
        assert backend.sent == [[format_retrieval_query(RAW_QUESTION)]]

    def test_documents_are_embedded_unprefixed(self, schema_engine: Engine) -> None:
        """The other half of the asymmetry, at build time."""
        factory = sessionmaker(bind=schema_engine, expire_on_commit=False)
        backend = RecordingBackend()
        with factory() as session:
            session.execute(text("DELETE FROM change_request"))
            add_change(session, "b" * 32, number="CHG0055555")
            session.commit()
            assert builder(factory, backend).build().activated

        assert backend.sent, "nothing was indexed"
        assert backend.asked_as_query == [], "a document went through the query side"
        for batch in backend.sent:
            for passage in batch:
                assert "Instruct:" not in passage
                assert not passage.startswith("Query:")

        with factory() as session:
            session.execute(text("DELETE FROM change_request"))
            session.commit()
