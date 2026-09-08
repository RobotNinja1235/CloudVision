"""What the planner is allowed to decide, and what it must refuse.

The property under test throughout: **recognised, or refused.** A structured
question is either mapped to the meaning it asked for, or it becomes a
clarification. It is never mapped to a *different* supported meaning.

That failure is the reason this file exists. An average of "משך הביצוע"
answered as the average *delay* produces a number that is correctly computed
from the right rows with a real citation attached - and answers a question
nobody asked. Nothing downstream can catch it, because every part of it is
valid except the part nobody recorded. So each case below pins the exact
mapping, and the refusal cases pin that no substitution happens.

These run against PostgreSQL because resolution is half the job: a team name
means nothing without the catalogue, and an identifier means nothing without
the mirror.
"""

from __future__ import annotations

from collections.abc import Iterator
from datetime import timedelta

import pytest
from sqlalchemy import Engine, text
from sqlalchemy.orm import Session

from app.models.organization import Team
from app.services.assistant.planner import PlanningContext, plan
from app.services.assistant.plans import (
    AverageField,
    ConversationContext,
    GroupDimension,
    PlanFilters,
    Route,
    StructuredOperation,
    TimeAxis,
    TimeRange,
)
from tests.database_safety import assert_dedicated_test_database
from tests.schema.search.conftest import NOW, add_change

pytestmark = pytest.mark.integration

TZ = "Asia/Jerusalem"
PLATFORM = "a" * 32
CORE = "b" * 32
STORAGE = "c" * 32


@pytest.fixture(autouse=True)
def _clean_teams(schema_engine: Engine) -> Iterator[None]:
    def empty() -> None:
        with schema_engine.begin() as connection:
            assert_dedicated_test_database(connection.engine.url)
            connection.execute(text("TRUNCATE teams RESTART IDENTITY CASCADE"))

    empty()
    yield
    empty()


@pytest.fixture
def teams(db: Session) -> None:
    """A catalogue with a single-word name, a multi-word name, and English."""
    db.add(Team(team_key="p", display_name="פלטפורמה", servicenow_group_sys_id=PLATFORM))
    db.add(Team(team_key="c", display_name="תשתיות ליבה", servicenow_group_sys_id=CORE))
    db.add(Team(team_key="s", display_name="Core Storage", servicenow_group_sys_id=STORAGE))
    db.commit()


def _plan(db: Session, question: str, *, inherited: ConversationContext | None = None):
    return plan(
        db,
        question,
        PlanningContext(timezone=TZ, now=NOW, inherited=inherited or ConversationContext()),
    )


class TestCounting:
    def test_a_plain_count_is_a_count(self, db: Session) -> None:
        result = _plan(db, "כמה שינויים היו?")
        assert result.route is Route.STRUCTURED
        assert result.structured_request is not None
        assert result.structured_request.operation is StructuredOperation.COUNT_RECORDS
        assert result.structured_request.table == "change_request"

    def test_an_english_count_is_a_count(self, db: Session) -> None:
        result = _plan(db, "how many changes were there?")
        assert result.structured_request is not None
        assert result.structured_request.operation is StructuredOperation.COUNT_RECORDS

    def test_a_count_scopes_to_the_table_the_question_named(self, db: Session) -> None:
        """`טיקטים` is a customer ticket; `תקלות` is an internal fault.

        The two were routed the wrong way round, so a question about broken
        services was counted over the customer ticket table.
        """
        assert _plan(db, "כמה טיקטים היו?").structured_request.table == "incident"  # type: ignore[union-attr]
        assert _plan(db, "כמה תקלות היו?").structured_request.table == "problem"  # type: ignore[union-attr]


class TestAverages:
    @pytest.mark.parametrize(
        ("question", "expected"),
        [
            ("מה ממוצע משך הביצוע?", AverageField.DURATION_ACTUAL),
            ("מה הממוצע של משך הביצוע של השינויים?", AverageField.DURATION_ACTUAL),
            ("what is the average duration?", AverageField.DURATION_ACTUAL),
            ("מה ממוצע העיכוב?", AverageField.DURATION_DELAY),
            ("what is the average delay?", AverageField.DURATION_DELAY),
            ("מה ממוצע אחוז החריגה?", AverageField.EXCEEDED_PERCENT),
            ("what is the average overrun?", AverageField.EXCEEDED_PERCENT),
            ("מה ממוצע הזמן שלא נוצל?", AverageField.UNUSED_PERCENT),
            ("מה ממוצע אחוז הזמן שלא נוצל?", AverageField.UNUSED_PERCENT),
            ("what is the average unused percentage?", AverageField.UNUSED_PERCENT),
        ],
    )
    def test_each_supported_average_maps_to_its_own_field(
        self, db: Session, question: str, expected: AverageField
    ) -> None:
        result = _plan(db, question)
        assert result.route is Route.STRUCTURED, result.clarification_question
        assert result.structured_request is not None
        assert result.structured_request.operation is StructuredOperation.AVERAGE_FIELD
        assert result.structured_request.average_field is expected

    def test_execution_duration_is_not_answered_as_delay(self, db: Session) -> None:
        """The exact substitution the correction exists to prevent."""
        result = _plan(db, "מה ממוצע משך הביצוע?")
        assert result.structured_request is not None
        assert result.structured_request.average_field is not AverageField.DURATION_DELAY

    def test_an_unsupported_average_is_a_clarification(self, db: Session) -> None:
        result = _plan(db, "מה ממוצע הטמפרטורה?")
        assert result.route is Route.CLARIFICATION
        assert result.structured_request is None

    def test_utilisation_is_not_answered_with_the_unused_percentage(self, db: Session) -> None:
        """The complement of a metric is not that metric.

        ``db_actual_unused_percents`` is the share of the planned window that
        was *not* used. A question about utilisation asks for the other 80%,
        and CloudVision computes no such column - so this clarifies rather than
        returning the inverse with a confident label on it.
        """
        result = _plan(db, "מה ממוצע אחוז הניצול?")
        assert result.route is Route.CLARIFICATION
        assert result.structured_request is None

    def test_the_clarification_offers_the_metric_by_its_real_meaning(self, db: Session) -> None:
        """Listing "אחוז ניצול" as available would repeat the same inversion."""
        result = _plan(db, "מה ממוצע הטמפרטורה?")
        assert "שלא נוצל" in result.clarification_question
        assert "אחוז ניצול" not in result.clarification_question

    def test_an_average_on_a_table_without_the_metrics_is_a_clarification(
        self, db: Session
    ) -> None:
        """The averageable columns are Phase 06 change metrics only."""
        result = _plan(db, "מה ממוצע משך הביצוע של התקלות?")
        assert result.route is Route.CLARIFICATION


class TestGrouping:
    @pytest.mark.parametrize(
        ("question", "expected"),
        [
            ("כמה שינויים לפי צוות?", GroupDimension.TEAM),
            ("כמה שינויים לפי סוג?", GroupDimension.CHANGE_TYPE),
            ("כמה שינויים לפי סטטוס?", GroupDimension.STATE),
            ("כמה שינויים לפי מצב?", GroupDimension.STATE),
            # Priority is a customer-ticket column; change_request has none.
            ("כמה טיקטים לפי עדיפות?", GroupDimension.PRIORITY),
            ("כמה שינויים לפי שירות?", GroupDimension.SERVICE),
            # Customer is a real dimension - on customer tickets and request
            # items. ChangeForge dropped `company` from change_request, so a
            # Change customer question is a clarification, not a grouping.
            ("כמה טיקטים לפי לקוח?", GroupDimension.CUSTOMER),
            ("how many changes by team?", GroupDimension.TEAM),
            ("how many changes by state?", GroupDimension.STATE),
        ],
    )
    def test_each_supported_dimension_maps_to_itself(
        self, db: Session, question: str, expected: GroupDimension
    ) -> None:
        result = _plan(db, question)
        assert result.route is Route.STRUCTURED, result.clarification_question
        assert result.structured_request is not None
        assert result.structured_request.operation is StructuredOperation.GROUP_COUNT
        assert result.structured_request.group_by is expected

    def test_group_by_state_is_not_answered_as_group_by_team(self, db: Session) -> None:
        """The second substitution the correction exists to prevent."""
        result = _plan(db, "כמה שינויים לפי סטטוס?")
        assert result.structured_request is not None
        assert result.structured_request.group_by is not GroupDimension.TEAM

    def test_an_unsupported_dimension_is_a_clarification(self, db: Session) -> None:
        result = _plan(db, "כמה שינויים לפי אזור?")
        assert result.route is Route.CLARIFICATION
        assert "אזור" in result.clarification_question, "the refused term was not named back"

    def test_a_change_customer_grouping_is_a_clarification(self, db: Session) -> None:
        """ChangeForge dropped `company` from change_request.

        The dimension is not degraded globally to cope: an incident customer
        question still works. The assistant distinguishes table capabilities
        rather than removing one because two tables lack it.
        """
        result = _plan(db, "כמה שינויים לפי לקוח?")
        assert result.route is Route.CLARIFICATION

    def test_a_dimension_the_table_lacks_is_a_clarification(self, db: Session) -> None:
        """Priority is a real dimension - on incidents, not on changes.

        ``change_request`` has no priority column, so grouping changes by it
        has no answer. Grouping by team instead would produce a perfectly
        plausible breakdown of something else.
        """
        result = _plan(db, "כמה שינויים לפי עדיפות?")
        assert result.route is Route.CLARIFICATION


class TestStateFilter:
    def test_a_state_word_becomes_a_state_filter(self, db: Session) -> None:
        result = _plan(db, "כמה שינויים סגורים היו?")
        assert result.filters.states == (3,)

    def test_an_english_state_word_becomes_a_state_filter(self, db: Session) -> None:
        result = _plan(db, "how many changes are Closed?")
        assert result.filters.states == (3,)

    def test_a_cancelled_change_maps_to_its_own_code(self, db: Session) -> None:
        result = _plan(db, "כמה שינויים מבוטלים היו?")
        assert result.filters.states == (4,)

    def test_a_state_word_on_another_table_is_a_clarification(self, db: Session) -> None:
        """Only the change-state enumeration has been validated.

        Mapping those words onto an incident's codes by analogy would be a
        guess wearing a number.
        """
        result = _plan(db, "כמה תקלות סגורות היו?")
        assert result.route is Route.CLARIFICATION


class TestChangeTypeFilter:
    @pytest.mark.parametrize(
        ("question", "expected"),
        [
            ("כמה מיגרציות היו?", "מיגרציה"),
            ("כמה שדרוגים היו?", "שדרוג"),
            ("כמה שינויי תחזוקה היו?", "תחזוקה"),
            ("how many Decommissioning changes?", "גריטה"),
            ("how many Certificate Renewal changes?", "חידוש תעודות"),
        ],
    )
    def test_the_seven_canonical_types_are_recognised(
        self, db: Session, question: str, expected: str
    ) -> None:
        result = _plan(db, question)
        assert expected in result.filters.change_types

    def test_no_type_outside_the_phase_seven_taxonomy_is_invented(self, db: Session) -> None:
        from app.models.change_analysis import CHANGE_TYPE_SEED

        allowed = {key for key, _, _, _ in CHANGE_TYPE_SEED}
        result = _plan(db, "כמה מיגרציות ושדרוגים היו?")
        assert set(result.filters.change_types) <= allowed

    def test_a_type_word_in_a_narrative_question_is_not_a_filter(self, db: Session) -> None:
        """ "מה קרה עם network maintenance?" is a search, not a classification.

        Turning any mention of a type name into a filter silently narrows every
        narrative question whose subject happens to contain one, and the answer
        would look complete.
        """
        result = _plan(db, "מה קרה עם network maintenance?")
        assert result.filters.change_types == ()

    def test_a_type_filter_on_another_table_is_a_clarification(self, db: Session) -> None:
        result = _plan(db, "כמה תקלות מיגרציה היו?")
        assert result.route is Route.CLARIFICATION


class TestTeams:
    def test_a_single_word_team_resolves(self, db: Session, teams: None) -> None:
        result = _plan(db, "כמה שינויים עשה צוות פלטפורמה?")
        assert result.filters.teams == (PLATFORM,)

    def test_a_multi_word_hebrew_team_resolves_whole(self, db: Session, teams: None) -> None:
        """The name is two words. Capturing one of them constrains to a
        different team, or to none, and nothing in the answer would show it."""
        result = _plan(db, "כמה שינויים עשה צוות תשתיות ליבה?")
        assert result.filters.teams == (CORE,)

    def test_a_multi_word_english_team_resolves_whole(self, db: Session, teams: None) -> None:
        result = _plan(db, "how many changes did team Core Storage make?")
        assert result.filters.teams == (STORAGE,)

    def test_an_unknown_team_is_a_clarification(self, db: Session, teams: None) -> None:
        result = _plan(db, "כמה שינויים עשה צוות שאינו קיים?")
        assert result.route is Route.CLARIFICATION

    def test_a_team_question_is_hybrid_not_structured(self, db: Session, teams: None) -> None:
        """Team is a mirror constraint the index cannot enforce, so the
        population has to be decided in SQL even when prose is wanted."""
        result = _plan(db, "מה קרה אצל צוות פלטפורמה?")
        assert result.route is Route.HYBRID


class TestTimeAxis:
    @pytest.mark.parametrize(
        ("question", "expected"),
        [
            ("כמה שינויים נפתחו החודש?", TimeAxis.CREATED),
            ("כמה שינויים עודכנו החודש?", TimeAxis.UPDATED),
            ("כמה שינויים מתוכננים החודש?", TimeAxis.PLANNED_START),
            ("כמה שינויים התחילו החודש?", TimeAxis.ACTUAL_START),
            ("how many changes were opened this month?", TimeAxis.CREATED),
            ("how many changes were updated this month?", TimeAxis.UPDATED),
        ],
    )
    def test_axis_language_selects_the_axis(
        self, db: Session, question: str, expected: TimeAxis
    ) -> None:
        result = _plan(db, question)
        assert result.time_range is not None, result.clarification_question
        assert result.time_range.axis is expected

    def test_opened_and_updated_are_not_the_same_question(self, db: Session) -> None:
        opened = _plan(db, "כמה שינויים נפתחו החודש?")
        updated = _plan(db, "כמה שינויים עודכנו החודש?")
        assert opened.time_range is not None and updated.time_range is not None
        assert opened.time_range.axis is not updated.time_range.axis

    def test_an_axis_a_table_does_not_have_is_a_clarification(self, db: Session) -> None:
        """Incidents have no execution-start column, so the question has no
        answer rather than an approximate one."""
        result = _plan(db, "כמה תקלות התחילו החודש?")
        assert result.route is Route.CLARIFICATION

    def test_a_window_with_no_axis_language_defaults_to_created(self, db: Session) -> None:
        result = _plan(db, "כמה שינויים היו החודש?")
        assert result.time_range is not None
        assert result.time_range.axis is TimeAxis.CREATED


class TestUnresolvedIdentifiers:
    def test_a_missing_change_is_kept_as_unresolved(self, db: Session) -> None:
        result = _plan(db, "מה קרה ב-CHG0099999?")
        assert result.unresolved_records == ("CHG0099999",)
        assert result.needs_semantic is False, "an unresolved reference must not search broadly"

    @pytest.mark.parametrize("number", ["CHG0099999", "INC0099999", "PRB0099999", "RITM0099999"])
    def test_every_prefix_behaves_the_same_when_missing(self, db: Session, number: str) -> None:
        """Fixing only CHG would leave the same bug under three other names."""
        result = _plan(db, f"מה קרה ב-{number}?")
        assert result.unresolved_records == (number,)
        assert result.needs_semantic is False

    def test_a_resolved_reference_is_not_unresolved(self, db: Session) -> None:
        add_change(db, "d" * 32, number="CHG0012345", title="real change")
        db.commit()
        result = _plan(db, "מה קרה ב-CHG0012345?")
        assert result.unresolved_records == ()
        assert [ref.sys_id for ref in result.exact_records] == ["d" * 32]
        assert result.needs_semantic is True


class TestInheritance:
    def test_a_plural_reference_with_no_context_is_a_clarification(self, db: Session) -> None:
        """Answering it over every record would be a different question."""
        result = _plan(db, "וכמה מהם היו מיגרציות?")
        assert result.route is Route.CLARIFICATION

    def test_a_plural_reference_inherits_team_and_window(self, db: Session) -> None:
        earlier = ConversationContext(
            source_tables=("change_request",),
            filters=PlanFilters(teams=(PLATFORM,)),
            time_range=TimeRange(
                NOW - timedelta(days=7), NOW, TimeAxis.CREATED, label="השבוע שעבר"
            ),
        )
        result = _plan(db, "וכמה מהם היו מיגרציות?", inherited=earlier)
        assert result.filters.teams == (PLATFORM,), "the team constraint was dropped"
        assert result.filters.change_types == ("מיגרציה",), "the new filter was not applied"
        assert result.time_range is not None
        assert result.time_range.start == earlier.time_range.start  # type: ignore[union-attr]
        assert result.time_range.axis is TimeAxis.CREATED

    def test_a_new_window_replaces_the_inherited_one(self, db: Session) -> None:
        earlier = ConversationContext(
            source_tables=("change_request",),
            time_range=TimeRange(
                NOW - timedelta(days=7), NOW, TimeAxis.UPDATED, label="השבוע שעבר"
            ),
        )
        result = _plan(db, "וכמה מהם היו היום?", inherited=earlier)
        assert result.time_range is not None
        assert result.time_range.label == "היום"
        assert result.time_range.axis is TimeAxis.UPDATED, "the established axis was abandoned"

    def test_a_weak_reference_without_context_still_answers(self, db: Session) -> None:
        """ "מה קרה בזה?" opening a conversation is a bad question, not an
        unanswerable one - these words are too ordinary to block on."""
        result = _plan(db, "מה קרה בזה?")
        assert result.route is not Route.CLARIFICATION
