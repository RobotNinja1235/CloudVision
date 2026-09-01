"""Change Activity aggregation, against real PostgreSQL.

These pin the decisions that are invisible once a chart renders: which
timestamp decides membership, what happens to a missing measurement, and
whether a team that CloudVision cannot name still appears.

The recurring theme is that every one of those failure modes produces a
*plausible* dashboard. A chart filtered on the wrong column still draws. An
average with NULLs coerced to zero still has bars. A dropped unmapped team just
looks like a smaller organisation. So the assertions below are about meaning,
not shape.
"""

from __future__ import annotations

import re
from collections.abc import Iterator
from datetime import UTC, datetime, timedelta
from decimal import Decimal

import pytest
from sqlalchemy import Engine, event, text
from sqlalchemy.orm import Session

from app.models.change_analysis import (
    CLASSIFICATION_TYPE_CHANGE_TYPE,
    ChangeClassification,
)
from app.models.organization import Team
from app.models.servicenow import CHANGE_STATE_CANCELED, ChangeRequest
from app.schemas.time_range import TimeRange
from app.services.analytics import change_activity

pytestmark = pytest.mark.integration

TZ = "Asia/Jerusalem"
TEAM_A = "a" * 32
TEAM_B = "b" * 32

#: Sunday 9 August 2026, 00:00 Jerusalem = 21:00 UTC on the 8th.
WEEK_START = datetime(2026, 8, 8, 21, 0, tzinfo=UTC)


def window(start: datetime, end: datetime, timezone: str = TZ) -> TimeRange:
    return TimeRange(start=start, end=end, timezone=timezone)


@pytest.fixture(autouse=True)
def _clean(schema_engine: Engine) -> Iterator[None]:
    """Empty the tables these tests write, around every test."""

    def empty() -> None:
        with schema_engine.begin() as connection:
            database = connection.execute(text("SELECT current_database()")).scalar_one()
            if "test" not in database.lower():
                raise RuntimeError(f"refusing to truncate {database!r}")
            connection.execute(
                text(
                    "TRUNCATE change_classifications, change_state_history, change_request, teams"
                    " RESTART IDENTITY CASCADE"
                )
            )

    empty()
    try:
        yield
    finally:
        empty()


def add_change(
    db: Session,
    sys_id: str,
    *,
    team: str | None = TEAM_A,
    planned_start: datetime | None = None,
    planned_end: datetime | None = None,
    actual_end: datetime | None = None,
    actual_duration: timedelta | None = None,
    unused: str | None = None,
    exceeded: str | None = None,
    delay: timedelta | None = None,
    planned_duration: timedelta | None = None,
    change_type: str | None = None,
    number: str | None = None,
    title: str = "work",
    state: int | None = None,
) -> ChangeRequest:
    row = ChangeRequest(
        sys_id=sys_id,
        number=number or f"CHG{sys_id[:7]}",
        short_description=title,
        sys_updated_on=datetime(2026, 8, 1, tzinfo=UTC),
        assignment_group=team,
        start_date=planned_start,
        end_date=planned_end,
        db_actual_end_date=actual_end,
        db_actual_duration=actual_duration,
        db_actual_unused_percents=Decimal(unused) if unused is not None else None,
        db_actual_percents_exceeded=Decimal(exceeded) if exceeded is not None else None,
        db_delay_duration=delay,
        db_duration=planned_duration,
        db_change_type=change_type,
        state=state,
    )
    db.add(row)
    db.flush()
    return row


def add_team(db: Session, key: str, name: str, group: str | None) -> None:
    db.add(Team(team_key=key, display_name=name, servicenow_group_sys_id=group))
    db.flush()


class TestTimeRangeBoundaries:
    """Half-open, on the axis each metric actually uses."""

    def test_a_record_exactly_at_from_is_included(self, db: Session) -> None:
        start = datetime(2026, 8, 10, tzinfo=UTC)
        add_change(db, "1" * 32, actual_end=start, delay=timedelta(0))

        teams = change_activity.team_metrics(db, window(start, start + timedelta(days=1)))
        assert sum(team.record_count for team in teams) == 1

    def test_a_record_exactly_at_to_is_excluded(self, db: Session) -> None:
        """The boundary that decides whether adjacent ranges double-count."""
        start = datetime(2026, 8, 10, tzinfo=UTC)
        end = start + timedelta(days=1)
        add_change(db, "2" * 32, actual_end=end, delay=timedelta(0))

        teams = change_activity.team_metrics(db, window(start, end))
        assert sum(team.record_count for team in teams) == 0

    def test_adjacent_ranges_count_a_boundary_record_once(self, db: Session) -> None:
        boundary = datetime(2026, 8, 11, tzinfo=UTC)
        add_change(db, "3" * 32, actual_end=boundary, delay=timedelta(0))

        first = change_activity.team_metrics(db, window(boundary - timedelta(days=1), boundary))
        second = change_activity.team_metrics(db, window(boundary, boundary + timedelta(days=1)))
        counted = sum(t.record_count for t in first) + sum(t.record_count for t in second)
        assert counted == 1

    def test_an_empty_range_returns_no_groups(self, db: Session) -> None:
        add_change(db, "4" * 32, actual_end=datetime(2026, 1, 1, tzinfo=UTC))

        teams = change_activity.team_metrics(
            db, window(datetime(2026, 8, 1, tzinfo=UTC), datetime(2026, 8, 2, tzinfo=UTC))
        )
        assert teams == []


class TestTimeAxes:
    """Two axes, because there are two kinds of question."""

    def test_execution_metrics_use_the_completion_timestamp(self, db: Session) -> None:
        """Planned in January, completed in August: an August delay figure.

        Filtering these by planned start would report the delay in January,
        where it was not yet knowable.
        """
        add_change(
            db,
            "5" * 32,
            planned_start=datetime(2026, 1, 5, tzinfo=UTC),
            actual_end=datetime(2026, 8, 10, tzinfo=UTC),
            delay=timedelta(hours=3),
        )
        august = window(datetime(2026, 8, 1, tzinfo=UTC), datetime(2026, 9, 1, tzinfo=UTC))

        teams = change_activity.team_metrics(db, august)
        assert sum(team.record_count for team in teams) == 1

    def test_volume_metrics_use_the_planned_start(self, db: Session) -> None:
        """The same record is January volume, not August volume."""
        add_change(
            db,
            "5" * 32,
            planned_start=datetime(2026, 1, 5, tzinfo=UTC),
            actual_end=datetime(2026, 8, 10, tzinfo=UTC),
            delay=timedelta(hours=3),
        )
        august = window(datetime(2026, 8, 1, tzinfo=UTC), datetime(2026, 9, 1, tzinfo=UTC))
        january = window(datetime(2026, 1, 1, tzinfo=UTC), datetime(2026, 2, 1, tzinfo=UTC))

        _, august_total = change_activity.volume_by_team(db, august)
        _, january_total = change_activity.volume_by_team(db, january)
        assert august_total == 0
        assert january_total == 1

    def test_an_unfinished_activity_is_volume_but_not_quality(self, db: Session) -> None:
        """Still running: it was scheduled, but there is no delay to report."""
        add_change(
            db,
            "6" * 32,
            planned_start=datetime(2026, 8, 10, tzinfo=UTC),
            actual_end=None,
        )
        august = window(datetime(2026, 8, 1, tzinfo=UTC), datetime(2026, 9, 1, tzinfo=UTC))

        teams = change_activity.team_metrics(db, august)
        _, volume = change_activity.volume_by_team(db, august)
        assert sum(team.record_count for team in teams) == 0
        assert volume == 1

    def test_an_activity_spanning_the_range_does_not_appear(self, db: Session) -> None:
        """Point membership, not overlap.

        Overlap semantics belong to the Phase 18 calendar; a dashboard that
        quietly used them would disagree with it about the same week.
        """
        add_change(
            db,
            "7" * 32,
            planned_start=datetime(2026, 7, 1, tzinfo=UTC),
            planned_end=datetime(2026, 9, 30, tzinfo=UTC),
        )
        august = window(datetime(2026, 8, 1, tzinfo=UTC), datetime(2026, 9, 1, tzinfo=UTC))

        _, volume = change_activity.volume_by_team(db, august)
        assert volume == 0

    def test_a_timeless_record_is_not_reported_against_a_range(self, db: Session) -> None:
        """No range-scoped "excluded" count, because none can be true.

        A record with no axis timestamp has no position on that axis. It is not
        inside the selected window and not outside it - the window simply does
        not apply to it. The old response carried a corpus-wide count of such
        rows next to range-scoped metrics, which read as "and this many were
        left out of the period you chose". That claim was never true, and the
        giveaway is here: the number did not move when the range did.
        """
        add_change(db, "8" * 32, planned_start=None, actual_end=None)
        narrow = window(datetime(2026, 8, 1, tzinfo=UTC), datetime(2026, 8, 2, tzinfo=UTC))
        wide = window(datetime(2020, 1, 1, tzinfo=UTC), datetime(2030, 1, 1, tzinfo=UTC))

        for name, response in (
            ("volume", change_activity.volume_by_team(db, narrow)),
            ("by-type", change_activity.type_counts(db, narrow)),
        ):
            assert len(response) == 2, f"{name} still returns a third exclusion element"

        assert change_activity.volume_by_team(db, narrow) == change_activity.volume_by_team(
            db, wide
        ), "a timeless record must not vary a range-scoped answer"

        summary = change_activity.summary(db, narrow)
        assert not [key for key in summary if "excluded" in key]

        trend = change_activity.type_trend(db, narrow)
        assert "excluded_missing_axis" not in trend


class TestNullMetricsAreNotZero:
    """The most tempting mistake on this page."""

    def test_a_null_metric_is_excluded_from_the_average(self, db: Session) -> None:
        end = datetime(2026, 8, 10, tzinfo=UTC)
        add_change(db, "1" * 32, actual_end=end, unused="40.000")
        add_change(db, "2" * 32, actual_end=end, unused=None)
        august = window(datetime(2026, 8, 1, tzinfo=UTC), datetime(2026, 9, 1, tzinfo=UTC))

        teams = change_activity.team_metrics(db, august)
        team = teams[0]
        # 40, not 20: the NULL is skipped, never treated as a zero.
        assert team.unused.average == pytest.approx(40.0)
        assert team.unused.qualifying == 2
        assert team.unused.contributing == 1

    def test_an_all_null_group_reports_no_average(self, db: Session) -> None:
        end = datetime(2026, 8, 10, tzinfo=UTC)
        add_change(db, "1" * 32, actual_end=end, unused=None)
        august = window(datetime(2026, 8, 1, tzinfo=UTC), datetime(2026, 9, 1, tzinfo=UTC))

        teams = change_activity.team_metrics(db, august)
        assert teams[0].unused.average is None
        assert teams[0].unused.contributing == 0

    def test_zero_and_missing_stay_distinguishable(self, db: Session) -> None:
        """A real zero is a measurement; a NULL is the absence of one."""
        end = datetime(2026, 8, 10, tzinfo=UTC)
        add_change(db, "1" * 32, actual_end=end, exceeded="0.000")
        august = window(datetime(2026, 8, 1, tzinfo=UTC), datetime(2026, 9, 1, tzinfo=UTC))

        teams = change_activity.team_metrics(db, august)
        assert teams[0].exceeded.average == pytest.approx(0.0)
        assert teams[0].exceeded.contributing == 1

    def test_percentages_keep_their_precision(self, db: Session) -> None:
        end = datetime(2026, 8, 10, tzinfo=UTC)
        add_change(db, "1" * 32, actual_end=end, unused="12.345")
        august = window(datetime(2026, 8, 1, tzinfo=UTC), datetime(2026, 9, 1, tzinfo=UTC))

        teams = change_activity.team_metrics(db, august)
        assert teams[0].unused.average == pytest.approx(12.345)

    def test_an_uncapped_exceeded_percentage_survives(self, db: Session) -> None:
        """A 15-minute window that ran two days is a real 19 100 %."""
        end = datetime(2026, 8, 10, tzinfo=UTC)
        add_change(db, "1" * 32, actual_end=end, exceeded="19100.000")
        august = window(datetime(2026, 8, 1, tzinfo=UTC), datetime(2026, 9, 1, tzinfo=UTC))

        teams = change_activity.team_metrics(db, august)
        assert teams[0].exceeded.average == pytest.approx(19100.0)


class TestDurations:
    def test_a_delay_average_is_reported_in_seconds(self, db: Session) -> None:
        end = datetime(2026, 8, 10, tzinfo=UTC)
        add_change(db, "1" * 32, actual_end=end, delay=timedelta(hours=2))
        add_change(db, "2" * 32, actual_end=end, delay=timedelta(hours=4))
        august = window(datetime(2026, 8, 1, tzinfo=UTC), datetime(2026, 9, 1, tzinfo=UTC))

        teams = change_activity.team_metrics(db, august)
        assert teams[0].delay.average == pytest.approx(3 * 3600)

    def test_planned_duration_comes_from_db_duration(self, db: Session) -> None:
        """The ChangeForge planned-duration authority.

        The planned *window* is set to something obviously different, so an
        implementation still computing `end_date - start_date` fails here. That
        was the pre-amendment definition; `end_date` now serves delay alone.
        """
        end = datetime(2026, 8, 10, tzinfo=UTC)
        add_change(
            db,
            "1" * 32,
            planned_start=datetime(2026, 8, 10, 8, 0, tzinfo=UTC),
            planned_end=datetime(2026, 8, 11, 20, 0, tzinfo=UTC),
            planned_duration=timedelta(hours=4),
            actual_end=end,
        )
        august = window(datetime(2026, 8, 1, tzinfo=UTC), datetime(2026, 9, 1, tzinfo=UTC))

        teams = change_activity.team_metrics(db, august)
        assert teams[0].planned_duration.average == pytest.approx(4 * 3600)

    def test_a_non_positive_planned_window_contributes_nothing(self, db: Session) -> None:
        """Phase 06 returns NULL rather than fabricating a divisor."""
        end = datetime(2026, 8, 10, tzinfo=UTC)
        add_change(
            db,
            "1" * 32,
            planned_start=datetime(2026, 8, 10, 12, 0, tzinfo=UTC),
            planned_end=datetime(2026, 8, 10, 12, 0, tzinfo=UTC),
            actual_end=end,
        )
        august = window(datetime(2026, 8, 1, tzinfo=UTC), datetime(2026, 9, 1, tzinfo=UTC))

        teams = change_activity.team_metrics(db, august)
        assert teams[0].planned_duration.average is None
        assert teams[0].planned_duration.contributing == 0


class TestOnTimeRate:
    def test_zero_delay_counts_as_on_time(self, db: Session) -> None:
        """Phase 06 floors delay at zero, so early finishing is zero delay."""
        end = datetime(2026, 8, 10, tzinfo=UTC)
        add_change(db, "1" * 32, actual_end=end, delay=timedelta(0))
        add_change(db, "2" * 32, actual_end=end, delay=timedelta(0))
        add_change(db, "3" * 32, actual_end=end, delay=timedelta(hours=1))
        august = window(datetime(2026, 8, 1, tzinfo=UTC), datetime(2026, 9, 1, tzinfo=UTC))

        teams = change_activity.team_metrics(db, august)
        assert teams[0].on_time.average == pytest.approx(2 / 3)

    def test_a_null_delay_leaves_both_sides_of_the_ratio(self, db: Session) -> None:
        """No planned end is neither on time nor late."""
        end = datetime(2026, 8, 10, tzinfo=UTC)
        add_change(db, "1" * 32, actual_end=end, delay=timedelta(0))
        add_change(db, "2" * 32, actual_end=end, delay=None)
        august = window(datetime(2026, 8, 1, tzinfo=UTC), datetime(2026, 9, 1, tzinfo=UTC))

        teams = change_activity.team_metrics(db, august)
        assert teams[0].on_time.average == pytest.approx(1.0)
        assert teams[0].on_time.contributing == 1
        assert teams[0].on_time.qualifying == 2

    def test_no_delays_at_all_reports_no_rate(self, db: Session) -> None:
        end = datetime(2026, 8, 10, tzinfo=UTC)
        add_change(db, "1" * 32, actual_end=end, delay=None)
        august = window(datetime(2026, 8, 1, tzinfo=UTC), datetime(2026, 9, 1, tzinfo=UTC))

        teams = change_activity.team_metrics(db, august)
        assert teams[0].on_time.average is None


class TestTeamGrouping:
    def test_a_mapped_team_resolves_to_its_display_name(self, db: Session) -> None:
        add_team(db, "platform", "פלטפורמה", TEAM_A)
        add_change(db, "1" * 32, team=TEAM_A, actual_end=datetime(2026, 8, 10, tzinfo=UTC))
        august = window(datetime(2026, 8, 1, tzinfo=UTC), datetime(2026, 9, 1, tzinfo=UTC))

        teams = change_activity.team_metrics(db, august)
        assert teams[0].team_name == "פלטפורמה"
        assert teams[0].mapping_status == "mapped"

    def test_an_unmapped_group_is_reported_as_itself(self, db: Session) -> None:
        """Never dropped, never given an invented name.

        Dropping it removes real work from the page; naming it would be a
        fabrication.
        """
        add_change(db, "1" * 32, team=TEAM_B, actual_end=datetime(2026, 8, 10, tzinfo=UTC))
        august = window(datetime(2026, 8, 1, tzinfo=UTC), datetime(2026, 9, 1, tzinfo=UTC))

        teams = change_activity.team_metrics(db, august)
        assert len(teams) == 1
        assert teams[0].team_id == TEAM_B
        assert teams[0].team_name is None
        assert teams[0].mapping_status == "unmapped"

    def test_a_null_assignment_group_is_its_own_bucket(self, db: Session) -> None:
        add_change(db, "1" * 32, team=None, actual_end=datetime(2026, 8, 10, tzinfo=UTC))
        august = window(datetime(2026, 8, 1, tzinfo=UTC), datetime(2026, 9, 1, tzinfo=UTC))

        teams = change_activity.team_metrics(db, august)
        assert len(teams) == 1
        assert teams[0].team_id is None
        # Not a mapping failure: ServiceNow never assigned this work, and
        # calling that "unmapped" would send someone looking for a team row
        # that should not exist.
        assert teams[0].mapping_status == "none"

    def test_two_teams_mapping_one_group_do_not_inflate_counts(self, db: Session) -> None:
        """The join hazard, stated as a test.

        `teams.servicenow_group_sys_id` has no unique constraint. Joining it to
        `change_request` before aggregating multiplies rows, and every count
        and average silently doubles.
        """
        add_team(db, "first", "ראשון", TEAM_A)
        add_team(db, "second", "שני", TEAM_A)
        add_change(
            db, "1" * 32, team=TEAM_A, actual_end=datetime(2026, 8, 10, tzinfo=UTC), unused="40.000"
        )
        august = window(datetime(2026, 8, 1, tzinfo=UTC), datetime(2026, 9, 1, tzinfo=UTC))

        teams = change_activity.team_metrics(db, august)
        assert len(teams) == 1
        assert teams[0].record_count == 1, "a duplicate mapping inflated the count"
        assert teams[0].unused.average == pytest.approx(40.0)

    def test_conflicting_mappings_are_reported_as_ambiguous(self, db: Session) -> None:
        """Two active teams claiming one group: say so, do not pick one.

        Choosing by lowest `teams.id` would be perfectly deterministic and
        perfectly unfounded - nothing makes the older row the true owner. A
        wrong team name attached to another team's work is worse than an
        admission of ambiguity, because nobody can see that it is wrong.
        """
        add_team(db, "first", "ראשון", TEAM_A)
        add_team(db, "second", "שני", TEAM_A)
        add_change(db, "1" * 32, team=TEAM_A, actual_end=datetime(2026, 8, 10, tzinfo=UTC))
        august = window(datetime(2026, 8, 1, tzinfo=UTC), datetime(2026, 9, 1, tzinfo=UTC))

        teams = change_activity.team_metrics(db, august)
        assert teams[0].mapping_status == "ambiguous"
        assert teams[0].team_name is None, "a contested group must not show either claimant"
        assert teams[0].team_id == TEAM_A, "machine identity survives, so the row is traceable"

    def test_insertion_order_cannot_decide_which_team_is_shown(self, db: Session) -> None:
        """The mutation guard for the lowest-id rule.

        If resolution ever goes back to picking a winner by id, one of these
        two orderings produces a name and this fails.
        """
        add_team(db, "second", "שני", TEAM_A)
        add_team(db, "first", "ראשון", TEAM_A)
        add_change(db, "1" * 32, team=TEAM_A, actual_end=datetime(2026, 8, 10, tzinfo=UTC))
        august = window(datetime(2026, 8, 1, tzinfo=UTC), datetime(2026, 9, 1, tzinfo=UTC))

        teams = change_activity.team_metrics(db, august)
        assert teams[0].mapping_status == "ambiguous"
        assert teams[0].team_name is None

    def test_identical_names_are_not_ambiguous(self, db: Session) -> None:
        """The one objective exception.

        Two rows, same display name: whichever is "chosen", the answer is the
        same string. There is nothing for a reader to be misled about.
        """
        add_team(db, "primary", "פלטפורמה", TEAM_A)
        add_team(db, "duplicate", "פלטפורמה", TEAM_A)
        add_change(db, "1" * 32, team=TEAM_A, actual_end=datetime(2026, 8, 10, tzinfo=UTC))
        august = window(datetime(2026, 8, 1, tzinfo=UTC), datetime(2026, 9, 1, tzinfo=UTC))

        teams = change_activity.team_metrics(db, august)
        assert teams[0].mapping_status == "mapped"
        assert teams[0].team_name == "פלטפורמה"

    def test_an_ambiguous_mapping_still_does_not_inflate_numbers(self, db: Session) -> None:
        """Ambiguity is a labelling problem, never an arithmetic one."""
        add_team(db, "first", "ראשון", TEAM_A)
        add_team(db, "second", "שני", TEAM_A)
        add_change(
            db, "1" * 32, team=TEAM_A, actual_end=datetime(2026, 8, 10, tzinfo=UTC), unused="40.000"
        )
        august = window(datetime(2026, 8, 1, tzinfo=UTC), datetime(2026, 9, 1, tzinfo=UTC))

        teams = change_activity.team_metrics(db, august)
        assert len(teams) == 1
        assert teams[0].record_count == 1
        assert teams[0].unused.average == pytest.approx(40.0)

    def test_an_inactive_duplicate_does_not_create_ambiguity(self, db: Session) -> None:
        """Only active teams can contest a group."""
        add_team(db, "current", "נוכחי", TEAM_A)
        retired = Team(team_key="retired", display_name="ישן", servicenow_group_sys_id=TEAM_A)
        retired.active = False
        db.add(retired)
        add_change(db, "1" * 32, team=TEAM_A, actual_end=datetime(2026, 8, 10, tzinfo=UTC))
        db.flush()
        august = window(datetime(2026, 8, 1, tzinfo=UTC), datetime(2026, 9, 1, tzinfo=UTC))

        teams = change_activity.team_metrics(db, august)
        assert teams[0].mapping_status == "mapped"
        assert teams[0].team_name == "נוכחי"

    def test_ambiguity_reaches_volume_and_delayed_lists_too(self, db: Session) -> None:
        """One resolution rule, applied everywhere a team is named."""
        add_team(db, "first", "ראשון", TEAM_A)
        add_team(db, "second", "שני", TEAM_A)
        add_change(
            db,
            "1" * 32,
            team=TEAM_A,
            planned_start=datetime(2026, 8, 10, tzinfo=UTC),
            actual_end=datetime(2026, 8, 10, tzinfo=UTC),
            delay=timedelta(hours=3),
        )
        august = window(datetime(2026, 8, 1, tzinfo=UTC), datetime(2026, 9, 1, tzinfo=UTC))

        volume, _ = change_activity.volume_by_team(db, august)
        assert volume[0]["mapping_status"] == "ambiguous"
        assert volume[0]["team_name"] is None

        delayed = change_activity.longest_delayed(db, august)
        assert delayed[0]["mapping_status"] == "ambiguous"
        assert delayed[0]["team_name"] is None

    def test_an_inactive_team_does_not_supply_a_name(self, db: Session) -> None:
        team = Team(team_key="old", display_name="ישן", servicenow_group_sys_id=TEAM_A)
        team.active = False
        db.add(team)
        add_change(db, "1" * 32, team=TEAM_A, actual_end=datetime(2026, 8, 10, tzinfo=UTC))
        db.flush()
        august = window(datetime(2026, 8, 1, tzinfo=UTC), datetime(2026, 9, 1, tzinfo=UTC))

        teams = change_activity.team_metrics(db, august)
        assert teams[0].mapping_status == "unmapped"


class TestChangeTypes:
    def test_counts_are_exact_and_labelled_in_hebrew(self, db: Session) -> None:
        planned = datetime(2026, 8, 10, tzinfo=UTC)
        add_change(db, "1" * 32, planned_start=planned, change_type="מיגרציה")
        add_change(db, "2" * 32, planned_start=planned, change_type="מיגרציה")
        add_change(db, "3" * 32, planned_start=planned, change_type="שדרוג")
        august = window(datetime(2026, 8, 1, tzinfo=UTC), datetime(2026, 9, 1, tzinfo=UTC))

        buckets, total = change_activity.type_counts(db, august)
        by_key = {bucket["type_key"]: bucket for bucket in buckets}
        assert by_key["מיגרציה"]["count"] == 2
        assert by_key["שדרוג"]["count"] == 1
        assert by_key["מיגרציה"]["label"] == "מיגרציה"
        assert total == 3

    def test_an_unclassified_change_contributes_to_no_type_bucket(self, db: Session) -> None:
        """ChangeForge supersedes the explicit "unclassified" category.

        A row contributes to a metric only when the field that metric needs is
        present, and a change with no classification does not have a type. It
        is not merged into a real type and it is not given one of its own: it
        simply is not part of the answer to "how many of each type".

        This matters most right after cutover, when the entire retained
        baseline is deliberately unclassified. An unclassified bucket would
        then dominate the chart with rows CloudVision has explicitly decided
        not to classify.
        """
        planned = datetime(2026, 8, 10, tzinfo=UTC)
        add_change(db, "1" * 32, planned_start=planned, change_type=None)
        august = window(datetime(2026, 8, 1, tzinfo=UTC), datetime(2026, 9, 1, tzinfo=UTC))

        buckets, total = change_activity.type_counts(db, august)
        assert buckets == []
        assert total == 0

    def test_an_unclassified_change_still_counts_as_volume(self, db: Session) -> None:
        """Metric eligibility is per metric, never a blanket exclusion.

        A volume count must not vanish because a row has no classification -
        the row is real, it was scheduled, and volume does not need a type.
        """
        planned = datetime(2026, 8, 10, tzinfo=UTC)
        add_change(db, "1" * 32, planned_start=planned, change_type=None)
        august = window(datetime(2026, 8, 1, tzinfo=UTC), datetime(2026, 9, 1, tzinfo=UTC))

        _, volume_total = change_activity.volume_by_team(db, august)
        assert volume_total == 1

    def test_categories_keep_a_stable_order(self, db: Session) -> None:
        """Ordered by the Phase 07 seed, so a bar does not move when a count does."""
        planned = datetime(2026, 8, 10, tzinfo=UTC)
        add_change(db, "1" * 32, planned_start=planned, change_type="שדרוג")
        add_change(db, "2" * 32, planned_start=planned, change_type="שדרוג")
        add_change(db, "3" * 32, planned_start=planned, change_type="תחזוקה")
        august = window(datetime(2026, 8, 1, tzinfo=UTC), datetime(2026, 9, 1, tzinfo=UTC))

        buckets, _ = change_activity.type_counts(db, august)
        # maintenance sorts before upgrade despite having fewer records.
        assert [bucket["type_key"] for bucket in buckets] == ["תחזוקה", "שדרוג"]

    def test_only_classified_changes_reach_the_type_buckets(self, db: Session) -> None:
        planned = datetime(2026, 8, 10, tzinfo=UTC)
        add_change(db, "1" * 32, planned_start=planned, change_type=None)
        add_change(db, "2" * 32, planned_start=planned, change_type="תחזוקה")
        august = window(datetime(2026, 8, 1, tzinfo=UTC), datetime(2026, 9, 1, tzinfo=UTC))

        buckets, total = change_activity.type_counts(db, august)
        assert [bucket["type_key"] for bucket in buckets] == ["תחזוקה"]
        assert total == 1


class TestTrendBucketing:
    def test_granularity_follows_the_span(self, db: Session) -> None:
        base = datetime(2026, 8, 1, tzinfo=UTC)
        assert change_activity.bucket_size(window(base, base + timedelta(days=7))) == "day"
        assert change_activity.bucket_size(window(base, base + timedelta(days=90))) == "week"
        assert change_activity.bucket_size(window(base, base + timedelta(days=300))) == "month"

    def test_week_buckets_start_on_sunday(self, db: Session) -> None:
        """PostgreSQL's `date_trunc('week')` starts on Monday.

        The accepted CloudVision week - and the Phase 12 `Last week` preset -
        starts on Sunday. Using `date_trunc` directly yields a trend that
        disagrees, by one day, with the filter that produced it.
        """
        # Wednesday 12 August 2026, local.
        add_change(
            db,
            "1" * 32,
            planned_start=datetime(2026, 8, 12, 9, 0, tzinfo=UTC),
            change_type="מיגרציה",
        )
        span = window(datetime(2026, 7, 1, tzinfo=UTC), datetime(2026, 9, 1, tzinfo=UTC))

        trend = change_activity.type_trend(db, span)
        assert trend["bucket"] == "week"
        occupied = [point for point in trend["points"] if point["total"] > 0]
        assert len(occupied) == 1
        start = datetime.fromisoformat(occupied[0]["bucket_start"])
        assert start.strftime("%A") == "Sunday"
        assert start.date().isoformat() == "2026-08-09"

    def test_day_buckets_use_the_application_timezone(self, db: Session) -> None:
        """22:00 UTC is already the next day in Jerusalem.

        Bucketing in UTC would file this under the 11th; the local day it
        belongs to is the 12th.
        """
        add_change(
            db,
            "1" * 32,
            planned_start=datetime(2026, 8, 11, 22, 0, tzinfo=UTC),
            change_type="מיגרציה",
        )
        span = window(datetime(2026, 8, 1, tzinfo=UTC), datetime(2026, 8, 20, tzinfo=UTC))

        trend = change_activity.type_trend(db, span)
        occupied = [point for point in trend["points"] if point["total"] > 0]
        start = datetime.fromisoformat(occupied[0]["bucket_start"])
        assert start.date().isoformat() == "2026-08-12"

    def test_quiet_buckets_are_present_as_zeroes(self, db: Session) -> None:
        """A gap the chart interpolates through is a different claim.

        The range is local-midnight aligned, as every Phase 12 preset is:
        00:00 on 1 August in Jerusalem is 21:00 UTC on 31 July.
        """
        add_change(
            db,
            "1" * 32,
            planned_start=datetime(2026, 8, 2, 9, 0, tzinfo=UTC),
            change_type="מיגרציה",
        )
        span = window(
            datetime(2026, 7, 31, 21, 0, tzinfo=UTC),
            datetime(2026, 8, 7, 21, 0, tzinfo=UTC),
        )

        trend = change_activity.type_trend(db, span)
        assert len(trend["points"]) == 7
        assert sum(1 for point in trend["points"] if point["total"] == 0) == 6

    def test_a_range_not_aligned_to_local_midnight_still_covers_every_day(
        self, db: Session
    ) -> None:
        """A partial first or last day is still a bucket.

        Custom ranges from the UI are always local-midnight aligned, but the
        contract should not depend on that: a bucket that a record could fall
        into must exist, or the record would have nowhere to be counted.
        """
        span = window(datetime(2026, 8, 1, tzinfo=UTC), datetime(2026, 8, 8, tzinfo=UTC))

        trend = change_activity.type_trend(db, span)
        starts = [point["bucket_start"][:10] for point in trend["points"]]
        assert starts[0] == "2026-08-01"
        assert starts[-1] == "2026-08-08"

    def test_buckets_are_chronological(self, db: Session) -> None:
        add_change(db, "1" * 32, planned_start=datetime(2026, 8, 2, 9, 0, tzinfo=UTC))
        span = window(datetime(2026, 8, 1, tzinfo=UTC), datetime(2026, 8, 8, tzinfo=UTC))

        starts = [point["bucket_start"] for point in change_activity.type_trend(db, span)["points"]]
        assert starts == sorted(starts)


class TestSummary:
    def test_it_reports_both_populations_separately(self, db: Session) -> None:
        """They are different sets of records and are never merged into one."""
        add_change(db, "1" * 32, planned_start=datetime(2026, 8, 5, tzinfo=UTC), actual_end=None)
        add_change(
            db,
            "2" * 32,
            planned_start=None,
            actual_end=datetime(2026, 8, 10, tzinfo=UTC),
            delay=timedelta(0),
        )
        august = window(datetime(2026, 8, 1, tzinfo=UTC), datetime(2026, 9, 1, tzinfo=UTC))

        data = change_activity.summary(db, august)
        assert data["scheduled_count"] == 1
        assert data["completed_count"] == 1

    def test_an_empty_range_yields_no_averages(self, db: Session) -> None:
        august = window(datetime(2026, 8, 1, tzinfo=UTC), datetime(2026, 9, 1, tzinfo=UTC))

        data = change_activity.summary(db, august)
        assert data["completed_count"] == 0
        assert data["unused"].average is None
        assert data["on_time"].average is None


class TestLongestDelayed:
    def test_it_returns_the_most_delayed_first(self, db: Session) -> None:
        end = datetime(2026, 8, 10, tzinfo=UTC)
        add_change(db, "1" * 32, actual_end=end, delay=timedelta(hours=1), number="CHG0000001")
        add_change(db, "2" * 32, actual_end=end, delay=timedelta(hours=9), number="CHG0000002")
        august = window(datetime(2026, 8, 1, tzinfo=UTC), datetime(2026, 9, 1, tzinfo=UTC))

        rows = change_activity.longest_delayed(db, august)
        assert [row["number"] for row in rows] == ["CHG0000002", "CHG0000001"]
        assert rows[0]["delay_seconds"] == pytest.approx(9 * 3600)

    def test_records_without_a_delay_are_absent(self, db: Session) -> None:
        end = datetime(2026, 8, 10, tzinfo=UTC)
        add_change(db, "1" * 32, actual_end=end, delay=None)
        august = window(datetime(2026, 8, 1, tzinfo=UTC), datetime(2026, 9, 1, tzinfo=UTC))

        assert change_activity.longest_delayed(db, august) == []

    def test_the_limit_is_capped(self, db: Session) -> None:
        """A list, not an export."""
        end = datetime(2026, 8, 10, tzinfo=UTC)
        for index in range(60):
            add_change(db, f"{index:032d}", actual_end=end, delay=timedelta(minutes=index + 1))
        august = window(datetime(2026, 8, 1, tzinfo=UTC), datetime(2026, 9, 1, tzinfo=UTC))

        rows = change_activity.longest_delayed(db, august, limit=1000)
        assert len(rows) == change_activity.MAX_ACTIVITY_LIMIT


class TestCancelledActivitiesAreExcluded:
    """Scheduled volume counts what was scheduled, cancellations included.

    This is a deliberate decision, not an oversight. "How much work did we plan
    for August" is a question about planning, and a change that was booked and
    then called off was still planned - dropping it would quietly rewrite the
    plan after the fact and make capacity look smaller than it was.

    What the decision requires is that the page *say so*, which is the
    frontend's half of this finding. What it requires here is that the
    population actually be what is claimed.
    """

    def test_a_cancelled_change_contributes_to_no_graph_at_all(self, db: Session) -> None:
        """ChangeForge supersedes the earlier "cancelled still counts" contract.

        The previous reading was that a cancelled change was still *planned*,
        so it belonged in scheduled volume. The amendment is stronger and
        simpler: a cancelled activity contributes to zero Change graphs and
        statistics, because it did not happen. Counting it as scheduled work
        overstates what a team took on.
        """
        add_change(
            db,
            "1" * 32,
            team=TEAM_A,
            planned_start=datetime(2026, 8, 10, tzinfo=UTC),
            planned_end=datetime(2026, 8, 10, 4, tzinfo=UTC),
            change_type="תחזוקה",
            state=CHANGE_STATE_CANCELED,
        )
        august = window(datetime(2026, 8, 1, tzinfo=UTC), datetime(2026, 9, 1, tzinfo=UTC))

        _, type_total = change_activity.type_counts(db, august)
        assert type_total == 0

        _, volume_total = change_activity.volume_by_team(db, august)
        assert volume_total == 0

        trend = change_activity.type_trend(db, august)
        assert sum(point["total"] for point in trend["points"]) == 0

    def test_a_cancelled_row_is_excluded_even_with_valid_metrics(self, db: Session) -> None:
        """The exclusion is by state, not by whether the numbers look usable.

        A change cancelled after it ran can carry a perfectly valid delay. It
        still contributes nothing: the exclusion is a statement about what the
        activity was, not about what happened to be measured.
        """
        add_change(
            db,
            "2" * 32,
            team=TEAM_A,
            planned_start=datetime(2026, 8, 10, tzinfo=UTC),
            planned_end=datetime(2026, 8, 10, 4, tzinfo=UTC),
            actual_end=datetime(2026, 8, 10, 5, tzinfo=UTC),
            delay=timedelta(hours=1),
            unused="0.000",
            change_type="תחזוקה",
            state=CHANGE_STATE_CANCELED,
        )
        august = window(datetime(2026, 8, 1, tzinfo=UTC), datetime(2026, 9, 1, tzinfo=UTC))

        assert change_activity.team_metrics(db, august) == []
        assert change_activity.longest_delayed(db, august) == []
        assert change_activity.summary(db, august)["delay"].average is None

    def test_a_cancelled_change_contributes_nothing_to_execution_quality(self, db: Session) -> None:
        """It never ran, so it has no execution facts - and none are invented.

        Under ChangeForge the scheduled count excludes it too, which is the
        part that changed: it is not planned work that was carried, it is
        planned work that was abandoned.
        """
        add_change(
            db,
            "1" * 32,
            team=TEAM_A,
            planned_start=datetime(2026, 8, 10, tzinfo=UTC),
            planned_end=datetime(2026, 8, 10, 4, tzinfo=UTC),
            actual_end=None,
            state=CHANGE_STATE_CANCELED,
        )
        august = window(datetime(2026, 8, 1, tzinfo=UTC), datetime(2026, 9, 1, tzinfo=UTC))

        teams = change_activity.team_metrics(db, august)
        assert teams == [], "a cancelled change entered an execution-quality population"

        summary = change_activity.summary(db, august)
        assert summary["completed_count"] == 0
        assert summary["scheduled_count"] == 0
        assert summary["delay"].average is None

    def test_a_non_cancelled_change_with_an_unknown_state_still_counts(self, db: Session) -> None:
        """A NULL state is not a cancellation.

        `state != 4` is NULL for a NULL state, so a naive exclusion silently
        drops these from every chart. A change that has not told us its state
        is still a change that exists.
        """
        add_change(
            db,
            "3" * 32,
            team=TEAM_A,
            planned_start=datetime(2026, 8, 10, tzinfo=UTC),
            change_type="תחזוקה",
            state=None,
        )
        august = window(datetime(2026, 8, 1, tzinfo=UTC), datetime(2026, 9, 1, tzinfo=UTC))

        _, volume_total = change_activity.volume_by_team(db, august)
        assert volume_total == 1


class TestTrendEmptiness:
    """A quiet interior bucket and an entirely quiet range are different."""

    def test_an_entirely_quiet_range_produces_no_series(self, db: Session) -> None:
        """Nothing scheduled at all: there is no line to draw.

        The points are still zero-filled - that part is right - but with no
        series there is nothing to plot them against, and a chart frame with
        axes and no data reads as "loaded successfully, activity was zero"
        rather than "there is nothing here".
        """
        august = window(datetime(2026, 8, 1, tzinfo=UTC), datetime(2026, 9, 1, tzinfo=UTC))

        trend = change_activity.type_trend(db, august)
        assert trend["types"] == []
        assert trend["points"], "buckets are still emitted"
        assert all(point["total"] == 0 for point in trend["points"])

    def test_a_quiet_interior_bucket_stays_a_real_zero(self, db: Session) -> None:
        """The zero-fill this finding must not break."""
        add_change(
            db,
            "1" * 32,
            planned_start=datetime(2026, 8, 3, 9, tzinfo=UTC),
            change_type="תחזוקה",
        )
        add_change(
            db,
            "2" * 32,
            planned_start=datetime(2026, 8, 6, 9, tzinfo=UTC),
            change_type="תחזוקה",
        )
        span = window(datetime(2026, 8, 2, 21, tzinfo=UTC), datetime(2026, 8, 9, 21, tzinfo=UTC))

        trend = change_activity.type_trend(db, span)
        assert trend["types"], "a real series exists, so this is not an empty trend"
        totals = [point["total"] for point in trend["points"]]
        assert 0 in totals, "a quiet day between two busy ones must remain a zero"
        assert sum(totals) == 2


class TestBucketGranularityBoundaries:
    """The exact thresholds, pinned at the edges rather than near them."""

    def test_exactly_31_days_is_daily(self) -> None:
        start = datetime(2026, 3, 1, tzinfo=UTC)
        assert change_activity.bucket_size(window(start, start + timedelta(days=31))) == "day"

    def test_just_over_31_days_is_weekly(self) -> None:
        start = datetime(2026, 3, 1, tzinfo=UTC)
        span = window(start, start + timedelta(days=31, seconds=1))
        assert change_activity.bucket_size(span) == "week"

    def test_exactly_184_days_is_weekly(self) -> None:
        start = datetime(2026, 3, 1, tzinfo=UTC)
        assert change_activity.bucket_size(window(start, start + timedelta(days=184))) == "week"

    def test_just_over_184_days_is_monthly(self) -> None:
        start = datetime(2026, 3, 1, tzinfo=UTC)
        span = window(start, start + timedelta(days=184, seconds=1))
        assert change_activity.bucket_size(span) == "month"

    def test_a_dst_transition_does_not_shift_a_daily_bucket(self, db: Session) -> None:
        """Israel moves to DST on 27 March 2026, so that local day is 23 hours.

        Bucketing in the application timezone is the whole point: a change at
        09:00 local on the 27th belongs to the 27th, whatever UTC offset was in
        force that morning.
        """
        add_change(
            db,
            "1" * 32,
            planned_start=datetime(2026, 3, 27, 6, 0, tzinfo=UTC),
            change_type="תחזוקה",
        )
        span = window(
            datetime(2026, 3, 26, 22, 0, tzinfo=UTC),
            datetime(2026, 3, 29, 21, 0, tzinfo=UTC),
        )

        trend = change_activity.type_trend(db, span)
        assert change_activity.bucket_size(span) == "day"
        occupied = [point for point in trend["points"] if point["total"]]
        assert len(occupied) == 1
        assert occupied[0]["bucket_start"].startswith("2026-03-27")


class TestClassificationAuthorityIsBehavioural:
    """The accepted column decides the type, proved by changing everything else.

    Source inspection shows the query reads `db_change_type`. This shows that
    nothing *else* can move the number: the classification history is rewritten
    underneath a change while its accepted column stays put, and the dashboard
    does not budge.
    """

    @staticmethod
    def _classify(
        db: Session,
        change: str,
        value: str,
        *,
        confidence: str,
        status: str,
        is_current: bool = True,
    ) -> None:
        db.add(
            ChangeClassification(
                change_sys_id=change,
                classification_type=CLASSIFICATION_TYPE_CHANGE_TYPE,
                classification_value=value,
                confidence=Decimal(confidence),
                status=status,
                is_current=is_current,
            )
        )
        db.flush()

    def test_a_contradictory_classification_history_changes_nothing(self, db: Session) -> None:
        change = "1" * 32
        add_change(
            db,
            change,
            planned_start=datetime(2026, 8, 10, tzinfo=UTC),
            change_type="תחזוקה",
        )
        # A rejected low-confidence attempt naming a different type, and a
        # superseded accepted one naming a third. Neither is the authority.
        # `low_confidence` is the real below-threshold status: recorded as
        # evidence, never promoted to the accepted column.
        #
        # These name *retired* legacy keys on purpose. ChangeForge keeps those
        # lookup rows precisely so historical classifications stay structurally
        # valid, and a retired value reaching the dashboard would be the exact
        # failure the demotion exists to prevent.
        self._classify(db, change, "upgrade", confidence="0.2000", status="low_confidence")
        self._classify(
            db, change, "migration", confidence="0.9900", status="accepted", is_current=False
        )
        august = window(datetime(2026, 8, 1, tzinfo=UTC), datetime(2026, 9, 1, tzinfo=UTC))

        types, total = change_activity.type_counts(db, august)
        assert total == 1
        assert [(bucket["type_key"], bucket["count"]) for bucket in types] == [("תחזוקה", 1)]

    def test_rewriting_the_history_does_not_move_the_dashboard(self, db: Session) -> None:
        """The same query, before and after the history changes."""
        change = "2" * 32
        add_change(
            db,
            change,
            planned_start=datetime(2026, 8, 10, tzinfo=UTC),
            change_type="תחזוקה",
        )
        august = window(datetime(2026, 8, 1, tzinfo=UTC), datetime(2026, 9, 1, tzinfo=UTC))
        before, _ = change_activity.type_counts(db, august)

        # Re-classified three times, each superseding the last - the schema
        # permits only one current row per change, which is how the real
        # classifier records a re-run.
        for value in ("upgrade", "migration", "decommissioning"):
            db.execute(
                text(
                    "UPDATE change_classifications SET is_current = false"
                    " WHERE change_sys_id = :sys_id"
                ),
                {"sys_id": change},
            )
            self._classify(db, change, value, confidence="0.9900", status="accepted")

        after, _ = change_activity.type_counts(db, august)
        assert before == after
        assert [bucket["type_key"] for bucket in after] == ["תחזוקה"]

    def test_the_trend_reads_the_accepted_column_too(self, db: Session) -> None:
        change = "3" * 32
        add_change(
            db,
            change,
            planned_start=datetime(2026, 8, 10, tzinfo=UTC),
            change_type="תחזוקה",
        )
        self._classify(db, change, "upgrade", confidence="0.9900", status="accepted")
        august = window(datetime(2026, 8, 1, tzinfo=UTC), datetime(2026, 9, 1, tzinfo=UTC))

        trend = change_activity.type_trend(db, august)
        assert [series["type_key"] for series in trend["types"]] == ["תחזוקה"]


class TestTheDashboardNeverWrites:
    """Every statement the six endpoints send to PostgreSQL is a SELECT.

    Observed on the real connection rather than inferred from the source or
    from the HTTP verb: a GET handler issuing
    `session.execute(text("DELETE FROM change_request"))` would satisfy both of
    those and still empty the mirror table.
    """

    WRITE_VERBS = (
        "INSERT",
        "UPDATE",
        "DELETE",
        "MERGE",
        "TRUNCATE",
        "CREATE",
        "ALTER",
        "DROP",
        "GRANT",
        "COPY",
    )

    @staticmethod
    def _capture(db: Session, run) -> list[str]:
        """Statements issued inside one call, and only inside it.

        The listener is attached immediately before and removed immediately
        after, so fixture inserts and Alembic's setup never enter the sample.
        """
        statements: list[str] = []
        connection = db.connection()

        def record(conn, cursor, statement, parameters, context, executemany):  # noqa: ANN001
            statements.append(statement)

        event.listen(connection.engine, "before_cursor_execute", record)
        try:
            run()
        finally:
            event.remove(connection.engine, "before_cursor_execute", record)
        return statements

    @pytest.mark.parametrize(
        "name",
        ["summary", "by-team", "by-type", "volume", "trend", "longest-delayed"],
    )
    def test_an_endpoint_issues_only_select_statements(self, db: Session, name: str) -> None:
        august = window(datetime(2026, 8, 1, tzinfo=UTC), datetime(2026, 9, 1, tzinfo=UTC))
        add_change(
            db,
            "4" * 32,
            planned_start=datetime(2026, 8, 10, tzinfo=UTC),
            actual_end=datetime(2026, 8, 11, tzinfo=UTC),
            delay=timedelta(hours=1),
            change_type="תחזוקה",
        )
        calls = {
            "summary": lambda: change_activity.summary(db, august),
            "by-team": lambda: change_activity.team_metrics(db, august),
            "by-type": lambda: change_activity.type_counts(db, august),
            "volume": lambda: change_activity.volume_by_team(db, august),
            "trend": lambda: change_activity.type_trend(db, august),
            "longest-delayed": lambda: change_activity.longest_delayed(db, august),
        }

        statements = self._capture(db, calls[name])
        assert statements, f"{name} issued no statement at all"
        for statement in statements:
            first = statement.strip().split(None, 1)[0].upper()
            assert first == "SELECT", f"{name} issued: {statement.strip()[:120]}"
            words = set(re.findall(r"[A-Z]+", statement.upper()))
            offending = words & set(self.WRITE_VERBS)
            assert not offending, f"{name} statement contains {sorted(offending)}"

    def test_the_source_rows_are_untouched_by_a_full_page_render(self, db: Session) -> None:
        """Belt and braces: the data is identical afterwards.

        Weaker than statement observation on its own - a write that modified
        and restored a row would pass - which is why it accompanies the check
        above rather than replacing it.
        """
        add_change(
            db,
            "5" * 32,
            planned_start=datetime(2026, 8, 10, tzinfo=UTC),
            actual_end=datetime(2026, 8, 11, tzinfo=UTC),
            delay=timedelta(hours=2),
            change_type="תחזוקה",
        )
        august = window(datetime(2026, 8, 1, tzinfo=UTC), datetime(2026, 9, 1, tzinfo=UTC))
        snapshot = db.execute(
            text("SELECT sys_id, db_change_type, db_actual_end_date FROM change_request ORDER BY 1")
        ).all()

        change_activity.summary(db, august)
        change_activity.team_metrics(db, august)
        change_activity.type_counts(db, august)
        change_activity.volume_by_team(db, august)
        change_activity.type_trend(db, august)
        change_activity.longest_delayed(db, august)

        after = db.execute(
            text("SELECT sys_id, db_change_type, db_actual_end_date FROM change_request ORDER BY 1")
        ).all()
        assert after == snapshot
