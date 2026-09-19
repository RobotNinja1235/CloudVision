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
from app.models.servicenow import (
    CmdbCiService,
    Incident,
    Problem,
    RequestItem,
    SysUserGroup,
)
from app.services.assistant import entities, retrieval_adapter
from app.services.assistant.planner import PlanningContext, plan
from app.services.assistant.plans import (
    MAX_RESULT_LIMIT,
    AverageField,
    ConversationContext,
    GroupDimension,
    Lifecycle,
    PlanFilters,
    Route,
    StructuredOperation,
    StructuredRequest,
    TimeAxis,
    TimeRange,
)
from app.services.assistant.rendering import render_fact
from app.services.assistant.retrieval_adapter import exact_identities_for
from app.services.assistant.structured_queries import execute
from tests.database_safety import assert_dedicated_test_database
from tests.schema.search.conftest import NOW, add_change

pytestmark = pytest.mark.integration

TZ = "Asia/Jerusalem"
PLATFORM = "a" * 32
CORE = "b" * 32
STORAGE = "c" * 32

MONGO = "1" * 32
OBJECT_STORAGE = "2" * 32
BLOCK_STORAGE = "3" * 32
FILE_STORAGE = "4" * 32
COMPUTE = "5" * 32


@pytest.fixture(autouse=True)
def _clean_catalogues(schema_engine: Engine) -> Iterator[None]:
    """The three catalogues resolution reads, emptied around every test.

    ``teams`` is CloudVision's own; ``cmdb_ci_service`` and ``sys_user_group``
    are mirrors. None of them is in this package's shared truncation list, and a
    service left behind by one test changes what the next one resolves.
    """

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
def teams(db: Session) -> None:
    """A catalogue with a single-word name, a multi-word name, and English."""
    db.add(Team(team_key="p", display_name="פלטפורמה", servicenow_group_sys_id=PLATFORM))
    db.add(Team(team_key="c", display_name="תשתיות ליבה", servicenow_group_sys_id=CORE))
    db.add(Team(team_key="s", display_name="Core Storage", servicenow_group_sys_id=STORAGE))
    db.commit()


@pytest.fixture
def services(db: Session) -> None:
    """A slice of the real catalogue: the shapes that decide the behaviour.

    One unambiguous name, three that share a word, and one that is also the name
    of an assignment group. The sys_ids are readable rather than realistic; what
    matters is that they are 32 characters and not equal to any service name.
    """
    for sys_id, name, number in (
        (MONGO, "MongoDB", "BSN0001058"),
        (OBJECT_STORAGE, "Object Storage", "BSN0001064"),
        (BLOCK_STORAGE, "Block Storage", "BSN0001065"),
        (FILE_STORAGE, "File Storage", "BSN0001066"),
        (COMPUTE, "Compute", "BSN0001061"),
    ):
        db.add(
            CmdbCiService(
                sys_id=sys_id,
                name=name,
                number=number,
                sys_updated_on=NOW,
                sys_created_on=NOW,
                operational_status=1,
            )
        )
    # The overlap that makes "Compute" ambiguous. Incident and Problem store the
    # group's sys_id, so this mirror is where most team names actually live.
    db.add(SysUserGroup(sys_id="9" * 32, name="Compute", sys_updated_on=NOW))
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
        """`טיקטים` and `תקלות` are both incidents; `בעיות` are problems.

        `תקלות` sat on `problem` until the product owner ruled otherwise: asked
        "אילו תקלות פתוחות כרגע", they expect the hundred-row incident dataset,
        because that is where open tickets live. `בעיה`/`בעיות` keeps `problem`,
        so the underlying-fault sense still has words of its own and the two
        datasets stay distinguishable.
        """
        assert _plan(db, "כמה טיקטים היו?").structured_request.table == "incident"  # type: ignore[union-attr]
        assert _plan(db, "כמה תקלות היו?").structured_request.table == "incident"  # type: ignore[union-attr]
        assert _plan(db, "כמה בעיות היו?").structured_request.table == "problem"  # type: ignore[union-attr]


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
    def test_a_ladder_word_becomes_a_state_filter(self, db: Session) -> None:
        """A word that names a state on this table's own ladder."""
        result = _plan(db, "כמה שינויים שהסתיימו היו?")
        assert result.filters.states == (3,)

    def test_an_english_ladder_word_becomes_a_state_filter(self, db: Session) -> None:
        result = _plan(db, "how many changes are finished?")
        assert result.filters.states == (3,)

    def test_a_cancelled_change_maps_to_its_own_code(self, db: Session) -> None:
        result = _plan(db, "כמה שינויים מבוטלים היו?")
        assert result.filters.states == (4,)

    def test_each_table_reads_its_own_ladder(self, db: Session) -> None:
        """ "סגורות" is 3 on a change, 7 on an incident, 107 on a problem.

        Reading one ladder for all three filters on a code the table cannot
        hold: the query runs, returns nothing, and reports zero as the answer.
        Phase 02 discovery captured both built-in enumerations from the
        instance's own choice metadata, which is what makes them mappable at
        all - they are not derived from Change's by analogy.
        """
        assert _plan(db, "כמה שינויים שהסתיימו היו?").filters.states == (3,)
        assert _plan(db, "כמה תקלות נפתרו?").filters.states == (6,)
        assert _plan(db, "כמה בעיות נפתרו?").filters.states == (106,)

    def test_a_generic_lifecycle_word_is_not_a_ladder_word(self, db: Session) -> None:
        """One meaning, decided once.

        "סגור" asks a lifecycle question, and the lifecycle has one authority
        per table. Listing it on the ladder as well gave the same question two
        answers: "כמה בעיות סגורות" counted state 107 and returned seven while
        ``active`` said nine - and 7 plus 31 open did not even reach the forty
        problems that exist.
        """
        for question in (
            "כמה שינויים סגורים היו?",
            "כמה תקלות סגורות היו?",
            "כמה בעיות סגורות היו?",
        ):
            result = _plan(db, question)
            assert result.filters.states == (), question
            assert result.filters.lifecycle is Lifecycle.CLOSED, question

    def test_a_state_the_table_cannot_express_is_a_clarification(self, db: Session) -> None:
        """``sc_req_item`` has no verified enumeration.

        Discovery captured its choices from sample records rather than from the
        instance's choice dictionary, and the captured set holds no terminal
        state at all. Counting every request item instead would answer a
        broader question and present it as the answer to this one.
        """
        result = _plan(db, "כמה בקשות בטיפול היו?")
        assert result.route is Route.CLARIFICATION

    def test_an_axis_word_is_not_also_a_state_filter(self, db: Session) -> None:
        """ "נפתחו" says *when*, not *which state*.

        It sat in both tables, so this counted only the changes still in New
        while reading as a count of everything opened that month.
        """
        result = _plan(db, "כמה שינויים נפתחו החודש?")
        assert result.filters.states == ()
        assert result.time_range is not None
        assert result.time_range.axis is TimeAxis.CREATED


class TestLifecycle:
    """Open and closed, which every mirror can answer.

    Until this existed the assistant replied "אני יודע לסנן לפי סטטוס על
    שינויים בלבד" to "אילו תקלות פתוחות כרגע" - true of the state codes, and
    false of the question.
    """

    @pytest.mark.parametrize(
        "question",
        [
            "כמה תקלות פתוחות יש?",
            "כמה בעיות פתוחות יש?",
            "כמה בקשות פתוחות יש?",
            "כמה שינויים פתוחים יש?",
        ],
    )
    def test_open_is_answerable_on_every_mirror(self, db: Session, question: str) -> None:
        result = _plan(db, question)
        assert result.route is not Route.CLARIFICATION, result.clarification_question
        assert result.filters.lifecycle is Lifecycle.OPEN

    def test_a_request_item_resolves_open_without_a_state_enumeration(self, db: Session) -> None:
        """``active`` is a documented source fact; the state choices are not.

        So the lifecycle question is answerable on ``sc_req_item`` even though
        a specific state word there is refused.
        """
        result = _plan(db, "כמה בקשות פתוחות יש?")
        assert result.filters.lifecycle is Lifecycle.OPEN
        assert result.filters.states == ()

    def test_a_named_state_beats_the_lifecycle_reading(self, db: Session) -> None:
        """A word from the ladder is narrower, and only one applies.

        They genuinely disagree on this deployment - a problem sits at Resolved
        with ``active`` still true - so intersecting them would drop records
        neither reading excludes on its own.
        """
        result = _plan(db, "כמה בעיות נפתרו?")
        assert result.filters.states == (106,)
        assert result.filters.lifecycle is None

    @pytest.mark.parametrize(
        ("question", "expected"),
        [
            ("כמה תקלות לא סגורות יש?", Lifecycle.OPEN),
            ("כמה תקלות אינן סגורות?", Lifecycle.OPEN),
            ("כמה תקלות אינן פתוחות?", Lifecycle.CLOSED),
            ("כמה תקלות לא פתוחות?", Lifecycle.CLOSED),
        ],
    )
    def test_a_negated_lifecycle_resolves_to_its_opposite(
        self, db: Session, question: str, expected: Lifecycle
    ) -> None:
        """It used to vanish. "כמה תקלות אינן סגורות" counted all hundred - a
        question about a subset answered with the population, and the answer
        looked exactly like a correct one."""
        result = _plan(db, question)

        assert result.route is not Route.CLARIFICATION, result.clarification_question
        assert result.filters.lifecycle is expected

    def test_a_negated_named_state_is_refused_rather_than_dropped(self, db: Session) -> None:
        """ "אינן בטיפול" has no single complement - the other codes are not one
        state - so it asks rather than counting everything."""
        result = _plan(db, "כמה תקלות אינן בטיפול?")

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


class TestServices:
    """``cmdb_ci_service`` is a real local catalogue, so a service is resolvable.

    Every case here failed the same way before: the resolver was a stub that
    returned a clarification for any service term, on the premise that
    ``business_service`` was a sys_id everywhere with nothing local to join. The
    premise stopped being true twice - migration 0016 moved the Change column to
    display names, and the catalogue arrived - so "מהו שירות MongoDB" was
    unanswerable while MongoDB sat in the catalogue as BSN0001058, on
    CloudVision's own Services page.

    Both forms come back together. A Change stores the display name and an
    Incident stores the sys_id, and a 32-character sys_id never equals a service
    name, so the form that does not belong to the table matches nothing.
    """

    @pytest.mark.parametrize(
        "question",
        [
            "מהו שירות MongoDB",
            "מהו שירות mongodb",
            "מהו שירות mongo",
            "מהו שירות MONGODB",
            "מהו שירות Mongo DB",
            "מהו שירות mongo-db",
            "מה קרה בשירות BSN0001058?",
        ],
    )
    def test_every_spelling_of_one_service_reaches_that_service(
        self, db: Session, services: None, question: str
    ) -> None:
        result = _plan(db, question)
        assert result.route is not Route.CLARIFICATION, result.clarification_question
        assert set(result.filters.services) == {"MongoDB", MONGO}

    def test_the_catalogue_row_itself_comes_back(self, db: Session, services: None) -> None:
        """The resolver finds the identity; this is the row behind it.

        Both stored forms are matched because the mirror is asymmetric - a
        change keeps the display name and an incident keeps the sys_id - so the
        lookup has to accept whichever the resolver handed over.
        """
        plan_ = _plan(db, "מהו שירות MongoDB")
        assert plan_.structured_request is not None
        fact = execute(
            db,
            plan_.structured_request,
            filters=plan_.filters,
            time_range=plan_.time_range,
        )
        assert [service["number"] for service in fact.value] == ["BSN0001058"]
        assert fact.value[0]["sys_id"] == MONGO

    def test_a_service_the_catalogue_does_not_hold_returns_nothing_invented(
        self, db: Session, services: None
    ) -> None:
        """Sparse is sparse. Filling a service answer in from what a model knows
        about the technology describes something other than this deployment."""
        plan_ = _plan(db, "מהו שירות MongoDB")
        assert plan_.structured_request is not None
        fact = execute(
            db,
            plan_.structured_request,
            filters=PlanFilters(services=("Snowflake",)),
            time_range=None,
        )
        assert fact.value == []
        assert "לא מצאתי" in render_fact(fact)

    def test_asking_what_a_service_is_looks_it_up(self, db: Session, services: None) -> None:
        """A lookup, not a count and not a search.

        "מהו שירות MongoDB" answered with the number of changes that touched
        MongoDB answers a different question with a real number; answered from
        retrieval it describes the technology rather than this deployment.
        """
        result = _plan(db, "מהו שירות MongoDB")
        assert result.structured_request is not None, result.clarification_question
        assert result.structured_request.operation is StructuredOperation.SERVICE_LOOKUP
        assert result.structured_request.table == "cmdb_ci_service"

    def test_a_service_lookup_does_not_scope_retrieval_to_a_mirror(
        self, db: Session, services: None
    ) -> None:
        """The descriptive half lives in the company's own service profile,
        which is a knowledge document. Scoping to the table this question
        defaulted to would hide the one corpus that can answer it."""
        result = _plan(db, "מהו שירות MongoDB")
        assert result.source_tables == ()

    def test_a_count_that_names_a_service_is_still_a_count(
        self, db: Session, services: None
    ) -> None:
        """The lookup fills a silence; it never overrides a stated intent."""
        result = _plan(db, "כמה תקלות היו בשירות MongoDB?")
        assert result.structured_request is not None
        assert result.structured_request.operation is StructuredOperation.COUNT_RECORDS
        assert result.structured_request.table == "incident"

    def test_a_service_named_without_the_word_service_still_resolves(
        self, db: Session, services: None
    ) -> None:
        """Most questions never say "שירות". "כמה תקלות היו ב-MongoDB?" names
        a service as plainly as a question can, and matching the catalogue
        against the question is what sees it."""
        result = _plan(db, "כמה תקלות היו ב-MongoDB?")
        assert set(result.filters.services) == {"MongoDB", MONGO}

    def test_a_multi_word_service_resolves_whole(self, db: Session, services: None) -> None:
        result = _plan(db, "כמה שינויים היו בשירות Object Storage?")
        assert set(result.filters.services) == {"Object Storage", OBJECT_STORAGE}

    def test_an_ambiguous_term_asks_instead_of_picking(self, db: Session, services: None) -> None:
        """ "storage" is inside three catalogue names. Choosing one would answer
        about the wrong service with full confidence."""
        result = _plan(db, "כמה שינויים היו בשירות storage?")
        assert result.route is Route.CLARIFICATION
        assert "Object Storage" in result.clarification_question

    def test_an_unknown_service_is_a_clarification(self, db: Session, services: None) -> None:
        result = _plan(db, "כמה שינויים היו בשירות Snowflake?")
        assert result.route is Route.CLARIFICATION
        assert result.filters.services == ()

    def test_a_name_shared_with_a_team_is_decided_by_the_word_in_front(
        self, db: Session, services: None
    ) -> None:
        """ "Compute" is a group in ``sys_user_group`` and a service in the
        catalogue, and the two filters select different records."""
        as_service = _plan(db, "כמה שינויים היו בשירות Compute?")
        assert set(as_service.filters.services) == {"Compute", COMPUTE}

        as_team = _plan(db, "כמה שינויים היו בצוות Compute?")
        assert as_team.filters.services == (), "a team question was filtered by service"

    def test_a_bare_name_shared_with_a_team_asks(self, db: Session, services: None) -> None:
        """Neither reading is more natural, and both are answerable. Picking one
        silently answers about a different population."""
        result = _plan(db, "כמה שינויים היו ב-Compute?")
        assert result.route is Route.CLARIFICATION

    def test_a_service_filter_is_refused_where_the_table_lacks_the_column(
        self, db: Session, services: None
    ) -> None:
        """``sc_req_item`` carries no ``business_service``.

        Letting the constraint through would raise at execution; dropping it
        would count every request item and present the total as the answer for
        one service.
        """
        result = _plan(db, "כמה בקשות היו בשירות MongoDB?")
        assert result.route is Route.CLARIFICATION

    def test_a_team_name_inside_a_service_name_is_not_also_a_team(
        self, db: Session, services: None
    ) -> None:
        """One question, one span budget, services first.

        "Storage" is a team in the Change mirror and the tail of three service
        names. Read separately, "בשירות storage? Object Storage" resolved the
        service *and* matched the Storage team - two constraints where the user
        stated one, and the count that came back was their intersection.
        """
        change = add_change(db, "e" * 32, number="CHG0088888")
        change.assignment_group = "Storage"
        db.commit()

        result = _plan(db, "כמה שינויים היו בשירות Object Storage?")
        assert set(result.filters.services) == {"Object Storage", OBJECT_STORAGE}
        assert result.filters.teams == (), "a service name was also read as a team"

    @pytest.mark.parametrize(
        "term", ["notMongoDB", "MongoDBCluster", "XMongoDB", "Snowflake", "MongoDB-Atlas-Prod"]
    )
    def test_a_word_that_merely_spells_a_service_is_not_that_service(
        self, db: Session, services: None, term: str
    ) -> None:
        """Containment ran in both directions, so "mongodb" being *inside*
        "notMongoDB" resolved it to MongoDB. A term that contains a service name
        is a different word that happens to spell one."""
        resolution = entities.resolve_service(db, term)

        assert not resolution.resolved, f"{term} resolved to {resolution.identities}"

    @pytest.mark.parametrize(
        "term", ["MongoDB", "mongodb", "MONGODB", "Mongo DB", "mongo-db", "mongo", "BSN0001058"]
    )
    def test_every_intended_spelling_still_resolves(
        self, db: Session, services: None, term: str
    ) -> None:
        """Tightening the fuzzy pass must not cost the abbreviations people
        actually type."""
        resolution = entities.resolve_service(db, term)

        assert set(resolution.identities) == {"MongoDB", MONGO}, term

    def test_a_prefix_matching_two_services_asks(self, db: Session, services: None) -> None:
        """ "mon" opens both MongoDB and Monitoring. Choosing one silently
        answers about the wrong service."""
        db.add(
            CmdbCiService(
                sys_id="6" * 32,
                name="Monitoring",
                number="BSN0001070",
                sys_updated_on=NOW,
                sys_created_on=NOW,
            )
        )
        db.commit()

        resolution = entities.resolve_service(db, "mon")
        assert not resolution.resolved
        assert resolution.needs_clarification

    def test_a_service_name_inside_a_longer_word_is_not_a_mention(
        self, db: Session, services: None
    ) -> None:
        """Boundaries in natural language, not only in the explicit resolver."""
        result = _plan(db, "כמה תקלות יש ב-notMongoDB")

        assert result.filters.services == ()

    def test_a_customer_is_still_refused(self, db: Session) -> None:
        """``company`` is a reference sys_id and there is no customer catalogue.

        Services became resolvable because a real local catalogue arrived.
        Nothing equivalent exists for customers, so this stays a clarification
        rather than being loosened by association.
        """
        result = _plan(db, "כמה טיקטים היו אצל לקוח Acme?")
        assert result.route is Route.CLARIFICATION


class TestStructuredQuestionsDoNotNeedRetrieval:
    """A count PostgreSQL already computed must not depend on the index.

    A team or service filter used to force every count onto the hybrid path, so
    "כמה תקלות פתוחות" needed the vector index to be up in order to return a
    number - and reported itself as *partial* when it was not. A filter is about
    which rows, not about whether prose is wanted.
    """

    @pytest.mark.parametrize(
        "question",
        [
            "כמה תקלות פתוחות",
            "כמה שינויים היו החודש?",
            "אילו תקלות פתוחות כרגע?",
            "כמה תקלות לפי סטטוס?",
            "מהו שירות MongoDB",
        ],
    )
    def test_a_fully_structured_question_stays_structured(
        self, db: Session, services: None, question: str
    ) -> None:
        result = _plan(db, question)

        assert result.route is Route.STRUCTURED, result.clarification_question
        assert result.needs_semantic is False, "a computed answer waited on the index"

    def test_a_filtered_count_still_stays_structured(self, db: Session) -> None:
        db.add(SysUserGroup(sys_id="7" * 32, name="Data", sys_updated_on=NOW))
        db.commit()

        result = _plan(db, "כמה תקלות פתוחות של צוות Data")

        assert result.needs_semantic is False
        assert "7" * 32 in result.filters.teams, "the filter was dropped along with the route"

    def test_a_narrative_question_still_retrieves(self, db: Session, teams: None) -> None:
        """Nothing here is an argument against retrieval. It is an argument
        about when it is needed."""
        result = _plan(db, "מה קרה אצל צוות פלטפורמה?")

        assert result.route is Route.HYBRID
        assert result.needs_semantic is True

    def test_retrieval_is_never_globally_unconstrained(self, db: Session, services: None) -> None:
        """A service-scoped turn produced `source_tables=()` and no eligibility
        query at all - free to decorate a MongoDB answer with any document in
        the corpus."""
        result = _plan(db, "מה קרה בשירות MongoDB?")
        assert result.needs_semantic is True

        filters = retrieval_adapter.filters_for(result)
        assert filters.source_tables or filters.eligible_identities is not None, (
            "retrieval was left unscoped while the question carried a constraint"
        )


class TestTeamNamesAreMatchedAsWords:
    def test_a_team_name_inside_a_longer_word_is_not_a_mention(self, db: Session) -> None:
        """ "data" sits inside "metadata", and "כמה תקלות יש ב-metadata" came
        back filtered to the Data team - a constraint the question never
        carried, applied to a real number."""
        db.add(SysUserGroup(sys_id="7" * 32, name="Data", sys_updated_on=NOW))
        db.commit()

        result = _plan(db, "כמה תקלות יש ב-metadata")

        assert result.filters.teams == ()

    def test_the_same_name_as_its_own_word_still_resolves(self, db: Session) -> None:
        db.add(SysUserGroup(sys_id="7" * 32, name="Data", sys_updated_on=NOW))
        db.commit()

        result = _plan(db, "כמה תקלות יש ב-Data")

        assert "7" * 32 in result.filters.teams


class TestTeamIdentities:
    """A team name has to become whatever the *queried* table stores.

    Change keeps the display name; Incident, Problem and Request Item keep the
    group's sys_id. Resolving only through CloudVision's own ``teams`` table -
    which is empty on this deployment - turned "התקלות של צוות Data" into a
    filter on the string "Data", which no incident column can equal. The answer
    was a confident zero about a team with fifteen incidents.
    """

    def test_a_group_name_resolves_to_its_identity(self, db: Session) -> None:
        db.add(SysUserGroup(sys_id="7" * 32, name="Data", sys_updated_on=NOW))
        db.commit()

        result = _plan(db, "כמה תקלות של צוות Data?")
        assert "7" * 32 in result.filters.teams

    def test_both_stored_forms_come_back_together(self, db: Session) -> None:
        """The sys_id for the ticket tables, the name for Change. A
        32-character identity never equals a team name, so the form that does
        not belong to the queried table simply matches nothing."""
        db.add(SysUserGroup(sys_id="7" * 32, name="Software", sys_updated_on=NOW))
        change = add_change(db, "8" * 32, number="CHG0077777")
        change.assignment_group = "Software"
        db.commit()

        result = _plan(db, "כמה תקלות של צוות Software?")
        assert set(result.filters.teams) == {"7" * 32, "Software"}

    def test_one_team_in_two_mirrors_is_not_an_ambiguity(self, db: Session) -> None:
        """Two spellings of one team, not two teams. Counting them as two
        refused a name that exists exactly once."""
        db.add(SysUserGroup(sys_id="7" * 32, name="Data", sys_updated_on=NOW))
        change = add_change(db, "8" * 32, number="CHG0077778")
        change.assignment_group = "Data"
        db.commit()

        result = _plan(db, "כמה תקלות של צוות Data?")
        assert result.route is not Route.CLARIFICATION, result.clarification_question


class TestConversationalReferences:
    def test_a_pronoun_is_not_a_team_name(self, db: Session, services: None) -> None:
        """ "מי הצוות שלו?" captures "שלו" after the word צוות. Looking that up
        produced "לא מצאתי צוות בשם 'שלו'" - a confident refusal to answer a
        question whose subject the conversation had just established."""
        asked = _plan(db, "מהו שירות MongoDB")
        answered = _plan(db, "מי הצוות שלו?", inherited=asked.context)

        assert answered.route is not Route.CLARIFICATION, answered.clarification_question
        assert set(answered.filters.services) == {"MongoDB", MONGO}

    def test_a_question_opening_with_a_conjunction_continues_the_last_one(
        self, db: Session
    ) -> None:
        """Hebrew marks continuation with a prefixed vav and no pronoun at all.
        "ומה מהשבוע האחרון?" was planned as a fresh question, losing the dataset
        the conversation had established and answering about everything."""
        db.add(SysUserGroup(sys_id="7" * 32, name="Data", sys_updated_on=NOW))
        db.commit()

        asked = _plan(db, "תראה לי את התקלות של צוות Data")
        assert asked.structured_request is not None
        assert asked.structured_request.table == "incident"

        followed = _plan(db, "ומה מהשבוע האחרון?", inherited=asked.context)
        assert followed.structured_request is not None
        assert followed.structured_request.table == "incident", "the dataset was lost"
        assert "7" * 32 in followed.filters.teams, "the team was lost"
        assert followed.time_range is not None


class TestFollowUpsReplaceRatherThanAccumulate:
    """Two spellings of one constraint must not intersect each other.

    An independent review reproduced it: "כמה תקלות פתוחות" followed by "וכמה
    סגורות?" produced *closed* AND *active* - an impossible population answered
    with a confident zero, having been asked twice about two populations that
    each really exist.
    """

    def test_asking_for_closed_after_open_replaces_the_constraint(self, db: Session) -> None:
        opened = _plan(db, "כמה תקלות פתוחות")
        assert opened.filters.lifecycle is Lifecycle.OPEN

        closed = _plan(db, "וכמה סגורות?", inherited=opened.context)
        assert closed.filters.lifecycle is Lifecycle.CLOSED
        assert closed.filters.states == (), "closed AND active is not a population"

    def test_asking_for_open_after_closed_replaces_it_too(self, db: Session) -> None:
        """The same defect mirrored. Fixing one direction would leave it."""
        closed = _plan(db, "כמה תקלות סגורות")
        assert closed.filters.lifecycle is Lifecycle.CLOSED

        opened = _plan(db, "וכמה פתוחות?", inherited=closed.context)
        assert opened.filters.lifecycle is Lifecycle.OPEN

    def test_a_ladder_state_is_replaced_by_a_lifecycle_answer_too(self, db: Session) -> None:
        """The two spellings are one group whichever way round they arrive."""
        resolved = _plan(db, "כמה תקלות נפתרו?")
        assert resolved.filters.states == (6,)

        opened = _plan(db, "וכמה פתוחות?", inherited=resolved.context)
        assert opened.filters.lifecycle is Lifecycle.OPEN
        assert opened.filters.states == (), "a stale state code survived"

    def test_a_silent_follow_up_keeps_the_lifecycle_in_play(self, db: Session) -> None:
        """Replacement is for turns that *say* something about the lifecycle.
        One that says nothing still inherits."""
        opened = _plan(db, "כמה תקלות פתוחות")
        later = _plan(db, "וכמה מהם היו החודש?", inherited=opened.context)

        assert later.filters.lifecycle is Lifecycle.OPEN

    def test_an_unrelated_dimension_is_not_cleared(self, db: Session) -> None:
        """Only the group that was replaced moves. A lifecycle answer must not
        drop the team the conversation is about."""
        db.add(SysUserGroup(sys_id="7" * 32, name="Data", sys_updated_on=NOW))
        db.commit()

        opened = _plan(db, "כמה תקלות פתוחות של צוות Data")
        assert "7" * 32 in opened.filters.teams

        closed = _plan(db, "וכמה סגורות?", inherited=opened.context)
        assert "7" * 32 in closed.filters.teams


class TestARefinementKeepsTheAnswerShape:
    def test_a_time_refinement_of_a_listing_stays_a_listing(self, db: Session) -> None:
        """ "תראה לי את התקלות של Data" followed by "ומה בשבוע האחרון?" came back
        as a *count*: the follow-up named no operation, so the planner fell
        through to its aggregate default and answered with a number."""
        db.add(SysUserGroup(sys_id="7" * 32, name="Data", sys_updated_on=NOW))
        db.commit()

        listed = _plan(db, "תראה לי את התקלות של צוות Data")
        assert listed.structured_request is not None
        assert listed.structured_request.operation is StructuredOperation.LIST_RECORDS

        refined = _plan(db, "ומה בשבוע האחרון?", inherited=listed.context)
        assert refined.structured_request is not None
        assert refined.structured_request.operation is StructuredOperation.LIST_RECORDS
        assert refined.time_range is not None
        assert "7" * 32 in refined.filters.teams

    def test_a_breakdown_refined_by_time_stays_a_breakdown(self, db: Session) -> None:
        grouped = _plan(db, "כמה תקלות לפי סטטוס?")
        assert grouped.structured_request is not None

        refined = _plan(db, "ומה בשבוע האחרון?", inherited=grouped.context)
        assert refined.structured_request is not None
        assert refined.structured_request.operation is StructuredOperation.GROUP_COUNT
        assert refined.structured_request.group_by is GroupDimension.STATE

    def test_a_follow_up_that_names_its_own_operation_wins(self, db: Session) -> None:
        """Preservation fills a silence; it never overrides a stated intent."""
        listed = _plan(db, "אילו תקלות פתוחות כרגע?")
        counted = _plan(db, "וכמה מהם היו החודש?", inherited=listed.context)

        assert counted.structured_request is not None
        assert counted.structured_request.operation is StructuredOperation.COUNT_RECORDS


class TestContinuingAListing:
    """ "תראה לי עוד" means the *next* ten, under the same constraints."""

    def _listed(self, table: str, *, offset: int, more: bool) -> ConversationContext:
        return ConversationContext(
            source_tables=(table,),
            filters=PlanFilters(lifecycle=Lifecycle.OPEN),
            listed_table=table,
            next_offset=offset if more else 0,
        )

    def test_it_resumes_where_the_page_stopped(self, db: Session) -> None:
        result = _plan(db, "תראה לי עוד", inherited=self._listed("incident", offset=10, more=True))

        assert result.structured_request is not None
        assert result.structured_request.operation is StructuredOperation.LIST_RECORDS
        assert result.structured_request.table == "incident"
        assert result.structured_request.offset == 10

    def test_it_keeps_the_filters_of_the_list_it_continues(self, db: Session) -> None:
        """Without this the second page came back unfiltered - sixty-five open
        incidents became a hundred of every state, presented as more of the
        same."""
        result = _plan(db, "תראה לי עוד", inherited=self._listed("incident", offset=10, more=True))

        assert result.filters.lifecycle is Lifecycle.OPEN

    def test_it_says_so_when_there_is_nothing_more(self, db: Session) -> None:
        """Quietly re-running the same query would return the same rows and
        read as a product that ignored the request."""
        result = _plan(db, "תראה לי עוד", inherited=self._listed("incident", offset=0, more=False))

        assert result.route is Route.CLARIFICATION
        assert "הרשימה המלאה" in result.clarification_question

    def test_a_word_containing_more_is_not_a_request_for_more(self, db: Session) -> None:
        """ "עוד" sits inside "עודכנו". A substring test read "how many changes
        were *updated* this month" as "show me the next ten of that list"."""
        result = _plan(
            db,
            "כמה שינויים עודכנו החודש?",
            inherited=self._listed("incident", offset=10, more=True),
        )

        assert result.structured_request is not None
        assert result.structured_request.operation is StructuredOperation.COUNT_RECORDS
        assert result.structured_request.offset == 0

    def test_more_with_nothing_listed_is_an_ordinary_question(self, db: Session) -> None:
        """An opening "תראה לי עוד" has no list to continue. It should behave
        like any other listing question rather than resuming from nowhere."""
        result = _plan(db, "תראה לי עוד תקלות")

        assert result.structured_request is not None
        assert result.structured_request.offset == 0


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

    def test_a_window_with_no_axis_language_defaults_per_table(self, db: Session) -> None:
        """ "Recent" is a different clock for an activity than for a ticket.

        A change is placed by when it *ran* - or is due to run, if it has not -
        because "כמה שינויים היו החודש?" asks what happened this month, and a
        change opened in June and executed in August happened in August. A
        ticket has no execution window at all, so it is placed by when it was
        opened. The default is read per table rather than fixed globally,
        because one answer would be wrong for the other table.
        """
        changes = _plan(db, "כמה שינויים היו החודש?")
        assert changes.time_range is not None
        assert changes.time_range.axis is TimeAxis.ACTIVITY_START

        tickets = _plan(db, "כמה טיקטים היו החודש?")
        assert tickets.time_range is not None
        assert tickets.time_range.axis is TimeAxis.CREATED


class TestListing:
    """ "Which ones?" is a database question with a list for an answer.

    Until it had a route it fell through to semantic retrieval, which returned
    the three chunks that read most like the question and presented them as
    though they were the set. The records were real; the answer was not.
    """

    @pytest.mark.parametrize(
        "question",
        [
            "אילו תקלות פתוחות כרגע?",
            "איזה שינויים בוצעו השבוע?",
            "הצג את השינויים של החודש",
            "which incidents are open?",
        ],
    )
    def test_a_listing_question_asks_for_records(self, db: Session, question: str) -> None:
        result = _plan(db, question)
        assert result.structured_request is not None, result.clarification_question
        assert result.structured_request.operation is StructuredOperation.LIST_RECORDS

    def test_counting_still_beats_listing(self, db: Session) -> None:
        """ "כמה" asks for a number even when the sentence could carry a list."""
        result = _plan(db, "כמה תקלות פתוחות יש?")
        assert result.structured_request is not None
        assert result.structured_request.operation is StructuredOperation.COUNT_RECORDS

    def test_show_all_lifts_the_page_size(self, db: Session) -> None:
        """An explicit request for everything is still bounded.

        "All" is a request, not a promise: the cap stands and the total travels
        with the page, so a capped list can say it was capped.
        """
        default = _plan(db, "הצג את התקלות של החודש")
        everything = _plan(db, "הצג את כל הרשומות של התקלות החודש")
        assert default.structured_request is not None
        assert everything.structured_request is not None
        assert everything.structured_request.limit > default.structured_request.limit
        assert everything.structured_request.limit <= MAX_RESULT_LIMIT


class TestAnalysis:
    """ "How are we doing?" has a real answer, and it is a distribution.

    It used to route to semantic search, which returned the three chunks that
    read most like the question and narrated them as though they were the
    picture. PostgreSQL can produce the actual shape of the population; a model
    cannot infer it from a sample it was handed.
    """

    @pytest.mark.parametrize(
        "question",
        [
            "מה המצב של התקלות?",
            "מה מצב הבקשות?",
            "תמונת מצב של השינויים",
            "overview of the incidents",
        ],
    )
    def test_an_analytical_question_is_answered_with_a_breakdown(
        self, db: Session, question: str
    ) -> None:
        result = _plan(db, question)
        assert result.structured_request is not None, result.clarification_question
        assert result.structured_request.operation is StructuredOperation.GROUP_COUNT
        assert result.structured_request.group_by is GroupDimension.STATE

    def test_a_named_dimension_is_not_replaced_by_the_default(self, db: Session) -> None:
        """The default fills a silence; it never overrides what was asked."""
        result = _plan(db, "תמונת מצב של השינויים לפי צוות")
        assert result.structured_request is not None
        assert result.structured_request.group_by is GroupDimension.TEAM


class TestClarificationReplies:
    """A clarification that ignores its own answer is worse than not asking.

    Every case here produced the same failure before: the clarification turn
    established nothing, so the reply to it was planned as a brand-new question
    - two words, no table, no window - and answered by semantic search over
    whatever happened to rank.
    """

    def _pending(self, question: str, proposal: str = "") -> ConversationContext:
        return ConversationContext(pending_question=question, pending_proposal=proposal)

    def test_a_named_service_completes_the_question_it_answers(
        self, db: Session, services: None
    ) -> None:
        asked = _plan(db, "כמה שינויים היו בשירות storage?")
        assert asked.route is Route.CLARIFICATION

        answered = _plan(db, "Object Storage", inherited=asked.context)
        assert answered.route is not Route.CLARIFICATION, answered.clarification_question
        assert set(answered.filters.services) == {"Object Storage", OBJECT_STORAGE}

    def test_yes_accepts_the_alternative_that_was_offered(self, db: Session) -> None:
        """ "כן" means the question CloudVision proposed, not the one refused."""
        asked = _plan(db, "כמה תקלות מיגרציה היו?")
        assert asked.route is Route.CLARIFICATION
        assert asked.clarification_proposal, "nothing was offered for 'כן' to accept"

        answered = _plan(db, "כן", inherited=asked.context)
        assert answered.route is not Route.CLARIFICATION, answered.clarification_question
        assert answered.structured_request is not None
        assert answered.structured_request.table == "change_request"
        assert answered.filters.change_types == ("מיגרציה",)

    def test_no_declines_rather_than_re_asking(self, db: Session) -> None:
        """Declining must not staple the refused question back on."""
        asked = _plan(db, "כמה תקלות מיגרציה היו?")
        answered = _plan(db, "לא", inherited=asked.context)
        assert answered.filters.change_types == ()

    def test_a_full_question_after_a_clarification_stands_on_its_own(self, db: Session) -> None:
        """Only a short reply is a reply. A new question is a new question."""
        asked = _plan(db, "כמה שינויים היו בשירות storage?")
        answered = _plan(db, "כמה שינויים היו החודש בסך הכול?", inherited=asked.context)
        assert answered.route is not Route.CLARIFICATION, answered.clarification_question
        assert answered.filters.services == ()

    def test_a_clarification_does_not_erase_the_population_in_play(
        self, db: Session, teams: None
    ) -> None:
        """Being asked a question is not a reason to forget the subject.

        The pending question comes from the turn just before; the population
        comes from the most recent turn that established one. Reading both from
        the same row made a clarification wipe the team and window, so the
        conversation had to start again because it had been asked something.
        """
        established = ConversationContext(
            source_tables=("change_request",),
            filters=PlanFilters(teams=(PLATFORM,)),
        )
        asked = _plan(db, "כמה שינויים לפי אזור?", inherited=established)
        assert asked.route is Route.CLARIFICATION
        assert asked.context.is_empty, "a clarification established a population of its own"
        assert asked.context.has_pending


class TestAnExactRecordDominates:
    """A named record is the subject, and SQL is what answers it.

    Both halves were broken, and an independent review reproduced both. "הצג את
    INC0000001" matched the listing words, so the plan carried the resolved
    record *and* a listing over the whole hundred-row dataset - and reported the
    hundred. "מה קרה ב-INC0000001?" took the other branch and produced no
    structured request at all, which made the record's own state and dates
    depend on whether the vector index happened to be up.

    These run planner **and** executor, because the defect lived between them:
    the planner resolved the identity correctly and nothing passed it on.
    """

    @pytest.fixture
    def records(self, db: Session) -> dict[str, str]:
        """One record in each dataset, beside decoys in the same tables."""
        for index in range(3):
            add_change(db, f"c{index:031d}", number=f"CHG005000{index}")
        for index in range(3):
            db.add(
                Incident(
                    sys_id=f"i{index:031d}",
                    number=f"INC005000{index}",
                    short_description=f"incident {index}",
                    sys_updated_on=NOW,
                    sys_created_on=NOW,
                    opened_at=NOW,
                    state=2,
                )
            )
        for index in range(3):
            db.add(
                Problem(
                    sys_id=f"p{index:031d}",
                    number=f"PRB005000{index}",
                    short_description=f"problem {index}",
                    sys_updated_on=NOW,
                    sys_created_on=NOW,
                    opened_at=NOW,
                    state=101,
                )
            )
        for index in range(3):
            db.add(
                RequestItem(
                    sys_id=f"r{index:031d}",
                    number=f"RITM005000{index}",
                    short_description=f"request {index}",
                    sys_updated_on=NOW,
                    sys_created_on=NOW,
                    opened_at=NOW,
                    state=1,
                )
            )
        db.commit()
        return {
            "change_request": "CHG0050001",
            "incident": "INC0050001",
            "problem": "PRB0050001",
            "sc_req_item": "RITM0050001",
        }

    def _lookup(self, db: Session, question: str):
        result = _plan(db, question)
        assert result.structured_request is not None, result.clarification_question
        fact = execute(
            db,
            result.structured_request,
            filters=result.filters,
            time_range=result.time_range,
            identities=exact_identities_for(result, result.structured_request.table),
        )
        return result, fact

    @pytest.mark.parametrize("table", ["change_request", "incident", "problem", "sc_req_item"])
    def test_showing_a_named_record_returns_that_record(
        self, db: Session, records: dict[str, str], table: str
    ) -> None:
        """Every supported prefix, because fixing only INC would leave the same
        defect under three other names."""
        number = records[table]
        result, fact = self._lookup(db, f"הצג את {number}")

        assert result.structured_request.operation is StructuredOperation.RECORD_LOOKUP  # type: ignore[union-attr]
        assert result.structured_request.table == table  # type: ignore[union-attr]
        assert fact.contributing_count == 1, "the global population was returned"
        assert [row["number"] for row in fact.value] == [number]

    @pytest.mark.parametrize("table", ["change_request", "incident", "problem", "sc_req_item"])
    def test_a_narrative_question_still_establishes_the_record_in_sql(
        self, db: Session, records: dict[str, str], table: str
    ) -> None:
        """ "מה קרה ב-X?" wants prose, and prose is the *enrichment*. The record's
        own fields must not depend on the vector index being up."""
        number = records[table]
        result, fact = self._lookup(db, f"מה קרה ב-{number}?")

        assert result.route is Route.HYBRID, "retrieval should still enrich"
        assert [row["number"] for row in fact.value] == [number]

    def test_the_rendered_answer_names_the_record_that_was_asked_for(
        self, db: Session, records: dict[str, str]
    ) -> None:
        _, fact = self._lookup(db, "הצג את INC0050001")

        assert "INC0050001" in render_fact(fact)

    def test_a_window_does_not_exclude_a_named_record(
        self, db: Session, records: dict[str, str]
    ) -> None:
        """A window describes which records to consider, not which named record
        to believe in."""
        result, fact = self._lookup(db, "הצג את INC0050001 מהשבוע האחרון")

        assert result.time_range is None
        assert [row["number"] for row in fact.value] == ["INC0050001"]

    def test_a_lookup_with_no_identities_returns_nothing_rather_than_a_guess(
        self, db: Session, records: dict[str, str]
    ) -> None:
        """The generic branch ordered by sys_id and limited to one, so an
        unconstrained lookup returned an arbitrary record and presented it as
        the one that had been asked for. PRB0000001 came back as PRB0000050."""
        request = StructuredRequest(operation=StructuredOperation.RECORD_LOOKUP, table="problem")
        fact = execute(db, request, filters=PlanFilters(), time_range=None, identities=())

        assert fact.value == []
        assert fact.contributing_count == 0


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
