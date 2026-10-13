"""The prompt the model gets, and what happens to what it sends back.

Two halves, and the second is the one that matters. The prompt makes the
model's task small; the code after it assumes the model ignored every
instruction anyway. Both are tested here because the guarantee - an answer only
ever cites what CloudVision supplied - is enforced in the second half and only
*encouraged* in the first.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import UTC, datetime

import pytest

from app.services.ai.exceptions import LLMGatewayUnavailableError
from app.services.ai.gateway_types import GatewayCompletion
from app.services.assistant.evidence import (
    SEMANTIC,
    EvidencePackage,
    RecordEvidence,
)
from app.services.assistant.generation import (
    AnswerUnavailableError,
    InvalidModelResponseError,
    build_prompt,
    generate,
)
from app.services.assistant.plans import (
    PlanFilters,
    QuestionPlan,
    Route,
    StructuredOperation,
    TimeAxis,
    TimeRange,
)
from app.services.assistant.structured_queries import StructuredFact

NOW = datetime(2026, 8, 1, 12, 0, tzinfo=UTC)


@dataclass
class StubGateway:
    """Answers with whatever it was told to, and remembers the prompt."""

    reply: str = '{"answer": "תשובה", "cited_evidence_ids": ["S1"], "insufficient_evidence": false}'
    model_id: str = "stub-assistant"
    prompts: list[str] = field(default_factory=list)
    fail: bool = False

    def complete(self, prompt: str) -> GatewayCompletion:
        self.prompts.append(prompt)
        if self.fail:
            raise LLMGatewayUnavailableError("the gateway is down")
        return GatewayCompletion(content=self.reply, model_id=self.model_id, latency_ms=1.0)


def _plan(route: Route = Route.SEMANTIC, **kwargs: object) -> QuestionPlan:
    asked = str(kwargs.pop("question", "מה קרה?"))
    return QuestionPlan(
        route=route,
        question=asked,
        normalized_question=" ".join(asked.split()),
        **kwargs,  # type: ignore[arg-type]
    )


def _record(evidence_id: str = "S1", excerpt: str = "database migration failed") -> RecordEvidence:
    return RecordEvidence(
        evidence_id=evidence_id,
        evidence_type=SEMANTIC,
        source_kind="servicenow",
        source_table="change_request",
        source_identity="a" * 32,
        source_reference="CHG0012345",
        excerpts=[excerpt],
    )


def _fact(evidence_id: str = "Q1", value: int = 4) -> StructuredFact:
    return StructuredFact(
        evidence_id=evidence_id,
        operation=StructuredOperation.COUNT_RECORDS,
        table="change_request",
        value=value,
        filters=PlanFilters(),
        contributing_count=value,
    )


class TestPromptContents:
    def test_an_empty_package_tells_the_model_there_is_nothing(self) -> None:
        """The failure this design exists to prevent looks most like success.

        Asked to be resourceful about an empty package, a model will describe
        a perfectly plausible change request that does not exist.
        """
        prompt = build_prompt("מה קרה?", EvidencePackage(), _plan())
        assert "אין ראיות זמינות" in prompt

    def test_english_only_answer_is_retried_then_refused(self) -> None:
        gateway = StubGateway(
            reply=(
                '{"answer":"Redis is an in-memory database.",'
                '"cited_evidence_ids":[],"insufficient_evidence":false}'
            )
        )
        with pytest.raises(InvalidModelResponseError, match="Hebrew"):
            generate(gateway, "מהו Redis?", EvidencePackage(), _plan())
        assert len(gateway.prompts) == 2

    def test_a_populated_package_does_not_claim_emptiness(self) -> None:
        package = EvidencePackage()
        package.records.append(_record())
        prompt = build_prompt("מה קרה?", package, _plan())
        assert "אין ראיות זמינות" not in prompt

    def test_retrieved_records_appear_under_their_citation_ids(self) -> None:
        package = EvidencePackage()
        package.records.append(_record())
        prompt = build_prompt("מה קרה?", package, _plan())
        assert "[S1]" in prompt
        assert "CHG0012345" in prompt
        assert "database migration failed" in prompt

    def test_a_structured_fact_is_marked_as_precomputed(self) -> None:
        """The model may say what a number means. It may not recompute it."""
        package = EvidencePackage()
        package.facts.append(_fact(value=4))
        prompt = build_prompt("כמה?", package, _plan())
        assert "[Q1]" in prompt
        assert "אל תשנה" in prompt
        assert "4" in prompt

    def test_an_applied_time_window_is_stated(self) -> None:
        """A reader must be able to see which range produced the answer."""
        window = TimeRange(NOW, NOW.replace(hour=23), TimeAxis.CREATED, label="היום")
        prompt = build_prompt("מה קרה היום?", EvidencePackage(), _plan(time_range=window))
        assert "טווח זמן שהוחל" in prompt
        assert "היום" in prompt

    def test_no_window_means_no_window_line(self) -> None:
        """An unconstrained question must not appear to have been constrained."""
        assert "טווח זמן שהוחל" not in build_prompt("מה קרה?", EvidencePackage(), _plan())

    def test_the_question_reaches_the_model(self) -> None:
        assert "מה קרה בשרת?" in build_prompt("מה קרה בשרת?", EvidencePackage(), _plan())

    def test_the_prompt_forbids_general_knowledge(self) -> None:
        """The instruction is not the enforcement, but it should still be there."""
        prompt = build_prompt("מה קרה?", EvidencePackage(), _plan())
        assert "אל תשתמש בידע כללי" in prompt

    def test_the_prompt_carries_no_gateway_details(self) -> None:
        """Nothing about how to reach the model belongs in what it is sent."""
        package = EvidencePackage()
        package.records.append(_record())
        prompt = build_prompt("מה קרה?", package, _plan())
        for leak in ("api_key", "Authorization", "Bearer", "http://", "https://"):
            assert leak not in prompt


class TestParsingTheReply:
    def test_a_clean_json_reply_is_read(self) -> None:
        package = EvidencePackage()
        package.records.append(_record())
        answer = generate(StubGateway(), "מה קרה?", package, _plan())
        assert answer.answer == "תשובה [S1]"  # the marker is put beside the claim
        assert answer.cited_evidence_ids == ["S1"]
        assert answer.model_id == "stub-assistant"

    def test_json_wrapped_in_prose_is_still_read(self) -> None:
        """Models fence their JSON. That is not a reason to lose a good answer."""
        gateway = StubGateway(
            reply='בטח! הנה: ```json\n{"answer": "ארבעה", "cited_evidence_ids": ["S1"], '
            '"insufficient_evidence": false}\n``` בהצלחה'
        )
        package = EvidencePackage()
        package.records.append(_record())
        answer = generate(gateway, "כמה?", package, _plan())
        assert answer.answer == "ארבעה [S1]"
        assert answer.cited_evidence_ids == ["S1"]


class TestMalformedOutputIsRefused:
    """A reply that does not validate is a failure, not prose.

    This is the corrected contract. The previous behaviour fell back to the raw
    gateway text with no citations and ``insufficient_evidence`` false, which
    put unvalidated model output in front of a user as a normal grounded
    company answer - identical in the UI to one the backend stands behind.
    Every case below must instead raise, so the caller can report it as what it
    is.
    """

    @pytest.mark.parametrize(
        ("label", "reply"),
        [
            ("prose with no JSON at all", "ארבעה שינויים"),
            ("malformed JSON", '{"answer": broken'),
            ("fenced but malformed", '```json\n{"answer": "x",}\n```'),
            ("valid JSON that is not an object", '["answer"]'),
            ("missing the answer field", '{"cited_evidence_ids": ["S1"]}'),
            ("empty answer", '{"answer": "   ", "cited_evidence_ids": []}'),
            ("answer of the wrong type", '{"answer": 42, "cited_evidence_ids": []}'),
            ("citations not a list", '{"answer": "x", "cited_evidence_ids": "S1"}'),
            ("citations not strings", '{"answer": "x", "cited_evidence_ids": [1, 2]}'),
            ("insufficient flag not boolean", '{"answer": "x", "insufficient_evidence": "yes"}'),
            ("empty content", ""),
            ("whitespace only", "   \n  "),
        ],
    )
    def test_it_raises_instead_of_answering(self, label: str, reply: str) -> None:
        package = EvidencePackage()
        package.records.append(_record())
        with pytest.raises(InvalidModelResponseError):
            generate(StubGateway(reply=reply), "כמה?", package, _plan())
        assert label  # names the case in the failure output

    def test_an_outage_and_a_bad_reply_are_different_exceptions(self) -> None:
        """Diagnosed differently, so they must not be one error.

        A broken endpoint is an operator's problem; a model that cannot follow
        a response contract is a prompt or model problem.
        """
        package = EvidencePackage()
        package.records.append(_record())
        with pytest.raises(AnswerUnavailableError):
            generate(StubGateway(fail=True), "כמה?", package, _plan())
        with pytest.raises(InvalidModelResponseError):
            generate(StubGateway(reply="not json"), "כמה?", package, _plan())


class TestCitationsAreNotTakenOnTrust:
    def test_a_citation_outside_the_package_is_dropped(self) -> None:
        """``S7`` against a one-record package is a plausible string, not a source."""
        gateway = StubGateway(
            reply='{"answer": "לפי S7", "cited_evidence_ids": ["S7"], '
            '"insufficient_evidence": false}'
        )
        package = EvidencePackage()
        package.records.append(_record())
        answer = generate(gateway, "מה קרה?", package, _plan())
        assert answer.cited_evidence_ids == []

    def test_valid_citations_survive_alongside_invented_ones(self) -> None:
        gateway = StubGateway(
            reply='{"answer": "לפי S1 ו-S9", "cited_evidence_ids": ["S1", "S9"], '
            '"insufficient_evidence": false}'
        )
        package = EvidencePackage()
        package.records.append(_record())
        answer = generate(gateway, "מה קרה?", package, _plan())
        assert answer.cited_evidence_ids == ["S1"]


class TestInsufficientEvidence:
    def test_an_empty_package_is_insufficient_whatever_the_model_says(self) -> None:
        """The model does not get a vote on whether evidence existed.

        A confident answer over an empty package is precisely the case the flag
        exists to catch, so the backend's view wins.
        """
        gateway = StubGateway(
            reply='{"answer": "היו ארבעה שינויים", "cited_evidence_ids": [], '
            '"insufficient_evidence": false}'
        )
        answer = generate(gateway, "כמה?", EvidencePackage(), _plan())
        assert answer.insufficient_evidence

    def test_the_model_may_still_declare_insufficiency_over_real_evidence(self) -> None:
        """Evidence existing does not mean it answered the question asked."""
        gateway = StubGateway(
            reply='{"answer": "לא ברור", "cited_evidence_ids": [], "insufficient_evidence": true}'
        )
        package = EvidencePackage()
        package.records.append(_record())
        assert generate(gateway, "מה קרה?", package, _plan()).insufficient_evidence


class TestClarification:
    def test_a_clarification_never_costs_a_model_call(self) -> None:
        """The clarification was written by code that knows why it stopped.

        Asking a model to phrase it risks it answering the question instead,
        which is the one thing the clarification route exists to avoid.
        """
        gateway = StubGateway()
        plan = QuestionPlan(
            route=Route.CLARIFICATION,
            question="מה עשה צוות אחסון?",
            normalized_question="מה עשה צוות אחסון?",
            clarification_question="לאיזה צוות אחסון התכוונת?",
        )
        answer = generate(gateway, "מה עשה צוות אחסון?", EvidencePackage(), plan)
        assert gateway.prompts == []
        assert answer.answer == "לאיזה צוות אחסון התכוונת?"
        assert answer.cited_evidence_ids == []
        assert not answer.insufficient_evidence


class TestGatewayFailure:
    def test_a_transport_failure_is_raised_as_unavailable(self) -> None:
        """Distinct from an unusable answer on purpose.

        A broken endpoint is an outage an operator should see, not a parsing
        problem to be swallowed into a counter nobody reads.
        """
        package = EvidencePackage()
        package.records.append(_record())
        with pytest.raises(AnswerUnavailableError):
            generate(StubGateway(fail=True), "מה קרה?", package, _plan())
