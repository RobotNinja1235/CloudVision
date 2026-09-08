"""The redesigned dashboard's two contracts, against a real database.

**A team is the name in the column.** "Software" must reach the page as
"Software". It did not: the Change analytics resolved ``assignment_group``
through a map of ``sys_id`` to local team, which was right while the column
held identities and became silently wrong when the source realignment made it
hold display names. Nothing matched, everything reported as unmapped, and the
page rendered "צוות לא ממופה" over real data - for *every* team, because with
no local teams configured the map is empty.

**Completed means ``u_state = 3``.** The fixtures below deliberately give
unfinished and canceled activities non-NULL delay, overrun and classification
values. Without that the tests would pass against a broken filter simply
because unfinished work usually has nothing to average - proving the fixture
rather than the predicate.
"""

from __future__ import annotations

from collections.abc import Iterator
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from typing import Any

import pytest
from sqlalchemy import Engine, text
from sqlalchemy.orm import Session

from app.models.servicenow import ChangeRequest
from app.schemas.time_range import TimeRange
from app.services.analytics import change_dashboard

pytestmark = pytest.mark.integration

#: Everything below finished inside this window, on the completion axis.
IN_RANGE_END = datetime(2026, 6, 15, 12, 0, tzinfo=UTC)
OUT_OF_RANGE_END = datetime(2026, 3, 1, 12, 0, tzinfo=UTC)

RANGE = TimeRange(
    start=datetime(2026, 6, 1, tzinfo=UTC),
    end=datetime(2026, 7, 1, tzinfo=UTC),
    timezone="Asia/Jerusalem",
)


def change(
    sys_id: str,
    *,
    team: str | None,
    u_state: int,
    delay_hours: float | None = 1.0,
    exceeded: str | None = "20",
    change_type: str | None = "תחזוקה",
    actual_end: datetime = IN_RANGE_END,
) -> ChangeRequest:
    """One Change, with metrics populated regardless of lifecycle state.

    An in-progress activity would not normally carry a delay. Giving it one is
    the point: if the completed-only filter is removed, these rows appear, and
    the test fails for the right reason.
    """
    return ChangeRequest(
        sys_id=sys_id,
        number=f"CHG{sys_id[:7]}",
        short_description=f"work {sys_id[:4]}",
        sys_created_on=datetime(2026, 6, 1, tzinfo=UTC),
        sys_updated_on=actual_end,
        u_state=u_state,
        u_type=0,
        assignment_group=team,
        start_date=datetime(2026, 6, 10, 9, tzinfo=UTC),
        end_date=datetime(2026, 6, 10, 17, tzinfo=UTC),
        u_duration=timedelta(hours=8),
        db_duration=timedelta(hours=8),
        db_actual_start_date=datetime(2026, 6, 10, 9, tzinfo=UTC),
        db_actual_end_date=actual_end,
        db_actual_duration=timedelta(hours=9),
        db_delay_duration=(None if delay_hours is None else timedelta(hours=delay_hours)),
        db_actual_percents_exceeded=None if exceeded is None else Decimal(exceeded),
        db_change_type=change_type,
    )


@pytest.fixture
def seeded(schema_engine: Engine) -> Iterator[None]:
    """One completed activity per team, plus every excluded lifecycle state."""
    with Session(schema_engine) as session:
        session.execute(text("DELETE FROM change_request"))
        session.add_all(
            [
                # Completed, and therefore counted.
                change("a" * 32, team="Software", u_state=3, delay_hours=2, exceeded="20"),
                change("b" * 32, team="Network", u_state=3, delay_hours=1, exceeded="10"),
                change(
                    "c" * 32,
                    team=None,
                    u_state=3,
                    delay_hours=3,
                    exceeded="30",
                    change_type=None,
                ),
                # Every other lifecycle state, each carrying metrics that would
                # visibly distort the averages if the filter were dropped.
                change("d" * 32, team="Software", u_state=-5, delay_hours=100, exceeded="900"),
                change("e" * 32, team="Software", u_state=-2, delay_hours=100, exceeded="900"),
                change("f" * 32, team="Software", u_state=-3, delay_hours=100, exceeded="900"),
                change("0" * 32, team="Software", u_state=-1, delay_hours=100, exceeded="900"),
                change("4" * 32, team="Software", u_state=4, delay_hours=100, exceeded="900"),
                # Completed, but finished outside the selected window.
                change(
                    "9" * 32,
                    team="Software",
                    u_state=3,
                    delay_hours=50,
                    exceeded="500",
                    actual_end=OUT_OF_RANGE_END,
                ),
            ]
        )
        session.commit()
    yield
    with Session(schema_engine) as session:
        session.execute(text("DELETE FROM change_request"))
        session.commit()


def by_team(rows: list[Any]) -> dict[str, Any]:
    return {row.team: row.value for row in rows}


class TestTheTeamIsTheNameInTheColumn:
    def test_software_reaches_the_page_as_software(self, db: Session, seeded: None) -> None:
        """The reported bug, as an assertion."""
        names = by_team(change_dashboard.average_delay_by_team(db, RANGE))

        assert "Software" in names
        assert "צוות לא ממופה" not in {name for name in names if name == "Software"}

    def test_a_second_named_team_also_survives(self, db: Session, seeded: None) -> None:
        assert "Network" in by_team(change_dashboard.average_delay_by_team(db, RANGE))

    def test_only_a_genuinely_absent_team_falls_back(self, db: Session, seeded: None) -> None:
        names = by_team(change_dashboard.average_delay_by_team(db, RANGE))

        assert "צוות לא ממופה" in names, "a NULL group must still be reported"
        assert set(names) == {"Software", "Network", "צוות לא ממופה"}

    @pytest.mark.parametrize("blank", ["", "   "])
    def test_whitespace_counts_as_absent(self, blank: str) -> None:
        """A column holding spaces tells us nothing that NULL does not."""
        assert change_dashboard._team_label(blank) == "צוות לא ממופה"

    def test_the_selector_offers_the_real_names(self, db: Session, seeded: None) -> None:
        teams = change_dashboard.distinct_teams(db)

        assert teams == ["Network", "Software"]
        assert "צוות לא ממופה" not in teams, "the fallback is a label, not a choice"


class TestCompletedOnly:
    """The three charts and both tables see only ``u_state = 3``."""

    def test_the_delay_average_ignores_every_other_state(self, db: Session, seeded: None) -> None:
        """Software has one completed activity at 2h and five others at 100h.

        The average is 2h if the filter works and 83.6h if it does not, so the
        assertion cannot pass by accident.
        """
        values = by_team(change_dashboard.average_delay_by_team(db, RANGE))

        assert values["Software"] == pytest.approx(timedelta(hours=2).total_seconds())

    def test_the_overrun_average_ignores_every_other_state(self, db: Session, seeded: None) -> None:
        values = by_team(change_dashboard.average_overrun_by_team(db, RANGE))

        assert values["Software"] == pytest.approx(20.0)

    @pytest.mark.parametrize("excluded", [-5, -2, -3, -1, 4])
    def test_no_unfinished_or_canceled_activity_reaches_the_top_table(
        self, db: Session, seeded: None, excluded: int
    ) -> None:
        """Parametrised over every state that is not 3, canceled included."""
        numbers = {row.number for row in change_dashboard.top_delayed(db, RANGE)}
        with_state = {
            row.number
            for row in db.execute(
                text("SELECT number FROM change_request WHERE u_state = :s"),
                {"s": excluded},
            ).all()
        }

        assert numbers & with_state == set()

    def test_the_top_delay_table_is_sorted_and_bounded(self, db: Session, seeded: None) -> None:
        rows = change_dashboard.top_delayed(db, RANGE)
        delays = [row.delay_seconds for row in rows]

        assert delays == sorted(delays, reverse=True)
        assert len(rows) <= change_dashboard.TOP_LIMIT
        # The three completed, in-range activities and nothing else.
        assert len(rows) == 3

    def test_the_top_overrun_table_is_sorted_and_bounded(self, db: Session, seeded: None) -> None:
        rows = change_dashboard.top_overrun(db, RANGE)
        values = [row.db_actual_percents_exceeded for row in rows]

        assert values == sorted(values, reverse=True)
        assert len(rows) == 3

    def test_the_type_chart_ignores_every_other_state(self, db: Session, seeded: None) -> None:
        _, teams = change_dashboard.types_by_team(db, RANGE)
        software = next(row for row in teams if row["team"] == "Software")

        # One completed activity, not the six Software rows in the fixture.
        assert software["total"] == 1

    def test_an_unclassified_completed_activity_falls_back_to_the_default(
        self, db: Session, seeded: None
    ) -> None:
        """Phase 15.1: every activity carries one of the seven categories.

        The NULL-classification row is completed and must be visible. It used
        to appear as `לא סווג`, a bucket an operator could not act on; it now
        reads as `תחזוקה`, the same fallback the assistant's filters and the
        search corpus apply. Which of those `תחזוקה` values a model actually
        chose is a provenance question, answered in `change_classifications`.
        """
        from app.models.change_analysis import DEFAULT_CHANGE_TYPE

        labels, teams = change_dashboard.types_by_team(db, RANGE)
        unassigned = next(row for row in teams if row["team"] == "צוות לא ממופה")

        assert change_dashboard.UNCLASSIFIED_LABEL not in labels
        assert unassigned["counts"][DEFAULT_CHANGE_TYPE] == 1


class TestTheFiltersCombine:
    def test_the_team_filter_narrows_without_replacing_completed(
        self, db: Session, seeded: None
    ) -> None:
        values = by_team(change_dashboard.average_delay_by_team(db, RANGE, "Software"))

        assert set(values) == {"Software"}
        # Still 2h, not 100h: completed-only survived the team filter.
        assert values["Software"] == pytest.approx(timedelta(hours=2).total_seconds())

    def test_the_range_filter_narrows_without_replacing_completed(
        self, db: Session, seeded: None
    ) -> None:
        """The 50-hour completed activity finished in March, outside the window."""
        values = by_team(change_dashboard.average_delay_by_team(db, RANGE, "Software"))

        assert values["Software"] != pytest.approx(timedelta(hours=50).total_seconds())

    def test_no_team_selected_still_means_every_team(self, db: Session, seeded: None) -> None:
        assert len(by_team(change_dashboard.average_delay_by_team(db, RANGE, None))) == 3

    @pytest.mark.parametrize("blank", ["", "   "])
    def test_a_blank_team_parameter_means_every_team(
        self, db: Session, seeded: None, blank: str
    ) -> None:
        assert len(by_team(change_dashboard.average_delay_by_team(db, RANGE, blank))) == 3


class TestTheLifecycleStripIsNotCompletedOnly:
    """The one part of the page that must count the other statuses."""

    def test_every_status_is_counted(self, db: Session, seeded: None) -> None:
        counts = {row.u_state: row.count for row in change_dashboard.lifecycle_counts(db, RANGE)}

        assert counts[-5] == 1
        assert counts[-2] == 1
        assert counts[-3] == 1
        assert counts[-1] == 1
        assert counts[3] >= 1

    def test_canceled_is_not_a_stage(self, db: Session, seeded: None) -> None:
        states = {row.u_state for row in change_dashboard.lifecycle_counts(db, RANGE)}

        assert 4 not in states

    def test_the_sequence_and_labels_are_exact(self, db: Session, seeded: None) -> None:
        rows = change_dashboard.lifecycle_counts(db, RANGE)

        assert [row.u_state for row in rows] == [-5, -2, -3, -1, 3]
        assert [row.label for row in rows] == [
            "נפתח",
            "ממתין לאישור",
            "ממתין לביצוע",
            "בביצוע",
            "הסתיים",
        ]

    def test_an_empty_status_is_reported_as_zero(self, db: Session, schema_engine: Engine) -> None:
        """A strip that hides empty stages changes shape with the data."""
        with Session(schema_engine) as session:
            session.execute(text("DELETE FROM change_request"))
            session.commit()

        rows = change_dashboard.lifecycle_counts(db, RANGE)

        assert len(rows) == 5
        assert all(row.count == 0 for row in rows)
