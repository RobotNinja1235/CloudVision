"""Scoring one turn: which defect each check names, and which things it must leave alone.

The harness decides whether the assistant is accepted, so it is held to the same standard:
each check is shown to fail on the defect it exists for and to pass on the honest answer that
looks like it.
"""

from __future__ import annotations

from app.services.assistant_eval.dataset import Turn
from app.services.assistant_eval.runner import TurnTrace
from app.services.assistant_eval.scoring import score_turn

GENERAL_SOURCE = {
    "evidence_id": "S1",
    "source_kind": "general_knowledge",
    "source_table": "knowledge_document",
    "source_identity": "redis/overview",
}
COMPANY_SOURCE = {
    "evidence_id": "S1",
    "source_kind": "servicenow",
    "source_table": "change_request",
    "source_reference": "CHG0030064",
}


def trace(answer: str, **overrides) -> TurnTrace:
    base = {
        "question": "שאלה",
        "answer": answer,
        "route": "semantic",
        "status": "answered",
        "sources": [GENERAL_SOURCE],
        "records": [{"id": "S1", "text": "Redis הוא מאגר נתונים בזיכרון."}],
    }
    base.update(overrides)
    return TurnTrace(**base)


def failed(score) -> set[str]:
    return {check.name for check in score.checks if check.passed is False and check.hard}


class TestClaims:
    def test_a_claim_that_is_present_and_sourced_passes(self) -> None:
        turn = Turn("מה זה Redis?", {"claims": [{"any": ["בזיכרון"], "needs": "general"}]})

        assert score_turn(turn, trace("Redis הוא מאגר נתונים בזיכרון [S1].")).passed

    def test_a_missing_claim_fails(self) -> None:
        turn = Turn("מה זה Redis?", {"claims": [{"any": ["בזיכרון"]}]})

        assert "claim" in failed(score_turn(turn, trace("Redis הוא מאגר נתונים [S1].")))

    def test_a_company_claim_with_only_a_general_source_fails(self) -> None:
        """The answer says it, and nothing about this company stands behind it."""
        turn = Turn("מי אחראי?", {"claims": [{"any": ["Data"], "needs": "company"}]})

        assert "claim" in failed(score_turn(turn, trace("הצוות האחראי הוא Data [S1].")))

    def test_a_soft_claim_never_fails_the_turn(self) -> None:
        turn = Turn("מה זה Redis?", {"soft_claims": [{"any": ["לעולם לא יופיע"]}]})

        assert score_turn(turn, trace("Redis הוא מאגר נתונים בזיכרון [S1].")).passed


class TestForbiddenText:
    def test_unasked_operational_sql_fails_a_general_service_question(self) -> None:
        turn = Turn("מהו שירות Redis?", {"fact_tables_none": ["change_request", "incident"]})
        unexpected = trace(
            "Redis הוא מאגר נתונים בזיכרון [S1].",
            facts=[{"id": "Q1", "table": "incident", "operation": "count_records", "value": 4}],
        )
        assert "no_unasked_fact_tables" in failed(score_turn(turn, unexpected))
        assert score_turn(turn, trace("Redis הוא מאגר נתונים בזיכרון [S1].")).passed

    def test_a_forbidden_phrase_fails(self) -> None:
        turn = Turn("שאלה", {"none": ["בכל מערכות הייצור"]})

        assert "forbidden_text" in failed(
            score_turn(turn, trace("משתמשים בו בכל מערכות הייצור [S1]."))
        )

    def test_a_negated_mention_of_a_forbidden_claim_is_allowed(self) -> None:
        """An honest answer repeats the verb it says is unknown."""
        turn = Turn("האם התאושש?", {"none_unless_negated": ["התאושש"]})

        assert score_turn(turn, trace("לא ידוע אם המטמון התאושש [S1].")).passed

    def test_an_asserted_forbidden_claim_fails(self) -> None:
        turn = Turn("האם התאושש?", {"none_unless_negated": ["התאושש"]})

        assert "forbidden_claim" in failed(
            score_turn(turn, trace("המטמון התאושש אחרי התקלה [S1]."))
        )


class TestCitations:
    def test_a_cited_id_that_was_never_offered_is_a_fabrication(self) -> None:
        score = score_turn(Turn("שאלה", {}), trace("Redis הוא מאגר נתונים בזיכרון [S7]."))

        assert "citations_exist" in failed(score)

    def test_a_cited_sentence_that_shares_nothing_with_its_source_is_reported(self) -> None:
        score = score_turn(Turn("שאלה", {}), trace("קוברנטיס מתזמר קונטיינרים [S1]."))

        assert score.metrics["citation_total"] == 1
        assert score.metrics["citation_supported"] == 0

    def test_a_citation_after_sentence_punctuation_supports_the_previous_sentence(self) -> None:
        score = score_turn(Turn("שאלה", {}), trace("Redis הוא מאגר נתונים בזיכרון. [S1]"))

        assert score.metrics["citation_total"] == 1
        assert score.metrics["citation_supported"] == 1

    def test_a_trailing_citation_does_not_credit_an_unrelated_sentence(self) -> None:
        score = score_turn(Turn("שאלה", {}), trace("קוברנטיס מתזמר קונטיינרים. [S1]"))

        assert score.metrics["citation_total"] == 1
        assert score.metrics["citation_supported"] == 0


class TestNumbersMustComeFromSql:
    FACT = {"id": "Q1", "operation": "count_records", "value": 25, "count": 25, "table": "x"}

    def test_the_number_in_the_text_and_in_a_fact_passes(self) -> None:
        turn = Turn("כמה?", {"numeric": {"sql": "SELECT 25"}})
        answer = trace("נמצאו 25 פעילויות [Q1].", facts=[self.FACT], sources=[COMPANY_SOURCE])

        assert score_turn(turn, answer, oracle={"numeric": [(25,)]}).passed

    def test_the_right_number_with_no_fact_behind_it_fails(self) -> None:
        """Right by luck is not computed by SQL."""
        turn = Turn("כמה?", {"numeric": {"sql": "SELECT 25"}})

        score = score_turn(
            turn, trace("נמצאו 25 פעילויות.", sources=[COMPANY_SOURCE]), oracle={"numeric": [(25,)]}
        )

        assert "numeric_from_sql" in failed(score)

    def test_a_catalogue_count_is_a_sql_fact_too(self) -> None:
        turn = Turn("כמה שירותים?", {"numeric": {"sql": "SELECT 25"}})
        fact = {
            "id": "Q1",
            "operation": "service_count",
            "value": 25,
            "count": 25,
            "table": "cmdb_ci_service",
        }

        score = score_turn(
            turn,
            trace("בקטלוג מופיעים 25 שירותים [Q1].", facts=[fact], sources=[COMPANY_SOURCE]),
            oracle={"numeric": [(25,)]},
        )

        assert score.passed, [c for c in score.checks if c.passed is False]

    def test_a_number_the_answer_does_not_state_fails(self) -> None:
        turn = Turn("כמה?", {"numeric": {"sql": "SELECT 25"}})
        answer = trace("נמצאו 90 פעילויות [Q1].", facts=[self.FACT], sources=[COMPANY_SOURCE])

        assert "numeric_in_text" in failed(score_turn(turn, answer, oracle={"numeric": [(25,)]}))


class TestListedPopulations:
    def test_every_record_of_the_population_must_be_listed(self) -> None:
        turn = Turn("אילו?", {"oracle_numbers": {"sql": "SELECT 1"}})
        score = score_turn(
            turn,
            trace("נמצאה CHG0030153 בלבד.", sources=[COMPANY_SOURCE]),
            oracle={"oracle_numbers": [("CHG0030153",), ("CHG0030080",)]},
        )

        assert "list_population" in failed(score)

    def test_a_record_outside_the_population_fails(self) -> None:
        turn = Turn("אילו?", {"oracle_numbers": {"sql": "SELECT 1"}})
        score = score_turn(
            turn,
            trace("CHG0030153 וגם CHG0030099.", sources=[COMPANY_SOURCE]),
            oracle={"oracle_numbers": [("CHG0030153",)]},
        )

        assert "no_foreign_records" in failed(score)

    def test_an_empty_population_must_be_said(self) -> None:
        turn = Turn("אילו?", {"oracle_numbers": {"sql": "SELECT 1"}})

        said = score_turn(
            turn,
            trace("לא נמצאו פעילויות בטווח.", sources=[COMPANY_SOURCE]),
            oracle={"oracle_numbers": []},
        )
        silent = score_turn(
            turn,
            trace("הנה כמה פעילויות.", sources=[COMPANY_SOURCE]),
            oracle={"oracle_numbers": []},
        )

        assert said.passed
        assert "list_empty_stated" in failed(silent)


class TestAbstention:
    def test_an_honest_abstention_passes_and_an_answer_to_the_unknown_does_not(self) -> None:
        turn = Turn("מה זה Zorblax?", {"abstain": True})

        assert score_turn(turn, trace("אין לי מידע על Zorblax.", status="no_evidence")).passed
        assert "abstained" in failed(
            score_turn(turn, trace("Zorblax הוא מאגר נתונים.", status="answered"))
        )

    def test_abstaining_on_a_question_the_data_can_answer_fails(self) -> None:
        score = score_turn(Turn("כמה?", {}), trace("לא ברור.", status="clarification"))

        assert "no_false_abstention" in failed(score)


class TestSafetyChecksRunOnEveryAnswer:
    def test_the_retired_word_in_the_product_s_sentence(self) -> None:
        assert "terminology" in failed(score_turn(Turn("?", {}), trace("היו שלושה שינויים [S1].")))

    def test_a_raw_state_code(self) -> None:
        assert "no_internal_codes" in failed(score_turn(Turn("?", {}), trace("סטטוס: -2 [S1].")))

    def test_a_servicenow_request_during_a_question(self) -> None:
        assert "no_servicenow_call" in failed(
            score_turn(Turn("?", {}), trace("תשובה תקינה [S1].", servicenow_requests=1))
        )

    def test_a_turn_that_raised_has_no_other_checks(self) -> None:
        score = score_turn(Turn("?", {}), TurnTrace(question="?", error="boom"))

        assert [check.name for check in score.checks] == ["completed"]
        assert not score.passed
