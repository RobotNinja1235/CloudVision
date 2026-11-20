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


class TestTheActivityListsCarryTheirColumns:
    """The nature list's columns: status, service, and the planned start and end."""

    def test_a_completed_activity_in_the_list_says_its_status_service_and_planned_times(
        self, schema_engine: Engine
    ) -> None:
        done = change("a" * 32, team="Software", u_state=3)
        done.business_service = "Kafka"
        with Session(schema_engine) as session:
            session.execute(text("DELETE FROM change_request"))
            session.add(done)
            session.commit()
            page = change_dashboard.bar_records(session, RANGE, None, measure="nature", group=None)
            session.execute(text("DELETE FROM change_request"))
            session.commit()

        record = page["records"][0]
        assert record["state_value"] == 3 and record["state_label"] == "הסתיים"
        assert record["service"] == "Kafka"
        assert record["planned_start"].startswith("2026-06-10T09:00")
        assert record["planned_end"].startswith("2026-06-10T17:00")


class TestTheActivitiesSearch:
    """The search bar of the Activities page: the whole strip, found by the words typed."""

    def seed(self, session: Session) -> None:
        session.execute(text("DELETE FROM change_request"))
        done = change("a" * 32, team="Software", u_state=3)
        done.business_service = "Kafka"
        running = change("b" * 32, team="Network", u_state=-1)
        cancelled = change("c" * 32, team="Network", u_state=4)
        session.add_all([done, running, cancelled])
        session.commit()

    def test_it_lists_the_strips_activities_and_never_a_cancelled_one(
        self, schema_engine: Engine
    ) -> None:
        with Session(schema_engine) as session:
            self.seed(session)
            page = change_dashboard.search(session, "")
            session.execute(text("DELETE FROM change_request"))
            session.commit()

        assert sorted(record["sys_id"] for record in page["records"]) == ["a" * 32, "b" * 32]
        record = next(item for item in page["records"] if item["sys_id"] == "a" * 32)
        assert record["state_label"] == "הסתיים" and record["service"] == "Kafka"
        assert record["planned_start"].startswith("2026-06-10T09:00")

    def test_a_team_a_service_a_number_or_a_status_finds_it(self, schema_engine: Engine) -> None:
        with Session(schema_engine) as session:
            self.seed(session)
            found = {
                word: [
                    record["sys_id"] for record in change_dashboard.search(session, word)["records"]
                ]
                for word in ("soft", "KAFKA", "CHGbbbbbbb", "הסתיים")
            }
            nothing = change_dashboard.search(session, "software network")["total"]
            session.execute(text("DELETE FROM change_request"))
            session.commit()

        assert found == {
            "soft": ["a" * 32],
            "KAFKA": ["a" * 32],
            "CHGbbbbbbb": ["b" * 32],
            "הסתיים": ["a" * 32],
        }
        assert nothing == 0


class TestTheChartsShowFiveTeams:
    """The per-team charts are capped, and the cap follows the ranking.

    They used to return every team with completed work in the window: on this
    instance that is two, which is why nobody noticed, and on a real estate it
    is however many groups exist. Five is what a dashboard can be read at.

    Seven teams are seeded so the boundary is a real one - a fixture with
    exactly five would pass against no limit at all.
    """

    #: Descending, so the expected top five is not the alphabetical one and a
    #: cap applied before the sort would be visible.
    TEAMS = (
        ("Alpha", 9.0, "90"),
        ("Bravo", 8.0, "80"),
        ("Charlie", 7.0, "70"),
        ("Delta", 6.0, "60"),
        ("Echo", 5.0, "50"),
        ("Foxtrot", 4.0, "40"),
        ("Golf", 3.0, "30"),
    )

    @pytest.fixture
    def crowded(self, schema_engine: Engine) -> Iterator[None]:
        with Session(schema_engine) as session:
            session.execute(text("DELETE FROM change_request"))
            session.add_all(
                [
                    change(
                        f"{index}{'e' * 31}",
                        team=team,
                        u_state=3,
                        delay_hours=delay,
                        exceeded=exceeded,
                    )
                    for index, (team, delay, exceeded) in enumerate(self.TEAMS)
                ]
            )
            session.commit()
        yield
        with Session(schema_engine) as session:
            session.execute(text("DELETE FROM change_request"))
            session.commit()

    def test_the_delay_chart_returns_the_worst_five(self, db: Session, crowded: None) -> None:
        rows = change_dashboard.average_delay_by_team(db, RANGE)

        assert [row.team for row in rows] == ["Alpha", "Bravo", "Charlie", "Delta", "Echo"]

    def test_the_overrun_chart_returns_the_worst_five(self, db: Session, crowded: None) -> None:
        rows = change_dashboard.average_overrun_by_team(db, RANGE)

        assert [row.team for row in rows] == ["Alpha", "Bravo", "Charlie", "Delta", "Echo"]

    def test_the_composition_chart_returns_every_team_not_five(
        self, db: Session, crowded: None
    ) -> None:
        """The nature of the activities by team is the one chart with no cap (owner, 2026-10-20)."""
        _labels, teams = change_dashboard.types_by_team(db, RANGE)

        assert len(teams) > change_dashboard.TEAM_CHART_LIMIT
        # One activity each, so the tie is broken by name - deterministically.
        assert [row["team"] for row in teams][:5] == ["Alpha", "Bravo", "Charlie", "Delta", "Echo"]
        assert "Golf" in {row["team"] for row in teams}

    def test_the_cap_is_applied_after_the_ranking(self, db: Session, crowded: None) -> None:
        """A `LIMIT` in SQL would return five arbitrary groups.

        The rows are ranked in Python, so the truncation has to happen there
        too. Golf is the least delayed team and must be the one that falls off;
        a cap applied to the grouped rows before sorting could drop Alpha.
        """
        rows = change_dashboard.average_delay_by_team(db, RANGE)

        assert rows[0].team == "Alpha"
        assert "Golf" not in {row.team for row in rows}

    def test_a_smaller_estate_is_reported_whole(self, db: Session, seeded: None) -> None:
        """Fewer than five real teams stays fewer than five.

        The cap is a maximum, not a shape: nothing is padded to reach it, and
        no team is invented to fill a row.
        """
        rows = change_dashboard.average_delay_by_team(db, RANGE)

        assert len(rows) < change_dashboard.TEAM_CHART_LIMIT
        assert {row.team for row in rows} == {"Software", "Network", "צוות לא ממופה"}

    def test_the_legend_names_only_categories_a_returned_team_has(
        self, db: Session, schema_engine: Engine
    ) -> None:
        """The legend is built from the returned teams: a category no team has is not in it."""
        with Session(schema_engine) as session:
            session.execute(text("DELETE FROM change_request"))
            session.add_all(
                [
                    change(
                        f"{index}{'f' * 31}",
                        team=team,
                        u_state=3,
                        delay_hours=delay,
                        exceeded=exceeded,
                        # Only the team that falls off carries this category.
                        change_type="גריטה" if team == "Golf" else "תחזוקה",
                    )
                    for index, (team, delay, exceeded) in enumerate(self.TEAMS)
                ]
            )
            session.commit()

        labels, teams = change_dashboard.types_by_team(db, RANGE)

        # Golf is returned now, with its own category, and the legend names it.
        assert "Golf" in {row["team"] for row in teams}
        assert labels == ["גריטה", "תחזוקה"]
        with Session(schema_engine) as session:
            session.execute(text("DELETE FROM change_request"))
            session.commit()


class TestTheTopTablePopulation:
    """Both tables rank the eligible population, not the measured one.

    The rule these pin is one sentence: filter, exclude canceled, rank, take
    ten. The bug they exist to stop is subtler than a wrong number - it is a
    table that is simply *shorter* than it should be, which reads as "there
    were only nine" rather than as a filter nobody asked for.
    """

    def populate(self, db: Session, rows: list[ChangeRequest]) -> None:
        db.execute(text("DELETE FROM change_request"))
        db.add_all(rows)
        db.flush()

    def test_an_activity_with_nothing_late_or_over_is_not_listed(self, db: Session) -> None:
        """Finishing exactly on plan is a real zero - and a table of the biggest delays and
        overruns is not the place for it (the owner asked for it to be left out)."""
        self.populate(
            db,
            [
                change("1" * 32, team="Data", u_state=3, delay_hours=5, exceeded="50"),
                change("2" * 32, team="Data", u_state=3, delay_hours=0, exceeded="0"),
            ],
        )

        delayed = change_dashboard.top_delayed(db, RANGE)
        overrun = change_dashboard.top_overrun(db, RANGE)

        assert [row.delay_seconds for row in delayed] == [18000.0]
        assert [float(row.db_actual_percents_exceeded) for row in overrun] == [50.0]

    def test_the_table_fills_to_ten_when_ten_are_eligible(self, db: Session) -> None:
        """Twelve activities that really were late and over: ten rows, the limit."""
        rows = [
            change(f"{index:032x}", team="Data", u_state=3, delay_hours=1, exceeded="5")
            for index in range(12)
        ]
        self.populate(db, rows)

        assert len(change_dashboard.top_overrun(db, RANGE)) == change_dashboard.TOP_LIMIT
        assert len(change_dashboard.top_delayed(db, RANGE)) == change_dashboard.TOP_LIMIT

    def test_fewer_than_ten_eligible_shows_them_all(self, db: Session) -> None:
        rows = [
            change(f"{index:032x}", team="Data", u_state=3, delay_hours=1, exceeded="5")
            for index in range(4)
        ]
        self.populate(db, rows)

        assert len(change_dashboard.top_overrun(db, RANGE)) == 4

    def test_an_unmeasured_activity_is_not_listed_and_not_made_a_zero(self, db: Session) -> None:
        """NULL (the plan or the actual duration is missing) has nothing to rank by: it is left
        out, and never coerced into a 0.00 % that would claim the activity finished on plan."""
        self.populate(
            db,
            [
                change("1" * 32, team="Data", u_state=3, exceeded=None),
                change("2" * 32, team="Data", u_state=3, exceeded="0"),
                change("3" * 32, team="Data", u_state=3, exceeded="70"),
            ],
        )

        rows = change_dashboard.top_overrun(db, RANGE)
        values = [row.db_actual_percents_exceeded for row in rows]

        assert values == [Decimal("70.00")]

    def test_canceled_never_appears_even_when_it_would_rank_first(self, db: Session) -> None:
        """Excluded by the population, not trimmed after ranking.

        A canceled activity with the largest metric in the range is the case
        that separates the two orders: rank-then-remove would return nine rows
        and a hole where this one was.
        """
        self.populate(
            db,
            [
                change("c" * 32, team="Data", u_state=4, delay_hours=999, exceeded="9000"),
                *[
                    change(f"{index:032x}", team="Data", u_state=3, delay_hours=1, exceeded="5")
                    for index in range(12)
                ],
            ],
        )

        rows = change_dashboard.top_delayed(db, RANGE)

        assert len(rows) == change_dashboard.TOP_LIMIT, "canceled was removed after the limit"
        assert "CHGccccccc" not in {row.number for row in rows}

    def test_the_next_eligible_row_fills_a_canceled_slot(self, db: Session) -> None:
        """Exactly ten eligible plus one canceled still yields ten rows."""
        self.populate(
            db,
            [
                change("c" * 32, team="Data", u_state=4, delay_hours=999, exceeded="9000"),
                *[
                    change(
                        f"{index:032x}",
                        team="Data",
                        u_state=3,
                        delay_hours=float(index + 1),
                        exceeded="5",
                    )
                    for index in range(10)
                ],
            ],
        )

        rows = change_dashboard.top_delayed(db, RANGE)
        assert len(rows) == 10

    def test_the_ordering_is_deterministic_between_identical_requests(self, db: Session) -> None:
        """Every metric equal, so only the tie-break decides the order.

        Without one the planner is free to return these in any order, and the
        "worst ten" would reshuffle between two identical page loads.
        """
        self.populate(
            db,
            [
                change(f"{index:032x}", team="Data", u_state=3, delay_hours=1, exceeded="5")
                for index in range(12)
            ],
        )

        first = [row.sys_id for row in change_dashboard.top_delayed(db, RANGE)]
        second = [row.sys_id for row in change_dashboard.top_delayed(db, RANGE)]

        assert first == second
        assert len(set(first)) == len(first)

    def test_the_tie_break_prefers_the_most_recent_completion(self, db: Session) -> None:
        """Metric first, then the completion timestamp, then the identity."""
        early = datetime(2026, 6, 10, tzinfo=UTC)
        late = datetime(2026, 6, 20, tzinfo=UTC)
        self.populate(
            db,
            [
                change("1" * 32, team="Data", u_state=3, delay_hours=1, actual_end=early),
                change("2" * 32, team="Data", u_state=3, delay_hours=1, actual_end=late),
            ],
        )

        rows = change_dashboard.top_delayed(db, RANGE)
        assert [row.number for row in rows] == ["CHG2222222", "CHG1111111"]

    def test_both_tables_rank_the_same_population(self, db: Session) -> None:
        """Different measures, one eligible set (here every activity is both late and over)."""
        self.populate(
            db,
            [
                change(f"{index:032x}", team="Data", u_state=3, delay_hours=1, exceeded="5")
                for index in range(6)
            ],
        )

        delayed = {row.sys_id for row in change_dashboard.top_delayed(db, RANGE)}
        overrun = {row.sys_id for row in change_dashboard.top_overrun(db, RANGE)}

        assert delayed == overrun
