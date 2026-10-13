"""The ordering the whole synchronisation rests on, tested without a database.

``sys_updated_on`` has one-second resolution and is not unique. Everything in
this module exists because of that one fact: a bulk update, a workflow or an
integration stamps many rows with the same second, and a cursor that remembers
only the second cannot say which of them were processed.

The comparator, the two query shapes and the round trip through ServiceNow's
wire format are pure functions, so they are tested as pure functions. A bug in
any of them is a skipped record, and a skipped record is invisible: the mirror
looks healthy, the counts look ordinary, and the row is simply never there.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest

from app.services.servicenow.conversion import parse_servicenow_datetime
from app.services.servicenow.importer import format_servicenow_timestamp
from app.services.sync.cursor import (
    SyncCursor,
    build_boundary_query,
    build_first_query,
    build_forward_query,
    build_single_query,
    closed_through,
    cursor_of,
)

FIELD = "sys_updated_on"
T = datetime(2026, 8, 19, 12, 30, 0, tzinfo=UTC)
LATER = T + timedelta(seconds=1)
SYNC_TO = datetime(2026, 8, 19, 13, 0, 0, tzinfo=UTC)

A = "a" * 32
B = "b" * 32
C = "c" * 32


class TestTheComparator:
    def test_a_later_second_comes_after(self) -> None:
        assert SyncCursor(T, B).precedes(LATER, A) is True

    def test_an_earlier_second_does_not(self) -> None:
        assert SyncCursor(LATER, A).precedes(T, C) is False

    def test_the_same_second_is_decided_by_the_identifier(self) -> None:
        """The whole reason the tie-breaker exists."""
        assert SyncCursor(T, B).precedes(T, C) is True
        assert SyncCursor(T, B).precedes(T, A) is False

    def test_a_row_never_precedes_itself(self) -> None:
        """Idempotency at the boundary: re-reading the cursor row is a no-op."""
        assert SyncCursor(T, B).precedes(T, B) is False

    def test_a_second_without_an_identifier_is_wholly_unprocessed(self) -> None:
        """What a migrated pre-15.7 watermark means.

        The second is a boundary, not a row. Every row in it is still owed, so
        every one of them comes after the cursor.
        """
        boundary = SyncCursor(T, None)

        assert boundary.precedes(T, A) is True
        assert boundary.precedes(T, C) is True
        assert boundary.precedes(T - timedelta(seconds=1), C) is False

    def test_a_naive_timestamp_is_refused(self) -> None:
        """An unzoned instant cannot be ordered against a zoned one."""
        with pytest.raises(ValueError, match="timezone-aware"):
            SyncCursor(datetime(2026, 8, 19, 12, 30), A)


class TestAdvancing:
    def test_it_moves_to_a_later_row(self) -> None:
        assert SyncCursor(T, A).advanced_to(T, B) == SyncCursor(T, B)

    def test_it_refuses_to_move_backwards(self) -> None:
        """A retry carrying an older row must not undo committed ground."""
        assert SyncCursor(LATER, A).advanced_to(T, C) == SyncCursor(LATER, A)

    def test_it_refuses_to_move_sideways(self) -> None:
        assert SyncCursor(T, B).advanced_to(T, A) == SyncCursor(T, B)

    def test_a_boundary_becomes_exact(self) -> None:
        assert SyncCursor(T, None).advanced_to(T, A) == SyncCursor(T, A)


class TestTheQueries:
    def test_the_boundary_query_drains_one_second(self) -> None:
        query = build_boundary_query(FIELD, SyncCursor(T, B))

        assert query == f"sys_updated_on=2026-08-19 12:30:00^sys_id>{B}^ORDERBYsys_id"

    def test_the_forward_query_moves_strictly_past(self) -> None:
        query = build_forward_query(FIELD, SyncCursor(T, B), SYNC_TO, inclusive=False)

        assert query == (
            "sys_updated_on>2026-08-19 12:30:00"
            "^sys_updated_on<=2026-08-19 13:00:00"
            "^ORDERBYsys_updated_on^ORDERBYsys_id"
        )

    def test_an_inexact_cursor_includes_its_own_second(self) -> None:
        """The migrated shape: the second has not been drained, so re-read it."""
        query = build_forward_query(FIELD, SyncCursor(T, None), SYNC_TO, inclusive=True)

        assert query.startswith("sys_updated_on>=2026-08-19 12:30:00")

    def test_every_query_is_ordered(self) -> None:
        """Unordered paging is not paging; it is sampling."""
        for query in (
            build_boundary_query(FIELD, SyncCursor(T, B)),
            build_forward_query(FIELD, SyncCursor(T, B), SYNC_TO, inclusive=False),
        ):
            assert "ORDERBY" in query

    def test_the_forward_query_is_bounded_above(self) -> None:
        """One coherent moment of the source, not a smear across the run."""
        query = build_forward_query(FIELD, SyncCursor(T, B), SYNC_TO, inclusive=False)

        assert "^sys_updated_on<=2026-08-19 13:00:00^" in query

    def test_a_boundary_query_needs_an_exact_cursor(self) -> None:
        with pytest.raises(ValueError):
            build_boundary_query(FIELD, SyncCursor(T, None))

    def test_the_two_halves_are_written_as_one_query_with_a_new_query_separator(self) -> None:
        query = build_single_query(FIELD, SyncCursor(T, B), SYNC_TO)

        assert query == (
            "sys_updated_on>2026-08-19 12:30:00^sys_updated_on<=2026-08-19 13:00:00"
            f"^NQsys_updated_on=2026-08-19 12:30:00^sys_id>{B}^sys_updated_on<=2026-08-19 13:00:00"
            "^ORDERBYsys_updated_on^ORDERBYsys_id"
        )

    def test_the_upper_bound_is_on_both_branches(self) -> None:
        """``^NQ`` starts a new query: a bound written once would not bind the other branch."""
        first, second = build_single_query(FIELD, SyncCursor(T, B), SYNC_TO).split("^NQ")

        assert "sys_updated_on<=2026-08-19 13:00:00" in first
        assert "sys_updated_on<=2026-08-19 13:00:00" in second

    def test_a_scope_is_on_both_branches(self) -> None:
        scope = "table_nameINchange_request,ZZ_YYchange_request"

        first, second = build_single_query(FIELD, SyncCursor(T, B), SYNC_TO, scope=scope).split(
            "^NQ"
        )

        assert f"^{scope}" in first and f"^{scope}" in second

    def test_the_order_is_one_total_order_at_the_end(self) -> None:
        query = build_single_query(FIELD, SyncCursor(T, B), SYNC_TO)

        assert query.endswith("^ORDERBYsys_updated_on^ORDERBYsys_id")
        assert query.count("ORDERBY") == 2  # not once per branch

    def test_a_cursor_that_names_only_a_second_needs_one_branch_and_no_separator(self) -> None:
        query = build_single_query(FIELD, SyncCursor(T, None), SYNC_TO, scope="x=1")

        assert query == (
            "sys_updated_on>=2026-08-19 12:30:00^sys_updated_on<=2026-08-19 13:00:00"
            "^x=1^ORDERBYsys_updated_on^ORDERBYsys_id"
        )

    def test_there_is_no_or_in_it_only_the_separator(self) -> None:
        query = build_single_query(FIELD, SyncCursor(T, B), SYNC_TO)

        assert "^OR" not in query.replace("^ORDERBY", "")
        assert query.count("^NQ") == 1


class TestTheWireRoundTrip:
    def test_a_timestamp_survives_the_journey(self) -> None:
        """wire -> internal -> query must mean the same instant throughout."""
        wire = "2026-08-19 12:30:00"

        internal = parse_servicenow_datetime(wire)
        back = format_servicenow_timestamp(internal)

        assert internal == T
        assert back == wire

    def test_the_wire_form_is_read_as_utc(self) -> None:
        """The verified contract: raw values are UTC, whatever the session zone.

        Reading them as local time would move the boundary by the offset and
        skip or replay hours of history at every deployment in a zone that is
        not UTC.
        """
        assert parse_servicenow_datetime("2026-08-19 12:30:00").tzinfo is UTC

    def test_a_zoned_boundary_is_converted_before_formatting(self) -> None:
        """A cursor in another zone still asks about the same instant."""
        elsewhere = T.astimezone(tz=None).astimezone()

        assert format_servicenow_timestamp(elsewhere) == "2026-08-19 12:30:00"

    def test_a_naive_boundary_is_refused(self) -> None:
        with pytest.raises(ValueError, match="timezone-aware"):
            format_servicenow_timestamp(datetime(2026, 8, 19, 12, 30))

    def test_the_query_carries_second_precision(self) -> None:
        """No rounding: a truncated boundary re-reads or skips a whole second."""
        query = build_forward_query(FIELD, SyncCursor(T, B), SYNC_TO, inclusive=False)

        assert "12:30:00" in query
        assert "13:00:00" in query


class TestReadingARow:
    def test_it_takes_the_position_from_the_row(self) -> None:
        record = {"sys_id": A, "sys_updated_on": "2026-08-19 12:30:00"}

        assert cursor_of(record, FIELD) == (T, A)

    def test_a_row_with_no_identifier_is_refused(self) -> None:
        """A row that cannot be ordered cannot be a boundary."""
        with pytest.raises(ValueError, match="sys_id"):
            cursor_of({"sys_updated_on": "2026-08-19 12:30:00"}, FIELD)

    def test_a_row_with_no_timestamp_is_refused(self) -> None:
        with pytest.raises(ValueError, match=FIELD):
            cursor_of({"sys_id": A}, FIELD)

    def test_a_malformed_timestamp_is_refused(self) -> None:
        with pytest.raises(ValueError):
            cursor_of({"sys_id": A, "sys_updated_on": "yesterday"}, FIELD)


class TestADisplayValuePage:
    """`change_request` is read with ``sysparm_display_value=all``.

    Every field then arrives as a mapping, and the cursor is taken from the
    page before conversion flattens it. This is the shape the incremental path
    has got wrong before - see `tests/schema/test_change_source_fidelity.py`,
    which exists because a previous version of that path treated a
    display-value page as a raw one and stored 32-character identities in the
    team dimension of every dashboard.
    """

    @staticmethod
    def field(value: str, label: str) -> dict[str, str]:
        return {"value": value, "display_value": label}

    def test_the_position_comes_from_the_raw_side(self) -> None:
        record = {
            "sys_id": self.field(A, A),
            # The display side is the same instant rendered UTC-7 - the shape
            # that makes reading the wrong half a silent seven-hour skip.
            "sys_updated_on": self.field("2026-08-19 12:30:00", "2026-08-19 05:30:00"),
        }

        assert cursor_of(record, FIELD) == (T, A)

    def test_a_raw_page_still_works(self) -> None:
        """The other three mirrors are fetched raw; one function serves both."""
        record = {"sys_id": A, "sys_updated_on": "2026-08-19 12:30:00"}

        assert cursor_of(record, FIELD) == (T, A)

    def test_an_empty_display_value_field_is_refused(self) -> None:
        with pytest.raises(ValueError, match="sys_id"):
            cursor_of({"sys_id": {"display_value": "nothing"}}, FIELD)


class TestTheCursorIsAValueNotAReference:
    def test_a_deleted_row_still_makes_a_usable_boundary(self) -> None:
        """The record named by a cursor can vanish from ServiceNow.

        Nothing looks it up. The next query asks for rows after a timestamp and
        an id, and a boundary made of values does not care whether anything
        still sits on it.
        """
        cursor = SyncCursor(T, B)

        query = build_boundary_query(FIELD, cursor)

        assert B in query
        assert cursor.precedes(T, C) is True
        assert cursor.precedes(LATER, A) is True


class TestSealingAnOpenSecond:
    """CV-15.7-CP-001, as the two pure functions that decide it."""

    RUN_AT = datetime(2026, 8, 19, 12, 5, 0, 400000, tzinfo=UTC)

    def test_the_second_the_run_ends_inside_is_open(self) -> None:
        # 12:05:00 is still being written to at 12:05:00.4, so the newest
        # second anyone may claim is 12:04:58 - one for the source's own
        # resolution, one for the clock skew allowance.
        assert closed_through(self.RUN_AT, timedelta(seconds=1)) == datetime(
            2026, 8, 19, 12, 4, 58, tzinfo=UTC
        )

    def test_no_allowance_still_leaves_the_current_second_open(self) -> None:
        assert closed_through(self.RUN_AT, timedelta(0)) == datetime(
            2026, 8, 19, 12, 4, 59, tzinfo=UTC
        )

    def test_a_negative_allowance_is_refused(self) -> None:
        # It would seal the future.
        with pytest.raises(ValueError, match="must not be negative"):
            closed_through(self.RUN_AT, timedelta(seconds=-1))

    def test_a_cursor_in_an_open_second_loses_its_tie_breaker(self) -> None:
        open_second = datetime(2026, 8, 19, 12, 5, 0, tzinfo=UTC)
        sealed = SyncCursor(open_second, A).sealed_below(
            closed_through(self.RUN_AT, timedelta(seconds=1))
        )

        assert sealed == SyncCursor(open_second, None)
        assert sealed.is_exact is False

    def test_a_cursor_in_a_closed_second_keeps_it(self) -> None:
        closed = datetime(2026, 8, 19, 12, 4, 0, tzinfo=UTC)
        cursor = SyncCursor(closed, A)

        assert cursor.sealed_below(closed_through(self.RUN_AT, timedelta(seconds=1))) is cursor

    def test_an_already_inexact_cursor_is_unchanged(self) -> None:
        boundary = SyncCursor(datetime(2026, 8, 19, 12, 5, 0, tzinfo=UTC), None)

        assert boundary.sealed_below(datetime(2026, 8, 19, 12, 4, 58, tzinfo=UTC)) is boundary

    def test_the_sealed_boundary_still_reads_its_whole_second(self) -> None:
        """Which is the point: `>=`, not `>`, and no id narrowing."""
        open_second = datetime(2026, 8, 19, 12, 5, 0, tzinfo=UTC)
        sealed = SyncCursor(open_second, A).sealed_below(
            closed_through(self.RUN_AT, timedelta(seconds=1))
        )

        query = build_first_query(FIELD, sealed, SYNC_TO)

        assert query.startswith("sys_updated_on>=2026-08-19 12:05:00")
        assert "sys_id>" not in query
