"""The deep filter and the sort of the header's search lists, against real PostgreSQL.

"כל הפעילויות", "כל הטיקטים", "כל הבקשות" and "כל התקלות" take what a person who knows what they are
after asks of a list in ServiceNow - *field, condition, value* - and a click on a heading to order
by it. What these tests hold is the meaning of each condition, not the shape of a response: the
records a condition keeps and the ones it must not, a day read where the person is, a status chosen
by the stage its page draws it at, and a request the list cannot do refused out loud - a filter that
quietly matched nothing would draw an empty list that looks like a quiet period.
"""

from __future__ import annotations

import json
from collections.abc import Iterator
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import Engine, text
from sqlalchemy.orm import Session

from app.api.deps import get_db
from app.main import create_app
from app.models.record_facts import RecordClassification, RequestItemVariables
from app.models.servicenow import (
    ChangeRequest,
    CmdbCiService,
    Incident,
    Problem,
    RequestItem,
    SysUserGroup,
)
from app.services.analytics import change_dashboard
from app.services.dashboards import problems, request_items, search_filters, tickets
from app.services.dashboards.search_filters import Condition, FilterError, Sort

pytestmark = pytest.mark.integration

STORAGE = "a" * 32
NETWORK = "b" * 32
KAFKA = "c" * 32
REDIS = "d" * 32
NEVER = datetime(2026, 12, 31, tzinfo=UTC)
AUG_10 = datetime(2026, 8, 10, 12, 0, tzinfo=UTC)


@pytest.fixture(autouse=True)
def _clean(schema_engine: Engine) -> Iterator[None]:
    def empty() -> None:
        with schema_engine.begin() as connection:
            database = connection.execute(text("SELECT current_database()")).scalar_one()
            if "test" not in database.lower():
                raise RuntimeError(f"refusing to truncate {database!r}")
            connection.execute(
                text(
                    "TRUNCATE incident, problem, sc_req_item, sys_user_group, cmdb_ci_service, "
                    "teams, record_classifications, request_item_variables, change_request "
                    "RESTART IDENTITY CASCADE"
                )
            )

    empty()
    try:
        yield
    finally:
        empty()


@pytest.fixture(autouse=True)
def _names(db: Session, _clean: None) -> None:
    """The teams and services the lists are named from."""
    db.add_all(
        [
            SysUserGroup(sys_id=STORAGE, sys_updated_on=NEVER, name="Storage"),
            SysUserGroup(sys_id=NETWORK, sys_updated_on=NEVER, name="Network"),
            CmdbCiService(sys_id=KAFKA, sys_updated_on=NEVER, name="Kafka"),
            CmdbCiService(sys_id=REDIS, sys_updated_on=NEVER, name="Redis"),
        ]
    )
    db.flush()


def cond(field: str, operator: str, *values: str) -> Condition:
    return Condition(field, operator, tuple(values))


def joined(join: str, field: str, operator: str, *values: str) -> Condition:
    """A condition that says how it joins the one before it: ``and``, ``or`` or ``new``."""
    return Condition(field, operator, tuple(values), join)


def ticket(db: Session, n: int, **fields: Any) -> Incident:
    sys_id = f"{n:032d}"
    row = Incident(
        sys_id=sys_id,
        number=f"INC{n:07d}",
        short_description=fields.pop("name", f"ticket {n}"),
        sys_created_on=AUG_10,
        sys_updated_on=NEVER,
        state=fields.pop("state", 2),
        active=True,
        impact=fields.pop("impact", 2),
        assignment_group=fields.pop("team", STORAGE),
        opened_at=fields.pop("opened_at", AUG_10),
        **fields,
    )
    db.add(row)
    db.flush()
    return row


def numbers(page: dict[str, Any]) -> list[str]:
    return [record["number"] for record in page["records"]]


def search(db: Session, **kwargs: Any) -> dict[str, Any]:
    return tickets.search(db, "", **kwargs)


# --- the language --------------------------------------------------------------------------------


class TestWhatIsAsked:
    def test_a_list_of_conditions_is_read_whole(self) -> None:
        raw = json.dumps(
            [
                {"field": "name", "operator": "contains", "values": ["disk"]},
                {"field": "status", "operator": "in", "values": ["new", "closed"]},
            ]
        )

        assert search_filters.parse_conditions(raw) == (
            Condition("name", "contains", ("disk",)),
            Condition("status", "in", ("new", "closed")),
        )

    def test_each_condition_may_say_how_it_joins_the_one_before_it(self) -> None:
        raw = json.dumps(
            [
                {"field": "name", "operator": "contains", "values": ["disk"]},
                {"field": "name", "operator": "contains", "values": ["net"], "join": "OR"},
                {"field": "status", "operator": "in", "values": ["new"], "join": " new "},
                {"field": "team", "operator": "is_empty", "join": "and"},
            ]
        )

        assert [c.join for c in search_filters.parse_conditions(raw)] == [None, "or", "new", "and"]

    @pytest.mark.parametrize(
        "join", ['"xor"', '""', "1", "true", '["or"]', '{"a": 1}', '"or and"', '"^OR"']
    )
    def test_a_join_that_is_not_one_is_refused_not_read_as_and(self, join: str) -> None:
        raw = f'[{{"field": "name", "operator": "contains", "values": ["a"], "join": {join}}}]'

        with pytest.raises(FilterError):
            search_filters.parse_conditions(raw)

    @pytest.mark.parametrize("raw", [None, "", "   ", "[]"])
    def test_nothing_is_no_condition(self, raw: str | None) -> None:
        assert search_filters.parse_conditions(raw) == ()

    @pytest.mark.parametrize(
        "raw",
        [
            "not json",
            "{}",
            '"text"',
            '[{"field": "name"}]',
            '[{"field": 1, "operator": "contains"}]',
            '[{"field": "name", "operator": "contains", "values": "disk"}]',
            '[{"field": "name", "operator": "contains", "values": [{"a": 1}]}]',
            '[{"field": "name", "operator": "contains", "extra": 1}]',
            '[{"field": "name", "operator": "contains", "values": [true]}]',
        ],
    )
    def test_what_is_not_a_filter_is_refused_not_ignored(self, raw: str) -> None:
        with pytest.raises(FilterError):
            search_filters.parse_conditions(raw)

    def test_a_filter_is_a_question_and_not_a_program(self) -> None:
        many = json.dumps([{"field": "name", "operator": "contains", "values": ["x"]}] * 13)
        many_alternatives = json.dumps(
            [{"field": "name", "operator": "contains", "values": ["x"], "join": "or"}] * 13
        )
        long_value = json.dumps([{"field": "name", "operator": "contains", "values": ["x" * 201]}])
        many_values = json.dumps(
            [{"field": "status", "operator": "in", "values": [str(n) for n in range(61)]}]
        )

        for raw in (many, many_alternatives, long_value, many_values):
            with pytest.raises(FilterError):
                search_filters.parse_conditions(raw)

    def test_the_sort_is_a_field_and_a_direction(self) -> None:
        assert search_filters.parse_sort("opened:desc") == Sort("opened", "desc")
        assert search_filters.parse_sort("name") == Sort("name", "asc")
        assert search_filters.parse_sort(None) is None
        assert search_filters.parse_sort("") is None

    @pytest.mark.parametrize("raw", ["opened:sideways", ":asc"])
    def test_a_sort_that_is_not_one_is_refused(self, raw: str) -> None:
        with pytest.raises(FilterError):
            search_filters.parse_sort(raw)


class TestWhatTheScreenIsTold:
    def test_each_field_says_what_conditions_it_takes(self, db: Session) -> None:
        described = {
            field["key"]: field for field in search_filters.describe(tickets.search_fields(), db)
        }

        assert list(described) == [
            "number",
            "name",
            "status",
            "team",
            "service",
            "project",
            "impact",
            "opened",
            "resolved",
            "description",
        ]
        assert [op["key"] for op in described["name"]["operators"]] == [
            "contains",
            "not_contains",
            "equals",
            "starts_with",
            "ends_with",
            "is_empty",
            "is_not_empty",
        ]
        assert [op["key"] for op in described["status"]["operators"]] == [
            "in",
            "not_in",
            "is_empty",
            "is_not_empty",
        ]
        assert [op["key"] for op in described["opened"]["operators"]] == [
            "on",
            "on_or_after",
            "on_or_before",
            "between",
            "is_empty",
            "is_not_empty",
        ]
        arity = {op["key"]: op["arity"] for op in described["opened"]["operators"]}
        assert arity["between"] == "two" and arity["on"] == "one" and arity["is_empty"] == "none"

    def test_a_status_is_offered_as_the_stages_of_the_pages_rail(self, db: Session) -> None:
        status = next(
            field
            for field in search_filters.describe(tickets.search_fields(), db)
            if field["key"] == "status"
        )

        assert [(o["value"], o["label"]) for o in status["options"]] == [
            ("new", "חדש"),
            ("awaiting_caller", "ממתין לפונה"),
            ("in_progress", "בטיפול"),
            ("closed", "נסגר"),
        ]

    def test_the_teams_and_services_are_offered_by_name(self, db: Session) -> None:
        ticket(db, 1, team=STORAGE, business_service=KAFKA)
        ticket(db, 2, team=NETWORK, business_service=REDIS)
        described = {
            field["key"]: field for field in search_filters.describe(tickets.search_fields(), db)
        }

        assert {(o["value"], o["label"]) for o in described["team"]["options"]} == {
            (STORAGE, "Storage"),
            (NETWORK, "Network"),
        }
        assert {(o["value"], o["label"]) for o in described["service"]["options"]} == {
            (KAFKA, "Kafka"),
            (REDIS, "Redis"),
        }

    def test_only_what_can_be_ordered_by_says_so(self, db: Session) -> None:
        sortable = {
            field["key"]: field["sortable"]
            for field in search_filters.describe(tickets.search_fields(), db)
        }

        # Every field of the tickets list can be ordered by: a text and a date by themselves, a
        # status by the rail, a team and a service by name, the SLA by its severity.
        assert all(sortable.values())


# --- text ----------------------------------------------------------------------------------------


class TestText:
    @pytest.fixture(autouse=True)
    def rows(self, db: Session) -> None:
        ticket(db, 1, name="Disk full on node 7", u_project_name="Polaris")
        ticket(db, 2, name="Network latency", u_project_name=None)
        ticket(db, 3, name="disk at 50% capacity", u_project_name="  ")

    def test_contains_is_case_insensitive(self, db: Session) -> None:
        page = search(db, conditions=(cond("name", "contains", "DISK"),))

        assert sorted(numbers(page)) == ["INC0000001", "INC0000003"]

    def test_a_percent_or_an_underscore_is_a_character_and_not_a_wildcard(
        self, db: Session
    ) -> None:
        assert numbers(search(db, conditions=(cond("name", "contains", "50%"),))) == ["INC0000003"]
        assert search(db, conditions=(cond("name", "contains", "_"),))["total"] == 0

    def test_not_contains_keeps_a_record_with_no_value(self, db: Session) -> None:
        page = search(db, conditions=(cond("project", "not_contains", "Pol"),))

        assert sorted(numbers(page)) == ["INC0000002", "INC0000003"]

    def test_equals_ignores_case_and_surrounding_space(self, db: Session) -> None:
        page = search(db, conditions=(cond("name", "equals", "  NETWORK LATENCY "),))

        assert numbers(page) == ["INC0000002"]

    def test_starts_with_and_ends_with(self, db: Session) -> None:
        starts = search(db, conditions=(cond("name", "starts_with", "disk"),))
        ends = search(db, conditions=(cond("name", "ends_with", "7"),))

        assert sorted(numbers(starts)) == ["INC0000001", "INC0000003"]
        assert numbers(ends) == ["INC0000001"]

    def test_empty_is_a_missing_value_and_a_blank_one(self, db: Session) -> None:
        empty = search(db, conditions=(cond("project", "is_empty"),))
        filled = search(db, conditions=(cond("project", "is_not_empty"),))

        assert sorted(numbers(empty)) == ["INC0000002", "INC0000003"]
        assert numbers(filled) == ["INC0000001"]


# --- choices -------------------------------------------------------------------------------------


class TestChoices:
    def test_a_status_is_chosen_by_the_stage_the_page_draws_it_at(self, db: Session) -> None:
        ticket(db, 1, state=1)  # New
        ticket(db, 2, state=6)  # Resolved
        ticket(db, 3, state=7)  # Closed
        ticket(db, 4, state=2)  # In Progress

        closed = search(db, conditions=(cond("status", "in", "closed"),))

        # "נסגר" is a ticket Resolved *and* Closed: the last shape of the rail.
        assert sorted(numbers(closed)) == ["INC0000002", "INC0000003"]

    def test_two_stages_are_either_of_them(self, db: Session) -> None:
        ticket(db, 1, state=1)
        ticket(db, 2, state=2)
        ticket(db, 3, state=7)

        page = search(db, conditions=(cond("status", "in", "new", "in_progress"),))

        assert sorted(numbers(page)) == ["INC0000001", "INC0000002"]

    def test_is_not_one_of_keeps_what_is_in_no_stage_at_all(self, db: Session) -> None:
        ticket(db, 1, state=2)
        ticket(db, 2, state=7)
        ticket(db, 3, state=None)

        page = search(db, conditions=(cond("status", "not_in", "closed"),))

        assert sorted(numbers(page)) == ["INC0000001", "INC0000003"]

    def test_a_state_the_page_hides_is_not_listed_whatever_the_filter_says(
        self, db: Session
    ) -> None:
        ticket(db, 1, state=2)
        ticket(db, 2, state=3)  # On Hold: read and stored, shown nowhere

        assert numbers(search(db, conditions=(cond("status", "not_in", "closed"),))) == [
            "INC0000001"
        ]

    def test_a_team_is_chosen_by_identity_and_listed_by_name(self, db: Session) -> None:
        ticket(db, 1, team=STORAGE)
        ticket(db, 2, team=NETWORK)
        ticket(db, 3, team=None)

        assert numbers(search(db, conditions=(cond("team", "in", NETWORK),))) == ["INC0000002"]
        assert sorted(numbers(search(db, conditions=(cond("team", "in", STORAGE, NETWORK),)))) == [
            "INC0000001",
            "INC0000002",
        ]
        assert sorted(numbers(search(db, conditions=(cond("team", "not_in", NETWORK),)))) == [
            "INC0000001",
            "INC0000003",
        ]
        assert numbers(search(db, conditions=(cond("team", "is_empty"),))) == ["INC0000003"]

    def test_an_sla_level_is_chosen_by_the_values_it_stands_for(self, db: Session) -> None:
        ticket(db, 1, impact=1)  # High
        ticket(db, 2, impact=2)  # Normal
        ticket(db, 3, impact=4)  # Urgent
        ticket(db, 4, impact=None)

        assert numbers(search(db, conditions=(cond("impact", "in", "urgent"),))) == ["INC0000003"]
        both = search(db, conditions=(cond("impact", "in", "high", "urgent"),))
        assert sorted(numbers(both)) == ["INC0000001", "INC0000003"]
        assert numbers(search(db, conditions=(cond("impact", "is_empty"),))) == ["INC0000004"]

    def test_a_level_nobody_defines_matches_nothing_and_not_everything(self, db: Session) -> None:
        ticket(db, 1, impact=2)

        assert search(db, conditions=(cond("impact", "in", "no_such_level"),))["total"] == 0


# --- dates ---------------------------------------------------------------------------------------


class TestDates:
    @pytest.fixture(autouse=True)
    def rows(self, db: Session) -> None:
        # 22:30 UTC on the 9th is half past one in the morning of the 10th in Jerusalem (UTC+3).
        ticket(db, 1, opened_at=datetime(2026, 8, 9, 22, 30, tzinfo=UTC))
        ticket(db, 2, opened_at=datetime(2026, 8, 10, 12, 0, tzinfo=UTC))
        ticket(db, 3, opened_at=datetime(2026, 8, 10, 21, 30, tzinfo=UTC))  # the 11th, locally
        ticket(db, 4, opened_at=datetime(2026, 8, 20, 9, 0, tzinfo=UTC))
        ticket(db, 5, opened_at=None)

    def test_a_day_is_read_where_the_person_is(self, db: Session) -> None:
        page = search(db, conditions=(cond("opened", "on", "2026-08-10"),))

        assert sorted(numbers(page)) == ["INC0000001", "INC0000002"]

    def test_on_or_after_and_on_or_before_include_the_day_they_name(self, db: Session) -> None:
        after = search(db, conditions=(cond("opened", "on_or_after", "2026-08-11"),))
        before = search(db, conditions=(cond("opened", "on_or_before", "2026-08-10"),))

        assert sorted(numbers(after)) == ["INC0000003", "INC0000004"]
        assert sorted(numbers(before)) == ["INC0000001", "INC0000002"]

    def test_between_includes_both_ends(self, db: Session) -> None:
        page = search(db, conditions=(cond("opened", "between", "2026-08-10", "2026-08-11"),))

        assert sorted(numbers(page)) == ["INC0000001", "INC0000002", "INC0000003"]

    def test_empty_and_not_empty(self, db: Session) -> None:
        assert numbers(search(db, conditions=(cond("opened", "is_empty"),))) == ["INC0000005"]
        assert search(db, conditions=(cond("opened", "is_not_empty"),))["total"] == 4

    @pytest.mark.parametrize("value", ["2026-02-30", "17/10/2026", "yesterday", "2026-8-1x"])
    def test_a_date_that_is_not_one_is_the_persons_to_fix(self, db: Session, value: str) -> None:
        with pytest.raises(FilterError, match="התאריך"):
            search(db, conditions=(cond("opened", "on", value),))

    def test_an_end_before_the_start_is_refused(self, db: Session) -> None:
        with pytest.raises(FilterError):
            search(db, conditions=(cond("opened", "between", "2026-08-12", "2026-08-10"),))


# --- combining, ordering, refusing ---------------------------------------------------------------


class TestCombiningAndOrdering:
    @pytest.fixture(autouse=True)
    def rows(self, db: Session) -> None:
        ticket(
            db, 1, name="alpha", state=1, team=STORAGE, opened_at=datetime(2026, 8, 1, tzinfo=UTC)
        )
        ticket(
            db, 2, name="beta", state=7, team=NETWORK, opened_at=datetime(2026, 8, 3, tzinfo=UTC)
        )
        ticket(
            db, 3, name="gamma", state=2, team=STORAGE, opened_at=datetime(2026, 8, 2, tzinfo=UTC)
        )
        ticket(db, 4, name="delta", state=4, team=None, opened_at=None)

    def test_every_condition_must_hold_by_default(self, db: Session) -> None:
        page = search(
            db, conditions=(cond("team", "in", STORAGE), cond("status", "in", "in_progress"))
        )

        assert numbers(page) == ["INC0000003"]

    def test_with_any_at_least_one_holds(self, db: Session) -> None:
        page = search(
            db,
            conditions=(cond("name", "equals", "alpha"), cond("name", "equals", "beta")),
            match="any",
        )

        assert sorted(numbers(page)) == ["INC0000001", "INC0000002"]

    def test_the_words_typed_and_the_conditions_both_apply(self, db: Session) -> None:
        page = tickets.search(db, "alpha", conditions=(cond("team", "in", STORAGE),))

        assert numbers(page) == ["INC0000001"]
        assert tickets.search(db, "alpha", conditions=(cond("team", "in", NETWORK),))["total"] == 0

    def test_the_total_is_the_conditions_population(self, db: Session) -> None:
        page = search(db, conditions=(cond("team", "in", STORAGE),), limit=1)

        assert (page["total"], len(page["records"])) == (2, 1)

    def test_without_a_sort_the_newest_come_first(self, db: Session) -> None:
        assert numbers(search(db)) == ["INC0000002", "INC0000003", "INC0000001", "INC0000004"]

    @pytest.mark.parametrize(
        ("sort", "expected"),
        [
            (Sort("opened", "asc"), ["INC0000001", "INC0000003", "INC0000002", "INC0000004"]),
            (Sort("opened", "desc"), ["INC0000002", "INC0000003", "INC0000001", "INC0000004"]),
            (Sort("name", "asc"), ["INC0000001", "INC0000002", "INC0000004", "INC0000003"]),
            (Sort("name", "desc"), ["INC0000003", "INC0000004", "INC0000002", "INC0000001"]),
            (Sort("number", "desc"), ["INC0000004", "INC0000003", "INC0000002", "INC0000001"]),
        ],
    )
    def test_a_column_orders_the_list_and_a_missing_value_is_last(
        self, db: Session, sort: Sort, expected: list[str]
    ) -> None:
        assert numbers(search(db, sort=sort)) == expected

    def test_a_status_is_ordered_by_the_rail_and_not_by_its_number(self, db: Session) -> None:
        asc = numbers(search(db, sort=Sort("status", "asc")))

        # new (1), awaiting the caller (4), in progress (2), closed (7): the order of the shapes.
        assert asc == ["INC0000001", "INC0000004", "INC0000003", "INC0000002"]

    def test_a_team_is_ordered_by_its_name_and_not_by_its_identity(self, db: Session) -> None:
        asc = numbers(search(db, sort=Sort("team", "asc")))

        # Network (b...) before Storage (a...), though its identity sorts after.
        assert asc[:1] == ["INC0000002"]
        assert asc[1:3] == ["INC0000001", "INC0000003"]
        assert asc[-1] == "INC0000004"

    def test_a_sort_pages_without_repeating_or_losing_a_row(self, db: Session) -> None:
        for n in range(5, 31):
            ticket(db, n, name=f"same {n % 3}")

        seen = [
            number
            for offset in (0, 10, 20, 30)
            for number in numbers(search(db, sort=Sort("name", "asc"), offset=offset))
        ]

        assert len(seen) == len(set(seen)) == 30

    @pytest.mark.parametrize(
        "conditions",
        [
            (cond("nonexistent", "contains", "x"),),
            (cond("name", "in", "x"),),
            (cond("status", "contains", "x"),),
            (cond("opened", "contains", "x"),),
            (cond("name", "contains"),),
            (cond("name", "contains", "a", "b"),),
            (cond("name", "is_empty", "x"),),
            (cond("opened", "between", "2026-08-01"),),
            (cond("status", "in"),),
        ],
    )
    def test_a_condition_the_list_cannot_say_is_refused_not_dropped(
        self, db: Session, conditions: tuple[Condition, ...]
    ) -> None:
        with pytest.raises(FilterError):
            search(db, conditions=conditions)

    def test_a_sort_by_something_the_list_does_not_have_is_refused(self, db: Session) -> None:
        with pytest.raises(FilterError):
            search(db, sort=Sort("nonexistent", "asc"))

    def test_match_is_all_or_any(self, db: Session) -> None:
        with pytest.raises(FilterError):
            search(db, conditions=(cond("name", "contains", "a"),), match="most")


# --- and, or, and a new set of criteria -----------------------------------------------------------


class TestHowConditionsJoin:
    """ServiceNow's condition builder: ``^`` and, ``^OR`` an alternative of the condition before it,
    ``^NQ`` a new set of criteria. What these hold is which records each shape keeps."""

    @pytest.fixture(autouse=True)
    def rows(self, db: Session) -> None:
        ticket(db, 1, name="alpha", state=1, team=STORAGE)
        ticket(db, 2, name="beta", state=7, team=NETWORK)
        ticket(db, 3, name="gamma", state=2, team=STORAGE)
        ticket(db, 4, name="delta", state=4, team=None)

    def test_the_sets_a_filter_is_read_as(self) -> None:
        a, b, c, d, e = (cond("name", "equals", name) for name in "abcde")

        assert search_filters.criteria((a,)) == [[[a]]]
        assert search_filters.criteria((a, b, c)) == [[[a], [b], [c]]]
        assert search_filters.criteria((a, b, c), match="any") == [[[a, b, c]]]
        or_c = Condition("name", "equals", "c", "or")
        new_d = Condition("name", "equals", "d", "new")
        assert search_filters.criteria((a, b, or_c, new_d, e)) == [[[a], [b, or_c]], [[new_d], [e]]]
        assert search_filters.criteria(()) == []

    def test_or_is_an_alternative_of_the_condition_before_it(self, db: Session) -> None:
        # A and (B or C): Storage, and either alpha or beta - beta is Network's, so alpha alone.
        page = search(
            db,
            conditions=(
                cond("team", "in", STORAGE),
                cond("name", "equals", "alpha"),
                joined("or", "name", "equals", "beta"),
            ),
        )

        assert numbers(page) == ["INC0000001"]

    def test_or_does_not_reach_back_over_the_whole_filter(self, db: Session) -> None:
        # (A or B) and C is not A or (B and C): the alternatives are the two names, Storage narrows.
        page = search(
            db,
            conditions=(
                cond("name", "equals", "alpha"),
                joined("or", "name", "equals", "beta"),
                joined("and", "team", "in", STORAGE),
            ),
        )

        assert numbers(page) == ["INC0000001"]

    def test_a_chain_of_alternatives_is_any_of_them(self, db: Session) -> None:
        page = search(
            db,
            conditions=(
                cond("name", "equals", "alpha"),
                joined("or", "name", "equals", "beta"),
                joined("or", "name", "equals", "delta"),
            ),
        )

        assert sorted(numbers(page)) == ["INC0000001", "INC0000002", "INC0000004"]

    def test_a_new_set_of_criteria_is_an_alternative_of_everything_before_it(
        self, db: Session
    ) -> None:
        # (Storage and in progress) or beta.
        page = search(
            db,
            conditions=(
                cond("team", "in", STORAGE),
                cond("status", "in", "in_progress"),
                joined("new", "name", "equals", "beta"),
            ),
        )

        assert sorted(numbers(page)) == ["INC0000002", "INC0000003"]

    def test_every_set_has_its_own_terms_and_alternatives(self, db: Session) -> None:
        # (alpha or delta) or (Storage and in progress).
        page = search(
            db,
            conditions=(
                cond("name", "equals", "alpha"),
                joined("or", "name", "equals", "delta"),
                joined("new", "team", "in", STORAGE),
                joined("and", "status", "in", "in_progress"),
            ),
        )

        assert sorted(numbers(page)) == ["INC0000001", "INC0000003", "INC0000004"]

    def test_a_record_in_two_sets_is_listed_once(self, db: Session) -> None:
        page = search(
            db,
            conditions=(
                cond("name", "equals", "alpha"),
                joined("new", "team", "in", STORAGE),
                joined("new", "status", "in", "new"),
            ),
        )

        assert sorted(numbers(page)) == ["INC0000001", "INC0000003"]
        assert page["total"] == 2

    def test_a_record_with_no_value_is_kept_by_an_alternative_that_says_not_in(
        self, db: Session
    ) -> None:
        # delta has no team, so it is certainly not Storage's: "is not one of" keeps it.
        page = search(
            db,
            conditions=(
                cond("name", "equals", "alpha"),
                joined("or", "team", "not_in", STORAGE),
            ),
        )

        assert sorted(numbers(page)) == ["INC0000001", "INC0000002", "INC0000004"]

    def test_the_total_and_the_pages_count_the_records_the_filter_keeps(self, db: Session) -> None:
        conditions = (
            cond("name", "equals", "alpha"),
            joined("or", "name", "equals", "beta"),
            joined("new", "name", "equals", "gamma"),
        )

        first = search(db, conditions=conditions, limit=2)
        second = search(db, conditions=conditions, limit=2, offset=2)

        assert (first["total"], len(first["records"]), len(second["records"])) == (3, 2, 1)
        assert sorted(numbers(first) + numbers(second)) == [
            "INC0000001",
            "INC0000002",
            "INC0000003",
        ]

    def test_a_filter_with_no_join_is_read_as_match_says(self, db: Session) -> None:
        both = (cond("team", "in", STORAGE), cond("team", "in", NETWORK))

        assert search(db, conditions=both)["total"] == 0
        assert search(db, conditions=both, match="any")["total"] == 3

    def test_a_join_that_is_named_beats_match(self, db: Session) -> None:
        # match=any would make the second an alternative of the first; its own "and" says it is not.
        # alpha and (Storage or Network): Storage's alpha.
        conditions = (
            cond("name", "equals", "alpha"),
            joined("and", "team", "in", STORAGE),
            cond("team", "in", NETWORK),
        )

        assert numbers(search(db, conditions=conditions, match="any")) == ["INC0000001"]
        assert search(db, conditions=conditions)["total"] == 0

    @pytest.mark.parametrize("join", ["or", "new"])
    def test_the_first_condition_has_nothing_to_join(self, db: Session, join: str) -> None:
        with pytest.raises(FilterError, match="התנאי הראשון"):
            search(db, conditions=(joined(join, "name", "equals", "alpha"),))

    def test_the_first_condition_may_say_and(self, db: Session) -> None:
        page = search(db, conditions=(joined("and", "name", "equals", "alpha"),))

        assert numbers(page) == ["INC0000001"]

    @pytest.mark.parametrize("join", ["and", "or", "new"])
    def test_a_condition_the_list_cannot_say_is_refused_wherever_it_stands(
        self, db: Session, join: str
    ) -> None:
        with pytest.raises(FilterError):
            search(
                db,
                conditions=(
                    cond("name", "equals", "alpha"),
                    joined(join, "nonexistent", "contains", "x"),
                ),
            )

    def test_the_words_typed_and_the_alternatives_both_apply(self, db: Session) -> None:
        page = tickets.search(
            db,
            "a",
            conditions=(
                cond("name", "equals", "alpha"),
                joined("or", "name", "equals", "beta"),
            ),
        )

        assert sorted(numbers(page)) == ["INC0000001", "INC0000002"]
        none = tickets.search(
            db,
            "zzz",
            conditions=(cond("name", "equals", "alpha"), joined("or", "name", "equals", "beta")),
        )
        assert none["total"] == 0


# --- the other three pages -----------------------------------------------------------------------


class TestRequests:
    def _request(self, db: Session, n: int, **fields: Any) -> RequestItem:
        row = RequestItem(
            sys_id=f"{n:032d}",
            number=f"RITM{n:07d}",
            short_description=f"request {n}",
            sys_updated_on=NEVER,
            state=fields.pop("state", 1),
            active=True,
            assignment_group=fields.pop("team", STORAGE),
            opened_at=fields.pop("opened_at", AUG_10),
            business_service=fields.pop("service", KAFKA),
            u_project_name=fields.pop("project", None),
            attributes={"catalog_item_name": fields.pop("name", f"item {n}")},
        )
        db.add(row)
        db.flush()
        urgent = fields.pop("urgent", None)
        if urgent is not None:
            db.add(
                RequestItemVariables(
                    request_item_sys_id=row.sys_id,
                    variables={},
                    source_updated_at=NEVER,
                    checked_at=NEVER,
                    urgent_production_issue=urgent,
                )
            )
            db.flush()
        return row

    def test_the_name_is_the_catalogue_items(self, db: Session) -> None:
        self._request(db, 1, name="Increase Your Budget")
        self._request(db, 2, name="New Database")

        page = request_items.search(
            db, "", conditions=(cond("name", "contains", "budget"),), match="all"
        )

        assert numbers(page) == ["RITM0000001"]

    def test_a_status_is_a_stage_of_the_requests_rail(self, db: Session) -> None:
        self._request(db, 1, state=1)  # Open: "נפתחה"
        self._request(db, 2, state=3)  # Closed Complete: "נסגרה"
        self._request(db, 3, state=6)  # Awaiting Caller

        page = request_items.search(db, "", conditions=(cond("status", "in", "closed", "open"),))

        assert sorted(numbers(page)) == ["RITM0000001", "RITM0000002"]

    def test_urgent_is_a_request_whose_answer_is_yes_and_normal_is_every_other(
        self, db: Session
    ) -> None:
        self._request(db, 1, urgent=True)
        self._request(db, 2, urgent=False)
        self._request(db, 3)  # nobody read its form: not urgent

        urgent = request_items.search(db, "", conditions=(cond("impact", "in", "urgent"),))
        normal = request_items.search(db, "", conditions=(cond("impact", "in", "normal"),))
        both = request_items.search(db, "", conditions=(cond("impact", "in", "urgent", "normal"),))

        assert numbers(urgent) == ["RITM0000001"]
        assert sorted(numbers(normal)) == ["RITM0000002", "RITM0000003"]
        assert both["total"] == 3

    def test_a_project_is_a_text(self, db: Session) -> None:
        self._request(db, 1, project="Polaris")
        self._request(db, 2, project=None)

        page = request_items.search(db, "", conditions=(cond("project", "is_not_empty"),))

        assert numbers(page) == ["RITM0000001"]

    def test_a_request_the_registry_hides_stays_hidden(self, db: Session) -> None:
        self._request(db, 1, state=1)
        self._request(db, 2, state=5)  # On Hold: read and stored, shown nowhere

        page = request_items.search(db, "", conditions=(cond("status", "not_in", "closed"),))

        assert numbers(page) == ["RITM0000001"]

    def test_the_catalogue_offers_the_two_levels_the_page_has(self, db: Session) -> None:
        impact = next(
            field
            for field in search_filters.describe(request_items.search_fields(), db)
            if field["key"] == "impact"
        )

        assert [(o["value"], o["label"]) for o in impact["options"]] == [
            ("normal", "Normal"),
            ("urgent", "Urgent"),
        ]


class TestProblems:
    def _problem(self, db: Session, n: int, **fields: Any) -> Problem:
        opened = fields.pop("opened", AUG_10)
        ended = fields.pop("ended", None)
        row = Problem(
            sys_id=f"{n:032d}",
            number=f"PRB{n:07d}",
            short_description=f"problem {n}",
            sys_updated_on=NEVER,
            state=fields.pop("state", 101),
            active=True,
            assignment_group=fields.pop("team", STORAGE),
            business_service=fields.pop("service", KAFKA),
            opened_at=opened,
            work_start=opened,
            work_end=ended,
            resolved_at=ended,
        )
        db.add(row)
        db.flush()
        label = fields.pop("nature", None)
        if label is not None:
            db.add(
                RecordClassification(
                    source_table="problem",
                    source_sys_id=row.sys_id,
                    task="problem_nature",
                    label=label,
                    status="accepted",
                    confidence=Decimal("0.900"),
                    input_fingerprint="f" * 64,
                    classifier_version="pn-1",
                    model_name="test-model",
                    source_updated_at=NEVER,
                    classified_at=NEVER,
                )
            )
            db.flush()
        return row

    def test_a_problem_is_in_investigation_or_resolved(self, db: Session) -> None:
        self._problem(db, 1, state=101)
        self._problem(db, 2, state=102)
        self._problem(db, 3, state=106)
        self._problem(db, 4, state=107)

        resolved = problems.search(db, "", conditions=(cond("status", "in", "resolved"),))
        investigating = problems.search(db, "", conditions=(cond("status", "in", "investigating"),))

        assert sorted(numbers(resolved)) == ["PRB0000003", "PRB0000004"]
        assert sorted(numbers(investigating)) == ["PRB0000001", "PRB0000002"]

    def test_the_nature_is_what_a_model_chose_and_a_problem_it_has_not_read_has_none(
        self, db: Session
    ) -> None:
        self._problem(db, 1, nature="infrastructure")
        self._problem(db, 2, nature="resources")
        self._problem(db, 3)

        network = problems.search(db, "", conditions=(cond("nature", "in", "infrastructure"),))
        unread = problems.search(db, "", conditions=(cond("nature", "is_empty"),))
        not_storage = problems.search(db, "", conditions=(cond("nature", "not_in", "resources"),))

        assert numbers(network) == ["PRB0000001"]
        assert numbers(unread) == ["PRB0000003"]
        assert sorted(numbers(not_storage)) == ["PRB0000001", "PRB0000003"]

    def test_the_nature_is_offered_by_its_words(self, db: Session) -> None:
        nature = next(
            field
            for field in search_filters.describe(problems.search_fields(), db)
            if field["key"] == "nature"
        )

        labels = {o["value"]: o["label"] for o in nature["options"]}
        assert labels["infrastructure"] == "כשל תשתית"
        assert len(labels) == 7

    def test_a_problem_is_opened_when_its_fault_began(self, db: Session) -> None:
        self._problem(db, 1, opened=datetime(2026, 8, 1, 9, 0, tzinfo=UTC))
        self._problem(db, 2, opened=datetime(2026, 8, 20, 9, 0, tzinfo=UTC))

        page = problems.search(db, "", conditions=(cond("opened", "on_or_after", "2026-08-10"),))

        assert numbers(page) == ["PRB0000002"]

    def test_the_end_is_the_works_end(self, db: Session) -> None:
        self._problem(db, 1, state=106, ended=datetime(2026, 8, 15, 9, 0, tzinfo=UTC))
        self._problem(db, 2)

        done = problems.search(db, "", conditions=(cond("ended", "is_not_empty"),))

        assert numbers(done) == ["PRB0000001"]

    def test_the_nature_is_filtered_by_and_not_ordered_by(self, db: Session) -> None:
        self._problem(db, 1, nature="resources")
        self._problem(db, 2, nature="infrastructure")

        described = {f["key"]: f for f in search_filters.describe(problems.search_fields(), db)}
        assert described["nature"]["sortable"] is False
        with pytest.raises(FilterError):
            problems.search(db, "", sort=Sort("nature", "asc"))


class TestActivities:
    def _change(self, db: Session, n: int, **fields: Any) -> ChangeRequest:
        row = ChangeRequest(
            sys_id=f"{n:032d}",
            number=f"CHG{n:07d}",
            short_description=fields.pop("name", f"activity {n}"),
            sys_created_on=AUG_10,
            sys_updated_on=NEVER,
            u_state=fields.pop("state", -3),
            u_type=fields.pop("type", 0),
            assignment_group=fields.pop("team", "Storage"),
            business_service=fields.pop("service", "Object Storage"),
            start_date=fields.pop("start", AUG_10),
            end_date=fields.pop("end", AUG_10 + timedelta(hours=4)),
            db_actual_start_date=fields.pop("actual_start", None),
            db_actual_end_date=fields.pop("actual_end", None),
            db_change_type=fields.pop("nature", None),
        )
        db.add(row)
        db.flush()
        return row

    def _search(self, db: Session, *conditions: Condition, **kwargs: Any) -> dict[str, Any]:
        return change_dashboard.search(db, "", conditions=tuple(conditions), **kwargs)

    def test_a_status_is_one_of_the_five_the_strip_draws(self, db: Session) -> None:
        self._change(db, 1, state=-3)
        self._change(db, 2, state=-1)
        self._change(db, 3, state=3)
        self._change(db, 4, state=4)  # Canceled: stays off, as on the strip

        page = self._search(db, cond("status", "in", "-3", "3"))

        assert sorted(numbers(page)) == ["CHG0000001", "CHG0000003"]
        assert self._search(db, cond("status", "in", "4"))["total"] == 0

    def test_the_catalogue_offers_the_activities_own_words(self, db: Session) -> None:
        status = next(
            field
            for field in search_filters.describe(change_dashboard.search_fields(), db)
            if field["key"] == "status"
        )

        assert [(o["value"], o["label"]) for o in status["options"]] == [
            ("-5", "נפתח"),
            ("-2", "ממתין לאישור"),
            ("-3", "ממתין לביצוע"),
            ("-1", "בביצוע"),
            ("3", "הסתיים"),
        ]

    def test_a_team_and_a_service_are_the_names_in_the_columns(self, db: Session) -> None:
        self._change(db, 1, team="Storage", service="Kafka")
        self._change(db, 2, team="Software", service="API Gateway")
        self._change(db, 3, team=None, service=None)

        assert numbers(self._search(db, cond("team", "in", "Software"))) == ["CHG0000002"]
        assert numbers(self._search(db, cond("service", "in", "Kafka"))) == ["CHG0000001"]
        assert numbers(self._search(db, cond("team", "is_empty"))) == ["CHG0000003"]
        described = {
            field["key"]: field
            for field in search_filters.describe(change_dashboard.search_fields(), db)
        }
        assert [o["value"] for o in described["team"]["options"]] == ["Software", "Storage"]

    def test_the_start_in_fact_is_that_of_an_activity_that_has_started(self, db: Session) -> None:
        stray = datetime(2026, 8, 17, 9, 0, tzinfo=UTC)
        # Waiting to run, with the plan copied into the start in fact (ChangeForge's rule).
        self._change(db, 1, state=-3, actual_start=stray)
        self._change(db, 2, state=-1, actual_start=stray)
        self._change(db, 3, state=3, actual_start=stray, actual_end=stray + timedelta(hours=1))

        found = self._search(db, cond("actual_start", "on", "2026-08-17"))
        none = self._search(db, cond("actual_start", "is_empty"))

        assert sorted(numbers(found)) == ["CHG0000002", "CHG0000003"]
        assert numbers(none) == ["CHG0000001"]

    def test_the_planned_dates(self, db: Session) -> None:
        self._change(db, 1, start=datetime(2026, 8, 1, 9, 0, tzinfo=UTC))
        self._change(db, 2, start=datetime(2026, 8, 20, 9, 0, tzinfo=UTC))

        page = self._search(db, cond("planned_start", "between", "2026-08-15", "2026-08-25"))

        assert numbers(page) == ["CHG0000002"]

    def test_the_nature_and_the_type(self, db: Session) -> None:
        self._change(db, 1, nature="שדרוג", type=1)
        self._change(db, 2, nature="תחזוקה", type=0)

        assert numbers(self._search(db, cond("nature", "in", "שדרוג"))) == ["CHG0000001"]
        assert numbers(self._search(db, cond("type", "in", "0"))) == ["CHG0000002"]

    def test_an_activity_is_ordered_by_its_status_along_the_strip(self, db: Session) -> None:
        self._change(db, 1, state=3)
        self._change(db, 2, state=-5)
        self._change(db, 3, state=-1)

        page = self._search(db, sort=Sort("status", "asc"))

        assert numbers(page) == ["CHG0000002", "CHG0000003", "CHG0000001"]

    def test_the_default_order_is_the_newest_planned_start(self, db: Session) -> None:
        self._change(db, 1, start=datetime(2026, 8, 1, 9, 0, tzinfo=UTC))
        self._change(db, 2, start=datetime(2026, 8, 20, 9, 0, tzinfo=UTC))

        assert numbers(self._search(db)) == ["CHG0000002", "CHG0000001"]


# --- over HTTP -----------------------------------------------------------------------------------


@pytest.fixture
def client(db: Session) -> Iterator[TestClient]:
    app = create_app()
    app.dependency_overrides[get_db] = lambda: db
    with TestClient(app) as test_client:
        yield test_client
    app.dependency_overrides.clear()


class TestTheEndpoints:
    def _filters(self, *conditions: dict[str, Any]) -> str:
        return json.dumps(list(conditions))

    def test_a_filter_narrows_the_page(self, client: TestClient, db: Session) -> None:
        ticket(db, 1, name="disk full")
        ticket(db, 2, name="network")

        response = client.get(
            "/api/analytics/incidents/search-records",
            params={
                "filters": self._filters(
                    {"field": "name", "operator": "contains", "values": ["disk"]}
                )
            },
        )

        assert response.status_code == 200, response.text
        assert [r["number"] for r in response.json()["records"]] == ["INC0000001"]
        assert response.json()["total"] == 1

    def test_a_sort_orders_it(self, client: TestClient, db: Session) -> None:
        ticket(db, 1, name="b")
        ticket(db, 2, name="a")

        response = client.get(
            "/api/analytics/incidents/search-records", params={"sort": "name:asc"}
        )

        assert [r["number"] for r in response.json()["records"]] == ["INC0000002", "INC0000001"]

    @pytest.mark.parametrize("page", ["incidents", "requests", "problems", "changes"])
    def test_a_filter_the_list_cannot_do_is_a_422_that_says_why(
        self, client: TestClient, page: str
    ) -> None:
        response = client.get(
            f"/api/analytics/{page}/search-records",
            params={
                "filters": self._filters(
                    {"field": "no_such_field", "operator": "contains", "values": ["x"]}
                )
            },
        )

        assert response.status_code == 422
        assert "לסנן" in response.json()["detail"]

    def test_alternatives_and_sets_come_through_the_endpoint(
        self, client: TestClient, db: Session
    ) -> None:
        ticket(db, 1, name="alpha")
        ticket(db, 2, name="beta")
        ticket(db, 3, name="gamma")

        response = client.get(
            "/api/analytics/incidents/search-records",
            params={
                "filters": self._filters(
                    {"field": "name", "operator": "equals", "values": ["alpha"]},
                    {"field": "name", "operator": "equals", "values": ["beta"], "join": "or"},
                    {"field": "name", "operator": "equals", "values": ["gamma"], "join": "new"},
                    {"field": "number", "operator": "contains", "values": ["3"], "join": "and"},
                )
            },
        )

        assert response.status_code == 200, response.text
        assert sorted(r["number"] for r in response.json()["records"]) == [
            "INC0000001",
            "INC0000002",
            "INC0000003",
        ]
        assert response.json()["total"] == 3

    @pytest.mark.parametrize("page", ["incidents", "requests", "problems", "changes"])
    def test_every_page_takes_alternatives_and_sets(self, client: TestClient, page: str) -> None:
        response = client.get(
            f"/api/analytics/{page}/search-records",
            params={
                "filters": self._filters(
                    {"field": "number", "operator": "equals", "values": ["nothing"]},
                    {"field": "number", "operator": "is_not_empty", "join": "or"},
                    {"field": "name", "operator": "is_empty", "join": "new"},
                    {"field": "number", "operator": "is_not_empty", "join": "and"},
                )
            },
        )

        assert response.status_code == 200, response.text

    @pytest.mark.parametrize("page", ["incidents", "requests", "problems", "changes"])
    @pytest.mark.parametrize("join", ["or", "new"])
    def test_a_first_condition_with_nothing_to_join_is_a_422_that_says_why(
        self, client: TestClient, page: str, join: str
    ) -> None:
        response = client.get(
            f"/api/analytics/{page}/search-records",
            params={
                "filters": self._filters(
                    {"field": "number", "operator": "is_not_empty", "join": join}
                )
            },
        )

        assert response.status_code == 422
        assert "התנאי הראשון" in response.json()["detail"]

    def test_a_join_that_is_not_one_is_a_422(self, client: TestClient) -> None:
        response = client.get(
            "/api/analytics/incidents/search-records",
            params={
                "filters": self._filters(
                    {"field": "number", "operator": "is_not_empty", "join": "xor"}
                )
            },
        )

        assert response.status_code == 422

    @pytest.mark.parametrize("params", [{"filters": "not json"}, {"sort": "name:sideways"}])
    def test_a_filter_that_is_not_one_is_a_422(
        self, client: TestClient, params: dict[str, str]
    ) -> None:
        response = client.get("/api/analytics/incidents/search-records", params=params)

        assert response.status_code == 422

    def test_match_must_be_all_or_any(self, client: TestClient) -> None:
        response = client.get("/api/analytics/incidents/search-records", params={"match": "most"})

        assert response.status_code == 422

    @pytest.mark.parametrize("page", ["incidents", "requests", "problems", "changes"])
    def test_every_page_describes_its_fields(self, client: TestClient, page: str) -> None:
        response = client.get(f"/api/analytics/{page}/search-fields")

        assert response.status_code == 200, response.text
        fields = response.json()["fields"]
        keys = [field["key"] for field in fields]
        assert "number" in keys and "name" in keys and "status" in keys
        for field in fields:
            assert field["kind"] in ("text", "choice", "date")
            assert field["operators"]
            assert (field["options"] is not None) == (field["kind"] == "choice")

    @pytest.mark.parametrize("page", ["incidents", "requests", "problems", "changes"])
    def test_every_field_a_page_describes_can_be_used_to_filter_it(
        self, client: TestClient, page: str
    ) -> None:
        """What the screen offers, the server accepts: one condition per field and operator."""
        sample = {"text": ["x"], "choice": ["x"], "date": ["2026-08-10"]}
        for field in client.get(f"/api/analytics/{page}/search-fields").json()["fields"]:
            for operator in field["operators"]:
                values = {
                    "none": [],
                    "one": sample[field["kind"]][:1],
                    "two": ["2026-08-10", "2026-08-11"],
                    "many": sample[field["kind"]][:1],
                }[operator["arity"]]
                response = client.get(
                    f"/api/analytics/{page}/search-records",
                    params={
                        "filters": json.dumps(
                            [{"field": field["key"], "operator": operator["key"], "values": values}]
                        )
                    },
                )
                assert response.status_code == 200, (
                    page,
                    field["key"],
                    operator["key"],
                    response.text,
                )

    @pytest.mark.parametrize("page", ["incidents", "requests", "problems", "changes"])
    def test_every_field_a_page_calls_sortable_can_be_sorted_by(
        self, client: TestClient, page: str
    ) -> None:
        for field in client.get(f"/api/analytics/{page}/search-fields").json()["fields"]:
            for direction in ("asc", "desc"):
                response = client.get(
                    f"/api/analytics/{page}/search-records",
                    params={"sort": f"{field['key']}:{direction}"},
                )
                expected = 200 if field["sortable"] else 422
                assert response.status_code == expected, (page, field["key"], response.text)
