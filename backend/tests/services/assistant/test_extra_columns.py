"""The columns a person asks a records table to carry, and the answers about one field of a record.

Two things the AI page was asked for (the owner, 2026-11-03):

* **Extra columns** - "עם עמודה של מהות וסיום מתוכנן". A closed catalogue per table (only what the
  rows already hold), at most ``MAX_EXTRA_COLUMNS`` at a time, and every word said about them is
  the code's. A word after "עמודה" that is no column of the table is said, never dropped; a word
  *before* it ("בשירות Redis") is a filter and is never read as a column.
* **A dialogue about one activity** - "מתי היא אמורה להתחיל?", "באיזה שירות?", "מי הצוות האחראי
  עליה?". Each was answered with the wrong thing: the first with "אי אפשר לקבוע שהפעילות בוצעה
  בהצלחה" (the word "להסתיים" read as a report), the second with "לא נמצא שירות בשם 'הפעילות'", the
  third with a service called "יה" (the tail of "עליה"). A field the question asks for is answered
  with that field, before the card.
"""

from __future__ import annotations

import pytest

from app.models.servicenow import CHANGE_TABLE, INCIDENT_TABLE, PROBLEM_TABLE, REQUEST_ITEM_TABLE
from app.services.assistant import record_answers, record_tables, technical_questions
from app.services.assistant.plans import (
    ConversationContext,
    StructuredOperation,
    StructuredRequest,
)
from app.services.assistant.rendering import render_facts
from app.services.assistant.structured_queries import StructuredFact

ZONE = "Asia/Jerusalem"


def keys_of(table: str, question: str) -> tuple[str, ...]:
    return record_tables.ask_columns(table, question).keys


class TestTheColumnsAskedFor:
    def test_a_question_that_does_not_speak_of_columns_asks_for_none(self) -> None:
        ask = record_tables.ask_columns(CHANGE_TABLE, "תראה לי את הפעילויות של השבוע האחרון")

        assert ask == record_tables.ColumnAsk()
        assert record_tables.column_note(CHANGE_TABLE, ask) == ""

    def test_one_column_is_added(self) -> None:
        assert keys_of(CHANGE_TABLE, "הפעילויות של השבוע עם עמודה של מהות") == ("nature",)

    def test_several_are_added_in_the_order_they_were_asked(self) -> None:
        assert keys_of(CHANGE_TABLE, "פעילויות עם העמודות עדכון אחרון, מהות וסיום מתוכנן") == (
            "updated",
            "nature",
            "planned_end",
        )

    @pytest.mark.parametrize(
        "question",
        [
            "פעילויות עם עמודה של מהות וגם סיום מתוכנן",
            "פעילויות עם עמודות: מהות, סיום מתוכנן",
            "פעילויות והוסף עמודה מהות וכן עמודה של סיום מתוכנן",
            "פעילויות עם עמודת מהות ועם עמודת סיום מתוכנן",
            "פעילויות עם העמודה החדשה של המהות והעמודה הנוספת של הסיום המתוכנן",
        ],
    )
    def test_the_little_words_around_a_column_are_read_off(self, question: str) -> None:
        assert keys_of(CHANGE_TABLE, question) == ("nature", "planned_end")

    def test_a_word_the_question_filters_by_is_not_a_column(self) -> None:
        # "בשירות Redis" comes after the marker, but it is no column word ("בשירות" carries a prefix
        # that is not a column's): the list stops there. And "שירות" before it is the filter.
        assert keys_of(CHANGE_TABLE, "פעילויות בשירות Redis עם עמודה של מהות בשירות Redis") == (
            "nature",
        )
        ask = record_tables.ask_columns(CHANGE_TABLE, "פעילויות בשירות Redis עם עמודה של מהות")
        assert ask.present == () and ask.unavailable == ()

    def test_the_same_word_means_the_end_of_the_window_or_the_resolution_by_the_table(self) -> None:
        assert keys_of(CHANGE_TABLE, "עם עמודה של סיום") == ("planned_end",)
        assert keys_of(INCIDENT_TABLE, "עם עמודה של סיום") == ("resolved",)
        assert keys_of(PROBLEM_TABLE, "עם עמודה של פתרון") == ("resolved",)

    def test_latin_words_are_columns_too(self) -> None:
        assert keys_of(INCIDENT_TABLE, "טיקטים עם עמודה של SLA") == ("impact",)
        assert record_tables.ask_columns(REQUEST_ITEM_TABLE, "עם עמודה של cluster").present == (
            "קלאסטר",
        )

    def test_no_more_than_the_limit_is_added_and_the_rest_is_said(self) -> None:
        ask = record_tables.ask_columns(
            CHANGE_TABLE, "פעילויות עם העמודות מהות, סיום מתוכנן, סיום בפועל, עדכון אחרון, תיאור"
        )

        assert len(ask.keys) == record_tables.MAX_EXTRA_COLUMNS == 3
        assert ask.keys == ("nature", "planned_end", "actual_end")
        assert ask.overflow == ("עודכן בתאריך", "תיאור")
        note = record_tables.column_note(CHANGE_TABLE, ask)
        assert "אפשר להוסיף עד 3 עמודות בכל פעם" in note
        assert "עודכן בתאריך" in note and "תיאור" in note

    def test_a_column_asked_twice_is_added_once(self) -> None:
        assert keys_of(CHANGE_TABLE, "עם עמודה של מהות ועמודה של מהות") == ("nature",)

    def test_a_column_the_table_has_no_column_for_is_said_with_what_can_be_added(self) -> None:
        ask = record_tables.ask_columns(CHANGE_TABLE, "פעילויות עם עמודה של פרויקט")

        assert ask.keys == () and ask.unavailable == ("פרויקט",)
        note = record_tables.column_note(CHANGE_TABLE, ask)
        assert "בטבלה של פעילויות אין עמודה של פרויקט" in note
        assert "סיום מתוכנן" in note and "מהות" in note

    def test_a_column_the_table_already_draws_is_said_to_be_there(self) -> None:
        ask = record_tables.ask_columns(INCIDENT_TABLE, "טיקטים עם עמודה של פרויקט")

        assert ask.keys == () and ask.present == ("פרויקט",)
        assert record_tables.column_note(INCIDENT_TABLE, ask) == "העמודה פרויקט כבר בטבלה."

    def test_the_column_marker_without_a_column_says_what_can_be_added(self) -> None:
        ask = record_tables.ask_columns(PROBLEM_TABLE, "תוסיף עמודה")

        assert ask.asked and ask.keys == ()
        note = record_tables.column_note(PROBLEM_TABLE, ask)
        assert note.startswith("אפשר להוסיף לטבלה של תקלות עד 3 עמודות מתוך:")
        assert "סיבה" in note

    def test_what_was_added_is_said_in_the_codes_words(self) -> None:
        one = record_tables.ask_columns(CHANGE_TABLE, "עם עמודה של מהות")
        two = record_tables.ask_columns(CHANGE_TABLE, "עם עמודה של מהות וסיום מתוכנן")

        assert record_tables.column_note(CHANGE_TABLE, one) == "הוספתי לטבלה את העמודה: מהות."
        assert (
            record_tables.column_note(CHANGE_TABLE, two)
            == "הוספתי לטבלה את העמודות: מהות וסיום מתוכנן."
        )

    def test_every_optional_column_is_a_field_every_row_of_its_table_carries(self) -> None:
        # What a row holds (`structured_queries._record_summary`); a column over a field it does not
        # hold would draw a dash for every record, and look like a fault in the data.
        held = {
            CHANGE_TABLE: {
                "planned_end",
                "actual_end",
                "change_type",
                "sys_updated_on",
                "description",
            },
            INCIDENT_TABLE: {"impact_label", "resolved_at", "sys_updated_on", "description"},
            PROBLEM_TABLE: {"resolved_at", "cause", "sys_updated_on", "description"},
            REQUEST_ITEM_TABLE: {"sys_updated_on", "description"},
        }
        for table, columns in record_tables.OPTIONAL_COLUMNS.items():
            assert {column.field for column in columns} == held[table], table

    def test_no_optional_column_has_the_key_of_a_column_of_its_own_table(self) -> None:
        for table, columns in record_tables.OPTIONAL_COLUMNS.items():
            own = {column.key for column in record_tables.RECORD_TABLE_COLUMNS[table]}
            extra = {column.key for column in columns}
            assert not own & extra, table
            assert len(extra) == len(columns), table

    def test_every_word_of_a_column_leads_to_a_key_some_table_has(self) -> None:
        every_key = {
            column.key
            for table in record_tables.RECORD_TABLE_COLUMNS
            for column in (
                *record_tables.RECORD_TABLE_COLUMNS[table],
                *record_tables.OPTIONAL_COLUMNS.get(table, ()),
            )
        }
        for word, keys in record_tables._COLUMN_WORDS.items():
            assert keys and set(keys) <= every_key, word


class TestTheColumnsOfAListing:
    def test_a_table_is_drawn_with_its_own_columns_and_then_the_ones_asked_for(self) -> None:
        labels = [
            column["label"]
            for column in record_tables.column_payload(CHANGE_TABLE, ("nature", "planned_end"))
        ]

        assert labels == [
            "מספר",
            "שם",
            "סטטוס",
            "צוות",
            "שירות",
            "התחלה מתוכננת",
            "התחלה בפועל",
            "מהות",
            "סיום מתוכנן",
        ]

    def test_without_extra_columns_nothing_changes(self) -> None:
        for table in record_tables.RECORD_TABLE_COLUMNS:
            assert record_tables.column_payload(table) == record_tables.column_payload(table, ())

    def test_a_key_the_table_does_not_offer_is_dropped_and_a_key_twice_is_one_column(self) -> None:
        labels = [
            column["label"]
            for column in record_tables.column_payload(
                INCIDENT_TABLE, ("planned_end", "impact", "impact", "resolved")
            )
        ]

        assert labels[-2:] == ["SLA", "נפתר בתאריך"]
        assert "סיום מתוכנן" not in labels

    def test_the_limit_holds_whatever_is_asked(self) -> None:
        base = len(record_tables.column_payload(CHANGE_TABLE))
        payload = record_tables.column_payload(
            CHANGE_TABLE, ("planned_end", "actual_end", "nature", "updated", "description")
        )

        assert len(payload) == base + record_tables.MAX_EXTRA_COLUMNS

    def test_the_end_in_fact_is_drawn_only_for_an_activity_that_ended(self) -> None:
        column = next(
            item
            for item in record_tables.column_payload(CHANGE_TABLE, ("actual_end",))
            if item["key"] == "actual_end"
        )

        assert column["visible_when"] == {"field": "state", "in": [3]}

    def test_a_stored_listing_keeps_the_columns_it_was_drawn_with(self) -> None:
        listing = {
            "operation": "list_records",
            "source_table": CHANGE_TABLE,
            "value": [],
            "representative_records": [],
            "columns": record_tables.column_payload(CHANGE_TABLE, ("nature", "updated")),
        }

        brought_up = record_tables.normalised(listing)

        assert [column["key"] for column in brought_up["columns"][-2:]] == ["nature", "updated"]
        assert len(brought_up["columns"]) == len(record_tables.column_payload(CHANGE_TABLE)) + 2

    def test_a_stored_listing_from_before_extra_columns_gets_the_tables_own(self) -> None:
        listing = {
            "operation": "list_records",
            "source_table": INCIDENT_TABLE,
            "value": [],
            "representative_records": [],
        }

        assert record_tables.normalised(listing)["columns"] == record_tables.column_payload(
            INCIDENT_TABLE
        )

    def test_a_stored_key_the_table_does_not_offer_is_not_carried(self) -> None:
        listing = {
            "operation": "list_records",
            "source_table": INCIDENT_TABLE,
            "value": [],
            "representative_records": [],
            "columns": [{"key": "number"}, {"key": "planned_end"}, {"key": "nope"}],
        }

        keys = [column["key"] for column in record_tables.normalised(listing)["columns"]]

        assert "planned_end" not in keys and "nope" not in keys


class TestAListingFactAndItsPlan:
    def fact(self, *extra: str) -> StructuredFact:
        return StructuredFact(
            evidence_id="Q1",
            operation=StructuredOperation.LIST_RECORDS,
            table=CHANGE_TABLE,
            value=[
                {
                    "sys_id": "a" * 32,
                    "number": "CHG0000001",
                    "short_description": "Upgrade",
                    "state": -3,
                    "state_label": "ממתין לביצוע",
                    "change_type": "תחזוקה",
                    "planned_end": "2026-11-02T06:00:00+00:00",
                    "service": "Object Storage",
                    "team": "Storage",
                }
            ],
            unit="records",
            contributing_count=1,
            extra_columns=extra,
        )

    def test_the_listing_carries_the_columns_in_its_payload(self) -> None:
        payload = self.fact("nature", "planned_end").as_dict()

        assert [column["key"] for column in payload["columns"][-2:]] == ["nature", "planned_end"]

    def test_the_listing_without_them_carries_the_tables_own(self) -> None:
        assert self.fact().as_dict()["columns"] == record_tables.column_payload(CHANGE_TABLE)

    def test_the_answer_says_what_was_added_under_the_table(self) -> None:
        said = render_facts(
            [self.fact("nature")],
            timezone=ZONE,
            question="תראה לי פעילויות עם עמודה של מהות",
        )

        assert said.rstrip().endswith("הוספתי לטבלה את העמודה: מהות.")

    def test_the_answer_says_nothing_of_columns_a_question_did_not_mention(self) -> None:
        said = render_facts([self.fact("nature")], timezone=ZONE, question="תראה לי עוד פעילויות")

        assert "עמוד" not in said

    def test_the_answer_says_what_a_table_has_no_column_for(self) -> None:
        said = render_facts([self.fact()], timezone=ZONE, question="פעילויות עם עמודה של פרויקט")

        assert "בטבלה של פעילויות אין עמודה של פרויקט" in said

    def test_only_a_listing_has_columns_to_add(self) -> None:
        with pytest.raises(ValueError, match="only a listing has columns"):
            StructuredRequest(
                operation=StructuredOperation.COUNT_RECORDS,
                table=CHANGE_TABLE,
                extra_columns=("nature",),
            )

    def test_the_columns_travel_to_the_next_turn(self) -> None:
        context = ConversationContext(
            source_tables=(CHANGE_TABLE,), listed_columns=("nature", "planned_end")
        )

        assert ConversationContext.from_dict(context.as_dict()).listed_columns == (
            "nature",
            "planned_end",
        )

    def test_a_stored_context_with_nonsense_columns_is_read_without_them(self) -> None:
        restored = ConversationContext.from_dict(
            {"source_tables": [CHANGE_TABLE], "listed_columns": ["nature", 5, None, "x" * 99]}
        )

        assert restored.listed_columns[0] == "nature"
        assert all(isinstance(key, str) and len(key) <= 32 for key in restored.listed_columns)


ACTIVITY = {
    "number": "CHG0030130",
    "state": -3,
    "state_label": "ממתין לביצוע",
    "service": "Object Storage",
    "team": "Storage",
    "change_type": "תחזוקה",
    "planned_start": "2026-11-01T10:00:00+00:00",
    "planned_end": "2026-11-02T06:00:00+00:00",
    "sys_updated_on": "2026-09-29T20:28:00+00:00",
    "description": "בדיקת גיבוי חודשי",
}


def lines(question: str, row: dict | None = None, table: str = CHANGE_TABLE) -> list[str]:
    return record_answers.field_lines(row or ACTIVITY, table, question, timezone=ZONE)


class TestTheWindowOfAnActivity:
    def test_when_it_is_meant_to_start_and_end_is_the_plan_and_not_the_outcome(self) -> None:
        question = "מתי היא אמורה להתחיל ולהסתיים?"

        # The word "להסתיים" is not a report that something ended.
        assert not record_answers.asks_about_outcome(question)
        assert lines(question) == [
            "הפעילות CHG0030130 מתוכננת להתחיל ב-01/11/2026 12:00 ולהסתיים ב-02/11/2026 08:00."
        ]

    def test_only_the_start_when_only_the_start_is_asked(self) -> None:
        assert lines("מתי היא אמורה להתחיל?") == [
            "הפעילות CHG0030130 מתוכננת להתחיל ב-01/11/2026 12:00."
        ]

    def test_only_the_end_when_only_the_end_is_asked(self) -> None:
        assert lines("ומתי היא אמורה להסתיים?") == [
            "הפעילות CHG0030130 מתוכננת להסתיים ב-02/11/2026 08:00."
        ]

    @pytest.mark.parametrize(
        "question",
        [
            "מה חלון הביצוע של CHG0030130?",
            "מתי מתוכננת הפעילות?",
            "מתי היא צפויה להתחיל ולהסתיים?",
            "באיזה תאריך היא מתוכננת?",
        ],
    )
    def test_the_other_ways_to_ask_for_the_plan(self, question: str) -> None:
        assert lines(question) and "מתוכננת" in lines(question)[0]

    def test_a_window_with_one_end_says_what_is_missing(self) -> None:
        row = {**ACTIVITY, "planned_end": None}

        assert lines("מתי היא אמורה להתחיל ולהסתיים?", row) == [
            "הפעילות CHG0030130 מתוכננת להתחיל ב-01/11/2026 12:00; לא נקבע לה מועד סיום מתוכנן."
        ]

    def test_an_activity_with_no_window_says_so(self) -> None:
        row = {**ACTIVITY, "planned_start": None, "planned_end": None}

        assert lines("מתי היא אמורה להתחיל?", row) == [
            "לפעילות CHG0030130 לא נקבע מועד התחלה מתוכנן."
        ]
        assert lines("מה חלון הביצוע?", row) == ["לפעילות CHG0030130 לא נקבע חלון מתוכנן."]

    def test_how_long_it_is_meant_to_take_is_the_length_of_the_window(self) -> None:
        assert lines("כמה זמן אמורה לקחת?") == [
            "החלון המתוכנן של הפעילות CHG0030130 נמשך 20 שעות: "
            "מ-01/11/2026 12:00 עד 02/11/2026 08:00."
        ]
        row = {**ACTIVITY, "planned_end": "2026-11-02T14:00:00+00:00"}
        assert "יום ו-4 שעות" in lines("מה משך הפעילות?", row)[0]

    def test_a_question_about_what_happened_is_not_a_question_about_the_plan(self) -> None:
        assert lines("מתי התחילה בפועל?") == []
        assert lines("מתי הסתיימה?") == []
        assert record_answers.asks_when("מתי התחילה?")


class TestOneFieldOfARecord:
    def test_the_service_of_a_record(self) -> None:
        assert lines("באיזה שירות הפעילות CHG0030130?") == [
            "השירות של הפעילות CHG0030130 הוא Object Storage."
        ]
        assert lines("איזה שירות?", {**ACTIVITY, "service": None}) == [
            "ברשומה של פעילות CHG0030130 לא משויך שירות."
        ]

    def test_the_nature_of_an_activity_which_is_what_a_person_calls_its_type(self) -> None:
        assert lines("מה סוג הפעילות?") == ["המהות (סוג הפעילות) של CHG0030130 היא 'תחזוקה'."]
        assert lines("מה המהות שלה?", {**ACTIVITY, "change_type": ""}) == [
            "ברשומה של פעילות CHG0030130 לא מתועדת מהות."
        ]
        # A ticket has no nature to answer with.
        assert lines("מה המהות שלו?", {"number": "INC1"}, INCIDENT_TABLE) == []

    def test_the_status_in_the_words_of_the_pages(self) -> None:
        assert lines("מה הסטטוס שלה?") == ["הסטטוס של הפעילות CHG0030130 הוא 'ממתין לביצוע'."]
        no_word = {"number": "INC7", "state": 99, "state_label": None}
        assert lines("מה המצב?", no_word, INCIDENT_TABLE) == [
            "הסטטוס של הטיקט INC7 הוא 99, ואין לו מילה מוכרת בסולם הסטטוסים."
        ]

    def test_when_it_was_last_updated(self) -> None:
        assert lines("מתי עודכנה לאחרונה?") == [
            "הפעילות CHG0030130 עודכנה לאחרונה ב-ServiceNow ב-29/09/2026 23:28."
        ]
        ticket = {"number": "INC9", "sys_updated_on": "2026-09-29T20:28:00+00:00"}
        assert lines("מה העדכון האחרון?", ticket, INCIDENT_TABLE) == [
            "הטיקט INC9 עודכן לאחרונה ב-ServiceNow ב-29/09/2026 23:28."
        ]

    def test_the_description(self) -> None:
        assert lines("מה התיאור?") == ["התיאור של הפעילות CHG0030130: בדיקת גיבוי חודשי"]
        assert lines("מה התיאור?", {**ACTIVITY, "description": ""}) == [
            "לפעילות CHG0030130 לא נכתב תיאור."
        ]

    def test_several_fields_in_one_question_each_have_a_line(self) -> None:
        assert lines("מה הסוג שלה ובאיזה שירות היא ומה הסטטוס?") == [
            "השירות של הפעילות CHG0030130 הוא Object Storage.",
            "המהות (סוג הפעילות) של CHG0030130 היא 'תחזוקה'.",
            "הסטטוס של הפעילות CHG0030130 הוא 'ממתין לביצוע'.",
        ]

    @pytest.mark.parametrize(
        "question", ["מה הסיכון שלה?", "מי אישר אותה?", "ספר לי על הפעילות", "האם בוצעה בהצלחה?"]
    )
    def test_a_question_that_asks_for_none_of_them_gets_none(self, question: str) -> None:
        assert lines(question) == []


class TestAnOutcomeIsNotAnInfinitive:
    @pytest.mark.parametrize(
        "question",
        [
            "האם הפעילות בוצעה בהצלחה?",
            "האם היא הצליחה?",
            "האם נכשלה?",
            "מתי הסתיימה?",
            "האם התחילה והסתיימה?",
            "מי ביצע אותה?",
            "האם עברה בשלום?",
        ],
    )
    def test_what_happened_is_an_outcome_question(self, question: str) -> None:
        assert record_answers.asks_about_outcome(question)

    @pytest.mark.parametrize(
        "question",
        [
            "מתי היא אמורה להתחיל ולהסתיים?",
            "ומתי היא אמורה להסתיים?",
            "מתי היא צפויה לסיים?",
            "כמה זמן היא אמורה להימשך עד שתסתיים ולהצליח?",
        ],
    )
    def test_what_is_meant_to_happen_is_not(self, question: str) -> None:
        assert not record_answers.asks_about_outcome(question)


class TestAPronounIsNotAService:
    @pytest.mark.parametrize(
        "question",
        [
            "מי הצוות האחראי עליה?",
            "מי הצוות האחראי עליו?",
            "איזה צוות אחראי עליה?",
            "מי אחראי עליהם?",
            "מי מטפל בו?",
            "מי מטפלת בה?",
        ],
    )
    def test_the_tail_of_a_pronoun_is_no_subject(self, question: str) -> None:
        assert technical_questions.direct_company_subject(question) == ""

    @pytest.mark.parametrize(
        ("question", "subject"),
        [
            ("מי אחראי על Kafka?", "Kafka"),
            ("מי הצוות האחראי על שירות Redis?", "Redis"),
            ("מי מטפל ב-Redis?", "Redis"),
            ("מי הבעלים של Kafka?", "Kafka"),
        ],
    )
    def test_a_real_subject_still_is_one(self, question: str, subject: str) -> None:
        assert technical_questions.direct_company_subject(question) == subject
