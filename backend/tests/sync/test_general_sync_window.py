"""The window of the general sync, and how a table is read out of it page by page.

The first sync reads what was *created* in the last twelve months. These tests pin the window and
the requests as text, the way the transport judges them, and the paging against scripted answers: a
page that comes back short is not the end (row-level access rules drop rows after the query), the
keyset is the position of the last row, and a read that does not move or does not end is an error
and never a loop. Nothing here needs a database or an instance.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import Any

import pytest

from app.services.servicenow import request_rules
from app.services.servicenow.client import RecordsPage
from app.services.sync.cursor import SyncCursor
from app.services.sync.general_sync.window import (
    GENERAL_DATE_FIELD,
    GeneralWindow,
    WindowReadError,
    page_query,
    read_pages,
    subtract_months,
)

ANCHOR = datetime(2026, 11, 10, 12, 0, 0, tzinfo=UTC)
WINDOW = GeneralWindow.at(ANCHOR, 12)


def url_of(query: str) -> str:
    return (
        "https://example.invalid/api/now/table/incident?sysparm_query="
        f"{query.replace(' ', '%20')}&sysparm_fields=sys_id,sys_created_on&sysparm_limit=1000"
    )


def record(seed: str, created: str) -> dict[str, Any]:
    return {"sys_id": seed * 32, "sys_created_on": created}


class TestTheWindow:
    @pytest.mark.parametrize(
        ("moment", "months", "expected"),
        [
            (
                datetime(2026, 11, 10, 12, 0, tzinfo=UTC),
                12,
                datetime(2025, 11, 10, 12, 0, tzinfo=UTC),
            ),
            (
                datetime(2026, 11, 10, 12, 0, tzinfo=UTC),
                1,
                datetime(2026, 10, 10, 12, 0, tzinfo=UTC),
            ),
            (
                datetime(2026, 1, 15, 8, 30, tzinfo=UTC),
                2,
                datetime(2025, 11, 15, 8, 30, tzinfo=UTC),
            ),
            # A day the month lacks is its last day.
            (datetime(2026, 3, 31, 0, 0, tzinfo=UTC), 1, datetime(2026, 2, 28, 0, 0, tzinfo=UTC)),
            (datetime(2024, 2, 29, 9, 0, tzinfo=UTC), 12, datetime(2023, 2, 28, 9, 0, tzinfo=UTC)),
            (datetime(2024, 2, 29, 9, 0, tzinfo=UTC), 24, datetime(2022, 2, 28, 9, 0, tzinfo=UTC)),
            (
                datetime(2026, 12, 31, 23, 59, 59, tzinfo=UTC),
                6,
                datetime(2026, 6, 30, 23, 59, 59, tzinfo=UTC),
            ),
        ],
    )
    def test_months_are_calendar_months(
        self, moment: datetime, months: int, expected: datetime
    ) -> None:
        assert subtract_months(moment, months) == expected

    def test_a_window_reaches_back_at_least_a_month(self) -> None:
        with pytest.raises(ValueError):
            subtract_months(ANCHOR, 0)

    def test_the_anchor_is_whole_seconds_in_utc_and_the_lower_end_follows_it(self) -> None:
        window = GeneralWindow.at(
            datetime(2026, 11, 10, 14, 0, 7, 912345, tzinfo=timezone_of(hours=2)), 12
        )

        assert window.anchor == datetime(2026, 11, 10, 12, 0, 7, tzinfo=UTC)
        assert window.lower == datetime(2025, 11, 10, 12, 0, 7, tzinfo=UTC)
        assert window.months == 12

    def test_a_moment_without_a_zone_is_refused(self) -> None:
        with pytest.raises(ValueError):
            GeneralWindow.at(datetime(2026, 11, 10, 12, 0), 12)


def timezone_of(*, hours: int):  # type: ignore[no-untyped-def]
    from datetime import timezone

    return timezone(timedelta(hours=hours))


class TestThePageQuery:
    def test_the_first_page_is_one_branch_with_both_ends_of_the_window(self) -> None:
        query = page_query(WINDOW, None)

        assert query == (
            "sys_created_on>=2025-11-10 12:00:00^sys_created_on<=2026-11-10 12:00:00"
            "^ORDERBYsys_created_on^ORDERBYsys_id"
        )
        assert request_rules.violations(url_of(query)) == []

    def test_the_scope_of_a_table_is_on_the_first_page(self) -> None:
        query = page_query(WINDOW, None, scope="name=incident^element=comments")

        assert "^name=incident^element=comments^" in query + "^"
        assert request_rules.violations(url_of(query)) == []

    def test_a_next_page_continues_after_the_last_row_and_still_names_the_window(self) -> None:
        cursor = SyncCursor(datetime(2026, 3, 1, 9, 30, 5, tzinfo=UTC), "a" * 32)

        query = page_query(WINDOW, cursor, scope="name=incident")

        first, second = query.split("^NQ")
        assert first.startswith("sys_created_on>2026-03-01 09:30:05^sys_created_on<=")
        assert second.startswith("sys_created_on=2026-03-01 09:30:05^sys_id>" + "a" * 32)
        for branch in (first, second):
            parts = branch.split("^")
            # The window's two ends and the table's own condition are written on every branch.
            assert "sys_created_on<=2026-11-10 12:00:00" in parts
            assert "sys_created_on>=2025-11-10 12:00:00" in parts
            assert "name=incident" in parts
        assert request_rules.violations(url_of(query)) == []

    def test_a_reference_table_is_read_whole_with_no_lower_end(self) -> None:
        first = page_query(WINDOW, None, windowed=False)
        later = page_query(
            WINDOW, SyncCursor(datetime(2020, 1, 1, tzinfo=UTC), "b" * 32), windowed=False
        )

        assert first == "sys_created_on<=2026-11-10 12:00:00^ORDERBYsys_created_on^ORDERBYsys_id"
        assert ">=2025" not in later
        for query in (first, later):
            assert request_rules.violations(url_of(query)) == []

    def test_the_clock_is_the_creation_time_never_the_update_time(self) -> None:
        for cursor in (None, SyncCursor(datetime(2026, 1, 1, tzinfo=UTC), "c" * 32)):
            assert "sys_updated_on" not in page_query(WINDOW, cursor)
        assert GENERAL_DATE_FIELD == "sys_created_on"


class Script:
    """A client that answers with scripted pages and remembers what it was asked."""

    def __init__(self, pages: list[RecordsPage]) -> None:
        self.pages = list(pages)
        self.queries: list[str] = []

    def get_records_envelope(self, table: str, **kwargs: Any) -> RecordsPage:
        self.queries.append(kwargs["query"])
        if not self.pages:
            raise AssertionError("one request more than the script holds")
        return self.pages.pop(0)


def walk(client: Script, **overrides: Any) -> list[Any]:
    kwargs: dict[str, Any] = {
        "table": "incident",
        "fields": ["sys_id", "sys_created_on"],
        "display_value": False,
        "window": WINDOW,
        "page_limit": 3,
    }
    return list(read_pages(client, **{**kwargs, **overrides}))  # type: ignore[arg-type]


class TestThePages:
    def test_the_count_that_says_nothing_is_left_ends_the_read_without_another_request(
        self,
    ) -> None:
        client = Script([RecordsPage(rows=[record("a", "2026-01-01 00:00:00")], total=1)])

        pages = walk(client)

        assert len(pages) == 1 and len(client.queries) == 1
        assert pages[0].remaining == 0

    def test_a_short_page_with_more_waiting_is_not_the_end(self) -> None:
        """Row-level access rules drop rows after the query: a page can come back short."""
        client = Script(
            [
                RecordsPage(
                    rows=[record("a", "2026-01-01 00:00:01"), record("b", "2026-01-01 00:00:02")],
                    total=5,
                ),
                RecordsPage(
                    rows=[record("c", "2026-01-01 00:00:03"), record("d", "2026-01-01 00:00:04")],
                    total=3,
                ),
                RecordsPage(rows=[record("e", "2026-01-01 00:00:05")], total=1),
            ]
        )

        pages = walk(client)

        assert [len(page.rows) for page in pages] == [2, 2, 1]
        assert len(client.queries) == 3
        # Each request after the first continues after the last row of the page before.
        assert "^NQ" not in client.queries[0]
        assert "sys_id>" + "b" * 32 in client.queries[1]
        assert "sys_id>" + "d" * 32 in client.queries[2]
        for query in client.queries:
            assert request_rules.violations(url_of(query)) == []

    def test_an_instance_that_sends_no_count_is_read_until_an_empty_page(self) -> None:
        client = Script(
            [
                RecordsPage(rows=[record("a", "2026-01-01 00:00:01")], total=None),
                RecordsPage(rows=[record("b", "2026-01-01 00:00:02")], total=None),
                RecordsPage(rows=[], total=None),
            ]
        )

        pages = walk(client)

        assert [len(page.rows) for page in pages] == [1, 1, 0]
        assert pages[0].remaining is None

    def test_an_empty_window_is_one_request(self) -> None:
        client = Script([RecordsPage(rows=[], total=0)])

        pages = walk(client)

        assert len(pages) == 1 and pages[0].rows == [] and pages[0].position is None

    def test_a_page_reports_where_its_last_row_is(self) -> None:
        client = Script(
            [
                RecordsPage(
                    rows=[record("a", "2026-01-01 00:00:01"), record("b", "2026-01-01 00:00:02")],
                    total=2,
                )
            ]
        )

        [page] = walk(client)

        assert page.position == SyncCursor(datetime(2026, 1, 1, 0, 0, 2, tzinfo=UTC), "b" * 32)

    def test_a_row_may_arrive_in_the_display_shape(self) -> None:
        shaped = {
            "sys_id": {"value": "a" * 32, "display_value": "x"},
            "sys_created_on": {"value": "2026-01-01 00:00:01", "display_value": "01/01/2026"},
        }
        client = Script([RecordsPage(rows=[shaped], total=1)])

        [page] = walk(client, display_value="all")

        assert page.position == SyncCursor(datetime(2026, 1, 1, 0, 0, 1, tzinfo=UTC), "a" * 32)

    def test_a_read_goes_on_from_where_it_was_left(self) -> None:
        resume = SyncCursor(datetime(2026, 2, 1, 10, 0, 0, tzinfo=UTC), "f" * 32)
        client = Script([RecordsPage(rows=[record("g", "2026-02-01 10:00:05")], total=1)])

        walk(client, resume=resume)

        assert (
            client.queries[0]
            .split("^NQ")[1]
            .startswith("sys_created_on=2026-02-01 10:00:00^sys_id>" + "f" * 32)
        )

    def test_it_waits_between_two_requests_and_not_after_the_last(self) -> None:
        waited: list[float] = []
        client = Script(
            [
                RecordsPage(rows=[record("a", "2026-01-01 00:00:01")], total=3),
                RecordsPage(rows=[record("b", "2026-01-01 00:00:02")], total=2),
                RecordsPage(rows=[record("c", "2026-01-01 00:00:03")], total=1),
            ]
        )

        walk(client, pause_seconds=1.5, sleep=waited.append)

        assert waited == [1.5, 1.5]

    def test_a_page_that_does_not_come_after_the_last_is_an_error_not_a_loop(self) -> None:
        """The instance ignored the position and answered the same rows."""
        same = [record("a", "2026-01-01 00:00:01"), record("b", "2026-01-01 00:00:02")]
        client = Script(
            [RecordsPage(rows=list(same), total=9), RecordsPage(rows=list(same), total=9)]
        )

        with pytest.raises(WindowReadError, match="does not come after"):
            walk(client)

        assert len(client.queries) == 2

    def test_a_read_that_never_ends_is_stopped(self) -> None:
        rows = [
            [record(letter, f"2026-01-01 00:00:0{index}")]
            for index, letter in enumerate("abcd", start=1)
        ]
        client = Script([RecordsPage(rows=page, total=99) for page in rows])

        with pytest.raises(WindowReadError, match="2 pages were read"):
            walk(client, max_pages=2)

        assert len(client.queries) == 2
