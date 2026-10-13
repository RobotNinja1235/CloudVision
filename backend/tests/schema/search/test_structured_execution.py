"""Execution properties that only PostgreSQL can prove.

Ordering, pagination and the clock each dataset is read by are claims about
SQL, not about Python, so these run against the real database with real row
counts. The failures they pin were all invisible in a passing unit test: a
listing that silently repeats a row, an answer that needs the vector index to
return a number, a "created" axis reading a column nobody checked.
"""

from __future__ import annotations

from datetime import timedelta

import pytest
from sqlalchemy.orm import Session

from app.models.servicenow import Incident, RequestItem
from app.services.assistant.plans import (
    MAX_RESULT_LIMIT,
    NameMatch,
    NameMode,
    PlanFilters,
    StructuredOperation,
    StructuredRequest,
    TimeAxis,
    TimeRange,
)
from app.services.assistant.structured_queries import default_axis, execute
from tests.schema.search.conftest import NOW

pytestmark = pytest.mark.integration


def _list(table: str, *, offset: int, limit: int = 10) -> StructuredRequest:
    return StructuredRequest(
        operation=StructuredOperation.LIST_RECORDS, table=table, limit=limit, offset=offset
    )


class TestSearchByName:
    """ "שמתחילות ב", "שנגמרות ב", "שמכילות": the name is compared as written, not as a pattern."""

    NAMES = (
        "החלפת צומת A",
        "החלפת צומת B",
        "ביצוע החלפת צומת",
        "Redis timeout",
        "redis TIMEOUT",
        "100% done",
        "a_b",
        "a.b",
        None,
    )

    @pytest.fixture
    def named(self, db: Session) -> None:
        for index, name in enumerate(self.NAMES):
            db.add(
                Incident(
                    sys_id=f"{index:032d}",
                    number=f"INC{index:07d}",
                    short_description=name,
                    sys_updated_on=NOW,
                    sys_created_on=NOW,
                    opened_at=NOW,
                    state=2,
                )
            )
        db.commit()

    def _names(self, db: Session, *matches: NameMatch) -> set[str | None]:
        fact = execute(
            db,
            StructuredRequest(
                operation=StructuredOperation.LIST_RECORDS, table="incident", limit=MAX_RESULT_LIMIT
            ),
            filters=PlanFilters(names=matches),
            time_range=None,
        )
        return {row["short_description"] for row in fact.value}

    def test_starts_with(self, db: Session, named: None) -> None:
        assert self._names(db, NameMatch(NameMode.STARTS, "החלפת צומת")) == {
            "החלפת צומת A",
            "החלפת צומת B",
        }

    def test_ends_with(self, db: Session, named: None) -> None:
        assert self._names(db, NameMatch(NameMode.ENDS, "החלפת צומת")) == {"ביצוע החלפת צומת"}

    def test_contains(self, db: Session, named: None) -> None:
        assert self._names(db, NameMatch(NameMode.CONTAINS, "החלפת צומת")) == {
            "החלפת צומת A",
            "החלפת צומת B",
            "ביצוע החלפת צומת",
        }

    def test_case_does_not_matter(self, db: Session, named: None) -> None:
        assert self._names(db, NameMatch(NameMode.CONTAINS, "REDIS")) == {
            "Redis timeout",
            "redis TIMEOUT",
        }

    def test_is_exactly(self, db: Session, named: None) -> None:
        assert self._names(db, NameMatch(NameMode.EQUALS, "REDIS timeout")) == {
            "Redis timeout",
            "redis TIMEOUT",
        }
        assert self._names(db, NameMatch(NameMode.EQUALS, "Redis")) == set()

    def test_not_containing_keeps_a_record_with_no_name(self, db: Session, named: None) -> None:
        kept = self._names(db, NameMatch(NameMode.CONTAINS, "החלפת צומת", negate=True))
        assert kept == {"Redis timeout", "redis TIMEOUT", "100% done", "a_b", "a.b", None}

    def test_two_phrases_are_both_required(self, db: Session, named: None) -> None:
        assert self._names(
            db,
            NameMatch(NameMode.STARTS, "החלפת צומת"),
            NameMatch(NameMode.ENDS, "B"),
        ) == {"החלפת צומת B"}

    def test_a_percent_sign_is_a_character_and_not_a_wildcard(
        self, db: Session, named: None
    ) -> None:
        assert self._names(db, NameMatch(NameMode.CONTAINS, "100%")) == {"100% done"}
        assert self._names(db, NameMatch(NameMode.CONTAINS, "%")) == {"100% done"}

    def test_an_underscore_is_a_character_and_not_a_wildcard(
        self, db: Session, named: None
    ) -> None:
        assert self._names(db, NameMatch(NameMode.CONTAINS, "a_b")) == {"a_b"}

    def test_the_count_agrees_with_the_listing(self, db: Session, named: None) -> None:
        counted = execute(
            db,
            StructuredRequest(operation=StructuredOperation.COUNT_RECORDS, table="incident"),
            filters=PlanFilters(names=(NameMatch(NameMode.CONTAINS, "החלפת צומת"),)),
            time_range=None,
        )
        assert counted.value == 3

    def test_every_table_has_a_name_to_search(self, db: Session) -> None:
        for table in ("change_request", "incident", "problem", "sc_req_item"):
            fact = execute(
                db,
                StructuredRequest(operation=StructuredOperation.COUNT_RECORDS, table=table),
                filters=PlanFilters(names=(NameMatch(NameMode.CONTAINS, "x"),)),
                time_range=None,
            )
            assert fact.value == 0, table


class TestPaginationIsStable:
    """A timestamp is not a total order, and pagination needs one.

    Three incidents on the deployment share an ``opened_at`` to the second.
    With ties, PostgreSQL may return them in any order per query, so page two
    can repeat a row page one showed and omit one it did not - a list that is
    neither complete nor free of duplicates, and nothing about it looks wrong.
    """

    TIED = 300

    @pytest.fixture
    def tied_incidents(self, db: Session) -> int:
        """Hundreds of rows sharing one timestamp, which is the hard case."""
        for index in range(self.TIED):
            db.add(
                Incident(
                    sys_id=f"{index:032d}",
                    number=f"INC{index:07d}",
                    short_description=f"tied {index}",
                    sys_updated_on=NOW,
                    sys_created_on=NOW,
                    opened_at=NOW,
                    state=2,
                )
            )
        db.commit()
        return self.TIED

    def _page(self, db: Session, offset: int) -> list[str]:
        fact = execute(
            db,
            _list("incident", offset=offset),
            filters=PlanFilters(),
            time_range=None,
        )
        return [row["number"] for row in fact.value]

    def test_consecutive_pages_do_not_overlap(self, db: Session, tied_incidents: int) -> None:
        first, second = self._page(db, 0), self._page(db, 10)

        assert len(first) == 10
        assert set(first).isdisjoint(second), "a row appeared on two pages"

    def test_walking_every_page_visits_each_record_once(
        self, db: Session, tied_incidents: int
    ) -> None:
        seen: list[str] = []
        for offset in range(0, tied_incidents, 10):
            seen.extend(self._page(db, offset))

        assert len(seen) == tied_incidents, "pages did not cover the population"
        assert len(set(seen)) == tied_incidents, "a record was listed twice"

    def test_the_same_page_twice_is_the_same_page(self, db: Session, tied_incidents: int) -> None:
        """Without a tiebreaker the engine is free to reorder between queries."""
        assert self._page(db, 20) == self._page(db, 20)


class TestNullTimestampsDoNotDisplaceDatedRows:
    def test_a_row_with_no_date_sorts_after_dated_ones(self, db: Session) -> None:
        """ "The latest ten" must not be ten rows that have no date at all."""
        for index in range(5):
            db.add(
                Incident(
                    sys_id=f"d{index:031d}",
                    number=f"INC900{index:04d}",
                    short_description="dated",
                    sys_updated_on=NOW,
                    sys_created_on=NOW,
                    opened_at=NOW - timedelta(days=index),
                    state=2,
                )
            )
        for index in range(5):
            db.add(
                Incident(
                    sys_id=f"n{index:031d}",
                    number=f"INC800{index:04d}",
                    short_description="undated",
                    sys_updated_on=NOW,
                    sys_created_on=NOW,
                    opened_at=None,
                    state=2,
                )
            )
        db.commit()

        # Ten rows is under the full-list threshold, so every one comes back.
        # What is under test is the *order* they come back in.
        fact = execute(db, _list("incident", offset=0), filters=PlanFilters(), time_range=None)
        numbers = [row["number"] for row in fact.value]

        assert len(numbers) == 10
        assert all(number.startswith("INC900") for number in numbers[:5]), (
            "an undated row displaced a dated one from the front of the list"
        )
        assert all(number.startswith("INC800") for number in numbers[5:])


class TestTheRequestClock:
    """``opened_at`` is the canonical "created" axis for a request.

    Both columns exist and are identical on every one of the twenty-one rows
    this deployment holds, so no query can tell them apart today. That is
    exactly why the choice needs a test: it is deliberate, it is the same field
    Incident and Problem are read by, and it must not drift by accident.
    """

    @pytest.fixture
    def divergent(self, db: Session) -> None:
        """A request whose two timestamps differ, which the real data never has."""
        db.add(
            RequestItem(
                sys_id="q" * 32,
                number="RITM0099999",
                short_description="divergent",
                sys_updated_on=NOW,
                # A year apart, so a window can only match one of them.
                sys_created_on=NOW - timedelta(days=365),
                opened_at=NOW,
                state=1,
            )
        )
        db.commit()

    def test_created_reads_the_opened_column(self, db: Session, divergent: None) -> None:
        window = TimeRange(
            NOW - timedelta(days=1), NOW + timedelta(days=1), TimeAxis.CREATED, label="now"
        )
        fact = execute(
            db,
            StructuredRequest(operation=StructuredOperation.COUNT_RECORDS, table="sc_req_item"),
            filters=PlanFilters(),
            time_range=window,
        )

        assert fact.value == 1, "the created axis did not follow opened_at"

    def test_the_row_creation_stamp_is_not_the_created_axis(
        self, db: Session, divergent: None
    ) -> None:
        """A window around ``sys_created_on`` alone must not match."""
        window = TimeRange(
            NOW - timedelta(days=366),
            NOW - timedelta(days=364),
            TimeAxis.CREATED,
            label="a year ago",
        )
        fact = execute(
            db,
            StructuredRequest(operation=StructuredOperation.COUNT_RECORDS, table="sc_req_item"),
            filters=PlanFilters(),
            time_range=window,
        )

        assert fact.value == 0

    def test_requests_share_the_ticket_clock(self) -> None:
        assert default_axis("sc_req_item") is TimeAxis.CREATED
        assert default_axis("incident") is TimeAxis.CREATED


class TestBoundedMaterialisation:
    @pytest.mark.parametrize("total", [0, 1, 30, 31, 300])
    def test_no_listing_ever_returns_more_than_the_page(self, db: Session, total: int) -> None:
        """A listing is one page of ten however large the population is, and the total is
        the real one. An unbounded listing is an unbounded prompt, and the reader pages."""
        for index in range(total):
            db.add(
                Incident(
                    sys_id=f"{index:032d}",
                    number=f"INC{index:07d}",
                    short_description="x",
                    sys_updated_on=NOW,
                    sys_created_on=NOW,
                    opened_at=NOW,
                    state=2,
                )
            )
        db.commit()

        fact = execute(db, _list("incident", offset=0), filters=PlanFilters(), time_range=None)

        assert fact.contributing_count == total, "the total must be the real one"
        assert len(fact.value) <= MAX_RESULT_LIMIT
        assert len(fact.value) == min(total, 10)
