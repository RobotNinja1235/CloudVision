"""An authoritative answer must survive an unavailable model.

The defect these were written against: PostgreSQL computed a count of 17, and
because the gateway was unreachable the service returned a generic "the AI is
unavailable" message with ``insufficient_evidence`` set. The number was sitting
in ``sources`` the whole time, unmentioned. CloudVision knew the answer and did
not say it.

The gateway is phrasing infrastructure for a structured question. PostgreSQL is
the authority. So every test here asserts the *value itself* appears in the
answer text - not merely that a status changed - which is what makes them fail
if the service ever again discards a computed fact after ``gateway is None`` or
``AnswerUnavailableError``.

The distinction being preserved on the other side matters just as much: a
question that genuinely needs the model still fails truthfully. An outage is
never permission to invent an answer.
"""

from __future__ import annotations

from collections.abc import Iterator
from dataclasses import dataclass, field
from datetime import timedelta
from decimal import Decimal

import pytest
from sqlalchemy import Engine, text
from sqlalchemy.orm import Session, sessionmaker

from app.models.organization import Team
from app.models.servicenow import ChangeRequest
from app.services.ai.exceptions import LLMGatewayUnavailableError
from app.services.ai.gateway_types import GatewayCompletion
from app.services.assistant.service import AssistantService
from app.services.search.embedding import DeterministicFakeEmbeddingBackend
from tests.schema.search.conftest import NOW, add_change, builder

pytestmark = pytest.mark.integration

TEAM_PLATFORM = "a" * 32

_LOCAL_TABLES = ("ai_message_sources", "ai_messages", "ai_conversations", "teams")


@pytest.fixture(autouse=True)
def _clean_local_tables(schema_engine: Engine) -> Iterator[None]:
    def empty() -> None:
        with schema_engine.begin() as connection:
            database = connection.execute(text("SELECT current_database()")).scalar_one()
            if "test" not in database.lower():
                raise RuntimeError(f"refusing to truncate {database!r}")
            connection.execute(
                text(f"TRUNCATE {', '.join(_LOCAL_TABLES)} RESTART IDENTITY CASCADE")
            )

    empty()
    try:
        yield
    finally:
        empty()


@dataclass
class Gateway:
    """A gateway that answers, fails, or replies with something unusable."""

    reply: str = '{"answer": "תשובה", "cited_evidence_ids": ["Q1"], "insufficient_evidence": false}'
    fail: bool = False
    prompts: list[str] = field(default_factory=list)

    def complete(self, prompt: str) -> GatewayCompletion:
        self.prompts.append(prompt)
        if self.fail:
            raise LLMGatewayUnavailableError("the gateway is down")
        return GatewayCompletion(content=self.reply, model_id="stub", latency_ms=1.0)


def _service(
    session_factory: sessionmaker[Session],
    backend: DeterministicFakeEmbeddingBackend,
    gateway: Gateway | None,
) -> AssistantService:
    return AssistantService(session_factory, gateway, backend, timezone="Asia/Jerusalem", top_k=5)


def _seed(db: Session, *, count: int, team: str = TEAM_PLATFORM, prefix: str = "10") -> list[str]:
    identities: list[str] = []
    for index in range(count):
        identity = f"{prefix}{index:030d}"
        row = add_change(db, identity, number=f"CHG{prefix}{index:04d}", title="database work")
        row.assignment_group = team
        row.sys_created_on = NOW
        identities.append(identity)
    return identities


def _facts(result) -> list[dict]:
    return [source for source in result.sources if source["evidence_type"] == "structured"]


#: The two ways the model can be missing. Every structured case runs against
#: both, because the defect had two entry points and fixing one would leave the
#: other exactly as broken.
ABSENT_MODEL = [
    pytest.param(None, id="gateway-is-None"),
    pytest.param(Gateway(fail=True), id="gateway-raises"),
]


class TestPureStructuredCount:
    @pytest.mark.parametrize("gateway", ABSENT_MODEL)
    def test_the_count_reaches_the_user(
        self,
        db: Session,
        session_factory: sessionmaker[Session],
        backend: DeterministicFakeEmbeddingBackend,
        schema_engine: Engine,
        gateway: Gateway | None,
    ) -> None:
        """The exact reported defect.

        Asserting on the answer *text* is deliberate. The number was always in
        ``sources``; what was lost was the answer, so a test that only checked
        ``sources`` would have passed against the broken build.
        """
        _seed(db, count=17)
        db.commit()
        assert builder(session_factory, backend).build().activated

        result = _service(session_factory, backend, gateway).ask("כמה שינויים היו היום?", now=NOW)

        assert "17" in result.answer, "an authoritative count was discarded"
        assert result.status == "answered", "a successful structured answer looked like a failure"
        assert result.insufficient_evidence is False
        assert _facts(result)[0]["value"] == 17

    @pytest.mark.parametrize("gateway", ABSENT_MODEL)
    def test_a_count_of_zero_still_answers(
        self,
        db: Session,
        session_factory: sessionmaker[Session],
        backend: DeterministicFakeEmbeddingBackend,
        schema_engine: Engine,
        gateway: Gateway | None,
    ) -> None:
        """Zero is an answer, not an absence of one."""
        _seed(db, count=1)
        db.commit()
        assert builder(session_factory, backend).build().activated

        result = _service(session_factory, backend, gateway).ask(
            "כמה שינויים סגורים היו אתמול?", now=NOW
        )
        assert result.status == "answered"
        assert "0" in result.answer

    def test_the_persisted_turn_matches_what_was_shown(
        self,
        db: Session,
        session_factory: sessionmaker[Session],
        backend: DeterministicFakeEmbeddingBackend,
        schema_engine: Engine,
    ) -> None:
        """Answer, status, sources and stored trail describe one outcome."""
        from sqlalchemy import select

        from app.models.assistant import AiMessage, AiMessageSource

        _seed(db, count=5)
        db.commit()
        assert builder(session_factory, backend).build().activated

        result = _service(session_factory, backend, None).ask("כמה שינויים היו היום?", now=NOW)

        with session_factory() as session:
            stored = (
                session.execute(
                    select(AiMessage)
                    .where(AiMessage.conversation_id == result.conversation_id)
                    .where(AiMessage.role == "assistant")
                )
                .scalars()
                .one()
            )
            sources = (
                session.execute(
                    select(AiMessageSource.evidence_id).where(
                        AiMessageSource.message_id == stored.id
                    )
                )
                .scalars()
                .all()
            )

        assert stored.content == result.answer
        assert stored.insufficient_evidence is False
        assert stored.extra["status"] == "answered"
        assert list(sources) == ["Q1"], "the fact the answer stands on was not persisted"


class TestPureStructuredAverage:
    @pytest.mark.parametrize("gateway", ABSENT_MODEL)
    def test_the_average_and_its_metric_reach_the_user(
        self,
        db: Session,
        session_factory: sessionmaker[Session],
        backend: DeterministicFakeEmbeddingBackend,
        schema_engine: Engine,
        gateway: Gateway | None,
    ) -> None:
        identities = _seed(db, count=2, prefix="20")
        for identity in identities:
            db.get(ChangeRequest, identity).duration_delay_db = timedelta(hours=2)
        db.commit()
        assert builder(session_factory, backend).build().activated

        result = _service(session_factory, backend, gateway).ask("מה ממוצע העיכוב?", now=NOW)

        assert result.status == "answered"
        assert "2 שעות" in result.answer, "the computed average was lost"
        assert "העיכוב" in result.answer, "the number was shown without saying what it measures"


class TestUnusedPercentSurvivesAndMeansWhatItSays:
    """The metric whose label was inverted, end to end.

    Two things have to hold at once here, and only one of them was true before:
    the authoritative figure must survive an unavailable model, and it must be
    described as the share of the planned window that was *not* used. A stored
    20 shown as "utilisation: 20%" is a correct number attached to the opposite
    claim, and the whole answer reads as authoritative.
    """

    @pytest.mark.parametrize("gateway", ABSENT_MODEL)
    def test_the_unused_percentage_reaches_the_user_correctly_labelled(
        self,
        db: Session,
        session_factory: sessionmaker[Session],
        backend: DeterministicFakeEmbeddingBackend,
        schema_engine: Engine,
        gateway: Gateway | None,
    ) -> None:
        identities = _seed(db, count=2, prefix="21")
        for identity in identities:
            # 20% of the planned window went unused.
            db.get(ChangeRequest, identity).unused_percent_actual_db = Decimal("20.000")
        db.commit()
        assert builder(session_factory, backend).build().activated

        result = _service(session_factory, backend, gateway).ask("מה ממוצע הזמן שלא נוצל?", now=NOW)

        assert result.status == "answered"
        assert "20.00%" in result.answer, "the authoritative percentage was lost"
        assert "שלא נוצל" in result.answer, "the metric was not identified as unused time"
        assert "אחוז הניצול" not in result.answer, (
            "the unused percentage was presented as utilisation - the inverse claim"
        )
        assert _facts(result)[0]["value"] == pytest.approx(20.0)

    @pytest.mark.parametrize("gateway", ABSENT_MODEL)
    def test_the_value_is_relabelled_never_recomputed(
        self,
        db: Session,
        session_factory: sessionmaker[Session],
        backend: DeterministicFakeEmbeddingBackend,
        schema_engine: Engine,
        gateway: Gateway | None,
    ) -> None:
        """Fixing the wording by inverting the number would be a worse bug.

        PostgreSQL stored 20. The answer says 20 - not 80, and not anything
        else derived from it.
        """
        identities = _seed(db, count=1, prefix="22")
        db.get(ChangeRequest, identities[0]).unused_percent_actual_db = Decimal("20.000")
        db.commit()
        assert builder(session_factory, backend).build().activated

        result = _service(session_factory, backend, gateway).ask("מה ממוצע הזמן שלא נוצל?", now=NOW)
        assert "20.00%" in result.answer
        assert "80" not in result.answer

    def test_a_malformed_reply_does_not_change_the_metric_either(
        self,
        db: Session,
        session_factory: sessionmaker[Session],
        backend: DeterministicFakeEmbeddingBackend,
        schema_engine: Engine,
    ) -> None:
        """The third way the model can fail, on the same metric."""
        identities = _seed(db, count=1, prefix="23")
        db.get(ChangeRequest, identities[0]).unused_percent_actual_db = Decimal("20.000")
        db.commit()
        assert builder(session_factory, backend).build().activated

        leak = "בדרך כלל הניצול עומד על 80 אחוז"
        result = _service(session_factory, backend, Gateway(reply=leak)).ask(
            "מה ממוצע הזמן שלא נוצל?", now=NOW
        )

        assert leak not in result.answer
        assert "20.00%" in result.answer
        assert "שלא נוצל" in result.answer
        assert result.status == "answered"

    def test_a_question_about_utilisation_is_not_answered_with_this_metric(
        self,
        db: Session,
        session_factory: sessionmaker[Session],
        backend: DeterministicFakeEmbeddingBackend,
        schema_engine: Engine,
    ) -> None:
        """The same inversion on the way in.

        CloudVision computes no utilisation column. Answering "how much of the
        window was used?" with the figure for how much was not would be the
        identical error, arriving through the planner instead of the renderer.
        """
        identities = _seed(db, count=1, prefix="24")
        db.get(ChangeRequest, identities[0]).unused_percent_actual_db = Decimal("20.000")
        db.commit()
        assert builder(session_factory, backend).build().activated

        result = _service(session_factory, backend, None).ask("מה ממוצע אחוז הניצול?", now=NOW)

        assert result.status == "clarification"
        assert "20" not in result.answer


class TestPureStructuredGrouping:
    @pytest.mark.parametrize("gateway", ABSENT_MODEL)
    def test_the_breakdown_reaches_the_user(
        self,
        db: Session,
        session_factory: sessionmaker[Session],
        backend: DeterministicFakeEmbeddingBackend,
        schema_engine: Engine,
        gateway: Gateway | None,
    ) -> None:
        identities = _seed(db, count=5, prefix="30")
        for identity in identities[:3]:
            db.get(ChangeRequest, identity).change_type_db = "migration"
        for identity in identities[3:]:
            db.get(ChangeRequest, identity).change_type_db = "upgrade"
        db.commit()
        assert builder(session_factory, backend).build().activated

        result = _service(session_factory, backend, gateway).ask("כמה שינויים לפי סוג?", now=NOW)

        assert result.status == "answered"
        assert "מיגרציה" in result.answer
        assert "שדרוג" in result.answer
        assert "3" in result.answer
        assert "2" in result.answer


class TestMalformedOutputAfterStructuredSuccess:
    def test_the_fact_survives_and_the_prose_never_appears(
        self,
        db: Session,
        session_factory: sessionmaker[Session],
        backend: DeterministicFakeEmbeddingBackend,
        schema_engine: Engine,
    ) -> None:
        """Two rules at once, and they do not conflict.

        The model failed to describe a fact PostgreSQL had already computed.
        That failure says nothing about the fact, so the fact stands - rendered
        deterministically. What must never happen is the model's unvalidated
        text being shown as the answer, and it is not: the rendered text is the
        application's own.
        """
        _seed(db, count=9, prefix="40")
        db.commit()
        assert builder(session_factory, backend).build().activated

        leak = "בדרך כלל מדובר בכשלושים שינויים בחודש"
        result = _service(session_factory, backend, Gateway(reply=leak)).ask(
            "כמה שינויים היו היום?", now=NOW
        )

        assert leak not in result.answer, "unvalidated model prose was shown as an answer"
        assert "9" in result.answer, "an authoritative fact was hidden by a model failure"
        assert result.status == "answered"

    def test_a_semantic_question_with_malformed_output_still_refuses(
        self,
        db: Session,
        session_factory: sessionmaker[Session],
        backend: DeterministicFakeEmbeddingBackend,
        schema_engine: Engine,
    ) -> None:
        """No fact to fall back on, so CV-11-005 stands unchanged."""
        _seed(db, count=3, prefix="50")
        db.commit()
        assert builder(session_factory, backend).build().activated

        leak = "בדרך כלל שינוי כזה נמשך כשעתיים"
        result = _service(session_factory, backend, Gateway(reply=leak)).ask(
            "מה קרה בשינויים האחרונים?", now=NOW
        )

        assert result.status == "invalid_model_response"
        assert leak not in result.answer
        assert result.insufficient_evidence is True


class TestHybrid:
    def test_a_structured_fact_survives_a_gateway_failure(
        self,
        db: Session,
        session_factory: sessionmaker[Session],
        backend: DeterministicFakeEmbeddingBackend,
        schema_engine: Engine,
    ) -> None:
        """Retrieval succeeded; only the phrasing failed.

        The number is authoritative and must survive. The narrative half did
        not happen, and the answer has to say so rather than reading as a
        complete account.
        """
        db.add(Team(team_key="p", display_name="פלטפורמה", servicenow_group_sys_id=TEAM_PLATFORM))
        _seed(db, count=6, prefix="60")
        db.commit()
        assert builder(session_factory, backend).build().activated

        result = _service(session_factory, backend, Gateway(fail=True)).ask(
            "כמה שינויים עשה צוות פלטפורמה ומה קרה בהם?", now=NOW
        )

        assert result.route == "hybrid"
        assert "6" in result.answer, "the authoritative number was lost"
        assert result.status == "partial", "a half-answered question was reported as complete"
        assert "אינו זמין" in result.answer, "the missing narrative half was not disclosed"
        assert _facts(result)[0]["value"] == 6

    def test_only_the_facts_are_cited_by_a_rendered_answer(
        self,
        db: Session,
        session_factory: sessionmaker[Session],
        backend: DeterministicFakeEmbeddingBackend,
        schema_engine: Engine,
    ) -> None:
        """The renderer describes facts and nothing else.

        Retrieved records were never referred to, so showing their cards would
        make the answer look better sourced than it is - the policy CV-11-005
        established, applied to this path too.
        """
        db.add(Team(team_key="p", display_name="פלטפורמה", servicenow_group_sys_id=TEAM_PLATFORM))
        _seed(db, count=4, prefix="70")
        db.commit()
        assert builder(session_factory, backend).build().activated

        result = _service(session_factory, backend, Gateway(fail=True)).ask(
            "כמה שינויים עשה צוות פלטפורמה ומה קרה בהם?", now=NOW
        )

        assert [source["evidence_id"] for source in result.sources] == ["Q1"]

    def test_a_hybrid_turn_with_no_index_and_no_gateway_still_counts(
        self,
        db: Session,
        session_factory: sessionmaker[Session],
        backend: DeterministicFakeEmbeddingBackend,
        schema_engine: Engine,
    ) -> None:
        """Both optional halves gone; the authoritative half remains."""
        db.add(Team(team_key="p", display_name="פלטפורמה", servicenow_group_sys_id=TEAM_PLATFORM))
        _seed(db, count=8, prefix="80")
        db.commit()
        # Deliberately not indexed.

        result = _service(session_factory, backend, None).ask(
            "כמה שינויים עשה צוות פלטפורמה ומה קרה בהם?", now=NOW
        )

        assert result.status == "partial"
        assert "8" in result.answer


class TestSemanticStillFailsTruthfully:
    @pytest.mark.parametrize("gateway", ABSENT_MODEL)
    def test_no_answer_is_invented_when_the_model_is_required(
        self,
        db: Session,
        session_factory: sessionmaker[Session],
        backend: DeterministicFakeEmbeddingBackend,
        schema_engine: Engine,
        gateway: Gateway | None,
    ) -> None:
        """The other half of the contract.

        A narrative question has no deterministic fallback - there is no fact
        to render - so the outage is reported as itself. The fix must not have
        turned "the model is down" into a licence to answer anyway.
        """
        _seed(db, count=3, prefix="90")
        db.commit()
        assert builder(session_factory, backend).build().activated

        result = _service(session_factory, backend, gateway).ask(
            "מה קרה בשינויים האחרונים?", now=NOW
        )

        assert result.status == "gateway_unavailable"
        assert result.insufficient_evidence is True
        assert result.sources == []

    @pytest.mark.parametrize("gateway", ABSENT_MODEL)
    def test_a_clarification_is_unaffected(
        self,
        db: Session,
        session_factory: sessionmaker[Session],
        backend: DeterministicFakeEmbeddingBackend,
        schema_engine: Engine,
        gateway: Gateway | None,
    ) -> None:
        """It never needed the model in the first place."""
        _seed(db, count=1, prefix="95")
        db.commit()
        assert builder(session_factory, backend).build().activated

        result = _service(session_factory, backend, gateway).ask("כמה שינויים לפי אזור?", now=NOW)
        assert result.status == "clarification"
