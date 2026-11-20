"""What a literal question means: names, numbers, levels, environments, grouping, follow-ups.

Each case asks the planner a Hebrew question, runs the plan against PostgreSQL and compares the
*set of records* that comes back with the set the words describe - not the SQL, which could be
wrong in a way the right-looking count hides. The registry is the company's, because that is the
instance whose levels and environments a question is read against.

The matrix (A01-A05, A11-A13, A23, A24 of the specification):

* ``starts``/``ends``/``contains`` find exactly what they say, case aside
* ``%`` and ``_`` in the words are characters, not wildcards
* AND is not OR, and the grouping is kept
* "רק Urgent" is impact ``4`` in the company's profile, and an error where there is no Urgent
* closed requests are state 3 on screen, and 4 (Closed Incomplete) never comes back
* a follow-up adds a condition to the answer on screen instead of replacing it
* a follow-up about another kind of record does not carry a state code across
* a count is a count in the database, not the size of a page
* a label renamed in the registry is renamed for the dashboards and the assistant alike
* nothing found says so, and invents no table
"""

from __future__ import annotations

from collections.abc import Iterator
from dataclasses import replace
from datetime import UTC, datetime
from typing import Any

import pytest
from sqlalchemy import Engine, text
from sqlalchemy.orm import Session

from app.models.organization import Team
from app.models.servicenow import Incident, Problem, RequestItem, SysUserGroup
from app.services.assistant.planner import PlanningContext, plan
from app.services.assistant.plans import (
    ConversationContext,
    QuestionPlan,
    Route,
    StructuredOperation,
    StructuredRequest,
)
from app.services.assistant.rendering import render_fact
from app.services.assistant.structured_queries import eligible_identities, execute
from app.services.servicenow import registry
from tests.database_safety import assert_dedicated_test_database

pytestmark = pytest.mark.integration

TZ = "Asia/Jerusalem"
NOW = datetime(2026, 10, 16, 6, 18, 12, tzinfo=UTC)
COMPANY = registry.load_registry(profile=registry.PROFILE_COMPANY)
PDI = registry.load_registry(profile=registry.PROFILE_PDI)


def _without_urgent(base: registry.Registry) -> registry.Registry:
    """An instance whose Impact list has no Urgent (the demonstration used to be one)."""
    impact = registry.ChoiceSet(
        name="incident_impact",
        values={
            "3": registry.ChoiceValue("3", "Low", key="low", rank=4),
            "2": registry.ChoiceValue("2", "Normal", key="normal", rank=3),
            "1": registry.ChoiceValue("1", "High", key="high", rank=2),
        },
    )
    return registry.dataclasses.replace(base, choices={**base.choices, "incident_impact": impact})


NO_URGENT = _without_urgent(PDI)

PLATFORM = "a" * 32
OTHER_TEAM = "b" * 32

#: Impact in the company's instance: Low=3, Normal=2, High=1, Urgent=4.
LOW, NORMAL, HIGH, URGENT = 3, 2, 1, 4
#: Environment: 1 non production, 4 pre production, 2 production, 3 "I don't know / Not relevant".
NON_PRODUCTION, PRE_PRODUCTION, PRODUCTION, UNKNOWN_ENV = "1", "4", "2", "3"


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


def ask(
    db: Session, question: str, *, inherited: ConversationContext | None = None
) -> QuestionPlan:
    return plan(
        db,
        question,
        PlanningContext(timezone=TZ, now=NOW, inherited=inherited or ConversationContext()),
    )


def numbers_of(db: Session, table: str, answer: QuestionPlan) -> set[str]:
    """The numbers of the records the plan's population holds - what its WHERE actually selects."""
    assert answer.route is Route.STRUCTURED, answer.clarification_question
    model = {"incident": Incident, "problem": Problem, "sc_req_item": RequestItem}[table]
    ids = db.execute(
        eligible_identities(table, filters=answer.filters, time_range=answer.time_range)
    ).scalars()
    return {
        number
        for number in db.execute(
            model.__table__.select()
            .with_only_columns(model.number)
            .where(model.sys_id.in_(list(ids)))
        ).scalars()
    }


def incident(db: Session, key: str, title: str, **fields: Any) -> Incident:
    row = Incident(
        sys_id=f"i{key}".ljust(32, "0"),
        number=num("INC", key),
        short_description=title,
        sys_updated_on=NOW,
        sys_created_on=NOW,
        opened_at=fields.pop("opened_at", NOW),
        state=fields.pop("state", 2),
        **fields,
    )
    db.add(row)
    db.flush()
    return row


def request(db: Session, key: str, title: str, **fields: Any) -> RequestItem:
    row = RequestItem(
        sys_id=f"r{key}".ljust(32, "0"),
        number=num("RITM", key),
        short_description=title,
        sys_updated_on=NOW,
        sys_created_on=NOW,
        opened_at=fields.pop("opened_at", NOW),
        state=fields.pop("state", 1),
        **fields,
    )
    db.add(row)
    db.flush()
    return row


def problem(db: Session, key: str, title: str, **fields: Any) -> Problem:
    row = Problem(
        sys_id=f"p{key}".ljust(32, "0"),
        number=num("PRB", key),
        short_description=title,
        sys_updated_on=NOW,
        sys_created_on=NOW,
        opened_at=fields.pop("opened_at", NOW),
        state=fields.pop("state", 101),
        **fields,
    )
    db.add(row)
    db.flush()
    return row


def num(prefix: str, key: str) -> str:
    """A number as ServiceNow writes one: the prefix and seven digits."""
    return f"{prefix}{int(key):07d}"


class TestNamesAreMatchedAsWritten:
    """A01: starts_with / ends_with / contains give exactly the literal result."""

    @pytest.fixture
    def tickets(self, db: Session) -> None:
        incident(db, "1", "Redis restart")
        incident(db, "2", "Restart Redis")
        incident(db, "3", "restart redis now")
        incident(db, "4", "Node replacement")
        incident(db, "5", "Replace node (Redis)")
        db.commit()

    def test_starts_with(self, db: Session, tickets: None) -> None:
        answer = ask(db, 'אילו טיקטים שמתחילים ב"Redis"?')

        assert numbers_of(db, "incident", answer) == {num("INC", "1")}

    def test_starts_with_ignores_case(self, db: Session, tickets: None) -> None:
        answer = ask(db, 'אילו טיקטים שמתחילים ב"restart"?')

        assert numbers_of(db, "incident", answer) == {num("INC", "2"), num("INC", "3")}

    def test_ends_with(self, db: Session, tickets: None) -> None:
        answer = ask(db, 'אילו טיקטים שנגמרים ב"Redis"?')

        assert numbers_of(db, "incident", answer) == {num("INC", "2")}

    def test_contains(self, db: Session, tickets: None) -> None:
        answer = ask(db, 'אילו טיקטים שמכילים "redis"?')

        assert numbers_of(db, "incident", answer) == {num("INC", n) for n in ("1", "2", "3", "5")}

    def test_a_word_is_not_a_prefix_of_a_longer_one_unless_it_is(
        self, db: Session, tickets: None
    ) -> None:
        answer = ask(db, 'אילו טיקטים שמתחילים ב"Replace"?')

        assert numbers_of(db, "incident", answer) == {num("INC", "5")}

    def test_not_contains(self, db: Session, tickets: None) -> None:
        answer = ask(db, 'אילו טיקטים שלא מכילים "redis"?')

        assert numbers_of(db, "incident", answer) == {num("INC", "4")}

    def test_the_number_not_the_name(self, db: Session) -> None:
        request(db, "1", "Compute increase")
        request(db, "2", "RITM in the title only")
        db.commit()

        answer = ask(db, "אילו בקשות שמספרן מתחיל ב-RITM0000001?")

        assert numbers_of(db, "sc_req_item", answer) == {num("RITM", "1")}
        assert answer.filters.names[0].field == "number"

    def test_the_number_is_said_back_as_the_number(self, db: Session) -> None:
        request(db, "1", "Compute increase")
        request(db, "2", "Storage increase")
        db.commit()
        answer = ask(db, "כמה בקשות שמספרן מתחיל ב-RITM?")
        assert answer.structured_request is not None
        fact = execute(
            db, answer.structured_request, filters=answer.filters, time_range=answer.time_range
        )

        said = render_fact(fact, timezone=TZ)

        assert "שמספרן מתחיל ב'RITM'" in said
        assert "ששמן" not in said


class TestAWildcardIsACharacter:
    """A02: a % or _ in the words is a character."""

    @pytest.fixture
    def tickets(self, db: Session) -> None:
        incident(db, "1", "100% uptime")
        incident(db, "2", "100X uptime")
        incident(db, "3", "disk a_b full")
        incident(db, "4", "disk aXb full")
        db.commit()

    def test_percent(self, db: Session, tickets: None) -> None:
        answer = ask(db, 'אילו טיקטים שמתחילים ב"100%"?')

        assert numbers_of(db, "incident", answer) == {num("INC", "1")}

    def test_underscore(self, db: Session, tickets: None) -> None:
        answer = ask(db, 'אילו טיקטים שמכילים "a_b"?')

        assert numbers_of(db, "incident", answer) == {num("INC", "3")}

    def test_a_lone_percent_is_not_everything(self, db: Session, tickets: None) -> None:
        answer = ask(db, 'אילו טיקטים שמכילים "%"?')

        assert numbers_of(db, "incident", answer) == {num("INC", "1")}


class TestAndIsNotOr:
    """A03: grouping is kept."""

    @pytest.fixture
    def tickets(self, db: Session) -> None:
        incident(db, "1", "alpha one")
        incident(db, "2", "beta two")
        incident(db, "3", "alpha two")
        incident(db, "4", "gamma one")
        db.commit()

    def test_or_between_two_phrases(self, db: Session, tickets: None) -> None:
        answer = ask(db, "אילו טיקטים שמתחילים ב-alpha או שמתחילים ב-beta?")

        assert numbers_of(db, "incident", answer) == {num("INC", n) for n in ("1", "2", "3")}

    def test_or_between_two_prefixes(self, db: Session, tickets: None) -> None:
        answer = ask(db, "אילו טיקטים שמתחילים ב-alpha או ב-beta?")

        assert numbers_of(db, "incident", answer) == {num("INC", n) for n in ("1", "2", "3")}

    def test_or_between_two_quotations(self, db: Session, tickets: None) -> None:
        answer = ask(db, 'אילו טיקטים שמתחילים ב"alpha" או "beta"?')

        assert numbers_of(db, "incident", answer) == {num("INC", n) for n in ("1", "2", "3")}

    def test_and_between_two_phrases(self, db: Session, tickets: None) -> None:
        answer = ask(db, 'אילו טיקטים שמתחילים ב"alpha" ומכילים "two"?')

        assert numbers_of(db, "incident", answer) == {num("INC", "3")}

    def test_the_same_words_with_and_are_a_smaller_set_than_with_or(
        self, db: Session, tickets: None
    ) -> None:
        either = numbers_of(db, "incident", ask(db, 'אילו טיקטים שמכילים "alpha" או "two"?'))
        both = numbers_of(db, "incident", ask(db, 'אילו טיקטים שמכילים "alpha" ומכילים "two"?'))

        assert both < either

    def test_or_binds_a_group_and_the_groups_are_required_together(
        self, db: Session, tickets: None
    ) -> None:
        """(alpha OR beta) AND two - not alpha OR (beta AND two)."""
        answer = ask(db, 'אילו טיקטים שמתחילים ב"alpha" או "beta" ומכילים "two"?')

        assert numbers_of(db, "incident", answer) == {num("INC", "2"), num("INC", "3")}

    def test_neither_under_a_negation(self, db: Session, tickets: None) -> None:
        answer = ask(db, 'אילו טיקטים שלא מתחילים ב"alpha" או "beta"?')

        assert numbers_of(db, "incident", answer) == {num("INC", "4")}

    def test_the_grouping_is_said_back(self, db: Session, tickets: None) -> None:
        answer = ask(db, 'כמה טיקטים שמתחילים ב"alpha" או "beta" ומכילים "two"?')
        assert answer.structured_request is not None
        fact = execute(
            db, answer.structured_request, filters=answer.filters, time_range=answer.time_range
        )

        said = render_fact(fact, timezone=TZ)

        assert "מתחיל ב'alpha' או ב'beta' ומכיל את 'two'" in said

    def test_the_grouping_survives_the_conversation(self, db: Session, tickets: None) -> None:
        answer = ask(db, 'אילו טיקטים שמתחילים ב"alpha" או "beta"?')
        revived = ConversationContext.from_dict(answer.context.as_dict())

        assert revived.filters.names == answer.filters.names
        assert [match.or_previous for match in revived.filters.names] == [False, True]


class TestALevelOrAnEnvironmentNarrowsTheTickets:
    """A04: "רק Urgent" is impact=4 in the company's profile; environment likewise."""

    @pytest.fixture
    def tickets(self, db: Session) -> None:
        incident(db, "1", "urgent in prod", impact=URGENT, u_environment=PRODUCTION)
        incident(db, "2", "urgent in test", impact=URGENT, u_environment=NON_PRODUCTION)
        incident(db, "3", "high in prod", impact=HIGH, u_environment=PRODUCTION)
        incident(db, "4", "low no environment", impact=LOW)
        incident(db, "5", "normal pre prod", impact=NORMAL, u_environment=PRE_PRODUCTION)
        incident(db, "6", "urgent unknown env", impact=URGENT, u_environment=UNKNOWN_ENV)
        db.commit()

    @pytest.mark.parametrize(
        "question",
        [
            "כמה טיקטים Urgent יש?",
            "כמה טיקטים רק Urgent יש?",
            "אילו טיקטים בהשפעה Urgent?",
            "אילו טיקטים עם impact urgent?",
            "אילו טיקטים Urgent impact?",
        ],
    )
    def test_urgent_is_impact_four(self, db: Session, tickets: None, question: str) -> None:
        answer = ask(db, question)

        assert numbers_of(db, "incident", answer) == {num("INC", n) for n in ("1", "2", "6")}

    def test_it_is_not_the_number_order(self, db: Session, tickets: None) -> None:
        """High is 1 and Urgent is 4: Urgent is not "the biggest number" nor "the first"."""
        high = numbers_of(db, "incident", ask(db, "אילו טיקטים בהשפעה High?"))

        assert high == {num("INC", "3")}

    def test_the_level_word_is_said_back_in_the_registrys_words(
        self, db: Session, tickets: None
    ) -> None:
        answer = ask(db, "כמה טיקטים רק Urgent יש?")
        assert answer.structured_request is not None
        fact = execute(
            db, answer.structured_request, filters=answer.filters, time_range=answer.time_range
        )

        assert fact.value == 3
        assert "עם Impact Urgent" in render_fact(fact, timezone=TZ)

    def test_production(self, db: Session, tickets: None) -> None:
        answer = ask(db, "אילו טיקטים בפרודקשן?")

        assert numbers_of(db, "incident", answer) == {num("INC", "1"), num("INC", "3")}

    def test_not_production_is_every_other_listed_environment_and_never_an_empty_one(
        self, db: Session, tickets: None
    ) -> None:
        answer = ask(db, "אילו טיקטים לא בפרודקשן?")

        assert numbers_of(db, "incident", answer) == {num("INC", n) for n in ("2", "5", "6")}

    def test_pre_production_is_its_own_environment(self, db: Session, tickets: None) -> None:
        answer = ask(db, "אילו טיקטים ב-pre production?")

        assert numbers_of(db, "incident", answer) == {num("INC", "5")}

    def test_a_level_and_an_environment_are_both_required(self, db: Session, tickets: None) -> None:
        answer = ask(db, "אילו טיקטים Urgent בפרודקשן?")

        assert numbers_of(db, "incident", answer) == {num("INC", "1")}

    def test_a_level_with_a_name_search(self, db: Session, tickets: None) -> None:
        answer = ask(db, 'אילו טיקטים Urgent שמכילים "test"?')

        assert numbers_of(db, "incident", answer) == {num("INC", "2")}

    def test_the_words_are_not_left_in_the_question_for_something_else_to_read(
        self, db: Session, tickets: None
    ) -> None:
        answer = ask(db, "כמה טיקטים Urgent בפרודקשן יש?")

        assert answer.filters.services == () and answer.filters.text_terms == ()
        assert answer.filters.teams == ()

    def test_a_level_the_instance_does_not_have_is_said_not_ignored(
        self, db: Session, tickets: None
    ) -> None:
        answer = ask(db, "כמה טיקטים בהשפעה Medium יש?")

        assert answer.route is Route.CLARIFICATION
        assert "Medium" in answer.clarification_question
        assert "Urgent" in answer.clarification_question

    def test_urgent_in_an_instance_with_no_such_level_is_a_clarification(
        self, db: Session, tickets: None
    ) -> None:
        with registry.use_registry(NO_URGENT):
            answer = ask(db, "כמה טיקטים Urgent יש?")

        assert answer.route is Route.CLARIFICATION
        assert "Urgent" in answer.clarification_question
        assert "ServiceNow" in answer.clarification_question

    def test_a_request_has_no_impact(self, db: Session) -> None:
        answer = ask(db, "כמה בקשות בהשפעה Urgent יש?")

        assert answer.route is Route.CLARIFICATION
        assert "Impact" in answer.clarification_question

    def test_a_bare_urgent_beside_another_kind_of_record_is_just_a_word(self, db: Session) -> None:
        answer = ask(db, "כמה בקשות Urgent יש?")

        assert answer.route is Route.STRUCTURED
        assert answer.filters.where == ()

    def test_a_category_with_spaces_and_a_slash_is_one_value(self, db: Session) -> None:
        incident(db, "1", "x", category="usage/configuration issue")
        incident(db, "2", "y", category="customer issue")
        incident(db, "3", "z", category="bug")
        db.commit()

        answer = ask(db, "אילו טיקטים בקטגוריה Usage/Configuration Issue?")
        assert numbers_of(db, "incident", answer) == {num("INC", "1")}

        answer = ask(db, 'אילו טיקטים בקטגוריה "Customer (account/user) Issue"?')
        assert numbers_of(db, "incident", answer) == {num("INC", "2")}

        answer = ask(db, "אילו טיקטים בקטגוריה bug?")
        assert numbers_of(db, "incident", answer) == {num("INC", "3")}

    def test_a_category_that_is_not_one_is_said_with_the_ones_that_are(self, db: Session) -> None:
        answer = ask(db, "כמה טיקטים בקטגוריה Foo יש?")

        assert answer.route is Route.CLARIFICATION
        assert "Foo" in answer.clarification_question
        assert "Bug" in answer.clarification_question

    def test_asking_about_a_records_category_is_not_a_filter(self, db: Session) -> None:
        incident(db, "1", "x", category="bug")
        db.commit()

        answer = ask(db, "מה הקטגוריה של הטיקט INC0000001?")

        assert answer.route is not Route.CLARIFICATION or "קטגוריות" not in (
            answer.clarification_question
        )


class TestAClosedRequestIsClosedAndCompleted:
    """A05: "בקשות סגורות" is state 3 on screen; 4 (Closed Incomplete) never comes back."""

    @pytest.fixture
    def requests(self, db: Session) -> None:
        request(db, "1", "open one", state=1, active=True)
        request(db, "2", "in progress", state=2, active=True)
        request(db, "3", "closed complete", state=3, active=False)
        request(db, "4", "closed incomplete", state=4, active=False)
        request(db, "5", "on hold", state=5, active=True)
        request(db, "6", "awaiting caller", state=6, active=True)
        db.commit()

    def test_closed_requests_are_the_complete_ones(self, db: Session, requests: None) -> None:
        answer = ask(db, "אילו בקשות סגורות?")

        assert numbers_of(db, "sc_req_item", answer) == {num("RITM", "3")}

    def test_open_requests_do_not_include_what_is_on_hold(
        self, db: Session, requests: None
    ) -> None:
        answer = ask(db, "אילו בקשות פתוחות?")

        assert numbers_of(db, "sc_req_item", answer) == {num("RITM", n) for n in ("1", "2", "6")}

    def test_no_phrasing_brings_back_a_hidden_state(self, db: Session, requests: None) -> None:
        for question in ("אילו בקשות?", "כמה בקשות?", "הצג את כל הבקשות"):
            answer = ask(db, question)
            seen = numbers_of(db, "sc_req_item", answer)
            assert not seen & {num("RITM", "4"), num("RITM", "5")}, question

    def test_a_count_does_not_count_them_either(self, db: Session, requests: None) -> None:
        answer = ask(db, "כמה בקשות יש?")
        assert answer.structured_request is not None

        fact = execute(
            db, answer.structured_request, filters=answer.filters, time_range=answer.time_range
        )

        assert fact.value == 4

    def test_asking_for_a_hidden_state_by_name_is_said_not_answered_with_zero(
        self, db: Session, requests: None
    ) -> None:
        answer = ask(db, "כמה בקשות בהמתנה יש?")

        assert answer.route is Route.CLARIFICATION
        assert "לא מוצגות" in answer.clarification_question

    def test_the_six_states_are_the_owners(self, db: Session, requests: None) -> None:
        in_progress = ask(db, "כמה בקשות בטיפול יש?")

        assert in_progress.filters.states == (2,)


class TestAFollowUpRefinesTheAnswerOnScreen:
    """A11: "ועכשיו רק של צוות X" adds to the earlier population."""

    @pytest.fixture
    def tickets(self, db: Session) -> None:
        db.add(Team(team_key="p", display_name="פלטפורמה", servicenow_group_sys_id=PLATFORM))
        db.add(SysUserGroup(sys_id=PLATFORM, name="פלטפורמה", sys_updated_on=NOW))
        incident(db, "1", "urgent platform", impact=URGENT, assignment_group=PLATFORM)
        incident(db, "2", "urgent other", impact=URGENT, assignment_group=OTHER_TEAM)
        incident(db, "3", "low platform", impact=LOW, assignment_group=PLATFORM)
        db.commit()

    def test_the_team_is_added_to_the_level(self, db: Session, tickets: None) -> None:
        first = ask(db, "אילו טיקטים Urgent?")
        followed = ask(db, "ועכשיו רק של צוות פלטפורמה", inherited=first.context)

        assert numbers_of(db, "incident", followed) == {num("INC", "1")}
        assert followed.filters.where == first.filters.where, "the level was dropped"

    def test_a_new_level_replaces_the_old_one_and_keeps_the_team(
        self, db: Session, tickets: None
    ) -> None:
        first = ask(db, "אילו טיקטים Urgent?")
        team = ask(db, "ועכשיו רק של צוות פלטפורמה", inherited=first.context)
        lower = ask(db, "ועכשיו בהשפעה Low", inherited=team.context)

        assert numbers_of(db, "incident", lower) == {num("INC", "3")}

    def test_an_environment_is_added_to_a_level_not_instead_of_it(
        self, db: Session, tickets: None
    ) -> None:
        incident(db, "4", "urgent prod platform", impact=URGENT, u_environment=PRODUCTION)
        db.commit()
        first = ask(db, "אילו טיקטים Urgent?")
        narrowed = ask(db, "ועכשיו רק בפרודקשן", inherited=first.context)

        assert numbers_of(db, "incident", narrowed) == {num("INC", "4")}


class TestAFollowUpAboutAnotherKindOfRecord:
    """A12: switching the subject does not carry one table's codes into another's."""

    def test_a_problem_state_is_not_a_request_state(self, db: Session) -> None:
        problem(db, "1", "investigated", state=101)
        request(db, "1", "an open request", state=1, active=True)
        db.commit()
        asked = ask(db, "אילו תקלות בתחקור?")
        assert asked.filters.states == (101, 102)

        followed = ask(db, "ומה עם בקשות?", inherited=asked.context)

        assert followed.filters.states == ()
        assert numbers_of(db, "sc_req_item", followed) == {num("RITM", "1")}

    def test_a_tickets_level_does_not_follow_it_to_requests(self, db: Session) -> None:
        incident(db, "1", "urgent", impact=URGENT)
        request(db, "1", "a request")
        db.commit()
        asked = ask(db, "אילו טיקטים Urgent?")
        assert asked.filters.where

        followed = ask(db, "ומה עם בקשות?", inherited=asked.context)

        assert followed.filters.where == ()
        assert numbers_of(db, "sc_req_item", followed) == {num("RITM", "1")}

    def test_what_means_the_same_everywhere_travels(self, db: Session) -> None:
        db.add(Team(team_key="p", display_name="פלטפורמה", servicenow_group_sys_id=PLATFORM))
        db.add(SysUserGroup(sys_id=PLATFORM, name="פלטפורמה", sys_updated_on=NOW))
        incident(db, "1", "mine", assignment_group=PLATFORM, active=True)
        request(db, "1", "mine too", assignment_group=PLATFORM, active=True)
        request(db, "2", "someone else's", assignment_group=OTHER_TEAM, active=True)
        db.commit()
        asked = ask(db, "אילו טיקטים פתוחים של צוות פלטפורמה?")

        followed = ask(db, "ומה עם בקשות?", inherited=asked.context)

        assert numbers_of(db, "sc_req_item", followed) == {num("RITM", "1")}
        assert followed.filters.lifecycle is not None


class TestACountIsCountedInTheDatabase:
    """A13: a number is SQL over the whole population, never the size of a page."""

    def test_more_than_any_page_or_retrieval_depth(self, db: Session) -> None:
        for index in range(37):
            incident(db, f"{index:03d}", f"ticket {index}")
        db.commit()

        answer = ask(db, "כמה טיקטים יש?")
        assert answer.structured_request is not None
        assert answer.structured_request.operation is StructuredOperation.COUNT_RECORDS
        fact = execute(
            db, answer.structured_request, filters=answer.filters, time_range=answer.time_range
        )

        assert fact.value == 37
        assert "37" in render_fact(fact, timezone=TZ)

    def test_a_list_says_the_total_and_not_the_length_of_the_page(self, db: Session) -> None:
        for index in range(37):
            incident(db, f"{index:03d}", f"ticket {index}")
        db.commit()
        listing = StructuredRequest(
            operation=StructuredOperation.LIST_RECORDS, table="incident", limit=10
        )

        fact = execute(db, listing, filters=ask(db, "הצג טיקטים").filters, time_range=None)

        assert len(fact.value) == 10
        assert fact.contributing_count == 37
        assert "נמצאו 37 טיקטים" in render_fact(fact, timezone=TZ)


class TestARegistryLabelIsOneLabel:
    """A23: renaming a label in the registry changes what the assistant and the dialog say."""

    def test_the_assistant_and_the_dialog_say_the_same_new_word(self, db: Session) -> None:
        from app.services.servicenow import presentation

        incident(db, "1", "urgent", impact=URGENT)
        db.commit()
        renamed = registry.ChoiceSet(
            name="incident_impact",
            values={
                "4": registry.ChoiceValue("4", "Critical", key="urgent", rank=1),
                "1": registry.ChoiceValue("1", "High", key="high", rank=2),
            },
        )
        changed = replace(COMPANY, choices={**COMPANY.choices, "incident_impact": renamed})

        with registry.use_registry(changed):
            answer = ask(db, "כמה טיקטים Urgent יש?")
            assert answer.structured_request is not None
            fact = execute(
                db, answer.structured_request, filters=answer.filters, time_range=answer.time_range
            )
            said = render_fact(fact, timezone=TZ)
            row = db.get(Incident, "i1".ljust(32, "0"))
            shown = {
                item.key: item.value.text for item in presentation.shown_fields("incident", row)
            }

        assert fact.value == 1
        assert "עם Impact Critical" in said
        assert shown["impact"] == "Critical"


class TestNothingFoundInventsNothing:
    """A24: zero results say so, with no table and no example rows."""

    def test_a_list_with_nothing_in_it(self, db: Session) -> None:
        incident(db, "1", "an ordinary ticket", impact=LOW)
        db.commit()
        answer = ask(db, "אילו טיקטים Urgent?")
        assert answer.structured_request is not None

        fact = execute(
            db, answer.structured_request, filters=answer.filters, time_range=answer.time_range
        )
        said = render_fact(fact, timezone=TZ)

        assert fact.value == []
        assert said.startswith("לא נמצאו טיקטים")
        assert "עם Impact Urgent" in said
        assert "INC" not in said and "\n" not in said

    def test_a_count_of_nothing_is_a_zero_the_reader_is_told(self, db: Session) -> None:
        answer = ask(db, "כמה טיקטים Urgent יש?")
        assert answer.structured_request is not None

        fact = execute(
            db, answer.structured_request, filters=answer.filters, time_range=answer.time_range
        )

        assert fact.value == 0
        assert render_fact(fact, timezone=TZ).startswith("נמצאו 0 טיקטים")


class TestAFollowUpOfACountIsACount:
    """The answer on screen was a number: a refinement of it is a number again."""

    def test_one_more_condition_is_the_same_count_narrowed(self, db: Session) -> None:
        incident(db, "1", "urgent prod", impact=URGENT, u_environment=PRODUCTION)
        incident(db, "2", "urgent test", impact=URGENT, u_environment=NON_PRODUCTION)
        db.commit()
        first = ask(db, "כמה טיקטים Urgent יש?")
        followed = ask(db, "ועכשיו רק בפרודקשן", inherited=first.context)

        assert followed.structured_request is not None
        assert followed.structured_request.operation is StructuredOperation.COUNT_RECORDS
        assert numbers_of(db, "incident", followed) == {num("INC", "1")}

    def test_another_kind_of_record_is_the_same_count_over_it(self, db: Session) -> None:
        request(db, "1", "a request")
        request(db, "2", "another")
        db.commit()
        first = ask(db, "כמה תקלות בתחקור יש?")
        followed = ask(db, "ומה עם בקשות?", inherited=first.context)

        assert followed.structured_request is not None
        assert followed.structured_request.operation is StructuredOperation.COUNT_RECORDS
        assert followed.structured_request.table == "sc_req_item"
        assert followed.filters.states == ()
        fact = execute(
            db,
            followed.structured_request,
            filters=followed.filters,
            time_range=followed.time_range,
        )
        assert fact.value == 2

    def test_a_follow_up_that_refines_nothing_is_not_taken_for_a_count(self, db: Session) -> None:
        first = ask(db, "כמה טיקטים Urgent יש?")
        followed = ask(db, "ומי הצוות האחראי עליהם?", inherited=first.context)

        assert (
            followed.structured_request is None
            or followed.structured_request.operation is not StructuredOperation.COUNT_RECORDS
        )


class TestAWordOfAnotherProfileIsNotIgnored:
    """The company's "בתחקור" is not a state of the development instance. Asked there, the word
    must be refused - not dropped, which would count every problem as the investigated ones."""

    def test_in_the_development_instance_it_is_a_state_the_table_cannot_express(
        self, db: Session
    ) -> None:
        problem(db, "1", "a problem", state=101)
        db.commit()

        with registry.use_registry(PDI):
            answer = ask(db, "כמה תקלות בתחקור יש?")

        assert answer.route is Route.CLARIFICATION
        assert "לא קיים בסולם המצבים" in answer.clarification_question

    def test_in_the_company_it_is_both_states(self, db: Session) -> None:
        answer = ask(db, "כמה תקלות בתחקור יש?")

        assert answer.route is Route.STRUCTURED
        assert answer.filters.states == (101, 102)

    def test_a_word_no_profile_declares_is_still_just_a_word(self, db: Session) -> None:
        answer = ask(db, "כמה תקלות בנושא רשת יש?")

        assert answer.route is not Route.CLARIFICATION or (
            "לא קיים בסולם המצבים" not in answer.clarification_question
        )


class TestAnAlternativeKeepsOnlyItsWords:
    def test_quotes_around_the_second_prefix_are_not_part_of_it(self, db: Session) -> None:
        incident(db, "1", "alpha one")
        incident(db, "2", "beta two")
        db.commit()

        answer = ask(db, 'אילו טיקטים שמתחילים ב-alpha או ב-"beta"?')

        assert [match.term for match in answer.filters.names] == ["alpha", "beta"]
        assert numbers_of(db, "incident", answer) == {num("INC", "1"), num("INC", "2")}
