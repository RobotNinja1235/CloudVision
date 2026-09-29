"""The coordination board's window query, executed against real PostgreSQL.

The rules worth pinning are properties of the SQL, not of Python: a half-open
overlap, a cancellation rule that must not swallow a NULL lifecycle, a local
week whose boundaries are that zone's midnights across a clock change. A test
that read the statement as text would pass for a query that gets every one of
those wrong.
"""

from __future__ import annotations

from datetime import UTC, date, datetime, timedelta

import pytest
from sqlalchemy import text
from sqlalchemy.orm import Session

from app.models.common import SOURCE_SERVICENOW
from app.models.servicenow import ChangeRequest
from app.models.sync import SyncRun
from app.services.activity_coordination import schedule

pytestmark = pytest.mark.integration

ZONE = "Asia/Jerusalem"
CANCELED = 4
CLOSED = 3

#: Sunday 4 - Saturday 10 October 2026, local. Israel is on UTC+3 until the
#: 25th, so the window runs 2026-10-03T21:00Z .. 2026-10-10T21:00Z.
WEEK = schedule.resolve_window(date(2026, 10, 4), date(2026, 10, 11), ZONE)


def utc(*parts: int) -> datetime:
    return datetime(*parts, tzinfo=UTC)


def change(
    seed: str,
    start: datetime | None,
    end: datetime | None,
    *,
    u_state: int | None = CLOSED,
    team: str | None = "Data",
) -> ChangeRequest:
    return ChangeRequest(
        sys_id=seed * 32,
        number=f"CHG{seed * 7}",
        short_description=f"activity {seed}",
        sys_created_on=utc(2026, 9, 1),
        sys_updated_on=utc(2026, 9, 2),
        u_state=u_state,
        u_type=0,
        assignment_group=team,
        business_service="PostgreSQL",
        start_date=start,
        end_date=end,
        u_duration=timedelta(hours=1),
        db_duration=timedelta(hours=1),
    )


def populate(db: Session, rows: list[ChangeRequest]) -> None:
    db.execute(text("DELETE FROM change_request"))
    db.add_all(rows)
    db.flush()


def numbers(result: schedule.WindowActivities) -> list[str | None]:
    return [item.number for item in result.items]


class TestHalfOpenOverlap:
    def test_an_activity_inside_the_window_is_on_the_board(self, db: Session) -> None:
        populate(db, [change("1", utc(2026, 10, 5, 6), utc(2026, 10, 5, 14))])
        assert numbers(schedule.list_window(db, WEEK, excluded_states={CANCELED})) == ["CHG1111111"]

    def test_one_that_started_before_the_window_and_runs_into_it_is_included(
        self, db: Session
    ) -> None:
        populate(db, [change("1", utc(2026, 10, 1, 6), utc(2026, 10, 5, 14))])
        assert schedule.list_window(db, WEEK, excluded_states=set()).total == 1

    def test_one_spanning_the_whole_window_is_included(self, db: Session) -> None:
        populate(db, [change("1", utc(2026, 9, 20), utc(2026, 10, 20))])
        assert schedule.list_window(db, WEEK, excluded_states=set()).total == 1

    def test_ending_exactly_at_the_window_start_does_not_occupy_it(self, db: Session) -> None:
        # Local Sunday 00:00. Under an inclusive test this would claim Sunday.
        populate(db, [change("1", utc(2026, 10, 3, 12), WEEK.start)])
        assert schedule.list_window(db, WEEK, excluded_states=set()).total == 0

    def test_starting_exactly_at_the_exclusive_end_is_not_in_the_window(self, db: Session) -> None:
        populate(db, [change("1", WEEK.end, WEEK.end + timedelta(hours=3))])
        assert schedule.list_window(db, WEEK, excluded_states=set()).total == 0

    def test_the_boundaries_are_the_zones_midnights(self) -> None:
        assert WEEK.start == utc(2026, 10, 3, 21)
        assert WEEK.end == utc(2026, 10, 10, 21)


class TestCancellation:
    def test_a_cancelled_activity_is_left_out(self, db: Session) -> None:
        populate(
            db,
            [
                change("1", utc(2026, 10, 5, 6), utc(2026, 10, 5, 8), u_state=CANCELED),
                change("2", utc(2026, 10, 5, 6), utc(2026, 10, 5, 8), u_state=CLOSED),
            ],
        )
        assert numbers(schedule.list_window(db, WEEK, excluded_states={CANCELED})) == ["CHG2222222"]

    def test_an_unknown_lifecycle_is_not_a_cancelled_one(self, db: Session) -> None:
        """`u_state NOT IN (4)` alone is NULL for a NULL state and drops the row."""
        populate(db, [change("1", utc(2026, 10, 5, 6), utc(2026, 10, 5, 8), u_state=None)])
        assert schedule.list_window(db, WEEK, excluded_states={CANCELED}).total == 1

    def test_an_empty_rule_excludes_nothing(self, db: Session) -> None:
        populate(db, [change("1", utc(2026, 10, 5, 6), utc(2026, 10, 5, 8), u_state=CANCELED)])
        assert schedule.list_window(db, WEEK, excluded_states=set()).total == 1


class TestBrokenSchedules:
    def test_a_missing_end_is_reported_and_never_drawn(self, db: Session) -> None:
        populate(db, [change("1", utc(2026, 10, 5, 6), None)])
        result = schedule.list_window(db, WEEK, excluded_states=set())
        assert result.total == 0
        assert [(i.number, i.problem) for i in result.issues] == [("CHG1111111", "missing")]
        assert result.issue_count == 1

    def test_an_end_before_the_start_is_invalid(self, db: Session) -> None:
        populate(db, [change("1", utc(2026, 10, 5, 8), utc(2026, 10, 5, 6))])
        result = schedule.list_window(db, WEEK, excluded_states=set())
        assert result.total == 0
        assert [i.problem for i in result.issues] == ["invalid"]

    def test_a_zero_length_activity_is_invalid_because_the_contract_has_no_milestones(
        self, db: Session
    ) -> None:
        moment = utc(2026, 10, 5, 8)
        populate(db, [change("1", moment, moment)])
        result = schedule.list_window(db, WEEK, excluded_states=set())
        assert (result.total, [i.problem for i in result.issues]) == (0, ["invalid"])

    def test_a_broken_schedule_outside_the_window_is_not_this_windows_problem(
        self, db: Session
    ) -> None:
        populate(db, [change("1", utc(2026, 11, 5, 6), None)])
        assert schedule.list_window(db, WEEK, excluded_states=set()).issue_count == 0

    def test_a_cancelled_broken_schedule_is_not_reported(self, db: Session) -> None:
        populate(db, [change("1", utc(2026, 10, 5, 6), None, u_state=CANCELED)])
        assert schedule.list_window(db, WEEK, excluded_states={CANCELED}).issue_count == 0


class TestOrderingAndCompleteness:
    def test_order_is_start_then_longer_first_then_identity(self, db: Session) -> None:
        populate(
            db,
            [
                change("3", utc(2026, 10, 5, 6), utc(2026, 10, 5, 8)),
                change("2", utc(2026, 10, 5, 6), utc(2026, 10, 5, 12)),
                change("1", utc(2026, 10, 6, 6), utc(2026, 10, 6, 7)),
                change("4", utc(2026, 10, 5, 6), utc(2026, 10, 5, 8)),
            ],
        )
        assert numbers(schedule.list_window(db, WEEK, excluded_states=set())) == [
            "CHG2222222",
            "CHG3333333",
            "CHG4444444",
            "CHG1111111",
        ]

    def test_an_overfull_window_says_it_is_partial_rather_than_cutting_silently(
        self, db: Session, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setattr(schedule, "MAX_ACTIVITIES", 2)
        populate(db, [change(s, utc(2026, 10, 5, 6), utc(2026, 10, 5, 8)) for s in "123"])
        result = schedule.list_window(db, WEEK, excluded_states=set())
        assert (len(result.items), result.total, result.coverage) == (2, 3, "partial")

    def test_as_of_is_the_last_successful_change_sync(self, db: Session) -> None:
        populate(db, [])
        db.add_all(
            [
                SyncRun(
                    source_name=SOURCE_SERVICENOW,
                    source_table="change_request",
                    run_type="incremental_sync",
                    status="succeeded",
                    finished_at=utc(2030, 1, 1, 10),
                ),
                SyncRun(
                    source_name=SOURCE_SERVICENOW,
                    source_table="change_request",
                    run_type="incremental_sync",
                    status="failed",
                    finished_at=utc(2030, 1, 1, 11),
                ),
            ]
        )
        db.flush()
        assert schedule.list_window(db, WEEK, excluded_states=set()).as_of == utc(2030, 1, 1, 10)


class TestClockChanges:
    def test_a_25_hour_local_day_is_one_window_day(self, db: Session) -> None:
        """25 October 2026 in Israel: clocks go back, the day runs 25 hours."""
        day = schedule.resolve_window(date(2026, 10, 25), date(2026, 10, 26), ZONE)
        assert day.start == utc(2026, 10, 24, 21)
        assert day.end == utc(2026, 10, 25, 22)
        assert day.end - day.start == timedelta(hours=25)

        populate(
            db,
            [
                # 23:30 local, after the fall-back - still the 25th.
                change("1", utc(2026, 10, 25, 21, 30), utc(2026, 10, 25, 21, 45)),
                # Local midnight of the 26th - not the 25th.
                change("2", utc(2026, 10, 25, 22), utc(2026, 10, 25, 23)),
            ],
        )
        assert numbers(schedule.list_window(db, day, excluded_states=set())) == ["CHG1111111"]


class TestWindowValidation:
    def test_an_inverted_window_is_refused(self) -> None:
        with pytest.raises(schedule.RangeError):
            schedule.resolve_window(date(2026, 10, 10), date(2026, 10, 4), ZONE)

    def test_an_empty_window_is_refused(self) -> None:
        with pytest.raises(schedule.RangeError):
            schedule.resolve_window(date(2026, 10, 4), date(2026, 10, 4), ZONE)

    def test_a_window_wider_than_a_month_grid_allows_is_refused(self) -> None:
        with pytest.raises(schedule.RangeError):
            schedule.resolve_window(date(2026, 1, 1), date(2026, 4, 1), ZONE)

    def test_a_six_row_month_grid_fits(self) -> None:
        assert schedule.resolve_window(date(2026, 8, 30), date(2026, 10, 11), ZONE).days == 42

    def test_an_unknown_zone_is_refused(self) -> None:
        with pytest.raises(schedule.RangeError):
            schedule.resolve_window(date(2026, 10, 4), date(2026, 10, 11), "Mars/Olympus")
