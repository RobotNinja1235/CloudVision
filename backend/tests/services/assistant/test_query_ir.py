"""The closed query language: what it can say, what it refuses, and the SQL it becomes.

Three promises are tested here. The language has no way to say anything but a comparison of a
registry field with a value (no SQL, no column, no table). A comparison means what the *live
profile's* registry says it means, so "Urgent" is ``4`` in the company's instance and an error in
the development one. And the SQL that comes out has every value as a bound parameter, with the
wildcards of ``LIKE`` escaped, so the words of a question are never part of the query.

None of this needs a database: a clause is compiled and read, not run.
"""

from __future__ import annotations

from datetime import datetime
from typing import Any
from zoneinfo import ZoneInfo

import pytest
from sqlalchemy.dialects import postgresql

from app.services.assistant import query_compiler, query_ir
from app.services.assistant.query_ir import (
    Group,
    Operator,
    Predicate,
    QueryError,
    all_of,
    any_of,
)
from app.services.servicenow import registry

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

INCIDENT = "incident"
REQUEST = "sc_req_item"
PROBLEM = "problem"
CHANGE = "change_request"

NEW_YORK = ZoneInfo("America/New_York")
SOME_TEAM = "a" * 32


@pytest.fixture
def company() -> Any:
    with registry.use_registry(COMPANY):
        yield


def sql_of(table: str, node: query_ir.Node) -> tuple[str, dict[str, Any]]:
    """The clause as PostgreSQL would be sent it: the text, and the parameters beside it."""
    compiled = query_compiler.compile_node(table, node).compile(dialect=postgresql.dialect())
    return str(compiled), dict(compiled.params)


def leaf(field: str, operator: Operator, value: Any = None) -> Predicate:
    return Predicate(field, operator, value)


class TestTheLanguage:
    def test_a_tree_round_trips_through_its_dictionary(self) -> None:
        tree = all_of(
            leaf("number", Operator.STARTS_WITH, "RITM"),
            any_of(
                leaf("impact", Operator.IN, ("urgent", "high")),
                leaf("category", Operator.EQUALS, "bug"),
            ),
        )

        assert query_ir.from_dict(tree.as_dict()) == tree

    def test_the_dictionary_is_json_data_with_no_code_in_it(self) -> None:
        tree = any_of(
            leaf("impact", Operator.IN, ("urgent", "high")), leaf("state", Operator.EQUALS, 2)
        )

        assert tree.as_dict() == {
            "any": [
                {"field": "impact", "operator": "in", "value": ["urgent", "high"]},
                {"field": "state", "operator": "equals", "value": 2},
            ]
        }

    @pytest.mark.parametrize(
        "payload",
        [
            "number starts_with RITM",
            ["number"],
            {"field": "number", "operator": "like", "value": "R%"},
            {"field": "number", "operator": "starts_with", "value": "R", "sql": "1=1"},
            {"field": "", "operator": "equals", "value": "x"},
            {"operator": "equals", "value": "x"},
            {"all": []},
            {"all": [], "any": []},
            {"all": [{"field": "number", "operator": "equals", "value": "x"}], "any": []},
            {"not": {"field": "number", "operator": "equals", "value": "x"}},
        ],
    )
    def test_anything_outside_the_language_is_refused(self, payload: Any) -> None:
        with pytest.raises(QueryError):
            query_ir.from_dict(payload)

    def test_a_tree_is_bounded_in_depth(self) -> None:
        node: dict[str, Any] = {"field": "number", "operator": "equals", "value": "x"}
        for _ in range(query_ir.MAX_DEPTH):
            node = {"all": [node]}

        with pytest.raises(QueryError, match="מורכב מדי"):
            query_ir.from_dict(node)

    def test_a_tree_is_bounded_in_leaves(self) -> None:
        many = {
            "all": [
                {"field": "number", "operator": "equals", "value": str(i)}
                for i in range(query_ir.MAX_LEAVES + 1)
            ]
        }

        with pytest.raises(QueryError, match="מורכב מדי"):
            query_ir.from_dict(many)

    def test_the_fields_a_tree_compares(self) -> None:
        tree = all_of(
            leaf("number", Operator.EQUALS, "x"),
            any_of(leaf("impact", Operator.EQUALS, "urgent"), leaf("category", Operator.IS_EMPTY)),
        )

        assert query_ir.fields_of(tree) == {"number", "impact", "category"}


class TestOnlyTheRegistrysFieldsAreAskable:
    def test_a_field_is_a_registry_key_never_a_column_or_an_expression(self, company: None) -> None:
        for field in (
            "1=1; DROP TABLE incident",
            "sys_id",
            "caller_id",
            "attributes",
            "u_environment",
        ):
            with pytest.raises(QueryError, match="אי אפשר לסנן לפי"):
                query_compiler.validate(INCIDENT, leaf(field, Operator.EQUALS, "x"))

    def test_what_a_table_offers(self, company: None) -> None:
        assert set(query_compiler.query_fields(INCIDENT)) >= {
            "number",
            "short_description",
            "state",
            "category",
            "impact",
            "environment",
            "opened_at",
        }
        assert "impact" not in query_compiler.query_fields(REQUEST)
        assert "catalog_item_name" in query_compiler.query_fields(REQUEST)
        assert "work_start" in query_compiler.query_fields(PROBLEM)
        assert "actual_start" in query_compiler.query_fields(CHANGE)

    def test_a_masked_or_private_field_is_not_one_of_them(self, company: None) -> None:
        offered = set().union(
            *(query_compiler.query_fields(table) for table in (INCIDENT, REQUEST, PROBLEM, CHANGE))
        )

        assert not offered & {"requester_phone", "requester_name", "caller_name", "caller_id"}

    def test_the_fields_offered_do_not_depend_on_the_profile_only_what_they_mean_does(self) -> None:
        with registry.use_registry(COMPANY):
            company_fields = set(query_compiler.query_fields(INCIDENT))
        with registry.use_registry(PDI):
            pdi_fields = set(query_compiler.query_fields(INCIDENT))

        # The PDI declares the same columns (the company's are typed ones the mirror has); what
        # differs is the choices behind them - see the tests below.
        assert company_fields == pdi_fields


class TestWhichOperatorsMeanSomethingForWhichField:
    @pytest.mark.parametrize(
        ("table", "field", "operator", "value"),
        [
            (INCIDENT, "number", Operator.STARTS_WITH, "INC"),
            (INCIDENT, "number", Operator.ENDS_WITH, "9"),
            (INCIDENT, "short_description", Operator.CONTAINS, "redis"),
            (INCIDENT, "short_description", Operator.NOT_CONTAINS, "redis"),
            (INCIDENT, "short_description", Operator.EQUALS, "Redis down"),
            (INCIDENT, "short_description", Operator.IN, ("a", "b")),
            (INCIDENT, "short_description", Operator.IS_EMPTY, None),
            (INCIDENT, "short_description", Operator.IS_NOT_EMPTY, None),
            (INCIDENT, "impact", Operator.EQUALS, "urgent"),
            (INCIDENT, "impact", Operator.IN, ("urgent", "high")),
            (INCIDENT, "category", Operator.EQUALS, "Bug"),
            (INCIDENT, "environment", Operator.IS_EMPTY, None),
            (INCIDENT, "opened_at", Operator.GT, "2026-10-01T00:00:00+03:00"),
            (INCIDENT, "opened_at", Operator.LT, "2026-10-01T00:00:00+03:00"),
            (INCIDENT, "assignment_group", Operator.EQUALS, SOME_TEAM),
            (INCIDENT, "assignment_group", Operator.IN, (SOME_TEAM, "b" * 32)),
            (REQUEST, "catalog_item_name", Operator.CONTAINS, "DEMO"),
            (REQUEST, "state", Operator.EQUALS, "Closed Complete"),
        ],
    )
    def test_these_are_askable(
        self, company: None, table: str, field: str, operator: Operator, value: Any
    ) -> None:
        assert query_compiler.validate(table, leaf(field, operator, value))

    @pytest.mark.parametrize(
        ("table", "field", "operator", "value"),
        [
            (INCIDENT, "impact", Operator.STARTS_WITH, "ur"),
            (INCIDENT, "impact", Operator.CONTAINS, "ur"),
            (INCIDENT, "impact", Operator.GT, 2),
            (INCIDENT, "category", Operator.ENDS_WITH, "issue"),
            (INCIDENT, "short_description", Operator.GT, "a"),
            (INCIDENT, "short_description", Operator.LT, "z"),
            (INCIDENT, "opened_at", Operator.EQUALS, "2026-10-01T00:00:00+03:00"),
            (INCIDENT, "opened_at", Operator.CONTAINS, "2026"),
            (INCIDENT, "assignment_group", Operator.STARTS_WITH, "Data"),
            (INCIDENT, "assignment_group", Operator.CONTAINS, "Data"),
            (INCIDENT, "assignment_group", Operator.GT, "a"),
        ],
    )
    def test_these_are_refused_rather_than_guessed(
        self, company: None, table: str, field: str, operator: Operator, value: Any
    ) -> None:
        with pytest.raises(QueryError):
            query_compiler.validate(table, leaf(field, operator, value))

    def test_a_prefix_of_a_reference_is_not_a_prefix_of_a_name(self, company: None) -> None:
        """The owner's rule: no starts_with on a raw sys_id when the person meant a label."""
        with pytest.raises(QueryError, match="הפניה"):
            query_compiler.validate(INCIDENT, leaf("assignment_group", Operator.STARTS_WITH, "Dat"))

    def test_a_reference_is_asked_by_its_full_identity_never_by_a_name(self, company: None) -> None:
        with pytest.raises(QueryError, match="32 תווים"):
            query_compiler.validate(INCIDENT, leaf("assignment_group", Operator.EQUALS, "Data"))
        with pytest.raises(QueryError, match="32 תווים"):
            query_compiler.validate(INCIDENT, leaf("assignment_group", Operator.EQUALS, "g" * 32))

    @pytest.mark.parametrize("operator", [Operator.IS_EMPTY, Operator.IS_NOT_EMPTY])
    def test_asking_whether_a_field_has_a_value_takes_no_value(
        self, company: None, operator: Operator
    ) -> None:
        with pytest.raises(QueryError, match="אין ערך"):
            query_compiler.validate(INCIDENT, leaf("category", operator, "bug"))

    def test_a_comparison_that_needs_a_value_has_one(self, company: None) -> None:
        with pytest.raises(QueryError, match="חסר ערך"):
            query_compiler.validate(INCIDENT, leaf("number", Operator.STARTS_WITH))
        with pytest.raises(QueryError, match="ריק"):
            query_compiler.validate(INCIDENT, leaf("number", Operator.STARTS_WITH, "   "))

    def test_in_takes_a_list_and_the_others_take_one_value(self, company: None) -> None:
        with pytest.raises(QueryError, match="רשימת ערכים"):
            query_compiler.validate(INCIDENT, leaf("number", Operator.IN, "RITM"))
        with pytest.raises(QueryError, match="ערך אחד"):
            query_compiler.validate(INCIDENT, leaf("number", Operator.EQUALS, ("a", "b")))

    def test_in_is_bounded(self, company: None) -> None:
        values = tuple(str(i) for i in range(query_ir.MAX_IN_VALUES + 1))

        with pytest.raises(QueryError, match="בין 1 ל"):
            query_compiler.validate(INCIDENT, leaf("number", Operator.IN, values))
        with pytest.raises(QueryError, match="בין 1 ל"):
            query_compiler.validate(INCIDENT, leaf("number", Operator.IN, ()))

    def test_a_value_is_bounded_and_has_no_nul(self, company: None) -> None:
        with pytest.raises(QueryError, match="ארוך מדי"):
            query_compiler.validate(
                INCIDENT, leaf("number", Operator.CONTAINS, "x" * (query_ir.MAX_VALUE_CHARS + 1))
            )
        with pytest.raises(QueryError, match="ארוך מדי"):
            query_compiler.validate(INCIDENT, leaf("number", Operator.CONTAINS, "a\x00b"))

    def test_a_moment_has_an_offset(self, company: None) -> None:
        with pytest.raises(QueryError, match="אזור זמן"):
            query_compiler.validate(INCIDENT, leaf("opened_at", Operator.GT, "2026-10-01T00:00:00"))
        with pytest.raises(QueryError, match="אינו תקין"):
            query_compiler.validate(INCIDENT, leaf("opened_at", Operator.GT, "last tuesday"))
        assert query_compiler.validate(
            INCIDENT,
            leaf("opened_at", Operator.GT, datetime(2026, 10, 1, tzinfo=NEW_YORK)),
        )

    def test_the_numbers_of_a_field_that_has_them(self, monkeypatch: pytest.MonkeyPatch) -> None:
        fields = {
            "size": query_compiler.QueryField(
                "size", INCIDENT, "גודל", query_compiler.NUMBER, column="impact", integer=True
            )
        }
        monkeypatch.setattr(query_compiler, "query_fields", lambda table: fields)

        assert query_compiler.validate(INCIDENT, leaf("size", Operator.GT, 3))
        assert query_compiler.validate(INCIDENT, leaf("size", Operator.IN, (1, "2")))
        with pytest.raises(QueryError, match="מספר"):
            query_compiler.validate(INCIDENT, leaf("size", Operator.GT, "big"))
        with pytest.raises(QueryError, match="מספר"):
            query_compiler.validate(INCIDENT, leaf("size", Operator.GT, True))

    def test_a_group_may_not_be_empty(self, company: None) -> None:
        with pytest.raises(QueryError, match="ריקה"):
            query_compiler.validate(INCIDENT, Group("all", ()))


class TestWhatAWordMeansDependsOnTheProfile:
    """Impact 4 is Urgent in the company's instance; the development one has no Urgent."""

    def test_urgent_is_four_in_the_company(self, company: None) -> None:
        text, params = sql_of(INCIDENT, leaf("impact", Operator.EQUALS, "Urgent"))

        assert "incident.impact IN" in text
        assert list(params.values()) == [[4]]

    @pytest.mark.parametrize("word", ["urgent", "URGENT", " Urgent ", "4"])
    def test_every_spelling_of_the_same_level_is_that_level(self, company: None, word: str) -> None:
        _, params = sql_of(INCIDENT, leaf("impact", Operator.EQUALS, word))

        assert list(params.values()) == [[4]]

    def test_the_company_order_is_not_the_number_order(self, company: None) -> None:
        """High is 1 and Urgent is 4: a range over the number would put Urgent last."""
        _, params = sql_of(INCIDENT, leaf("impact", Operator.IN, ("high", "urgent")))

        assert sorted(next(iter(params.values()))) == [1, 4]

    def test_an_instance_with_no_urgent_level_says_so(self) -> None:
        with registry.use_registry(NO_URGENT), pytest.raises(QueryError) as error:
            query_compiler.validate(INCIDENT, leaf("impact", Operator.EQUALS, "urgent"))

        assert "Urgent" in error.value.reason
        assert "High" in error.value.reason and "Low" in error.value.reason

    def test_an_unknown_word_lists_what_the_field_does_have(self, company: None) -> None:
        with pytest.raises(QueryError) as error:
            query_compiler.validate(INCIDENT, leaf("impact", Operator.EQUALS, "medium"))

        assert "Medium" in error.value.reason
        assert "Urgent" in error.value.reason

    def test_a_label_renamed_in_the_registry_is_understood_under_its_new_name(self) -> None:
        renamed = registry.ChoiceSet(
            name="incident_impact",
            values={
                "4": registry.ChoiceValue("4", "Critical", key="urgent", rank=1),
                "1": registry.ChoiceValue("1", "High", key="high", rank=2),
            },
        )
        base = COMPANY
        changed = registry.dataclasses.replace(
            base, choices={**base.choices, "incident_impact": renamed}
        )

        with registry.use_registry(changed):
            _, params = sql_of(INCIDENT, leaf("impact", Operator.EQUALS, "Critical"))
            _, by_key = sql_of(INCIDENT, leaf("impact", Operator.EQUALS, "urgent"))
            with pytest.raises(QueryError):
                query_compiler.validate(INCIDENT, leaf("impact", Operator.EQUALS, "Urgent!"))

        assert list(params.values()) == [[4]] == list(by_key.values())

    def test_a_label_two_states_share_names_both(self, company: None) -> None:
        """The company's Problem 101 (Open) and 102 (Investigating) are both "בתחקור"."""
        _, params = sql_of(PROBLEM, leaf("state", Operator.EQUALS, "בתחקור"))

        assert sorted(next(iter(params.values()))) == [101, 102]

    def test_the_hebrew_label_the_registry_gives_is_a_word_too(self, company: None) -> None:
        _, params = sql_of(REQUEST, leaf("state", Operator.EQUALS, "בטיפול"))

        assert list(params.values()) == [[2]]

    def test_a_request_state_that_is_shown_nowhere_cannot_be_asked_for(self, company: None) -> None:
        for word in ("Closed Incomplete", "On Hold", "5", "בהמתנה"):
            with pytest.raises(QueryError, match="לא מוצגות"):
                query_compiler.validate(REQUEST, leaf("state", Operator.EQUALS, word))

    def test_but_one_visible_state_beside_a_hidden_one_is_asked_for_what_it_is(
        self, company: None
    ) -> None:
        text, params = sql_of(REQUEST, leaf("state", Operator.IN, ("Closed Complete", "On Hold")))

        assert "sc_req_item.state IN" in text
        assert sorted(next(iter(params.values()))) == [3, 5]

    def test_a_category_with_a_slash_and_spaces_stays_one_value(self, company: None) -> None:
        _, by_label = sql_of(
            INCIDENT, leaf("category", Operator.EQUALS, "Usage/Configuration Issue")
        )
        _, by_value = sql_of(
            INCIDENT, leaf("category", Operator.EQUALS, "usage/configuration issue")
        )

        assert list(by_label.values()) == [["usage/configuration issue"]] == list(by_value.values())


class TestTheSqlIsParameterised:
    def test_the_words_of_a_question_are_never_in_the_text_of_the_query(
        self, company: None
    ) -> None:
        text, params = sql_of(
            INCIDENT, leaf("short_description", Operator.CONTAINS, "Robert'); --")
        )

        assert "Robert" not in text and "--" not in text
        assert "Robert'); --" in "".join(map(str, params.values()))

    @pytest.mark.parametrize(
        ("operator", "value", "escaped"),
        [
            (Operator.STARTS_WITH, "100%", "100/%"),
            (Operator.ENDS_WITH, "a_b", "a/_b"),
            (Operator.CONTAINS, "50%_off", "50/%/_off"),
            (Operator.NOT_CONTAINS, "100%", "100/%"),
        ],
    )
    def test_a_percent_or_an_underscore_is_a_character_not_a_wildcard(
        self, company: None, operator: Operator, value: str, escaped: str
    ) -> None:
        text, params = sql_of(INCIDENT, leaf("short_description", operator, value))

        assert "ESCAPE '/'" in text
        assert escaped in params.values()

    def test_equals_on_text_ignores_case_and_edges_not_wildcards(self, company: None) -> None:
        text, params = sql_of(INCIDENT, leaf("short_description", Operator.EQUALS, "  100% Redis "))

        assert "lower(btrim(incident.short_description)) =" in text
        assert "100% redis" in params.values()

    def test_a_negated_contains_keeps_a_record_with_no_value(self, company: None) -> None:
        text, _ = sql_of(INCIDENT, leaf("short_description", Operator.NOT_CONTAINS, "redis"))

        assert "incident.short_description IS NULL OR" in text

    def test_empty_means_null_or_blank_for_text_and_null_for_the_rest(self, company: None) -> None:
        text, _ = sql_of(INCIDENT, leaf("short_description", Operator.IS_EMPTY))
        assert "IS NULL OR btrim(incident.short_description) =" in text

        text, _ = sql_of(INCIDENT, leaf("impact", Operator.IS_EMPTY))
        assert text == "incident.impact IS NULL"

        text, _ = sql_of(INCIDENT, leaf("short_description", Operator.IS_NOT_EMPTY))
        assert text.startswith("NOT (")

    def test_a_field_kept_under_attributes_is_read_from_the_json_as_text(
        self, company: None
    ) -> None:
        text, params = sql_of(REQUEST, leaf("catalog_item_name", Operator.CONTAINS, "DEMO"))

        assert "sc_req_item.attributes ->>" in text
        assert "catalog_item_name" in params.values()

    def test_moments_are_compared_as_moments(self, company: None) -> None:
        text, params = sql_of(INCIDENT, leaf("opened_at", Operator.GT, "2026-10-01T00:00:00+03:00"))

        assert text == "incident.opened_at > %(opened_at_1)s"
        assert next(iter(params.values())).utcoffset().total_seconds() == 3 * 3600


class TestAndIsNotOr:
    def test_all_is_and_any_is_or(self, company: None) -> None:
        a = leaf("short_description", Operator.CONTAINS, "alpha")
        b = leaf("short_description", Operator.CONTAINS, "beta")

        and_text, _ = sql_of(INCIDENT, all_of(a, b))
        or_text, _ = sql_of(INCIDENT, any_of(a, b))

        assert " AND " in and_text and " OR " not in and_text
        assert " OR " in or_text and " AND " not in or_text

    def test_the_grouping_is_kept_not_flattened(self, company: None) -> None:
        a = leaf("short_description", Operator.CONTAINS, "alpha")
        b = leaf("short_description", Operator.CONTAINS, "beta")
        c = leaf("category", Operator.EQUALS, "bug")

        text, _ = sql_of(INCIDENT, all_of(any_of(a, b), c))

        assert text.count("(") >= 1
        assert text.index(" OR ") < text.index(" AND ")
        flat, _ = sql_of(INCIDENT, any_of(a, all_of(b, c)))
        assert text != flat

    def test_one_item_is_itself(self, company: None) -> None:
        single = leaf("number", Operator.EQUALS, "x")

        assert all_of(single) is single and any_of(single) is single


class TestSayingItBack:
    """A condition is said as a phrase that follows the records: "עם Impact Urgent"."""

    def test_a_choice_in_its_label(self, company: None) -> None:
        said = query_compiler.describe(INCIDENT, leaf("impact", Operator.EQUALS, "urgent"))

        assert said == "עם Impact Urgent"

    def test_a_prefix(self, company: None) -> None:
        said = query_compiler.describe(REQUEST, leaf("number", Operator.STARTS_WITH, "RITM"))

        assert said == "עם מספר שמתחיל ב'RITM'"

    @pytest.mark.parametrize(
        ("operator", "said"),
        [
            (Operator.ENDS_WITH, "עם שם הבקשה שנגמר ב'DEMO'"),
            (Operator.CONTAINS, "עם שם הבקשה שמכיל את 'DEMO'"),
            (Operator.NOT_CONTAINS, "עם שם הבקשה שאינו מכיל את 'DEMO'"),
        ],
    )
    def test_the_rest_of_the_text_operators(
        self, company: None, operator: Operator, said: str
    ) -> None:
        assert query_compiler.describe(REQUEST, leaf("catalog_item_name", operator, "DEMO")) == said

    def test_empty_and_not_empty(self, company: None) -> None:
        assert query_compiler.describe(INCIDENT, leaf("category", Operator.IS_EMPTY)) == (
            "בלי מטרת הפנייה"
        )
        assert query_compiler.describe(INCIDENT, leaf("category", Operator.IS_NOT_EMPTY)) == (
            "עם מטרת הפנייה"
        )

    def test_a_moment_is_after_or_before(self, company: None) -> None:
        after = query_compiler.describe(
            INCIDENT, leaf("opened_at", Operator.GT, "2026-10-01T00:00:00+03:00")
        )
        before = query_compiler.describe(
            INCIDENT, leaf("opened_at", Operator.LT, "2026-10-01T00:00:00+03:00")
        )

        assert after.startswith("עם ") and " אחרי 01/10/2026 00:00" in after
        assert " לפני 01/10/2026 00:00" in before

    def test_a_label_two_states_share_is_said_once(self, company: None) -> None:
        said = query_compiler.describe(PROBLEM, leaf("state", Operator.EQUALS, "בתחקור"))

        assert said == "עם מצב בתחקור"

    def test_several_values_of_one_field(self, company: None) -> None:
        said = query_compiler.describe(INCIDENT, leaf("impact", Operator.IN, ("urgent", "high")))

        assert said == "עם Impact Urgent או High"

    def test_groups_say_and_and_or(self, company: None) -> None:
        tree = all_of(
            any_of(
                leaf("impact", Operator.EQUALS, "urgent"), leaf("impact", Operator.EQUALS, "high")
            ),
            leaf("category", Operator.EQUALS, "bug"),
        )

        assert query_compiler.describe(INCIDENT, tree) == (
            "(עם Impact Urgent או עם Impact High) וגם עם מטרת הפנייה Bug"
        )
