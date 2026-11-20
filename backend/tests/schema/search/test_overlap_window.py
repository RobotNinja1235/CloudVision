"""A window asked on the overlap axis finds what was happening in it, not only what began in it.

The window is half-open, ``[start, end)``. A record's own interval is the one the entity keeps:
a change's execution window (when it ran; when it is planned, if it has not), a problem's
``work_start`` to ``work_end``. Each case below is a row against the same window, and the test
names say why that row is in or out.
"""

from __future__ import annotations

from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

import pytest
from sqlalchemy.orm import Session

from app.models.servicenow import CHANGE_TABLE, PROBLEM_TABLE, ChangeRequest, Problem
from app.services.assistant.plans import PlanFilters, TimeAxis, TimeRange
from app.services.assistant.structured_queries import (
    UnsupportedQueryError,
    eligible_identities,
    supports_axis,
)

pytestmark = pytest.mark.integration

ZONE = ZoneInfo("Asia/Jerusalem")


def at(day: int, hour: int = 0, minute: int = 0) -> datetime:
    return datetime(2026, 10, day, hour, minute, tzinfo=ZONE)


#: "Tomorrow", asked on the 16th: the 17th, midnight to midnight.
WINDOW = TimeRange(at(17), at(18), TimeAxis.OVERLAP, label="מחר")

OPEN_RUNNING = -1  # `u_state`: in progress
CLOSED = 3


def change(
    db: Session,
    key: str,
    *,
    start: datetime | None = None,
    end: datetime | None = None,
    ran_from: datetime | None = None,
    ran_to: datetime | None = None,
    state: int = CLOSED,
) -> str:
    """One change with the planned window (``start``/``end``) and the one it ran (``ran_*``)."""
    sys_id = f"c{key}".ljust(32, "0")
    db.add(
        ChangeRequest(
            sys_id=sys_id,
            number=f"CHG{key}".ljust(10, "0"),
            short_description=f"change {key}",
            sys_updated_on=at(1),
            sys_created_on=at(1),
            start_date=start,
            end_date=end,
            db_actual_start_date=ran_from,
            db_actual_end_date=ran_to,
            u_state=state,
            u_type=0,
        )
    )
    db.flush()
    return sys_id


def problem(
    db: Session,
    key: str,
    *,
    began: datetime | None = None,
    ended: datetime | None = None,
    active: bool = True,
) -> str:
    sys_id = f"p{key}".ljust(32, "0")
    db.add(
        Problem(
            sys_id=sys_id,
            number=f"PRB{key}".ljust(10, "0"),
            short_description=f"problem {key}",
            sys_updated_on=at(1),
            sys_created_on=at(1),
            opened_at=at(1),
            work_start=began,
            work_end=ended,
            active=active,
            state=101 if active else 107,
        )
    )
    db.flush()
    return sys_id


def found(db: Session, table: str, window: TimeRange = WINDOW) -> set[str]:
    statement = eligible_identities(table, filters=PlanFilters(), time_range=window)
    return set(db.execute(statement).scalars())


class TestAChangeIsFoundWhereverItsIntervalTouchesTheWindow:
    def test_everything_that_touches_it_and_nothing_that_does_not(self, db: Session) -> None:
        wanted = {
            "began-before": change(db, "01", start=at(16, 22), end=at(17, 2)),
            "inside": change(db, "02", start=at(17, 9), end=at(17, 11)),
            "ends-after": change(db, "03", start=at(17, 23), end=at(18, 3)),
            "covers-it": change(db, "04", start=at(15), end=at(20)),
        }
        unwanted = {
            "over-before": change(db, "05", start=at(16, 8), end=at(16, 20)),
            "ends-as-it-opens": change(db, "06", start=at(16, 20), end=at(17)),
            "starts-as-it-closes": change(db, "07", start=at(18), end=at(18, 4)),
            "over-after": change(db, "08", start=at(19), end=at(19, 5)),
        }

        assert found(db, CHANGE_TABLE) == set(wanted.values())
        assert not found(db, CHANGE_TABLE) & set(unwanted.values())

    def test_a_moment_belongs_to_the_window_that_contains_it(self, db: Session) -> None:
        inside = change(db, "11", start=at(17, 12), end=at(17, 12))
        on_the_first_instant = change(db, "12", start=at(17), end=at(17))
        on_the_last_instant = change(db, "13", start=at(18), end=at(18))
        before = change(db, "14", start=at(16, 23, 59), end=at(16, 23, 59))

        assert found(db, CHANGE_TABLE) == {inside, on_the_first_instant}
        assert not found(db, CHANGE_TABLE) & {on_the_last_instant, before}

    def test_a_change_that_ran_is_placed_where_it_ran_not_where_it_was_planned(
        self, db: Session
    ) -> None:
        planned_inside_but_ran_earlier = change(
            db, "21", start=at(17, 9), end=at(17, 11), ran_from=at(10), ran_to=at(12)
        )
        planned_earlier_but_ran_inside = change(
            db, "22", start=at(10), end=at(11), ran_from=at(17, 9), ran_to=at(17, 10)
        )

        assert found(db, CHANGE_TABLE) == {planned_earlier_but_ran_inside}
        assert planned_inside_but_ran_earlier not in found(db, CHANGE_TABLE)

    def test_one_still_running_is_in_every_window_after_it_began(self, db: Session) -> None:
        running = change(db, "31", ran_from=at(10), state=OPEN_RUNNING)

        assert running in found(db, CHANGE_TABLE)

    def test_a_late_change_is_still_running_its_planned_end_is_not_borrowed(
        self, db: Session
    ) -> None:
        late = change(db, "32", start=at(9), end=at(12), ran_from=at(10), state=OPEN_RUNNING)

        assert late in found(db, CHANGE_TABLE)

    def test_one_that_ran_with_no_end_and_is_closed_is_a_moment_at_its_start(
        self, db: Session
    ) -> None:
        """No end and not running: inventing a duration would put it in windows it never touched."""
        long_gone = change(db, "33", ran_from=at(10), state=CLOSED)
        inside = change(db, "34", ran_from=at(17, 9), state=CLOSED)

        assert found(db, CHANGE_TABLE) == {inside}
        assert long_gone not in found(db, CHANGE_TABLE)

    def test_a_planned_change_with_no_end_is_a_moment_at_its_start(self, db: Session) -> None:
        inside = change(db, "35", start=at(17, 9), state=OPEN_RUNNING)
        earlier = change(db, "36", start=at(16, 9), state=OPEN_RUNNING)

        assert found(db, CHANGE_TABLE) == {inside}
        assert earlier not in found(db, CHANGE_TABLE)

    def test_a_change_with_no_time_at_all_cannot_be_placed(self, db: Session) -> None:
        change(db, "41")

        assert found(db, CHANGE_TABLE) == set()

    def test_an_end_before_the_start_is_a_moment_not_a_negative_interval(self, db: Session) -> None:
        backwards = change(db, "42", start=at(17, 9), end=at(16, 9))

        assert found(db, CHANGE_TABLE) == {backwards}


class TestAProblemIsFoundWhereverItsWorkTouchesTheWindow:
    def test_its_work_start_and_work_end_are_the_interval(self, db: Session) -> None:
        inside = problem(db, "01", began=at(17, 3), ended=at(17, 4), active=False)
        spans = problem(db, "02", began=at(16, 22), ended=at(17, 1), active=False)
        before = problem(db, "03", began=at(16, 1), ended=at(16, 2), active=False)

        assert found(db, PROBLEM_TABLE) == {inside, spans}
        assert before not in found(db, PROBLEM_TABLE)

    def test_one_with_no_end_is_going_on_only_while_it_is_open(self, db: Session) -> None:
        ongoing = problem(db, "11", began=at(16, 22), active=True)
        closed = problem(db, "12", began=at(16, 22), active=False)

        assert found(db, PROBLEM_TABLE) == {ongoing}
        assert closed not in found(db, PROBLEM_TABLE)

    def test_the_day_it_was_opened_is_not_the_day_it_happened(self, db: Session) -> None:
        """`opened_at` is the 1st for every row here; only the work times place them."""
        opened_long_ago_but_happening = problem(db, "21", began=at(17, 5), ended=at(17, 6))

        assert found(db, PROBLEM_TABLE) == {opened_long_ago_but_happening}

    def test_a_problem_with_no_work_start_cannot_be_placed(self, db: Session) -> None:
        problem(db, "31")

        assert found(db, PROBLEM_TABLE) == set()


class TestTheWindowItself:
    def test_a_longer_window_finds_a_superset(self, db: Session) -> None:
        a = change(db, "51", start=at(17, 9), end=at(17, 10))
        b = change(db, "52", start=at(18, 9), end=at(18, 10))
        week = TimeRange(at(11), at(18), TimeAxis.OVERLAP)
        two_days = TimeRange(at(17), at(19), TimeAxis.OVERLAP)

        assert found(db, CHANGE_TABLE, WINDOW) == {a}
        assert found(db, CHANGE_TABLE, two_days) == {a, b}
        assert found(db, CHANGE_TABLE, week) == {a}

    def test_adjacent_windows_do_not_both_contain_a_boundary_moment(self, db: Session) -> None:
        on_the_boundary = change(db, "53", start=at(18), end=at(18))
        next_day = TimeRange(at(18), at(19), TimeAxis.OVERLAP)

        assert on_the_boundary not in found(db, CHANGE_TABLE, WINDOW)
        assert on_the_boundary in found(db, CHANGE_TABLE, next_day)

    def test_a_window_in_the_dst_week_is_asked_in_real_instants(self, db: Session) -> None:
        """Sunday 25 October 2026 holds a 25-hour day; 23:30 that evening is still inside it."""
        late = change(db, "54", start=at(25, 23, 30), end=at(25, 23, 45))
        after = change(db, "55", start=at(26, 0, 30), end=at(26, 1))
        day = TimeRange(at(25), at(26), TimeAxis.OVERLAP)

        assert found(db, CHANGE_TABLE, day) == {late}
        assert (day.end.astimezone(ZoneInfo("UTC")) - day.start.astimezone(ZoneInfo("UTC"))) == (
            timedelta(hours=25)
        )
        assert after not in found(db, CHANGE_TABLE, day)


class TestWhichTablesHaveAnInterval:
    def test_a_change_and_a_problem_do(self) -> None:
        assert supports_axis(CHANGE_TABLE, TimeAxis.OVERLAP)
        assert supports_axis(PROBLEM_TABLE, TimeAxis.OVERLAP)

    @pytest.mark.parametrize("table", ["incident", "sc_req_item"])
    def test_a_ticket_or_a_request_does_not(self, table: str) -> None:
        assert not supports_axis(table, TimeAxis.OVERLAP)

    @pytest.mark.parametrize("table", ["incident", "sc_req_item"])
    def test_asking_it_anyway_refuses_rather_than_using_another_column(self, table: str) -> None:
        with pytest.raises(UnsupportedQueryError):
            eligible_identities(table, filters=PlanFilters(), time_range=WINDOW)

    def test_a_problem_can_be_placed_by_the_fault_not_by_the_record(self) -> None:
        assert supports_axis(PROBLEM_TABLE, TimeAxis.ACTUAL_START)
