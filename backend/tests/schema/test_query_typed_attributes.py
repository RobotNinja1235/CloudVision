"""The assistant can filter on a registry attribute that is a number, a yes/no or a choice.

An attribute lives in the table's JSONB ``attributes``, one JSON value per key. Text was always
comparable; a number, a yes/no and a choice are now, each read through a guard on the JSON's own
type, so a value kept as text because the instance sent it in a shape its type could not read - or a
key a record does not have - is NULL and never a failed cast or a wrong match. A date, a reference
and a list kept there are still not asked about, and the language says so.

The unit half renders the SQL; the database half runs it against real rows.
"""

from __future__ import annotations

import dataclasses
from collections.abc import Iterator
from datetime import UTC, datetime
from typing import Any

import pytest
from sqlalchemy import Engine, select, text
from sqlalchemy.orm import Session, sessionmaker

from app.models.servicenow import Problem
from app.services.assistant import query_compiler, query_ir
from app.services.assistant.query_ir import Operator, Predicate, QueryError
from app.services.servicenow import registry
from tests.database_safety import assert_dedicated_test_database

pytestmark = pytest.mark.integration

PROBLEM = "problem"
COMPANY = registry.load_registry(profile=registry.PROFILE_COMPANY)
NOW = datetime(2026, 10, 19, 12, 0, tzinfo=UTC)


def exposing(**by_key: dict[str, Any]) -> registry.Registry:
    """The company's registry with some of the problem's attributes made askable (and retyped)."""
    source = COMPANY.source(PROBLEM)
    changed = []
    for item in source.fields:
        if item.key in by_key:
            item = dataclasses.replace(item, ai_expose=True, **by_key[item.key])
        changed.append(item)
    return dataclasses.replace(
        COMPANY,
        sources={**COMPANY.sources, PROBLEM: dataclasses.replace(source, fields=tuple(changed))},
    )


def leaf(field: str, operator: Operator, value: Any = None) -> Predicate:
    return Predicate(field, operator, value)


def sql_of(node: query_ir.Node) -> str:
    from sqlalchemy.dialects import postgresql

    return str(query_compiler.compile_node(PROBLEM, node).compile(dialect=postgresql.dialect()))


class TestWhatIsOffered:
    def test_a_yes_no_a_number_and_a_choice_are_askable(self) -> None:
        with registry.use_registry(
            exposing(
                monitored={},
                operational_significance={"type": "integer"},
                merchav={"choices": "incident_category"},
            )
        ):
            fields = query_compiler.query_fields(PROBLEM)

        assert fields["monitored"].kind == query_compiler.BOOL
        assert fields["operational_significance"].kind == query_compiler.NUMBER
        assert fields["merchav"].kind == query_compiler.CHOICE and fields["merchav"].choices

    def test_a_date_a_reference_and_a_list_kept_under_attributes_are_not(self) -> None:
        with registry.use_registry(
            exposing(past_problem_date={}, incident_report={}, affected_services={})
        ):
            fields = query_compiler.query_fields(PROBLEM)
            with pytest.raises(QueryError, match="אי אפשר לסנן"):
                query_compiler.validate(PROBLEM, leaf("past_problem_date", Operator.GT, NOW))

        assert not {"past_problem_date", "incident_report", "affected_services"} & set(fields)

    def test_a_choice_attribute_with_no_choice_list_is_not(self) -> None:
        with registry.use_registry(exposing(merchav={})):
            assert "merchav" not in query_compiler.query_fields(PROBLEM)


class TestTheSqlIsGuardedByTheJsonsOwnType:
    def test_a_yes_no_is_read_only_when_the_json_holds_a_boolean(self) -> None:
        with registry.use_registry(exposing(monitored={})):
            text_ = sql_of(leaf("monitored", Operator.EQUALS, "כן"))

        assert "jsonb_typeof" in text_ and "CASE" in text_

    def test_a_number_is_read_only_when_the_json_holds_one(self) -> None:
        with registry.use_registry(exposing(operational_significance={"type": "integer"})):
            text_ = sql_of(leaf("operational_significance", Operator.GT, 3))

        assert "CASE" in text_ and "NUMERIC" in text_.upper()


@pytest.fixture
def factory(schema_engine: Engine) -> Iterator[sessionmaker[Session]]:
    def empty() -> None:
        assert_dedicated_test_database(schema_engine.url)
        with schema_engine.begin() as connection:
            connection.execute(text("DELETE FROM problem"))

    empty()
    yield sessionmaker(schema_engine, expire_on_commit=False)
    empty()


def problem(factory: sessionmaker[Session], seed: str, attributes: dict[str, Any]) -> str:
    identity = seed * 32
    with factory() as session, session.begin():
        session.add(
            Problem(
                sys_id=identity,
                number=f"PRB{seed}0000",
                short_description=f"problem {seed}",
                sys_updated_on=NOW,
                active=True,
                attributes=attributes,
            )
        )
    return identity


def found(factory: sessionmaker[Session], node: query_ir.Node) -> set[str]:
    with factory() as session:
        return set(
            session.execute(
                select(Problem.sys_id).where(query_compiler.compile_node(PROBLEM, node))
            )
            .scalars()
            .all()
        )


class TestAgainstRealRows:
    def test_a_yes_no_matches_the_booleans_and_nothing_else(
        self, factory: sessionmaker[Session]
    ) -> None:
        yes = problem(factory, "a", {"monitored": True})
        no = problem(factory, "b", {"monitored": False})
        problem(factory, "c", {})  # the key is absent
        problem(factory, "d", {"monitored": {"value": "maybe", "quality": "unreadable"}})
        with registry.use_registry(exposing(monitored={})):
            assert found(factory, leaf("monitored", Operator.EQUALS, "כן")) == {yes}
            assert found(factory, leaf("monitored", Operator.EQUALS, "לא")) == {no}
            absent = found(factory, leaf("monitored", Operator.IS_EMPTY))

        assert absent == {"c" * 32, "d" * 32}

    def test_a_number_compares_as_a_number_whatever_the_text_looks_like(
        self, factory: sessionmaker[Session]
    ) -> None:
        ten = problem(factory, "a", {"operational_significance": 10})
        two = problem(factory, "b", {"operational_significance": 2})
        decimal = problem(factory, "c", {"operational_significance": "12.50"})
        problem(factory, "d", {"operational_significance": "twelve"})  # words are not a number
        problem(factory, "e", {"operational_significance": {"value": "9", "quality": "unreadable"}})
        with registry.use_registry(exposing(operational_significance={"type": "integer"})):
            above_five = found(factory, leaf("operational_significance", Operator.GT, 5))
            below_five = found(factory, leaf("operational_significance", Operator.LT, 5))

        assert above_five == {ten, decimal}
        assert below_five == {two}

    def test_a_choice_matches_its_stored_value_and_ignores_an_unreadable_one(
        self, factory: sessionmaker[Session]
    ) -> None:
        bug = problem(factory, "a", {"merchav": {"value": "bug", "label": "Bug"}})
        problem(factory, "b", {"merchav": {"value": "question", "label": "Question"}})
        problem(factory, "c", {"merchav": {"value": "bug", "quality": "unreadable"}})
        with registry.use_registry(exposing(merchav={"choices": "incident_category"})):
            matched = found(factory, leaf("merchav", Operator.EQUALS, "Bug"))

        assert matched == {bug}
