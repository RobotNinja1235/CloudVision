"""Columns a person asks a records table for, and a dialogue about one record, planned for real.

The planner is asked a Hebrew question and the plan is read - what it will list, with which columns,
about which record - against PostgreSQL and the company's registry, as the assistant does:

* "עם עמודה של מהות" is a column of the listing the plan asks for (a closed catalogue, at most
  three); "תראה לי עוד" keeps the columns the list on screen was drawn with;
* "מי הצוות האחראי עליה?" is about the record the conversation is about - not about a service
  that the tail of "עליה" spells ("יה"); "באיזה שירות הפעילות CHG...?" asks which service, and
  names none.
"""

from __future__ import annotations

from collections.abc import Iterator
from datetime import UTC, datetime

import pytest
from sqlalchemy import Engine, text
from sqlalchemy.orm import Session, sessionmaker

from app.models.servicenow import CHANGE_TABLE, INCIDENT_TABLE, ChangeRequest
from app.services.assistant.planner import PlanningContext, plan
from app.services.assistant.plans import (
    ConversationContext,
    QuestionPlan,
    RecordRef,
    Route,
    StructuredOperation,
)
from app.services.assistant.service import AssistantService
from app.services.assistant.structured_queries import execute
from app.services.search.embedding import DeterministicFakeEmbeddingBackend
from app.services.servicenow import registry
from tests.database_safety import assert_dedicated_test_database

pytestmark = pytest.mark.integration

TZ = "Asia/Jerusalem"
NOW = datetime(2026, 10, 16, 6, 18, 12, tzinfo=UTC)
COMPANY = registry.load_registry(profile=registry.PROFILE_COMPANY)

NUMBER = "CHG0030130"
SYS_ID = "c" * 32


@pytest.fixture(autouse=True)
def _company_profile() -> Iterator[None]:
    with registry.use_registry(COMPANY):
        yield


@pytest.fixture(autouse=True)
def _clean_catalogues(schema_engine: Engine) -> Iterator[None]:
    def empty() -> None:
        with schema_engine.begin() as connection:
            assert_dedicated_test_database(connection.engine.url)
            connection.execute(
                text("TRUNCATE teams, cmdb_ci_service, sys_user_group RESTART IDENTITY CASCADE")
            )

    empty()
    yield
    empty()


@pytest.fixture
def activity(db: Session) -> ChangeRequest:
    row = ChangeRequest(
        sys_id=SYS_ID,
        number=NUMBER,
        short_description="בדיקת גיבוי חודשי לארכיון",
        sys_updated_on=NOW,
        sys_created_on=NOW,
        start_date=NOW,
        end_date=NOW,
        u_state=-3,
        u_type=0,
        db_change_type="תחזוקה",
    )
    db.add(row)
    db.flush()
    return row


def ask(
    db: Session, question: str, *, inherited: ConversationContext | None = None
) -> QuestionPlan:
    return plan(
        db,
        question,
        PlanningContext(timezone=TZ, now=NOW, inherited=inherited or ConversationContext()),
    )


def columns_of(answer: QuestionPlan) -> tuple[str, ...]:
    assert answer.structured_request is not None
    return answer.structured_request.extra_columns


class TestAColumnIsAskedFor:
    def test_a_listing_carries_the_column_asked_for(self, db: Session) -> None:
        answer = ask(db, "תראה לי את הטיקטים הפתוחים עם עמודה של SLA")

        assert answer.structured_request is not None
        assert answer.structured_request.operation is StructuredOperation.LIST_RECORDS
        assert answer.structured_request.table == INCIDENT_TABLE
        assert columns_of(answer) == ("impact",)

    def test_several_in_the_order_asked(self, db: Session) -> None:
        answer = ask(db, "תראה לי את הפעילויות של החודש האחרון עם עמודות מהות וסיום מתוכנן")

        assert answer.structured_request is not None
        assert answer.structured_request.table == CHANGE_TABLE
        assert columns_of(answer) == ("nature", "planned_end")

    def test_no_more_than_three(self, db: Session) -> None:
        answer = ask(
            db, "תראה לי פעילויות עם העמודות מהות, סיום מתוכנן, סיום בפועל, עדכון אחרון ותיאור"
        )

        assert columns_of(answer) == ("nature", "planned_end", "actual_end")

    def test_a_listing_that_asked_for_none_has_none(self, db: Session) -> None:
        answer = ask(db, "תראה לי את הפעילויות של החודש האחרון")

        assert columns_of(answer) == ()

    def test_a_count_has_no_columns(self, db: Session) -> None:
        answer = ask(db, "כמה פעילויות היו בחודש האחרון עם עמודה של מהות")

        assert answer.structured_request is not None
        assert answer.structured_request.operation is StructuredOperation.COUNT_RECORDS
        assert answer.structured_request.extra_columns == ()

    def test_the_listing_is_drawn_with_them_and_the_rows_hold_what_they_show(
        self, db: Session, activity: ChangeRequest
    ) -> None:
        answer = ask(db, "תראה לי את כל הפעילויות עם עמודה של מהות")
        assert answer.structured_request is not None

        fact = execute(
            db, answer.structured_request, filters=answer.filters, time_range=answer.time_range
        )
        payload = fact.as_dict()

        assert [column["key"] for column in payload["columns"][-1:]] == ["nature"]
        row = next(item for item in payload["value"] if item["number"] == NUMBER)
        assert row["change_type"] == "תחזוקה"

    def test_the_next_turn_knows_the_columns_the_list_has(self, db: Session) -> None:
        answer = ask(db, "תראה לי את הפעילויות עם עמודה של מהות")

        assert answer.context.listed_columns == ("nature",)


class TestMoreKeepsTheColumns:
    def on_screen(self, *columns: str) -> ConversationContext:
        return ConversationContext(
            source_tables=(CHANGE_TABLE,),
            listed_table=CHANGE_TABLE,
            next_offset=10,
            operation=str(StructuredOperation.LIST_RECORDS),
            listed_columns=columns,
        )

    def test_more_of_the_list_keeps_its_columns(self, db: Session) -> None:
        answer = ask(db, "תראה לי עוד", inherited=self.on_screen("nature", "planned_end"))

        assert answer.structured_request is not None
        assert answer.structured_request.offset == 10
        assert columns_of(answer) == ("nature", "planned_end")

    def test_a_turn_that_asks_for_other_columns_replaces_them(self, db: Session) -> None:
        answer = ask(db, "תראה לי עוד עם עמודה של עדכון אחרון", inherited=self.on_screen("nature"))

        assert columns_of(answer) == ("updated",)

    def test_more_of_a_list_that_had_none_has_none(self, db: Session) -> None:
        answer = ask(db, "תראה לי עוד", inherited=self.on_screen())

        assert columns_of(answer) == ()


class TestADialogueAboutOneActivity:
    def about(self, activity: ChangeRequest) -> ConversationContext:
        return ConversationContext(
            source_tables=(CHANGE_TABLE,),
            exact_records=(RecordRef(table=CHANGE_TABLE, number=NUMBER, sys_id=SYS_ID),),
            operation=str(StructuredOperation.RECORD_LOOKUP),
        )

    @pytest.mark.parametrize(
        "question",
        [
            "מי הצוות האחראי עליה?",
            "מי אחראי עליה?",
            "איזה צוות אחראי עליה?",
            "מתי היא אמורה להתחיל ולהסתיים?",
            "באיזה שירות היא?",
            "מה המהות שלה?",
            "מה הסיכון שלה?",
            "מי אישר אותה?",
        ],
    )
    def test_a_follow_up_is_about_the_record_the_conversation_is_about(
        self, db: Session, activity: ChangeRequest, question: str
    ) -> None:
        answer = ask(db, question, inherited=self.about(activity))

        assert answer.route in (Route.STRUCTURED, Route.HYBRID), answer.clarification_question
        assert [ref.number for ref in answer.exact_records] == [NUMBER]
        assert answer.structured_request is not None
        assert answer.structured_request.operation is StructuredOperation.RECORD_LOOKUP
        # No service was invented from the tail of a pronoun.
        assert answer.filters.services == ()

    @pytest.mark.parametrize(
        "question",
        ["מה סוג הפעילות?", "מה משך הפעילות?", "באיזה שירות הפעילות?", "מה הסטטוס של הפעילות?"],
    )
    def test_a_field_of_the_activity_after_a_question_about_it_is_that_activity(
        self, db: Session, activity: ChangeRequest, question: str
    ) -> None:
        answer = ask(db, question, inherited=self.about(activity))

        assert [ref.number for ref in answer.exact_records] == [NUMBER]
        assert answer.structured_request is not None
        assert answer.structured_request.operation is StructuredOperation.RECORD_LOOKUP

    def test_the_same_words_with_nothing_before_them_name_no_record(
        self, db: Session, activity: ChangeRequest
    ) -> None:
        answer = ask(db, "מה סוג הפעילות?")

        assert answer.exact_records == ()

    def test_which_service_asks_for_the_service_and_names_none(
        self, db: Session, activity: ChangeRequest
    ) -> None:
        answer = ask(db, f"באיזה שירות הפעילות {NUMBER}?")

        assert answer.route in (Route.STRUCTURED, Route.HYBRID), answer.clarification_question
        assert [ref.number for ref in answer.exact_records] == [NUMBER]
        assert answer.filters.services == ()

    def test_the_plan_of_the_activity_is_not_asked_as_if_it_were_an_outcome(
        self, db: Session, activity: ChangeRequest
    ) -> None:
        answer = ask(db, f"מתי {NUMBER} אמורה להסתיים?")

        assert [ref.number for ref in answer.exact_records] == [NUMBER]

    def test_a_pronoun_with_nothing_to_refer_to_asks_what_is_meant(self, db: Session) -> None:
        answer = ask(db, "מי הצוות האחראי עליה?")

        assert answer.route is Route.CLARIFICATION
        assert "יה" not in (answer.clarification_question or "").split("'")


class TestThroughTheAssistant:
    """The whole turn - planner, executor, the sentence the person reads - on PostgreSQL."""

    LATER = datetime(2026, 11, 3, 8, 0, tzinfo=UTC)

    @pytest.fixture
    def stored(
        self, session_factory: sessionmaker[Session], schema_engine: Engine
    ) -> Iterator[None]:
        def clear() -> None:
            assert_dedicated_test_database(schema_engine.url)
            with schema_engine.begin() as connection:
                connection.execute(
                    text(
                        "TRUNCATE ai_message_sources, ai_messages, ai_conversations, "
                        "change_request RESTART IDENTITY CASCADE"
                    )
                )

        clear()
        with session_factory() as session, session.begin():
            session.add(
                ChangeRequest(
                    sys_id=SYS_ID,
                    number=NUMBER,
                    short_description="בדיקת גיבוי חודשי לארכיון",
                    description="בדיקת גיבוי",
                    sys_updated_on=datetime(2026, 9, 29, 20, 28, tzinfo=UTC),
                    sys_created_on=datetime(2026, 9, 29, 20, 28, tzinfo=UTC),
                    start_date=datetime(2026, 11, 1, 10, 0, tzinfo=UTC),
                    end_date=datetime(2026, 11, 2, 6, 0, tzinfo=UTC),
                    u_state=-3,
                    u_type=0,
                    db_change_type="תחזוקה",
                    business_service="Object Storage",
                    assignment_group="Storage",
                )
            )
        yield
        clear()

    @pytest.fixture
    def assistant(self, session_factory: sessionmaker[Session]) -> AssistantService:
        return AssistantService(
            session_factory, None, DeterministicFakeEmbeddingBackend(), timezone=TZ
        )

    def test_a_dialogue_about_one_activity_keeps_its_record_and_answers_each_field(
        self, assistant: AssistantService, stored: None
    ) -> None:
        first = assistant.ask(f"מה הסטטוס של {NUMBER}?", now=self.LATER)
        assert first.answer.startswith(f"הסטטוס של הפעילות {NUMBER} הוא 'ממתין לביצוע'.")

        def follow(question: str) -> str:
            turn = assistant.ask(question, conversation_id=first.conversation_id, now=self.LATER)
            assert turn.route == "structured", (question, turn.route, turn.answer[:80])
            return turn.answer

        # The plan, and not "אי אפשר לקבוע שהפעילות בוצעה בהצלחה".
        planned = follow("מתי היא אמורה להתחיל ולהסתיים?")
        assert planned.startswith(
            f"הפעילות {NUMBER} מתוכננת להתחיל ב-01/11/2026 12:00 ולהסתיים ב-02/11/2026 08:00."
        )
        assert "אי אפשר לקבוע" not in planned
        # The pronoun is the record, not a service called "יה".
        assert follow("מי הצוות האחראי עליה?").startswith(
            f"הצוות המשויך להפעילות {NUMBER} הוא Storage."
        )
        assert follow("באיזה שירות היא?").startswith(
            f"השירות של הפעילות {NUMBER} הוא Object Storage."
        )
        assert follow("מה המהות שלה?").startswith(f"המהות (סוג הפעילות) של {NUMBER} היא 'תחזוקה'.")
        assert follow("כמה זמן היא אמורה לקחת?").startswith(
            f"החלון המתוכנן של הפעילות {NUMBER} נמשך 20 שעות"
        )
        # And it is still that record after all of that.
        assert follow("מי הצוות שלה?").startswith(f"הצוות המשויך להפעילות {NUMBER}")

    def test_which_service_with_the_number_in_the_question(
        self, assistant: AssistantService, stored: None
    ) -> None:
        turn = assistant.ask(f"באיזה שירות הפעילות {NUMBER}?", now=self.LATER)

        assert turn.route == "structured"
        assert turn.answer.startswith(f"השירות של הפעילות {NUMBER} הוא Object Storage.")

    def test_a_listing_is_drawn_with_the_columns_asked_for_and_says_so(
        self, assistant: AssistantService, stored: None
    ) -> None:
        turn = assistant.ask(
            "תראה לי את הפעילויות של החודש האחרון עם עמודה של מהות וסיום מתוכנן", now=self.LATER
        )

        listing = next(item for item in turn.sources if item.get("operation") == "list_records")
        assert [column["key"] for column in listing["columns"][-2:]] == ["nature", "planned_end"]
        row = listing["value"][0]
        assert row["change_type"] == "תחזוקה" and row["planned_end"]
        assert turn.answer.rstrip().endswith("הוספתי לטבלה את העמודות: מהות וסיום מתוכנן.")

    def test_a_listing_that_asked_for_none_says_nothing_of_columns(
        self, assistant: AssistantService, stored: None
    ) -> None:
        turn = assistant.ask("תראה לי את הפעילויות של החודש האחרון", now=self.LATER)

        listing = next(item for item in turn.sources if item.get("operation") == "list_records")
        assert len(listing["columns"]) == 7
        assert "עמוד" not in turn.answer
