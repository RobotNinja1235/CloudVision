"""What a named record is allowed to say about the question asked of it.

A record answers from its own fields or says that it has none. These are the cases the
held-out run found answered with a bare card: a success question phrased with the other
spelling, a question about a cause, and two records asked about together.
"""

from __future__ import annotations

from datetime import UTC, datetime

import pytest

from app.models.servicenow import CHANGE_TABLE, INCIDENT_TABLE, PROBLEM_TABLE
from app.services.assistant import record_answers
from app.services.assistant.plans import PlanFilters, StructuredOperation
from app.services.assistant.rendering import render_fact, render_record
from app.services.assistant.structured_queries import StructuredFact

NOW = datetime(2026, 10, 8, 12, 0, tzinfo=UTC)


def _change(**overrides) -> dict:
    row = {
        "number": "CHG0030064",
        "state": -1,
        "service": "Redis",
        "team": "Data",
        "planned_start": "2026-09-29T09:46:00+00:00",
        "planned_end": "2026-09-29T12:16:00+00:00",
        "actual_start": "2026-09-29T09:46:00+00:00",
        "actual_end": None,
    }
    row.update(overrides)
    return row


def _problem(**overrides) -> dict:
    row = {
        "number": "PRB0040062",
        "short_description": "Replication Lag ב-PostgreSQL Standby",
        "state": 101,
        "service": "PostgreSQL",
        "team": "Data",
        "opened_at": "2026-09-08T17:46:00+00:00",
    }
    row.update(overrides)
    return row


class TestSuccessQuestionsInEitherSpelling:
    @pytest.mark.parametrize(
        "question",
        [
            "האם הפעילות CHG0030064 הצליחה?",
            "האם הפעילות CHG0030064 בוצעה בהצלחה?",
            "האם הפעילות CHG0030064 נכשלה?",
            "did the change succeed?",
        ],
    )
    def test_each_is_a_question_about_the_outcome(self, question: str) -> None:
        assert record_answers.asks_about_record(question)

    def test_the_answer_says_that_no_outcome_is_recorded(self) -> None:
        answer = record_answers.assess(
            _change(state=3, actual_end="2026-09-29T12:00:00+00:00"),
            CHANGE_TABLE,
            "האם הפעילות CHG0030064 הצליחה?",
            now=NOW,
        )

        assert "אי אפשר לקבוע" in answer.direct
        assert "אין תיעוד של תוצאת הביצוע" in answer.direct
        # Said as a limit of the data, never as a result.
        assert "הצליחה." not in answer.direct


class TestCauseQuestions:
    @pytest.mark.parametrize(
        "question",
        [
            "מה הסיבה שהוגדרה לתקלה PRB0040062?",
            "מה הסיבה לתקלה PRB0040062",
            "מה גרם לתקלה PRB0040062?",
            "מהי סיבת השורש של PRB0040062?",
            "what is the root cause of PRB0040062?",
        ],
    )
    def test_each_asks_for_the_cause(self, question: str) -> None:
        assert record_answers.asks_cause(question)

    @pytest.mark.parametrize(
        "question",
        ["מי מטפל בתקלה PRB0040062?", "מה הסטטוס של PRB0040062?", "מתי נפתחה PRB0040062?"],
    )
    def test_other_questions_about_a_record_are_not(self, question: str) -> None:
        assert not record_answers.asks_cause(question)

    def test_an_empty_cause_field_is_stated_and_is_not_filled_in_from_the_title(self) -> None:
        answer = record_answers.assess(
            _problem(cause=""), PROBLEM_TABLE, "מה הסיבה שהוגדרה לתקלה PRB0040062?", now=NOW
        )

        assert "לא תועדה סיבה" in answer.direct
        assert "Replication" not in answer.direct
        assert "הסיבה היא" not in answer.direct

    def test_a_recorded_cause_is_quoted_as_what_the_record_says(self) -> None:
        answer = record_answers.assess(
            _problem(cause="Unknown user changes caused performance issues"),
            PROBLEM_TABLE,
            "מה הסיבה לתקלה PRB0040062?",
            now=NOW,
        )

        assert "הסיבה שנרשמה בשדה הסיבה של התקלה PRB0040062" in answer.direct
        assert "Unknown user changes caused performance issues" in answer.direct

    def test_a_dataset_with_no_cause_field_says_so(self) -> None:
        answer = record_answers.assess(
            {"number": "INC0000001", "state": 2},
            INCIDENT_TABLE,
            "מה הסיבה לטיקט INC0000001?",
            now=NOW,
        )

        assert "אין שדה שמתעד סיבה" in answer.direct

    def test_the_card_of_a_problem_shows_its_cause_when_it_has_one(self) -> None:
        assert "סיבה שנרשמה: Intermittent issue" in render_record(
            _problem(cause="Intermittent issue"), PROBLEM_TABLE
        )
        assert "סיבה שנרשמה" not in render_record(_problem(cause=""), PROBLEM_TABLE)


class TestRelationQuestions:
    @pytest.mark.parametrize(
        "question",
        [
            "האם יש קשר בין הפעילות CHG0030064 לתקלה PRB0040061?",
            "האם הפעילות CHG0030064 קשורה לתקלה PRB0040061?",
            "האם יש פעילות מתוכננת שמטפלת בתקלה PRB0040062?",
            "האם הפעילות גרמה לתקלה?",
        ],
    )
    def test_each_asks_about_a_link(self, question: str) -> None:
        assert record_answers.asks_relation(question)

    def test_a_question_about_who_handles_a_record_is_not_a_link(self) -> None:
        assert not record_answers.asks_relation("מי מטפל בתקלה PRB0040062?")

    def test_the_note_says_that_no_link_is_recorded(self) -> None:
        note = record_answers.relation_note([_change(), _problem(service="Redis")])

        assert "לא נמצא קשר מפורש" in note
        assert "אי אפשר לאמת" in note

    def test_a_shared_service_is_stated_as_a_coincidence_and_not_as_a_link(self) -> None:
        note = record_answers.relation_note([_change(), _problem(service="Redis")])

        assert "אותו שירות (Redis)" in note
        assert "אינה מוכיחה קשר" in note

    def test_different_services_are_named(self) -> None:
        note = record_answers.relation_note([_change(), _problem()])

        assert "שירותים שונים: Redis, PostgreSQL" in note
        assert "אותו שירות" not in note

    def test_one_record_gets_the_plain_statement(self) -> None:
        note = record_answers.relation_note([_problem()])

        assert "לא נמצא קשר מפורש" in note
        assert "שירות" not in note.split("ביניהן.")[-1]


class TestListingText:
    def _fact(self, rows: list[dict], **filters) -> StructuredFact:
        return StructuredFact(
            evidence_id="Q1",
            operation=StructuredOperation.LIST_RECORDS,
            table="sc_req_item",
            value=rows,
            unit="records",
            filters=PlanFilters(**filters),
            contributing_count=len(rows),
            representative=tuple(rows),
        )

    ROW = {
        "sys_id": "r" * 32,
        "number": "RITM0010067",
        "short_description": "הקמת Redis Instance עבור Session Cache",
        "description": "פרויקט Mercury מבקש Redis Instance חדש עבור Sessions.",
        "state": 1,
        "opened_at": "2026-09-08T17:46:00+00:00",
    }

    def test_a_question_about_what_was_asked_shows_what_the_request_says(self) -> None:
        rendered = render_fact(self._fact([self.ROW]), content_question=True)

        assert "פרויקט Mercury מבקש" in rendered

    def test_a_plain_listing_stays_on_one_line_per_record(self) -> None:
        rendered = render_fact(self._fact([self.ROW]))

        assert "Mercury" not in rendered

    def test_a_question_about_who_asked_says_what_the_mirror_cannot(self) -> None:
        rendered = render_fact(
            self._fact([self.ROW]), content_question=True, requester_question=True
        )

        assert "מזהה משתמש" in rendered

    def test_the_verb_agrees_with_one_record(self) -> None:
        one = render_fact(self._fact([self.ROW], text_terms=("Redis",)), content_question=True)

        assert "נמצאה בקשה אחת שמזכירה" in one
        assert "שמזכירות" not in one


class TestParticipantsAreNamedByText:
    """The participants table keeps six plain-text columns (2026-11-07): a person is `u_name`."""

    @staticmethod
    def lines(*rows: dict) -> list[str]:
        return record_answers.render_sections({"participants": list(rows)}, "CHG0030001")

    def test_a_participant_is_named_by_u_name(self) -> None:
        lines = self.lines(
            {
                "u_name": {"value": "Dana Levi", "display_value": "Dana Levi"},
                "u_role": "מנהל פעילות",
            }
        )

        assert lines[-1] == "1. מנהל פעילות: Dana Levi"

    def test_a_row_read_before_the_user_column_went_still_has_its_name(self) -> None:
        lines = self.lines(
            {"u_role": "בודק", "u_user": {"value": "u1", "display_value": "Noa Cohen"}}
        )

        assert lines[-1] == "1. בודק: Noa Cohen"

    def test_a_row_with_no_name_says_only_the_role(self) -> None:
        lines = self.lines({"u_role": "בודק"})

        assert lines[-1] == "1. בודק"
