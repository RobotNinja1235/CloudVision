"""Requests in Closed Incomplete (4) and On Hold (5) are read, stored, and shown nowhere.

One rule, asked in one place (``app.services.servicenow.visibility``), applied wherever a request is
listed, counted, searched, opened or exported. The synchronisation is *not* narrowed by it: a
request that moves into or out of these states has to arrive, or the mirror would keep showing the
last state it saw.

Real PostgreSQL for what is counted and listed; the compiled SQL for what only has to carry the
clause.
"""

from __future__ import annotations

from collections.abc import Iterator
from datetime import UTC, datetime

import pytest
from sqlalchemy import Engine, text
from sqlalchemy.orm import Session, sessionmaker

from app.models.servicenow import REQUEST_ITEM_TABLE, RequestItem
from app.services.assistant.plans import PlanFilters, StructuredOperation, StructuredRequest
from app.services.assistant.structured_queries import constraints, execute
from app.services.search.filters import visibility_predicates
from app.services.servicenow import registry, vocabulary
from app.services.servicenow.visibility import request_state_is_visible, visible_requests

pytestmark = pytest.mark.integration

MOMENT = datetime(2026, 10, 10, 12, 0, tzinfo=UTC)


@pytest.fixture(autouse=True)
def _clean(schema_engine: Engine) -> Iterator[None]:
    def empty() -> None:
        with schema_engine.begin() as connection:
            database = connection.execute(text("SELECT current_database()")).scalar_one()
            if "test" not in database.lower():
                raise RuntimeError(f"refusing to truncate {database!r}")
            connection.execute(text("DELETE FROM sc_req_item"))

    empty()
    yield
    empty()


@pytest.fixture
def factory(schema_engine: Engine) -> sessionmaker[Session]:
    return sessionmaker(schema_engine, expire_on_commit=False)


def request_in(factory: sessionmaker[Session], seed: str, state: int | None) -> None:
    with factory() as session, session.begin():
        session.add(
            RequestItem(
                sys_id=seed * 32,
                number=f"RITM{seed * 6}",
                short_description=f"request {seed}",
                sys_updated_on=MOMENT,
                opened_at=MOMENT,
                state=state,
            )
        )


class TestTheRule:
    def test_the_hidden_states_are_the_registrys(self) -> None:
        assert vocabulary.hidden_request_states() == (4, 5)

    @pytest.mark.parametrize("state", [4, 5, "4", "5", 4.0, " 5 "])
    def test_a_hidden_state_in_any_form_is_not_visible(self, state: object) -> None:
        assert request_state_is_visible(state) is False

    @pytest.mark.parametrize("state", [1, 2, 3, 6, "1", None, "", "unknown", 7])
    def test_every_other_state_is_visible(self, state: object) -> None:
        """An empty state is a request nobody gave a state - not a hidden one - and a state the
        registry does not list is never hidden by a guess."""
        assert request_state_is_visible(state) is True

    def test_nothing_is_hidden_when_the_registry_hides_nothing(self) -> None:
        import dataclasses

        shown = dataclasses.replace(
            registry.get_registry().source("request_item"), exclude_states=()
        )

        with registry.use_registry(request_item=shown):
            assert request_state_is_visible(5) is True
            assert visible_requests(RequestItem.state) == []
            assert visibility_predicates() == []

    def test_the_predicate_keeps_an_empty_state(self) -> None:
        sql = str(
            visible_requests(RequestItem.state)[0].compile(compile_kwargs={"literal_binds": True})
        )

        assert "state IS NULL" in sql and "NOT IN (4, 5)" in sql


class TestTheAssistantNeverSeesThem:
    """``constraints`` is the one definition the structured count, the list and the retrieval
    eligibility share, so a hidden request is in none of them."""

    def sql(self, table: str) -> str:
        clauses = constraints(table, filters=PlanFilters(), time_range=None)
        return " AND ".join(
            str(clause.compile(compile_kwargs={"literal_binds": True})) for clause in clauses
        )

    def test_a_request_query_carries_the_visibility_clause(self) -> None:
        assert "sc_req_item.state NOT IN (4, 5)" in self.sql(REQUEST_ITEM_TABLE)

    @pytest.mark.parametrize("table", ["incident", "problem", "change_request"])
    def test_the_other_tables_do_not(self, table: str) -> None:
        assert "NOT IN (4, 5)" not in self.sql(table)

    def test_a_count_excludes_them(self, factory: sessionmaker[Session]) -> None:
        for seed, state in zip("abcdefg", (1, 2, 3, 4, 5, 6, None), strict=True):
            request_in(factory, seed, state)

        with factory() as session:
            fact = execute(
                session,
                StructuredRequest(StructuredOperation.COUNT_RECORDS, REQUEST_ITEM_TABLE),
                filters=PlanFilters(),
                time_range=None,
            )

        assert fact.value == 5

    def test_a_list_excludes_them(self, factory: sessionmaker[Session]) -> None:
        request_in(factory, "a", 2)
        request_in(factory, "b", 4)
        request_in(factory, "c", 5)

        with factory() as session:
            fact = execute(
                session,
                StructuredRequest(StructuredOperation.LIST_RECORDS, REQUEST_ITEM_TABLE, limit=10),
                filters=PlanFilters(),
                time_range=None,
            )

        assert [row["number"] for row in fact.value] == ["RITM" + "a" * 6]
        assert fact.contributing_count == 1

    def test_asking_for_a_hidden_state_by_name_returns_nothing(
        self, factory: sessionmaker[Session]
    ) -> None:
        request_in(factory, "a", 4)
        request_in(factory, "b", 5)

        with factory() as session:
            fact = execute(
                session,
                StructuredRequest(StructuredOperation.COUNT_RECORDS, REQUEST_ITEM_TABLE),
                filters=PlanFilters(states=(4, 5)),
                time_range=None,
            )

        assert fact.value == 0

    def test_a_question_about_closed_requests_means_closed_complete(
        self, factory: sessionmaker[Session]
    ) -> None:
        request_in(factory, "a", 3)
        request_in(factory, "b", 4)

        with factory() as session:
            fact = execute(
                session,
                StructuredRequest(StructuredOperation.COUNT_RECORDS, REQUEST_ITEM_TABLE),
                filters=PlanFilters(states=(3, 4)),
                time_range=None,
            )

        assert fact.value == 1


class TestSearchNeverRanksThem:
    def sql(self) -> str:
        return " AND ".join(
            str(clause.compile(compile_kwargs={"literal_binds": True}))
            for clause in visibility_predicates()
        )

    def test_the_retrieval_clause_spares_every_other_table(self) -> None:
        sql = self.sql()

        assert "source_table != 'sc_req_item'" in sql

    def test_the_state_is_the_mirrors_not_the_indexed_copys(self) -> None:
        """A document's own ``state`` metadata is a copy that can lag the mirror."""
        sql = self.sql()

        assert "EXISTS" in sql and "sc_req_item.state IN (4, 5)" in sql
        assert "sc_req_item.sys_id = search_documents.source_identity" in sql
        assert "metadata" not in sql  # the index's copy is never believed over the mirror

    def test_it_is_applied_by_the_retrieval_statement(self) -> None:
        import inspect

        from app.services.search import retrieval

        source = inspect.getsource(retrieval)
        assert "visibility_predicates()" in source
