"""The assistant, end to end, against real PostgreSQL and a fake gateway.

The gateway is a stub because these tests are about CloudVision's behaviour,
not a model's. What they pin is everything around the model call: which
subsystem computed the number, which population the narrative came from, what
happens when the gateway is down, and whether a second turn reads the database
again or repeats the first answer.

The stub records the prompt it was given, which is how several of these assert
what the model was and was not told.
"""

from __future__ import annotations

from collections.abc import Iterator
from dataclasses import dataclass, field
from datetime import datetime, timedelta

import pytest
from sqlalchemy import Engine, select, text
from sqlalchemy.orm import Session, sessionmaker

from app.models.assistant import AiMessage, AiMessageSource
from app.models.organization import Team
from app.models.servicenow import ChangeRequest
from app.services.ai.exceptions import LLMGatewayUnavailableError
from app.services.ai.gateway_types import GatewayCompletion
from app.services.assistant.service import AssistantService
from app.services.search.embedding import DeterministicFakeEmbeddingBackend
from tests.schema.search.conftest import NOW, add_change, builder

pytestmark = pytest.mark.integration

TEAM_PLATFORM = "a" * 32
TEAM_STORAGE = "b" * 32

#: Tables these tests write that the shared search fixture does not empty.
#: ``teams`` predates Phase 10 and its truncation list is a Phase 10 contract;
#: the ``ai_*`` tables are this phase's own. Cleaning them here keeps the
#: cleanup with the tests that need it rather than widening an accepted phase's
#: fixture, and without it two tests that both insert a team collide on
#: ``uq_teams_team_key``.
_LOCAL_TABLES = ("ai_message_sources", "ai_messages", "ai_conversations", "teams")


@pytest.fixture(autouse=True)
def _clean_local_tables(schema_engine: Engine) -> Iterator[None]:
    """Empty this module's tables around every test.

    Same guard as the shared fixture, for the same reason: this is destructive
    and driven by an environment variable, so a database whose name does not
    identify it as disposable must fail loudly rather than be truncated.
    """

    def empty() -> None:
        with schema_engine.begin() as connection:
            database = connection.execute(text("SELECT current_database()")).scalar_one()
            if "test" not in database.lower():
                raise RuntimeError(
                    f"refusing to truncate database {database!r}: these tests only run "
                    "against a disposable database whose name identifies it as one"
                )
            connection.execute(
                text(f"TRUNCATE {', '.join(_LOCAL_TABLES)} RESTART IDENTITY CASCADE")
            )

    empty()
    try:
        yield
    finally:
        empty()


#: A model answer that stands on the evidence: the record's own number, cited. An answer such as
#: "תשובה" says nothing the evidence says, and is refused - which is what these tests do not test.
_SUPPORTED_REPLY = (
    '{"answer": "הפעילות CHG0012345 נמצאה במערכת [S1]", "cited_evidence_ids": ["S1"], '
    '"insufficient_evidence": false}'
)


@dataclass
class StubGateway:
    """A gateway that answers predictably and remembers what it was asked."""

    reply: str = '{"answer": "תשובה", "cited_evidence_ids": ["S1"], "insufficient_evidence": false}'
    model_id: str = "stub-assistant"
    prompts: list[str] = field(default_factory=list)
    fail: bool = False

    def complete(self, prompt: str) -> GatewayCompletion:
        self.prompts.append(prompt)
        if self.fail:
            raise LLMGatewayUnavailableError("the gateway is down")
        return GatewayCompletion(content=self.reply, model_id=self.model_id, latency_ms=1.0)


def _service(
    session_factory: sessionmaker[Session],
    backend: DeterministicFakeEmbeddingBackend,
    gateway: StubGateway | None,
) -> AssistantService:
    return AssistantService(session_factory, gateway, backend, timezone="Asia/Jerusalem", top_k=5)


def _seed_changes(db: Session, *, team: str, count: int, title: str, prefix: str) -> list[str]:
    identities: list[str] = []
    for index in range(count):
        identity = f"{prefix}{index:028d}"
        row = add_change(db, identity, number=f"CHG{prefix[:2]}{index:05d}", title=title)
        row.assignment_group = team
        row.sys_created_on = NOW
        identities.append(identity)
    return identities


class TestAcceptanceScenarios:
    def test_a_structured_question_is_answered_by_sql(
        self,
        db: Session,
        session_factory: sessionmaker[Session],
        backend: DeterministicFakeEmbeddingBackend,
        schema_engine: Engine,
    ) -> None:
        """Scenario: STRUCTURED. The number comes from the database.

        A count is not phrased by a model at all: PostgreSQL computes it and the
        service says it in a fixed sentence. The stub would happily produce any
        number asked of it, so the assertions are that it was never asked, that
        the number in the answer is the computed one, and that it appears in the
        sources as structured evidence rather than as a record citation.
        """
        _seed_changes(db, team=TEAM_PLATFORM, count=7, title="migration work", prefix="11")
        db.commit()
        assert builder(session_factory, backend).build().activated

        gateway = StubGateway(
            reply='{"answer": "בוצעו 999 שינויים", "cited_evidence_ids": ["Q1"], '
            '"insufficient_evidence": false}'
        )
        result = _service(session_factory, backend, gateway).ask("כמה שינויים היו?")

        assert result.route == "structured"
        facts = [source for source in result.sources if source["evidence_type"] == "structured"]
        assert len(facts) == 1
        assert facts[0]["value"] == 7
        assert facts[0]["contributing_count"] == 7
        assert not gateway.prompts, "a computed number was handed to a model to restate"
        assert result.answer == "נמצאו 7 פעילויות."
        assert "999" not in result.answer

    def test_a_semantic_question_returns_record_evidence(
        self,
        db: Session,
        session_factory: sessionmaker[Session],
        backend: DeterministicFakeEmbeddingBackend,
        schema_engine: Engine,
    ) -> None:
        """Scenario: SEMANTIC."""
        _seed_changes(db, team=TEAM_PLATFORM, count=3, title="storage array firmware", prefix="22")
        db.commit()
        assert builder(session_factory, backend).build().activated

        result = _service(session_factory, backend, StubGateway()).ask(
            "מה קרה עם storage array firmware?"
        )

        assert result.route == "semantic"
        records = [source for source in result.sources if source["evidence_type"] == "semantic"]
        assert records
        assert all(source["source_table"] == "change_request" for source in records)
        assert all(source["search_generation_id"] for source in records)

    def test_a_hybrid_question_keeps_both_authorities(
        self,
        db: Session,
        session_factory: sessionmaker[Session],
        backend: DeterministicFakeEmbeddingBackend,
        schema_engine: Engine,
    ) -> None:
        """Scenario: HYBRID, and the population must be the same for both.

        The count and the narrative describe one team. If the eligibility
        subquery and the structured constraint could diverge, the answer would
        report a number over one population and examples from another, and
        nothing in the output would show it.
        """
        db.add(
            Team(
                team_key="platform",
                display_name="פלטפורמה",
                servicenow_group_sys_id=TEAM_PLATFORM,
            )
        )
        mine = _seed_changes(
            db, team=TEAM_PLATFORM, count=4, title="database migration", prefix="33"
        )
        _seed_changes(db, team=TEAM_STORAGE, count=9, title="database migration", prefix="44")
        db.commit()
        assert builder(session_factory, backend).build().activated

        gateway = StubGateway(
            reply='{"answer": "4 שינויים", "cited_evidence_ids": ["Q1", "S1"], '
            '"insufficient_evidence": false}'
        )
        result = _service(session_factory, backend, gateway).ask(
            "כמה שינויים עשה צוות פלטפורמה ומה קרה בהם?"
        )

        assert result.route == "hybrid"
        facts = [source for source in result.sources if source["evidence_type"] == "structured"]
        records = [source for source in result.sources if source["evidence_type"] == "semantic"]

        assert facts[0]["value"] == 4, "the count covered the wrong population"
        assert records, "hybrid produced no narrative evidence"
        assert {source["source_identity"] for source in records} <= set(mine), (
            "narrative evidence came from outside the counted population"
        )

    def test_an_exact_identifier_beats_similarity(
        self,
        db: Session,
        session_factory: sessionmaker[Session],
        backend: DeterministicFakeEmbeddingBackend,
        schema_engine: Engine,
    ) -> None:
        """Scenario: exact CHG identifier.

        Nine near-identical decoys share the wanted record's text. Naming the
        record must return that record, not whichever of the ten ranks best.
        """
        wanted = add_change(db, "c" * 32, number="CHG0012345", title="certificate renewal")
        wanted.assignment_group = TEAM_PLATFORM
        _seed_changes(db, team=TEAM_PLATFORM, count=9, title="certificate renewal", prefix="55")
        db.commit()
        assert builder(session_factory, backend).build().activated

        result = _service(session_factory, backend, StubGateway(reply=_SUPPORTED_REPLY)).ask(
            "מה קרה ב-CHG0012345?"
        )

        # Two shapes of evidence now, and `.get` rather than `[...]` because of
        # it: a named record is established in SQL *and* enriched by retrieval,
        # so the turn carries a structured lookup beside the retrieved chunk.
        # Before, the record's own state and dates depended entirely on whether
        # the vector index happened to be up.
        records = [source for source in result.sources if source.get("source_identity")]
        assert records
        assert {source["source_identity"] for source in records} == {"c" * 32}
        assert records[0]["evidence_type"] == "exact_record"

        lookups = [
            source for source in result.sources if source.get("operation") == "record_lookup"
        ]
        assert lookups, "the named record was not established in SQL"
        assert [row["number"] for row in lookups[0]["value"]] == ["CHG0012345"]

    def test_no_evidence_is_stated_rather_than_filled_in(
        self,
        db: Session,
        session_factory: sessionmaker[Session],
        backend: DeterministicFakeEmbeddingBackend,
        schema_engine: Engine,
    ) -> None:
        """Scenario: no evidence.

        The index holds a change and nothing else. The question asks about
        incidents, so the population it may draw on is empty - not ambiguous,
        not unresolvable, simply empty. This is deliberately *not* the
        clarification path: the question was understood perfectly well, and
        there was nothing to answer it with.

        The prompt must say so, and the answer must be flagged rather than
        filled in from whatever the model knows about incident management.
        """
        add_change(db, "d" * 32, number="CHG0099999", title="unrelated router patch")
        db.commit()
        assert builder(session_factory, backend).build().activated

        gateway = StubGateway(
            reply='{"answer": "אין ל-CloudVision מידע שעונה על השאלה", '
            '"cited_evidence_ids": [], "insufficient_evidence": true}'
        )
        result = _service(session_factory, backend, gateway).ask("מה קרה בתקלות האחרונות?")

        assert result.route == "semantic"
        assert gateway.prompts, "the model was never asked"
        assert "אין ראיות זמינות" in gateway.prompts[-1], (
            "the model was not told the evidence was empty"
        )
        assert "unrelated router patch" not in gateway.prompts[-1], (
            "a record outside the question's scope was offered as evidence"
        )
        assert result.insufficient_evidence
        assert result.sources == []

    def test_an_ambiguous_team_becomes_a_clarification(
        self,
        db: Session,
        session_factory: sessionmaker[Session],
        backend: DeterministicFakeEmbeddingBackend,
        schema_engine: Engine,
    ) -> None:
        """Scenario: ambiguous entity.

        Two teams match. The gateway is never called: a clarification is
        written by code that knows exactly why it could not proceed, and asking
        a model to phrase it would risk it answering instead.
        """
        db.add(Team(team_key="a", display_name="אחסון ראשי", servicenow_group_sys_id=TEAM_PLATFORM))
        db.add(Team(team_key="b", display_name="אחסון משני", servicenow_group_sys_id=TEAM_STORAGE))
        db.commit()

        gateway = StubGateway()
        result = _service(session_factory, backend, gateway).ask("מה עשה צוות אחסון?")

        assert result.route == "clarification"
        assert "אחסון" in result.answer
        assert gateway.prompts == [], "a clarification must not cost a model call"

    def test_a_gateway_outage_is_reported_without_touching_anything_else(
        self,
        db: Session,
        session_factory: sessionmaker[Session],
        backend: DeterministicFakeEmbeddingBackend,
        schema_engine: Engine,
    ) -> None:
        """Scenario: LLM gateway unavailable.

        The turn still completes, still persists, and says plainly that the AI
        service is down and the data is not. The index and mirror are
        untouched - a model outage is not a data incident.
        """
        _seed_changes(db, team=TEAM_PLATFORM, count=2, title="firmware upgrade", prefix="66")
        db.commit()
        outcome = builder(session_factory, backend).build()
        assert outcome.activated

        result = _service(session_factory, backend, StubGateway(fail=True)).ask(
            "מה קרה עם firmware upgrade?"
        )

        assert result.insufficient_evidence
        assert not result.gateway_available
        assert "אינו זמין" in result.answer

        with session_factory() as session:
            from app.services.search import repository

            assert repository.active_generation(session).id == outcome.generation_id

    def test_an_empty_semantic_result_is_not_an_error(
        self,
        db: Session,
        session_factory: sessionmaker[Session],
        backend: DeterministicFakeEmbeddingBackend,
        schema_engine: Engine,
    ) -> None:
        """Scenario: empty semantic result.

        A question about a table holding nothing returns no records and no
        crash, and the model is told the package is empty.
        """
        _seed_changes(db, team=TEAM_PLATFORM, count=1, title="only a change", prefix="77")
        db.commit()
        assert builder(session_factory, backend).build().activated

        gateway = StubGateway(
            reply='{"answer": "אין מידע", "cited_evidence_ids": [], "insufficient_evidence": true}'
        )
        result = _service(session_factory, backend, gateway).ask("מה קרה עם התקלות?")

        assert result.route in {"semantic", "hybrid"}
        assert not [s for s in result.sources if s.get("evidence_type") == "semantic"]
        assert "אין ראיות זמינות" in gateway.prompts[0]


class TestConversationSemantics:
    def test_a_follow_up_inherits_the_subject(
        self,
        db: Session,
        session_factory: sessionmaker[Session],
        backend: DeterministicFakeEmbeddingBackend,
        schema_engine: Engine,
    ) -> None:
        """Scenario: multi-turn follow-up."""
        add_change(db, "c" * 32, number="CHG0012345", title="payments migration")
        db.commit()
        assert builder(session_factory, backend).build().activated

        service = _service(session_factory, backend, StubGateway())
        first = service.ask("מה קרה ב-CHG0012345?")
        second = service.ask("ומי עשה את זה?", conversation_id=first.conversation_id)

        assert second.conversation_id == first.conversation_id
        # The follow-up is answered from the record's own row, so the subject it kept is
        # the identity of that row: it travels in the computed fact, not in a card.
        identities = {
            row["sys_id"]
            for source in second.sources
            if source.get("evidence_type") == "structured" and isinstance(source["value"], list)
            for row in source["value"]
        }
        assert identities == {"c" * 32}, "the follow-up lost the subject"
        assert "CHG0012345" in second.answer

    def test_a_follow_up_reads_current_data_not_the_previous_answer(
        self,
        db: Session,
        session_factory: sessionmaker[Session],
        backend: DeterministicFakeEmbeddingBackend,
        schema_engine: Engine,
    ) -> None:
        """The freshness rule, which is the point of the whole design.

        Turn one is answered and persisted. The source then changes and the
        index converges. Turn two refers back to the same record - and must be
        answered from what the record says *now*, not from the text the
        assistant produced a minute ago.
        """
        add_change(db, "c" * 32, number="CHG0012345", title="original firmware plan")
        db.commit()
        assert builder(session_factory, backend).build().activated

        gateway = StubGateway()
        service = _service(session_factory, backend, gateway)
        first = service.ask("מה קרה ב-CHG0012345?")
        assert "original firmware plan" in first.answer

        # The source moves, and Phase 10 converges on it.
        db.rollback()
        stored = db.get(ChangeRequest, "c" * 32)
        stored.short_description = "revised database migration"
        stored.sys_updated_on = NOW + timedelta(hours=4)
        db.commit()

        from app.services.search.service import SearchIndexService

        SearchIndexService(session_factory, backend, engine=schema_engine).refresh()

        second = service.ask("ומה הסטטוס שלו עכשיו?", conversation_id=first.conversation_id)

        # The follow-up reads the row again; it neither repeats the first answer nor
        # asks a model to paraphrase it. Both would carry the superseded title.
        assert "revised database migration" in second.answer, (
            "the follow-up was answered from stale evidence"
        )
        assert "original firmware plan" not in second.answer, (
            "the superseded text was repeated from the previous turn"
        )
        assert len(gateway.prompts) == 1, "the follow-up was phrased by a model"
        assert second.conversation_id == first.conversation_id

    def test_a_time_filtered_follow_up_applies_the_window(
        self,
        db: Session,
        session_factory: sessionmaker[Session],
        backend: DeterministicFakeEmbeddingBackend,
        schema_engine: Engine,
    ) -> None:
        """Scenario: time-filtered follow-up.

        The applied window is stated in the answer rather than assumed
        silently, so a reader can see which range produced the number.

        The follow-up continues the conversation. It previously passed
        ``conversation_id=None``, which starts a new one - so "מהם" referred to
        nothing, and the assertion passed only because it was reading the
        *first* turn's prompt back. A plural reference with nothing to refer to
        is now a clarification, which is what makes that a test bug rather than
        a passing test.
        """
        _seed_changes(db, team=TEAM_PLATFORM, count=3, title="scheduled work", prefix="88")
        db.commit()
        assert builder(session_factory, backend).build().activated

        gateway = StubGateway()
        service = _service(session_factory, backend, gateway)
        first = service.ask("כמה שינויים היו?")
        prompts_after_first = len(gateway.prompts)

        second = service.ask("וכמה מהם היו החודש?", conversation_id=first.conversation_id)

        assert len(gateway.prompts) == prompts_after_first == 0, "a count was phrased by a model"
        assert second.route == "structured"
        assert "פעילויות החודש." in second.answer, second.answer
        assert "בטווח" not in second.answer
        fact = next(s for s in second.sources if s["evidence_type"] == "structured")
        assert fact["time_range"]["label"] == "החודש"

    def test_the_turn_and_its_cited_sources_are_persisted(
        self,
        db: Session,
        session_factory: sessionmaker[Session],
        backend: DeterministicFakeEmbeddingBackend,
        schema_engine: Engine,
    ) -> None:
        """Only cited evidence is stored.

        Retrieval returned several records; the answer cited one. Recording the
        rest as sources would tell a reader the answer rested on records it
        never mentioned.
        """
        _seed_changes(db, team=TEAM_PLATFORM, count=4, title="network maintenance", prefix="99")
        db.commit()
        assert builder(session_factory, backend).build().activated

        result = _service(session_factory, backend, StubGateway()).ask(
            "מה קרה עם network maintenance?"
        )

        with session_factory() as session:
            messages = (
                session.execute(
                    select(AiMessage)
                    .where(AiMessage.conversation_id == result.conversation_id)
                    .order_by(AiMessage.id)
                )
                .scalars()
                .all()
            )
            assert [message.role for message in messages] == ["user", "assistant"]
            assistant = messages[1]
            assert assistant.route == "semantic"
            assert assistant.model == "stub-assistant"
            assert assistant.extra["timings_ms"]["total"] >= 0

            stored = (
                session.execute(
                    select(AiMessageSource).where(AiMessageSource.message_id == assistant.id)
                )
                .scalars()
                .all()
            )
        assert [source.evidence_id for source in stored] == ["S1"], (
            "sources were stored that the answer never cited"
        )


class TestSafetyProperties:
    def test_the_model_cannot_invent_a_citation(
        self,
        db: Session,
        session_factory: sessionmaker[Session],
        backend: DeterministicFakeEmbeddingBackend,
        schema_engine: Engine,
    ) -> None:
        """A citation the backend did not supply is not a source.

        The stub cites ``S9``, which does not exist. It is dropped, and because
        it was the *only* citation the answer ends up standing on nothing.

        The response must then show no record cards at all. Displaying the
        retrieved records anyway - they are right there in the package - would
        make an answer that cited nothing valid look source-backed, with cards
        beneath it that it never referred to. Live response and stored trail
        follow the same policy, so reopening the conversation shows the same
        thing.
        """
        _seed_changes(db, team=TEAM_PLATFORM, count=2, title="cache tuning", prefix="12")
        db.commit()
        assert builder(session_factory, backend).build().activated

        gateway = StubGateway(
            reply='{"answer": "לפי S9", "cited_evidence_ids": ["S9"], '
            '"insufficient_evidence": false}'
        )
        result = _service(session_factory, backend, gateway).ask("מה קרה עם cache tuning?")

        with session_factory() as session:
            stored = (
                session.execute(
                    select(AiMessageSource.evidence_id).join(
                        AiMessage, AiMessage.id == AiMessageSource.message_id
                    )
                )
                .scalars()
                .all()
            )
        assert "S9" not in stored
        assert list(stored) == [], "an uncited answer was given a source list anyway"
        assert result.sources == [], "the response showed records the answer never cited"

    def test_a_partly_cited_answer_shows_only_what_it_cited(
        self,
        db: Session,
        session_factory: sessionmaker[Session],
        backend: DeterministicFakeEmbeddingBackend,
        schema_engine: Engine,
    ) -> None:
        """Retrieval returns several; the answer used one.

        The other cards are not shown. They were candidates, not sources, and
        the difference is invisible once they are rendered side by side.
        """
        _seed_changes(db, team=TEAM_PLATFORM, count=4, title="disk expansion", prefix="21")
        db.commit()
        assert builder(session_factory, backend).build().activated

        gateway = StubGateway(
            reply='{"answer": "לפי S1", "cited_evidence_ids": ["S1"], '
            '"insufficient_evidence": false}'
        )
        result = _service(session_factory, backend, gateway).ask("מה קרה עם disk expansion?")

        assert [source["evidence_id"] for source in result.sources] == ["S1"]

    def test_no_sql_is_taken_from_the_model(self) -> None:
        """The plan has nowhere to put a query, by construction."""
        import dataclasses

        from app.services.assistant.plans import QuestionPlan, StructuredRequest

        for cls in (QuestionPlan, StructuredRequest):
            names = {f.name for f in dataclasses.fields(cls)}
            assert not {"sql", "raw_sql", "query", "statement"} & names

    def test_no_model_call_happens_inside_a_database_transaction(
        self,
        db: Session,
        session_factory: sessionmaker[Session],
        backend: DeterministicFakeEmbeddingBackend,
        schema_engine: Engine,
    ) -> None:
        """Asked of PostgreSQL, not of the code's shape.

        While the gateway is being called, no connection may be sitting idle in
        a transaction. Holding one across a model call pins it for as long as
        the model takes to think.
        """
        _seed_changes(db, team=TEAM_PLATFORM, count=2, title="idle check", prefix="13")
        db.commit()
        assert builder(session_factory, backend).build().activated
        db.rollback()

        observed: list[int] = []

        @dataclass
        class WatchingGateway(StubGateway):
            def complete(self, prompt: str) -> GatewayCompletion:  # type: ignore[override]
                from sqlalchemy import text

                with schema_engine.connect() as watcher:
                    observed.append(
                        int(
                            watcher.execute(
                                text(
                                    "SELECT count(*) FROM pg_stat_activity "
                                    "WHERE datname = current_database() "
                                    "AND state = 'idle in transaction' "
                                    "AND pid <> pg_backend_pid()"
                                )
                            ).scalar_one()
                        )
                    )
                return super().complete(prompt)

        _service(session_factory, backend, WatchingGateway()).ask("מה קרה עם idle check?")

        assert observed, "the gateway must have been called"
        assert observed == [0] * len(observed), (
            "a database transaction was open while the model was being called"
        )


def _now() -> datetime:
    return NOW


class TestUnresolvedExactReferences:
    """A well-formed identifier that names nothing must not become a search.

    The decoy is the whole point of these tests. Each seeds a record that reads
    almost exactly like the one asked for, so a broadening fallback would find
    it, cite it, and describe it - producing a confident answer about a
    different record with provenance that looks impeccable.
    """

    @pytest.mark.parametrize(
        ("missing", "decoy_number"),
        [
            ("CHG0099999", "CHG0012345"),
            ("INC0099999", "CHG0012346"),
            ("PRB0099999", "CHG0012347"),
            ("RITM0099999", "CHG0012348"),
        ],
    )
    def test_a_missing_record_returns_no_evidence_not_a_neighbour(
        self,
        db: Session,
        session_factory: sessionmaker[Session],
        backend: DeterministicFakeEmbeddingBackend,
        schema_engine: Engine,
        missing: str,
        decoy_number: str,
    ) -> None:
        add_change(db, "d" * 32, number=decoy_number, title="database migration")
        db.commit()
        assert builder(session_factory, backend).build().activated

        gateway = StubGateway()
        result = _service(session_factory, backend, gateway).ask(f"מה קרה ב-{missing}?")

        assert result.status == "record_not_found"
        assert result.insufficient_evidence
        assert result.sources == [], "a record the question did not name was offered as evidence"
        assert gateway.prompts == [], "a determinate miss should not cost a model call"
        assert missing in result.answer, "the answer did not say what was looked for"
        assert "database migration" not in result.answer

    def test_a_resolvable_reference_still_answers(
        self,
        db: Session,
        session_factory: sessionmaker[Session],
        backend: DeterministicFakeEmbeddingBackend,
        schema_engine: Engine,
    ) -> None:
        """The correction must not break the case that already worked."""
        add_change(db, "e" * 32, number="CHG0012345", title="database migration")
        db.commit()
        assert builder(session_factory, backend).build().activated

        result = _service(session_factory, backend, StubGateway(reply=_SUPPORTED_REPLY)).ask(
            "מה קרה ב-CHG0012345?"
        )

        assert result.status == "answered"
        # `.get`, because a named record now also carries a structured
        # lookup: its own fields come from SQL rather than from whatever
        # happened to rank closest to the question.
        identities = [
            source.get("source_identity")
            for source in result.sources
            if source.get("source_identity")
        ]
        assert identities == ["e" * 32]

    def test_a_pasted_servicenow_url_still_resolves(
        self,
        db: Session,
        session_factory: sessionmaker[Session],
        backend: DeterministicFakeEmbeddingBackend,
        schema_engine: Engine,
    ) -> None:
        sys_id = "0123456789abcdef0123456789abcdef"
        add_change(db, sys_id, number="CHG0012345", title="database migration")
        db.commit()
        assert builder(session_factory, backend).build().activated

        result = _service(session_factory, backend, StubGateway(reply=_SUPPORTED_REPLY)).ask(
            f"מה קרה ב-https://example.service-now.com/change_request.do?sys_id={sys_id}"
        )

        assert result.status == "answered"
        identities = [
            source.get("source_identity")
            for source in result.sources
            if source.get("source_identity")
        ]
        assert identities == [sys_id]


class TestRetrievalAvailability:
    """Search failing and search finding nothing are different facts.

    Reporting the first as the second tells a user their data contains nothing
    when the truth is that the index has not been built - and the answer gives
    them no way to tell the two apart.
    """

    def test_no_active_generation_is_reported_as_unavailable(
        self,
        db: Session,
        session_factory: sessionmaker[Session],
        backend: DeterministicFakeEmbeddingBackend,
        schema_engine: Engine,
    ) -> None:
        add_change(db, "a" * 32, number="CHG0012345", title="database migration")
        db.commit()
        # Deliberately not indexed.

        gateway = StubGateway()
        result = _service(session_factory, backend, gateway).ask("מה קרה בשינויים האחרונים?")

        assert result.status == "retrieval_unavailable"
        assert result.retrieval_available is False
        assert result.insufficient_evidence
        assert gateway.prompts == [], "nothing was retrieved, so there was nothing to ground on"
        assert "אינו זמין" in result.answer

    def test_an_incompatible_generation_is_reported_as_unavailable(
        self,
        db: Session,
        session_factory: sessionmaker[Session],
        backend: DeterministicFakeEmbeddingBackend,
        schema_engine: Engine,
    ) -> None:
        """Built with one vector space, queried with another."""
        add_change(db, "a" * 32, number="CHG0012345", title="database migration")
        db.commit()
        assert builder(session_factory, backend).build().activated

        other = DeterministicFakeEmbeddingBackend(dimension=32, model_id="different-model")
        result = _service(session_factory, other, StubGateway()).ask("מה קרה בשינויים האחרונים?")

        assert result.status == "retrieval_unavailable"
        assert result.retrieval_available is False

    def test_an_available_search_with_no_matches_is_not_unavailable(
        self,
        db: Session,
        session_factory: sessionmaker[Session],
        backend: DeterministicFakeEmbeddingBackend,
        schema_engine: Engine,
    ) -> None:
        """The distinction, from the other side.

        The index is built and healthy; the question is about a table it holds
        nothing for. That is genuine absence of evidence, and it must not be
        reported as an outage.
        """
        add_change(db, "a" * 32, number="CHG0012345", title="database migration")
        db.commit()
        assert builder(session_factory, backend).build().activated

        gateway = StubGateway(
            reply='{"answer": "אין מידע", "cited_evidence_ids": [], "insufficient_evidence": true}'
        )
        result = _service(session_factory, backend, gateway).ask("מה קרה בתקלות האחרונות?")

        assert result.status == "no_evidence"
        assert result.retrieval_available is True
        assert gateway.prompts, "an available search must still produce an answer attempt"

    def test_a_hybrid_turn_with_no_index_is_partial_not_unavailable(
        self,
        db: Session,
        session_factory: sessionmaker[Session],
        backend: DeterministicFakeEmbeddingBackend,
        schema_engine: Engine,
    ) -> None:
        """PostgreSQL answered; retrieval could not.

        The number is authoritative and must survive. What must not survive is
        the impression that the narrative half was checked.
        """
        db.add(Team(team_key="p", display_name="פלטפורמה", servicenow_group_sys_id=TEAM_PLATFORM))
        _seed_changes(db, team=TEAM_PLATFORM, count=3, title="database migration", prefix="55")
        db.commit()
        # Deliberately not indexed.

        gateway = StubGateway(
            reply='{"answer": "שלושה שינויים", "cited_evidence_ids": ["Q1"], '
            '"insufficient_evidence": false}'
        )
        result = _service(session_factory, backend, gateway).ask(
            "כמה שינויים עשה צוות פלטפורמה ומה קרה בהם?"
        )

        assert result.route == "hybrid"
        assert result.status == "partial"
        assert result.retrieval_available is False
        facts = [source for source in result.sources if source["evidence_type"] == "structured"]
        assert facts and facts[0]["value"] == 3, "the authoritative number was lost"
        assert "אינו זמין" in result.answer, "the missing half was not disclosed"


class TestInvalidModelOutput:
    def test_unvalidated_prose_is_never_shown_as_an_answer(
        self,
        db: Session,
        session_factory: sessionmaker[Session],
        backend: DeterministicFakeEmbeddingBackend,
        schema_engine: Engine,
    ) -> None:
        """The gateway is up and replied with something unusable.

        Its text must not reach the user. Displaying it would put unvalidated
        model output in front of someone as a grounded company answer, styled
        identically to one the backend stands behind.
        """
        add_change(db, "a" * 32, number="CHG0012345", title="database migration")
        db.commit()
        assert builder(session_factory, backend).build().activated

        leak = "בוודאי, בדרך כלל שינוי כזה נמשך כשעתיים"
        result = _service(session_factory, backend, StubGateway(reply=leak)).ask(
            "מה קרה בשינויים האחרונים?"
        )

        assert result.status == "invalid_model_response"
        assert result.insufficient_evidence
        assert leak not in result.answer, "raw gateway output was shown to the user"
        assert result.sources == []

    def test_it_is_distinguishable_from_an_outage(
        self,
        db: Session,
        session_factory: sessionmaker[Session],
        backend: DeterministicFakeEmbeddingBackend,
        schema_engine: Engine,
    ) -> None:
        """Different operational facts, diagnosed differently."""
        add_change(db, "a" * 32, number="CHG0012345", title="database migration")
        db.commit()
        assert builder(session_factory, backend).build().activated

        bad = _service(session_factory, backend, StubGateway(reply="not json")).ask("מה קרה?")
        down = _service(session_factory, backend, StubGateway(fail=True)).ask("מה קרה?")

        assert bad.status == "invalid_model_response"
        assert down.status == "gateway_unavailable"


class TestPopulationInheritance:
    def test_a_plural_follow_up_inherits_team_and_window_and_adds_its_own_filter(
        self,
        db: Session,
        session_factory: sessionmaker[Session],
        backend: DeterministicFakeEmbeddingBackend,
        schema_engine: Engine,
    ) -> None:
        """The scenario from the review, end to end.

        Turn one establishes a team. Turn two says only "how many of them were
        migrations?" - and must answer over that team, not over every change in
        the database.
        """
        db.add(Team(team_key="p", display_name="פלטפורמה", servicenow_group_sys_id=TEAM_PLATFORM))
        mine = _seed_changes(db, team=TEAM_PLATFORM, count=3, title="platform work", prefix="61")
        others = _seed_changes(db, team=TEAM_STORAGE, count=5, title="storage work", prefix="62")
        for identity in mine[:2]:
            db.get(ChangeRequest, identity).db_change_type = "מיגרציה"
        for identity in others:
            db.get(ChangeRequest, identity).db_change_type = "מיגרציה"
        db.commit()
        assert builder(session_factory, backend).build().activated

        service = _service(session_factory, backend, StubGateway())
        first = service.ask("כמה שינויים עשה צוות פלטפורמה?")
        second = service.ask("וכמה מהם היו מיגרציות?", conversation_id=first.conversation_id)

        facts = [source for source in second.sources if source["evidence_type"] == "structured"]
        assert facts, "the follow-up produced no authoritative number"
        assert facts[0]["value"] == 2, (
            "the follow-up counted outside the population the conversation established"
        )
        assert TEAM_PLATFORM in facts[0]["filters"]["teams"]
        assert facts[0]["filters"]["change_types"] == ["מיגרציה"]

    def test_a_follow_up_reads_current_data_rather_than_the_previous_number(
        self,
        db: Session,
        session_factory: sessionmaker[Session],
        backend: DeterministicFakeEmbeddingBackend,
        schema_engine: Engine,
    ) -> None:
        """Intent is inherited; facts are not.

        The population survives the turn. The count does not - it is
        recomputed, so a record added between turns changes the answer.
        """
        db.add(Team(team_key="p", display_name="פלטפורמה", servicenow_group_sys_id=TEAM_PLATFORM))
        _seed_changes(db, team=TEAM_PLATFORM, count=2, title="platform work", prefix="71")
        db.commit()
        assert builder(session_factory, backend).build().activated

        service = _service(session_factory, backend, StubGateway())
        first = service.ask("כמה שינויים עשה צוות פלטפורמה?")
        first_facts = [s for s in first.sources if s["evidence_type"] == "structured"]
        assert first_facts[0]["value"] == 2

        # The source moves between turns.
        db.rollback()
        _seed_changes(db, team=TEAM_PLATFORM, count=3, title="platform work later", prefix="72")
        db.commit()

        second = service.ask("וכמה מהם יש עכשיו?", conversation_id=first.conversation_id)
        second_facts = [s for s in second.sources if s["evidence_type"] == "structured"]

        assert second_facts, "the follow-up produced no number"
        assert second_facts[0]["value"] == 5, "the follow-up repeated the previous answer"
        assert TEAM_PLATFORM in second_facts[0]["filters"]["teams"], "the team was lost"

    def test_a_plural_reference_with_nothing_to_refer_to_is_a_clarification(
        self,
        db: Session,
        session_factory: sessionmaker[Session],
        backend: DeterministicFakeEmbeddingBackend,
        schema_engine: Engine,
    ) -> None:
        """Answering it over everything would be a different question."""
        _seed_changes(db, team=TEAM_PLATFORM, count=3, title="platform work", prefix="81")
        db.commit()
        assert builder(session_factory, backend).build().activated

        gateway = StubGateway()
        result = _service(session_factory, backend, gateway).ask("וכמה מהם היו מיגרציות?")

        assert result.status == "clarification"
        assert gateway.prompts == []

    def test_the_previous_answer_text_is_never_consulted(
        self,
        db: Session,
        session_factory: sessionmaker[Session],
        backend: DeterministicFakeEmbeddingBackend,
        schema_engine: Engine,
    ) -> None:
        """Inheritance is typed data the application recorded.

        The stored context carries tables, identities, filters and a window -
        never the assistant's prose, which is stale the moment the source
        changes.
        """
        db.add(Team(team_key="p", display_name="פלטפורמה", servicenow_group_sys_id=TEAM_PLATFORM))
        _seed_changes(db, team=TEAM_PLATFORM, count=2, title="platform work", prefix="91")
        db.commit()
        assert builder(session_factory, backend).build().activated

        gateway = StubGateway(
            reply='{"answer": "היו 999 שינויים בצוות אחר", "cited_evidence_ids": ["Q1"], '
            '"insufficient_evidence": false}'
        )
        service = _service(session_factory, backend, gateway)
        first = service.ask("כמה שינויים עשה צוות פלטפורמה?")

        with session_factory() as session:
            stored = (
                session.execute(
                    select(AiMessage.extra)
                    .where(AiMessage.conversation_id == first.conversation_id)
                    .where(AiMessage.role == "assistant")
                )
                .scalars()
                .all()
            )
        context = stored[0]["context"]
        assert context["filters"]["teams"] == ["פלטפורמה", TEAM_PLATFORM]
        assert "999" not in str(context), "the answer's own text leaked into inherited context"

        second = service.ask("וכמה מהם היו מיגרציות?", conversation_id=first.conversation_id)
        facts = [s for s in second.sources if s["evidence_type"] == "structured"]
        assert facts[0]["value"] == 0, "a number from the previous prose survived into this turn"


class TestRequestTimezone:
    def test_the_configured_timezone_is_used_by_default(
        self,
        db: Session,
        session_factory: sessionmaker[Session],
        backend: DeterministicFakeEmbeddingBackend,
        schema_engine: Engine,
    ) -> None:
        _seed_changes(db, team=TEAM_PLATFORM, count=1, title="platform work", prefix="41")
        db.commit()
        assert builder(session_factory, backend).build().activated

        gateway = StubGateway()
        service = _service(session_factory, backend, gateway)
        result = service.ask("כמה שינויים היו היום?", now=NOW)

        # 12:00 UTC on 1 August is mid-afternoon in Jerusalem: the same date, in the source.
        assert " היום." in result.answer, result.answer
        fact = next(s for s in result.sources if s["evidence_type"] == "structured")
        assert fact["time_range"]["from"].startswith("2026-08-01")
        assert fact["time_range"]["from"].endswith("+03:00")

    def test_a_request_timezone_moves_the_day_boundary(
        self,
        db: Session,
        session_factory: sessionmaker[Session],
        backend: DeterministicFakeEmbeddingBackend,
        schema_engine: Engine,
    ) -> None:
        """The same instant is two different local days.

        23:00 UTC on 1 August is already 02:00 on the 2nd in Jerusalem
        (UTC+3) and still 13:00 on the 1st in Honolulu (UTC-10). "היום" must
        therefore resolve to different windows, or the override is decoration.

        The instant is chosen late in the UTC day deliberately: at midday every
        zone in this range agrees on the date, and a test using it would pass
        while the override did nothing at all.
        """
        late = NOW.replace(hour=23)
        _seed_changes(db, team=TEAM_PLATFORM, count=1, title="platform work", prefix="42")
        db.commit()
        assert builder(session_factory, backend).build().activated

        def day(result: object) -> str:
            # The answer says "היום" in both zones; the day itself is in the source.
            fact = next(s for s in result.sources if s["evidence_type"] == "structured")  # type: ignore[attr-defined]
            return fact["time_range"]["from"][:10]

        jerusalem = _service(session_factory, backend, StubGateway())
        first = day(jerusalem.ask("כמה שינויים היו היום?", now=late))
        pacific = _service(session_factory, backend, StubGateway())
        second = day(pacific.ask("כמה שינויים היו היום?", now=late, timezone="Pacific/Honolulu"))

        assert first == "2026-08-02", "the configured zone did not roll over to the next day"
        assert second == "2026-08-01", "the request zone was ignored"
        assert first != second, "the request timezone did not change the resolved day"
