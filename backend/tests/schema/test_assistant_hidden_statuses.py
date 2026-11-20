"""The assistant lists no activity without a status or cancelled, and no request in state -5 or 7.

The owner's rule (2026-11-09) is applied where every question about a table is built
(``structured_queries.constraints``), so a count, a breakdown by status, a list and what retrieval
may rank are about the same records: the number in the sentence is the number of rows shown.
"""

from __future__ import annotations

from collections.abc import Iterator
from datetime import UTC, datetime

import pytest
from sqlalchemy import Engine, text
from sqlalchemy.orm import Session, sessionmaker

from app.models.servicenow import (
    CHANGE_TABLE,
    CHANGE_U_STATE_CANCELED,
    CHANGE_U_STATE_CLOSED,
    CHANGE_U_STATE_NEW,
    REQUEST_ITEM_TABLE,
    ChangeRequest,
    RequestItem,
)
from app.services.assistant.plans import (
    GroupDimension,
    PlanFilters,
    StructuredOperation,
    StructuredRequest,
)
from app.services.assistant.structured_queries import execute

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
            connection.execute(text("DELETE FROM change_request"))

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


def activity_in(factory: sessionmaker[Session], seed: str, u_state: int | None) -> None:
    with factory() as session, session.begin():
        session.add(
            ChangeRequest(
                sys_id=seed * 32,
                number=f"CHG{seed * 6}",
                short_description=f"activity {seed}",
                sys_updated_on=MOMENT,
                u_state=u_state,
            )
        )


def ask(
    factory: sessionmaker[Session], table: str, operation: StructuredOperation, **extra: object
):
    request = StructuredRequest(table=table, operation=operation, **extra)  # type: ignore[arg-type]
    with factory() as session:
        return execute(session, request, filters=PlanFilters(), time_range=None)


class TestRequests:
    @pytest.fixture(autouse=True)
    def seeded(self, factory: sessionmaker[Session]) -> None:
        for seed, state in (("a", 1), ("b", 2), ("c", -5), ("d", 7), ("e", 3), ("f", None)):
            request_in(factory, seed, state)

    def test_the_count_leaves_out_minus_five_and_seven(
        self, factory: sessionmaker[Session]
    ) -> None:
        fact = ask(factory, REQUEST_ITEM_TABLE, StructuredOperation.COUNT_RECORDS)

        assert fact.value == 4  # a, b, e and the one with no state

    def test_the_list_shows_exactly_what_was_counted(self, factory: sessionmaker[Session]) -> None:
        fact = ask(factory, REQUEST_ITEM_TABLE, StructuredOperation.LIST_RECORDS, limit=50)

        numbers = {row["number"] for row in fact.representative}  # type: ignore[union-attr]
        assert numbers == {"RITM" + seed * 6 for seed in "abef"}
        assert fact.contributing_count == 4

    def test_the_breakdown_by_status_has_no_group_for_them(
        self, factory: sessionmaker[Session]
    ) -> None:
        fact = ask(
            factory,
            REQUEST_ITEM_TABLE,
            StructuredOperation.GROUP_COUNT,
            group_by=GroupDimension.STATE,
        )

        assert sum(fact.value.values()) == 4  # type: ignore[union-attr]


class TestActivities:
    @pytest.fixture(autouse=True)
    def seeded(self, factory: sessionmaker[Session]) -> None:
        activity_in(factory, "a", CHANGE_U_STATE_NEW)
        activity_in(factory, "b", CHANGE_U_STATE_CLOSED)
        activity_in(factory, "c", CHANGE_U_STATE_CANCELED)
        activity_in(factory, "d", None)

    def test_the_count_leaves_out_no_status_and_cancelled(
        self, factory: sessionmaker[Session]
    ) -> None:
        assert ask(factory, CHANGE_TABLE, StructuredOperation.COUNT_RECORDS).value == 2

    def test_the_list_and_its_total_agree(self, factory: sessionmaker[Session]) -> None:
        fact = ask(factory, CHANGE_TABLE, StructuredOperation.LIST_RECORDS, limit=50)

        numbers = {row["number"] for row in fact.representative}  # type: ignore[union-attr]
        assert numbers == {"CHGaaaaaa", "CHGbbbbbb"}
        assert fact.contributing_count == 2

    def test_the_breakdown_by_status_has_neither(self, factory: sessionmaker[Session]) -> None:
        fact = ask(
            factory,
            CHANGE_TABLE,
            StructuredOperation.GROUP_COUNT,
            group_by=GroupDimension.STATE,
        )

        assert sum(fact.value.values()) == 2  # type: ignore[union-attr]
