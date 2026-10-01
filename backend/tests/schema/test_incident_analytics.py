"""Incident analytics, against real PostgreSQL.

These pin the decisions that become invisible once a chart renders: which
timestamp decided membership, what happens to an impossible duration, whether
"currently open" quietly started following the date filter.

The recurring theme is that every one of these failure modes produces a
*plausible* dashboard. A duration averaged from the sync watermark still draws
bars. A snapshot filtered by the range still returns numbers. An inverted
interval counted as zero still lowers a mean in a believable direction. So the
assertions below are about meaning, not shape.
"""

from __future__ import annotations

from collections.abc import Iterator
from datetime import UTC, datetime, timedelta

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import Engine, text
from sqlalchemy.orm import Session

from app.api.deps import get_db
from app.main import create_app
from app.models.organization import Team
from app.models.servicenow import Incident, SysUserGroup
from app.schemas.time_range import TimeRange
from app.services.analytics import incident_activity
from app.services.analytics.common import team_options

pytestmark = pytest.mark.integration

TZ = "Asia/Jerusalem"
TEAM_A = "a" * 32
TEAM_B = "b" * 32
TEAM_C = "c" * 32

#: Sunday 9 August 2026, 00:00 Jerusalem = 21:00 UTC on the 8th.
WEEK_START = datetime(2026, 8, 8, 21, 0, tzinfo=UTC)

AUGUST = (datetime(2026, 8, 1, tzinfo=UTC), datetime(2026, 9, 1, tzinfo=UTC))

#: Far from every range boundary these tests use, so a figure that mistakenly
#: read it would be visibly wrong rather than accidentally right.
NEVER_AN_AXIS = datetime(2026, 12, 31, tzinfo=UTC)


def window(start: datetime, end: datetime, timezone: str = TZ) -> TimeRange:
    return TimeRange(start=start, end=end, timezone=timezone)


def august() -> TimeRange:
    return window(*AUGUST)


@pytest.fixture(autouse=True)
def _clean(schema_engine: Engine) -> Iterator[None]:
    """Empty the tables these tests write, around every test."""

    def empty() -> None:
        with schema_engine.begin() as connection:
            database = connection.execute(text("SELECT current_database()")).scalar_one()
            if "test" not in database.lower():
                raise RuntimeError(f"refusing to truncate {database!r}")
            connection.execute(
                text("TRUNCATE incident, sys_user_group, teams RESTART IDENTITY CASCADE")
            )

    empty()
    try:
        yield
    finally:
        empty()


def add_incident(
    db: Session,
    sys_id: str,
    *,
    opened_at: datetime | None = None,
    resolved_at: datetime | None = None,
    state: int | None = 2,
    active: bool | None = True,
    priority: int | None = 3,
    team: str | None = TEAM_A,
    number: str | None = None,
    title: str = "ticket",
    created_on: datetime | None = None,
) -> Incident:
    row = Incident(
        sys_id=sys_id,
        number=number or f"INC{sys_id[:7]}",
        short_description=title,
        # Never a business axis. Set to a fixed instant far from every range
        # boundary these tests use, so a metric that mistakenly read it would
        # produce visibly wrong answers rather than accidentally right ones.
        sys_updated_on=datetime(2026, 12, 31, tzinfo=UTC),
        sys_created_on=created_on,
        state=state,
        active=active,
        priority=priority,
        assignment_group=team,
        opened_at=opened_at,
        resolved_at=resolved_at,
    )
    db.add(row)
    db.flush()
    return row


def add_team(db: Session, key: str, name: str, group: str | None, *, active: bool = True) -> None:
    team = Team(team_key=key, display_name=name, servicenow_group_sys_id=group)
    team.active = active
    db.add(team)
    db.flush()


class TestOpeningAuthority:
    """`opened_at` is the arrival axis. `sys_created_on` is not."""

    def test_the_opened_population_follows_opened_at_not_created_on(self, db: Session) -> None:
        """The two are separated so a swap cannot pass by coincidence."""
        add_incident(
            db,
            "1" * 32,
            opened_at=datetime(2026, 8, 10, tzinfo=UTC),
            created_on=datetime(2026, 3, 1, tzinfo=UTC),
        )
        add_incident(
            db,
            "2" * 32,
            opened_at=datetime(2026, 3, 10, tzinfo=UTC),
            created_on=datetime(2026, 8, 5, tzinfo=UTC),
        )

        assert incident_activity.summary(db, august())["opened_count"] == 1

    def test_grouped_panels_follow_the_same_axis(self, db: Session) -> None:
        add_incident(
            db,
            "1" * 32,
            opened_at=datetime(2026, 3, 10, tzinfo=UTC),
            created_on=datetime(2026, 8, 5, tzinfo=UTC),
        )

        _, team_total = incident_activity.opened_by_team(db, august())
        _, priority_total = incident_activity.opened_by_priority(db, august())
        assert team_total == 0
        assert priority_total == 0

    def test_the_opened_series_follows_the_same_axis(self, db: Session) -> None:
        add_incident(
            db,
            "1" * 32,
            opened_at=datetime(2026, 3, 10, tzinfo=UTC),
            created_on=datetime(2026, 8, 5, tzinfo=UTC),
        )

        trend = incident_activity.opened_resolved_trend(db, august())
        assert trend["opened_total"] == 0


class TestResolutionAuthority:
    """`resolved_at` is the completion axis. `sys_updated_on` is not."""

    def test_the_resolved_population_follows_resolved_at(self, db: Session) -> None:
        add_incident(
            db,
            "1" * 32,
            opened_at=datetime(2026, 7, 1, tzinfo=UTC),
            resolved_at=datetime(2026, 8, 10, tzinfo=UTC),
        )
        add_incident(db, "2" * 32, opened_at=datetime(2026, 8, 2, tzinfo=UTC), resolved_at=None)

        summary = incident_activity.summary(db, august())
        assert summary["resolved_count"] == 1

    def test_an_unresolved_incident_contributes_no_duration(self, db: Session) -> None:
        """Not zero. An open ticket has no resolution time at all."""
        add_incident(db, "1" * 32, opened_at=datetime(2026, 8, 2, tzinfo=UTC), resolved_at=None)

        duration = incident_activity.summary(db, august())["resolution_duration"]
        assert duration.average_seconds is None
        assert duration.contributing == 0

    def test_the_resolved_series_follows_resolved_at(self, db: Session) -> None:
        add_incident(
            db,
            "1" * 32,
            opened_at=datetime(2026, 7, 1, tzinfo=UTC),
            resolved_at=datetime(2026, 8, 10, tzinfo=UTC),
        )

        trend = incident_activity.opened_resolved_trend(db, august())
        assert trend["resolved_total"] == 1
        assert trend["opened_total"] == 0


class TestInvalidResolutionInterval:
    """An impossible duration is a data-quality fact, not a measurement."""

    def test_a_positive_interval_contributes(self, db: Session) -> None:
        add_incident(
            db,
            "1" * 32,
            opened_at=datetime(2026, 8, 10, tzinfo=UTC),
            resolved_at=datetime(2026, 8, 10, 2, tzinfo=UTC),
        )

        duration = incident_activity.summary(db, august())["resolution_duration"]
        assert duration.average_seconds == pytest.approx(7200)
        assert (duration.qualifying, duration.contributing) == (1, 1)

    def test_an_equal_interval_qualifies_without_contributing(self, db: Session) -> None:
        """Zero would look like an instant resolution and drag the mean down."""
        moment = datetime(2026, 8, 10, tzinfo=UTC)
        add_incident(db, "1" * 32, opened_at=moment, resolved_at=moment)

        duration = incident_activity.summary(db, august())["resolution_duration"]
        assert duration.average_seconds is None
        assert (duration.qualifying, duration.contributing) == (1, 0)

    def test_an_inverted_interval_qualifies_without_contributing(self, db: Session) -> None:
        """A negative would be arithmetic nonsense presented as a measurement."""
        add_incident(
            db,
            "1" * 32,
            opened_at=datetime(2026, 8, 10, 5, tzinfo=UTC),
            resolved_at=datetime(2026, 8, 10, 1, tzinfo=UTC),
        )

        duration = incident_activity.summary(db, august())["resolution_duration"]
        assert duration.average_seconds is None
        assert (duration.qualifying, duration.contributing) == (1, 0)

    def test_a_missing_opening_qualifies_without_contributing(self, db: Session) -> None:
        add_incident(db, "1" * 32, opened_at=None, resolved_at=datetime(2026, 8, 10, tzinfo=UTC))

        duration = incident_activity.summary(db, august())["resolution_duration"]
        assert duration.average_seconds is None
        assert (duration.qualifying, duration.contributing) == (1, 0)

    def test_invalid_rows_do_not_drag_a_valid_average(self, db: Session) -> None:
        """The whole point: the mean reflects only the rows that had one."""
        add_incident(
            db,
            "1" * 32,
            opened_at=datetime(2026, 8, 10, tzinfo=UTC),
            resolved_at=datetime(2026, 8, 10, 4, tzinfo=UTC),
        )
        moment = datetime(2026, 8, 11, tzinfo=UTC)
        add_incident(db, "2" * 32, opened_at=moment, resolved_at=moment)
        add_incident(
            db,
            "3" * 32,
            opened_at=datetime(2026, 8, 12, 9, tzinfo=UTC),
            resolved_at=datetime(2026, 8, 12, 1, tzinfo=UTC),
        )

        duration = incident_activity.summary(db, august())["resolution_duration"]
        assert duration.average_seconds == pytest.approx(4 * 3600)
        assert (duration.qualifying, duration.contributing) == (3, 1)

    def test_an_all_invalid_population_averages_to_null(self, db: Session) -> None:
        moment = datetime(2026, 8, 11, tzinfo=UTC)
        add_incident(db, "1" * 32, opened_at=moment, resolved_at=moment)

        duration = incident_activity.summary(db, august())["resolution_duration"]
        assert duration.average_seconds is None
        assert duration.qualifying == 1


class TestActiveIsTheOpenAuthority:
    """Current-open membership comes from `active`, not a state list."""

    def test_an_unknown_state_is_still_open_when_active(self, db: Session) -> None:
        """A state list would silently drop this record."""
        add_incident(
            db, "1" * 32, state=99, active=True, opened_at=datetime(2026, 8, 1, tzinfo=UTC)
        )

        snapshot = incident_activity.open_by_state(db)
        assert snapshot["total_open"] == 1
        assert snapshot["states"][0]["state"] == 99
        assert snapshot["states"][0]["label"] == "מצב 99"

    def test_a_known_open_state_is_not_open_when_inactive(self, db: Session) -> None:
        """State 1 is "New", but `active` is the authority and says otherwise."""
        add_incident(db, "1" * 32, state=1, active=False)

        assert incident_activity.open_by_state(db)["total_open"] == 0

    def test_a_null_active_is_neither_open_nor_closed(self, db: Session) -> None:
        add_incident(db, "1" * 32, state=1, active=None)

        snapshot = incident_activity.open_by_state(db)
        assert snapshot["total_open"] == 0
        assert snapshot["unknown_active_count"] == 1
        assert snapshot["states"] == []


class TestStateDisplay:
    """A state CloudVision cannot name is still a state it must count."""

    def test_a_verified_state_carries_both_labels(self, db: Session) -> None:
        add_incident(db, "1" * 32, state=2, active=True)

        bucket = incident_activity.open_by_state(db)["states"][0]
        assert bucket["label"] == "בטיפול"
        assert bucket["display_value"] == "In Progress"

    def test_an_unknown_state_survives_as_its_number(self, db: Session) -> None:
        add_incident(db, "1" * 32, state=42, active=True)

        bucket = incident_activity.open_by_state(db)["states"][0]
        assert bucket["state"] == 42
        assert bucket["label"] == "מצב 42"
        assert bucket["display_value"] is None

    def test_a_null_state_is_its_own_bucket(self, db: Session) -> None:
        add_incident(db, "1" * 32, state=None, active=True)

        bucket = incident_activity.open_by_state(db)["states"][0]
        assert bucket["state"] is None
        assert bucket["count"] == 1


class TestPriority:
    """The number is real. Its meaning is not CloudVision's to assert."""

    def test_priorities_sort_numerically_not_lexically(self, db: Session) -> None:
        for index, priority in enumerate((10, 1, 2)):
            add_incident(
                db,
                str(index) * 32,
                priority=priority,
                opened_at=datetime(2026, 8, 10, tzinfo=UTC),
            )

        buckets, _ = incident_activity.opened_by_priority(db, august())
        assert [bucket["priority"] for bucket in buckets] == [1, 2, 10]

    def test_an_unknown_priority_survives(self, db: Session) -> None:
        add_incident(db, "1" * 32, priority=99, opened_at=datetime(2026, 8, 10, tzinfo=UTC))

        buckets, _ = incident_activity.opened_by_priority(db, august())
        assert buckets[0]["priority"] == 99
        assert buckets[0]["label"] == "עדיפות 99"

    def test_a_null_priority_is_its_own_bucket_sorted_last(self, db: Session) -> None:
        add_incident(db, "1" * 32, priority=None, opened_at=datetime(2026, 8, 10, tzinfo=UTC))
        add_incident(db, "2" * 32, priority=5, opened_at=datetime(2026, 8, 10, tzinfo=UTC))

        buckets, _ = incident_activity.opened_by_priority(db, august())
        assert [bucket["priority"] for bucket in buckets] == [5, None]
        assert buckets[-1]["label"] == "ללא עדיפות"

    def test_no_label_asserts_a_severity(self, db: Session) -> None:
        """Discovery captured no choice metadata, so no name may be invented."""
        for index, priority in enumerate((1, 2, 3, 4, 5)):
            add_incident(
                db,
                str(index) * 32,
                priority=priority,
                opened_at=datetime(2026, 8, 10, tzinfo=UTC),
            )

        buckets, _ = incident_activity.opened_by_priority(db, august())
        labels = " ".join(bucket["label"] for bucket in buckets).lower()
        for invented in ("critical", "high", "medium", "moderate", "low", "קריטי", "חמור"):
            assert invented not in labels


class TestCancelledIncidentsStillCountAsOpened:
    """What was raised in a period was raised, whatever became of it."""

    def test_a_cancelled_incident_counts_in_every_opened_panel(self, db: Session) -> None:
        add_incident(
            db,
            "1" * 32,
            state=8,
            active=False,
            opened_at=datetime(2026, 8, 10, tzinfo=UTC),
        )

        assert incident_activity.summary(db, august())["opened_count"] == 1
        _, team_total = incident_activity.opened_by_team(db, august())
        _, priority_total = incident_activity.opened_by_priority(db, august())
        assert (team_total, priority_total) == (1, 1)
        assert incident_activity.opened_resolved_trend(db, august())["opened_total"] == 1

    def test_a_cancelled_incident_is_not_currently_open(self, db: Session) -> None:
        add_incident(
            db, "1" * 32, state=8, active=False, opened_at=datetime(2026, 8, 10, tzinfo=UTC)
        )

        assert incident_activity.open_by_state(db)["total_open"] == 0


class TestMixedAxes:
    """Crossed fixtures: each population sees only its own axis."""

    @staticmethod
    def _crossed(db: Session) -> None:
        # A: opened inside the range, resolved after it.
        add_incident(
            db,
            "a" * 32,
            opened_at=datetime(2026, 8, 10, tzinfo=UTC),
            resolved_at=datetime(2026, 9, 15, tzinfo=UTC),
        )
        # B: opened before the range, resolved inside it.
        add_incident(
            db,
            "b" * 32,
            opened_at=datetime(2026, 7, 10, tzinfo=UTC),
            resolved_at=datetime(2026, 8, 20, 3, tzinfo=UTC),
        )

    def test_opened_and_resolved_counts_see_different_records(self, db: Session) -> None:
        self._crossed(db)

        summary = incident_activity.summary(db, august())
        assert summary["opened_count"] == 1
        assert summary["resolved_count"] == 1

    def test_the_duration_uses_only_the_resolved_side(self, db: Session) -> None:
        """B took 41 days; A is not resolved in this window and is absent."""
        self._crossed(db)

        duration = incident_activity.summary(db, august())["resolution_duration"]
        expected = (
            datetime(2026, 8, 20, 3, tzinfo=UTC) - datetime(2026, 7, 10, tzinfo=UTC)
        ).total_seconds()
        assert duration.average_seconds == pytest.approx(expected)
        assert duration.qualifying == 1

    def test_the_grouped_panels_see_only_the_opened_side(self, db: Session) -> None:
        self._crossed(db)

        teams, total = incident_activity.opened_by_team(db, august())
        assert total == 1
        assert teams[0]["count"] == 1

    def test_each_trend_series_counts_its_own_axis(self, db: Session) -> None:
        self._crossed(db)

        trend = incident_activity.opened_resolved_trend(db, august())
        assert trend["opened_total"] == 1
        assert trend["resolved_total"] == 1
        opened_days = [point for point in trend["points"] if point["opened"]]
        resolved_days = [point for point in trend["points"] if point["resolved"]]
        assert opened_days[0]["bucket_start"] != resolved_days[0]["bucket_start"]


class TestOneSidedTrend:
    """Arrivals without completions is data, not absence."""

    def test_opened_only_still_produces_a_series(self, db: Session) -> None:
        add_incident(db, "1" * 32, opened_at=datetime(2026, 8, 10, tzinfo=UTC), resolved_at=None)

        trend = incident_activity.opened_resolved_trend(db, august())
        assert trend["opened_total"] == 1
        assert trend["resolved_total"] == 0
        assert any(point["opened"] for point in trend["points"])
        assert all(point["resolved"] == 0 for point in trend["points"])

    def test_resolved_only_still_produces_a_series(self, db: Session) -> None:
        add_incident(
            db,
            "1" * 32,
            opened_at=datetime(2026, 7, 1, tzinfo=UTC),
            resolved_at=datetime(2026, 8, 10, tzinfo=UTC),
        )

        trend = incident_activity.opened_resolved_trend(db, august())
        assert trend["opened_total"] == 0
        assert trend["resolved_total"] == 1

    def test_an_entirely_quiet_range_has_no_activity_at_all(self, db: Session) -> None:
        trend = incident_activity.opened_resolved_trend(db, august())
        assert (trend["opened_total"], trend["resolved_total"]) == (0, 0)
        assert trend["points"], "buckets are still emitted"
        assert all(point["opened"] == 0 and point["resolved"] == 0 for point in trend["points"])

    def test_a_quiet_interior_bucket_stays_a_real_zero(self, db: Session) -> None:
        add_incident(db, "1" * 32, opened_at=datetime(2026, 8, 3, 9, tzinfo=UTC))
        add_incident(db, "2" * 32, opened_at=datetime(2026, 8, 6, 9, tzinfo=UTC))
        span = window(datetime(2026, 8, 2, 21, tzinfo=UTC), datetime(2026, 8, 9, 21, tzinfo=UTC))

        trend = incident_activity.opened_resolved_trend(db, span)
        totals = [point["opened"] for point in trend["points"]]
        assert 0 in totals
        assert sum(totals) == 2


class TestSnapshotCaptureAndAge:
    """The database clock is the authority, and future data is not clamped."""

    def test_captured_at_is_database_side_and_aware(self, db: Session) -> None:
        snapshot = incident_activity.open_by_state(db)
        assert snapshot["captured_at"].tzinfo is not None

    def test_the_two_snapshots_are_not_one_atomic_read(self, db: Session) -> None:
        """Each endpoint carries its own clock; nothing may require equality."""
        first = incident_activity.open_by_state(db)["captured_at"]
        second = incident_activity.oldest_open(db)["captured_at"]
        assert first.tzinfo is not None and second.tzinfo is not None

    def test_a_past_opening_yields_a_positive_age(self, db: Session) -> None:
        add_incident(
            db,
            "1" * 32,
            active=True,
            opened_at=datetime.now(UTC) - timedelta(days=3),
        )

        result = incident_activity.oldest_open(db)
        assert result["incidents"][0]["age_seconds"] > 0

    def test_a_future_opening_is_excluded_and_counted(self, db: Session) -> None:
        """Clamping to zero would present a data fault as a fresh ticket."""
        add_incident(
            db,
            "1" * 32,
            active=True,
            opened_at=datetime.now(UTC) + timedelta(days=30),
        )

        result = incident_activity.oldest_open(db)
        assert result["incidents"] == []
        assert result["invalid_future_opened_at_count"] == 1
        assert result["missing_opened_at_count"] == 0

    def test_a_missing_opening_is_excluded_and_counted(self, db: Session) -> None:
        add_incident(db, "1" * 32, active=True, opened_at=None)

        result = incident_activity.oldest_open(db)
        assert result["incidents"] == []
        assert result["missing_opened_at_count"] == 1

    def test_no_returned_age_is_ever_negative(self, db: Session) -> None:
        add_incident(db, "1" * 32, active=True, opened_at=datetime.now(UTC) - timedelta(hours=1))
        add_incident(db, "2" * 32, active=True, opened_at=datetime.now(UTC) + timedelta(hours=1))

        result = incident_activity.oldest_open(db)
        assert all(record["age_seconds"] >= 0 for record in result["incidents"])

    def test_a_closed_incident_never_appears(self, db: Session) -> None:
        add_incident(
            db,
            "1" * 32,
            active=False,
            opened_at=datetime(2020, 1, 1, tzinfo=UTC),
        )

        assert incident_activity.oldest_open(db)["incidents"] == []


class TestSnapshotIgnoresTheRange:
    """The snapshot functions take no range, so none can be applied."""

    def test_the_same_answer_whatever_range_is_selected(self, db: Session) -> None:
        add_incident(db, "1" * 32, active=True, opened_at=datetime(2020, 6, 1, tzinfo=UTC))

        first = incident_activity.open_by_state(db)
        second = incident_activity.open_by_state(db)
        assert first["total_open"] == second["total_open"] == 1

    def test_the_snapshot_functions_accept_no_range_argument(self) -> None:
        """A structural guard: a range parameter could later be honoured."""
        import inspect

        for function in (incident_activity.open_by_state, incident_activity.oldest_open):
            parameters = set(inspect.signature(function).parameters)
            assert "range_" not in parameters, f"{function.__name__} accepts a range"


class TestOldestOpenBounds:
    """Bounded, and deterministic when timestamps tie."""

    def test_the_default_limit_is_ten(self, db: Session) -> None:
        for index in range(12):
            add_incident(
                db,
                f"{index:032d}",
                active=True,
                opened_at=datetime(2026, 1, 1, tzinfo=UTC) + timedelta(hours=index),
            )

        assert len(incident_activity.oldest_open(db)["incidents"]) == 10

    def test_the_hard_cap_survives_a_larger_request(self, db: Session) -> None:
        for index in range(60):
            add_incident(
                db,
                f"{index:032d}",
                active=True,
                opened_at=datetime(2026, 1, 1, tzinfo=UTC) + timedelta(minutes=index),
            )

        assert len(incident_activity.oldest_open(db, limit=500)["incidents"]) == 50

    def test_identical_timestamps_order_deterministically(self, db: Session) -> None:
        """Without the sys_id tie-break the "oldest ten" can reshuffle.

        The rows are inserted in **descending** sys_id order on purpose. With
        every `opened_at` identical, the only thing left to order by is the
        tie-break, and physical row order runs the other way - so a query
        missing the tie-break returns them reversed and this fails. Inserting
        them already sorted would let the storage order supply the right answer
        by accident, which is how this test passed a mutation it should have
        caught.
        """
        moment = datetime(2026, 1, 1, tzinfo=UTC)
        for index in reversed(range(8)):
            add_incident(db, f"{index:032d}", active=True, opened_at=moment)

        first = [r["sys_id"] for r in incident_activity.oldest_open(db, limit=4)["incidents"]]
        second = [r["sys_id"] for r in incident_activity.oldest_open(db, limit=4)["incidents"]]
        assert first == second
        assert first == sorted(first), "the oldest list is not deterministically ordered"
        assert first[0] == f"{0:032d}"

    def test_the_oldest_come_first(self, db: Session) -> None:
        add_incident(db, "1" * 32, active=True, opened_at=datetime(2026, 5, 1, tzinfo=UTC))
        add_incident(db, "2" * 32, active=True, opened_at=datetime(2020, 5, 1, tzinfo=UTC))

        records = incident_activity.oldest_open(db)["incidents"]
        assert records[0]["sys_id"] == "2" * 32


class TestTeamGrouping:
    """Aggregate by identity, resolve names afterwards."""

    def test_a_mapped_team_resolves_to_its_name(self, db: Session) -> None:
        add_team(db, "platform", "פלטפורמה", TEAM_A)
        add_incident(db, "1" * 32, team=TEAM_A, opened_at=datetime(2026, 8, 10, tzinfo=UTC))

        teams, _ = incident_activity.opened_by_team(db, august())
        assert teams[0]["team_name"] == "פלטפורמה"
        assert teams[0]["mapping_status"] == "mapped"

    def test_an_unmapped_group_is_reported_as_itself(self, db: Session) -> None:
        add_incident(db, "1" * 32, team=TEAM_B, opened_at=datetime(2026, 8, 10, tzinfo=UTC))

        teams, _ = incident_activity.opened_by_team(db, august())
        assert teams[0]["team_id"] == TEAM_B
        assert teams[0]["team_name"] is None
        assert teams[0]["mapping_status"] == "unmapped"

    def test_a_null_group_is_its_own_bucket(self, db: Session) -> None:
        add_incident(db, "1" * 32, team=None, opened_at=datetime(2026, 8, 10, tzinfo=UTC))

        teams, _ = incident_activity.opened_by_team(db, august())
        assert teams[0]["team_id"] is None
        assert teams[0]["mapping_status"] == "none"

    def test_conflicting_mappings_are_ambiguous_with_no_name(self, db: Session) -> None:
        add_team(db, "first", "ראשון", TEAM_A)
        add_team(db, "second", "שני", TEAM_A)
        add_incident(db, "1" * 32, team=TEAM_A, opened_at=datetime(2026, 8, 10, tzinfo=UTC))

        teams, _ = incident_activity.opened_by_team(db, august())
        assert teams[0]["mapping_status"] == "ambiguous"
        assert teams[0]["team_name"] is None

    def test_insertion_order_cannot_decide_the_name(self, db: Session) -> None:
        add_team(db, "second", "שני", TEAM_A)
        add_team(db, "first", "ראשון", TEAM_A)
        add_incident(db, "1" * 32, team=TEAM_A, opened_at=datetime(2026, 8, 10, tzinfo=UTC))

        teams, _ = incident_activity.opened_by_team(db, august())
        assert teams[0]["mapping_status"] == "ambiguous"
        assert teams[0]["team_name"] is None

    def test_identical_names_are_not_ambiguous(self, db: Session) -> None:
        add_team(db, "primary", "פלטפורמה", TEAM_A)
        add_team(db, "duplicate", "פלטפורמה", TEAM_A)
        add_incident(db, "1" * 32, team=TEAM_A, opened_at=datetime(2026, 8, 10, tzinfo=UTC))

        teams, _ = incident_activity.opened_by_team(db, august())
        assert teams[0]["mapping_status"] == "mapped"
        assert teams[0]["team_name"] == "פלטפורמה"

    def test_a_duplicate_mapping_cannot_inflate_the_count(self, db: Session) -> None:
        add_team(db, "first", "ראשון", TEAM_A)
        add_team(db, "second", "שני", TEAM_A)
        add_incident(db, "1" * 32, team=TEAM_A, opened_at=datetime(2026, 8, 10, tzinfo=UTC))

        teams, total = incident_activity.opened_by_team(db, august())
        assert len(teams) == 1
        assert teams[0]["count"] == 1
        assert total == 1

    def test_an_inactive_team_supplies_no_name(self, db: Session) -> None:
        add_team(db, "old", "ישן", TEAM_A, active=False)
        add_incident(db, "1" * 32, team=TEAM_A, opened_at=datetime(2026, 8, 10, tzinfo=UTC))

        teams, _ = incident_activity.opened_by_team(db, august())
        assert teams[0]["mapping_status"] == "unmapped"

    def test_the_oldest_list_resolves_teams_the_same_way(self, db: Session) -> None:
        add_team(db, "first", "ראשון", TEAM_A)
        add_team(db, "second", "שני", TEAM_A)
        add_incident(
            db, "1" * 32, team=TEAM_A, active=True, opened_at=datetime(2026, 1, 1, tzinfo=UTC)
        )

        record = incident_activity.oldest_open(db)["incidents"][0]
        assert record["mapping_status"] == "ambiguous"
        assert record["team_name"] is None


class TestAuthoritativeGroupNames:
    """Phase 17.1: the Tickets page names its owning teams.

    This is the page the defect was most visible on - ten distinct owning
    groups, every one of them rendering as "צוות לא ממופה" with a different
    identity appended, because `teams` is empty and nothing else could name
    them.
    """

    def test_a_group_in_the_source_mirror_is_named(self, db: Session) -> None:
        db.add(SysUserGroup(sys_id=TEAM_A, name="Network", sys_updated_on=NEVER_AN_AXIS))
        db.flush()
        add_incident(db, "1" * 32, team=TEAM_A, opened_at=datetime(2026, 8, 10, tzinfo=UTC))

        teams, _ = incident_activity.opened_by_team(db, august())
        assert teams[0]["team_name"] == "Network"
        assert teams[0]["mapping_status"] == "mapped"

    def test_an_inactive_local_team_falls_through_to_the_source_name(self, db: Session) -> None:
        """An inactive row is not a claim, so the authoritative name applies.

        The pre-17.1 behaviour - `unmapped` - is asserted directly above in
        ``test_an_inactive_team_supplies_no_name``; that test keeps passing
        because its group is in neither source.
        """
        add_team(db, "old", "ישן", TEAM_A, active=False)
        db.add(SysUserGroup(sys_id=TEAM_A, name="Storage", sys_updated_on=NEVER_AN_AXIS))
        db.flush()
        add_incident(db, "1" * 32, team=TEAM_A, opened_at=datetime(2026, 8, 10, tzinfo=UTC))

        teams, _ = incident_activity.opened_by_team(db, august())
        assert teams[0]["mapping_status"] == "mapped"
        assert teams[0]["team_name"] == "Storage"

    def test_the_oldest_list_uses_the_same_authority(self, db: Session) -> None:
        db.add(SysUserGroup(sys_id=TEAM_A, name="Observability", sys_updated_on=NEVER_AN_AXIS))
        db.flush()
        add_incident(
            db, "1" * 32, team=TEAM_A, active=True, opened_at=datetime(2026, 1, 1, tzinfo=UTC)
        )

        record = incident_activity.oldest_open(db)["incidents"][0]
        assert record["mapping_status"] == "mapped"
        assert record["team_name"] == "Observability"

    def test_distinct_unresolved_groups_do_not_collapse(self, db: Session) -> None:
        add_incident(db, "1" * 32, team=TEAM_A, opened_at=datetime(2026, 8, 10, tzinfo=UTC))
        add_incident(db, "2" * 32, team=TEAM_B, opened_at=datetime(2026, 8, 10, tzinfo=UTC))

        teams, total = incident_activity.opened_by_team(db, august())
        assert total == 2
        assert {bucket["team_id"] for bucket in teams} == {TEAM_A, TEAM_B}


class TestRangeBoundaries:
    """Half-open, on each axis independently."""

    def test_a_record_exactly_at_from_is_included(self, db: Session) -> None:
        start = datetime(2026, 8, 10, tzinfo=UTC)
        add_incident(db, "1" * 32, opened_at=start)

        assert (
            incident_activity.summary(db, window(start, start + timedelta(days=1)))["opened_count"]
            == 1
        )

    def test_a_record_exactly_at_to_is_excluded(self, db: Session) -> None:
        start = datetime(2026, 8, 10, tzinfo=UTC)
        end = start + timedelta(days=1)
        add_incident(db, "1" * 32, opened_at=end)

        assert incident_activity.summary(db, window(start, end))["opened_count"] == 0

    def test_adjacent_ranges_count_a_boundary_record_once(self, db: Session) -> None:
        boundary = datetime(2026, 8, 11, tzinfo=UTC)
        add_incident(db, "1" * 32, opened_at=boundary)

        before = incident_activity.summary(db, window(boundary - timedelta(days=1), boundary))
        after = incident_activity.summary(db, window(boundary, boundary + timedelta(days=1)))
        assert before["opened_count"] + after["opened_count"] == 1

    def test_the_resolved_axis_has_the_same_bracket(self, db: Session) -> None:
        start = datetime(2026, 8, 10, tzinfo=UTC)
        end = start + timedelta(days=1)
        add_incident(db, "1" * 32, opened_at=datetime(2026, 7, 1, tzinfo=UTC), resolved_at=end)

        assert incident_activity.summary(db, window(start, end))["resolved_count"] == 0


class TestTrendBucketing:
    """Application timezone, Sunday weeks, exact thresholds."""

    def test_buckets_use_the_application_timezone(self, db: Session) -> None:
        """22:30 UTC is already the next day in Jerusalem."""
        add_incident(db, "1" * 32, opened_at=datetime(2026, 8, 10, 22, 30, tzinfo=UTC))
        span = window(datetime(2026, 8, 9, 21, tzinfo=UTC), datetime(2026, 8, 13, 21, tzinfo=UTC))

        trend = incident_activity.opened_resolved_trend(db, span)
        occupied = [point for point in trend["points"] if point["opened"]]
        assert len(occupied) == 1
        assert occupied[0]["bucket_start"].startswith("2026-08-11")

    def test_week_buckets_start_on_sunday(self, db: Session) -> None:
        add_incident(db, "1" * 32, opened_at=datetime(2026, 8, 12, 9, tzinfo=UTC))
        span = window(WEEK_START, WEEK_START + timedelta(days=60))

        trend = incident_activity.opened_resolved_trend(db, span)
        assert trend["bucket"] == "week"
        occupied = [point for point in trend["points"] if point["opened"]]
        # 9 August 2026 is a Sunday; the 12th belongs to that week.
        assert occupied[0]["bucket_start"].startswith("2026-08-09")

    def test_exactly_31_days_is_daily(self) -> None:
        start = datetime(2026, 3, 1, tzinfo=UTC)
        assert incident_activity.bucket_size(window(start, start + timedelta(days=31))) == "day"

    def test_just_over_31_days_is_weekly(self) -> None:
        start = datetime(2026, 3, 1, tzinfo=UTC)
        span = window(start, start + timedelta(days=31, seconds=1))
        assert incident_activity.bucket_size(span) == "week"

    def test_exactly_184_days_is_weekly(self) -> None:
        start = datetime(2026, 3, 1, tzinfo=UTC)
        assert incident_activity.bucket_size(window(start, start + timedelta(days=184))) == "week"

    def test_just_over_184_days_is_monthly(self) -> None:
        start = datetime(2026, 3, 1, tzinfo=UTC)
        span = window(start, start + timedelta(days=184, seconds=1))
        assert incident_activity.bucket_size(span) == "month"

    def test_both_series_share_the_same_bucket_boundaries(self, db: Session) -> None:
        """One set of points; the two series are columns on it."""
        add_incident(
            db,
            "1" * 32,
            opened_at=datetime(2026, 8, 10, tzinfo=UTC),
            resolved_at=datetime(2026, 8, 10, 5, tzinfo=UTC),
        )

        trend = incident_activity.opened_resolved_trend(db, august())
        same_day = [p for p in trend["points"] if p["opened"] and p["resolved"]]
        assert len(same_day) == 1


class TestPriorityNullLastAcrossTheIntegerDomain:
    """The bug a sentinel hides only shows up at the top of the domain."""

    def test_a_very_large_priority_still_sorts_before_null(self, db: Session) -> None:
        """The exact regression: 2,000,000,000 beat the old 1,000,000 sentinel.

        `incident.priority` is a PostgreSQL integer and the contract preserves
        unknown values, so any value up to 2147483647 is legitimate. Ordering
        by a magic number placed NULL in the middle of the list.
        """
        for index, priority in enumerate((10, None, 2_000_000_000, 1)):
            add_incident(
                db,
                str(index) * 32,
                priority=priority,
                opened_at=datetime(2026, 8, 10, tzinfo=UTC),
            )

        buckets, total = incident_activity.opened_by_priority(db, august())
        assert [bucket["priority"] for bucket in buckets] == [1, 10, 2_000_000_000, None]
        assert total == 4

    def test_the_maximum_integer_still_sorts_before_null(self, db: Session) -> None:
        for index, priority in enumerate((2_147_483_647, None)):
            add_incident(
                db,
                str(index) * 32,
                priority=priority,
                opened_at=datetime(2026, 8, 10, tzinfo=UTC),
            )

        buckets, _ = incident_activity.opened_by_priority(db, august())
        assert [bucket["priority"] for bucket in buckets] == [2_147_483_647, None]

    def test_sort_order_is_a_display_index_not_the_priority(self, db: Session) -> None:
        """It records position, so it cannot collide with a real value."""
        for index, priority in enumerate((5, 2_000_000_000, None)):
            add_incident(
                db,
                str(index) * 32,
                priority=priority,
                opened_at=datetime(2026, 8, 10, tzinfo=UTC),
            )

        buckets, _ = incident_activity.opened_by_priority(db, august())
        assert [bucket["sort_order"] for bucket in buckets] == [0, 1, 2]

    def test_a_large_priority_keeps_its_raw_label(self, db: Session) -> None:
        add_incident(
            db, "1" * 32, priority=2_000_000_000, opened_at=datetime(2026, 8, 10, tzinfo=UTC)
        )

        buckets, _ = incident_activity.opened_by_priority(db, august())
        assert buckets[0]["label"] == "עדיפות 2000000000"


class TestSnapshotCoherenceBehaviour:
    """The single-statement snapshots still answer correctly."""

    def test_the_open_snapshot_returns_a_capture_even_with_no_open_incidents(
        self, db: Session
    ) -> None:
        """The outer join's placeholder row must not become a fake bucket."""
        add_incident(db, "1" * 32, active=False, state=7)

        snapshot = incident_activity.open_by_state(db)
        assert snapshot["states"] == []
        assert snapshot["total_open"] == 0
        assert snapshot["captured_at"] is not None

    def test_the_open_snapshot_reports_unknown_active_with_no_open_buckets(
        self, db: Session
    ) -> None:
        """`active IS NULL` is counted even when nothing is open."""
        add_incident(db, "1" * 32, active=None, state=1)

        snapshot = incident_activity.open_by_state(db)
        assert snapshot["states"] == []
        assert snapshot["total_open"] == 0
        assert snapshot["unknown_active_count"] == 1

    def test_the_oldest_snapshot_returns_counts_with_no_rankable_rows(self, db: Session) -> None:
        """Exclusion counts survive an empty ranked list."""
        add_incident(db, "1" * 32, active=True, opened_at=None)
        add_incident(db, "2" * 32, active=True, opened_at=datetime.now(UTC) + timedelta(days=5))

        result = incident_activity.oldest_open(db)
        assert result["incidents"] == []
        assert result["missing_opened_at_count"] == 1
        assert result["invalid_future_opened_at_count"] == 1
        assert result["captured_at"] is not None

    def test_total_open_matches_the_sum_of_the_buckets(self, db: Session) -> None:
        """One statement, so the total and the buckets cannot disagree."""
        add_incident(db, "1" * 32, active=True, state=1)
        add_incident(db, "2" * 32, active=True, state=2)
        add_incident(db, "3" * 32, active=True, state=2)

        snapshot = incident_activity.open_by_state(db)
        assert snapshot["total_open"] == sum(bucket["count"] for bucket in snapshot["states"])
        assert snapshot["total_open"] == 3

    def test_a_duplicate_mapping_cannot_multiply_the_oldest_list(self, db: Session) -> None:
        """The lateral aggregates names, so a second team row adds no row here.

        This is the same hazard the grouped endpoints avoid by resolving names
        after aggregation; resolving inside the snapshot statement must not
        reintroduce it.
        """
        add_team(db, "first", "ראשון", TEAM_A)
        add_team(db, "second", "שני", TEAM_A)
        add_incident(
            db, "1" * 32, team=TEAM_A, active=True, opened_at=datetime(2026, 1, 1, tzinfo=UTC)
        )

        result = incident_activity.oldest_open(db)
        assert len(result["incidents"]) == 1
        assert result["incidents"][0]["mapping_status"] == "ambiguous"
        assert result["incidents"][0]["team_name"] is None

    def test_identical_duplicate_names_still_map_in_the_snapshot(self, db: Session) -> None:
        add_team(db, "primary", "פלטפורמה", TEAM_A)
        add_team(db, "duplicate", "פלטפורמה", TEAM_A)
        add_incident(
            db, "1" * 32, team=TEAM_A, active=True, opened_at=datetime(2026, 1, 1, tzinfo=UTC)
        )

        record = incident_activity.oldest_open(db)["incidents"][0]
        assert record["mapping_status"] == "mapped"
        assert record["team_name"] == "פלטפורמה"

    def test_an_inactive_team_supplies_no_name_in_the_snapshot(self, db: Session) -> None:
        add_team(db, "old", "ישן", TEAM_A, active=False)
        add_incident(
            db, "1" * 32, team=TEAM_A, active=True, opened_at=datetime(2026, 1, 1, tzinfo=UTC)
        )

        record = incident_activity.oldest_open(db)["incidents"][0]
        assert record["mapping_status"] == "unmapped"

    def test_a_null_group_is_unassigned_in_the_snapshot(self, db: Session) -> None:
        add_incident(
            db, "1" * 32, team=None, active=True, opened_at=datetime(2026, 1, 1, tzinfo=UTC)
        )

        record = incident_activity.oldest_open(db)["incidents"][0]
        assert record["mapping_status"] == "none"
        assert record["team_name"] is None


class TestSnapshotEndpointsOverHttp:
    """The strict-parameter guard, end to end against a real database.

    The contract suite proves the guard rejects; this proves a permitted
    request actually succeeds rather than merely getting past the guard.
    """

    @pytest.fixture
    def client(self, db: Session) -> Iterator[TestClient]:
        app = create_app()
        app.dependency_overrides[get_db] = lambda: db
        with TestClient(app) as test_client:
            yield test_client
        app.dependency_overrides.clear()

    def test_open_succeeds_with_no_query_string(self, client: TestClient) -> None:
        response = client.get("/api/analytics/incidents/open")
        assert response.status_code == 200
        assert "captured_at" in response.json()

    def test_oldest_succeeds_with_no_query_string(self, client: TestClient) -> None:
        response = client.get("/api/analytics/incidents/open/oldest")
        assert response.status_code == 200
        assert "captured_at" in response.json()

    def test_oldest_accepts_its_one_declared_parameter(self, client: TestClient) -> None:
        assert client.get("/api/analytics/incidents/open/oldest?limit=10").status_code == 200

    @pytest.mark.parametrize(
        "url",
        [
            "/api/analytics/incidents/open?from=2026-08-01T00:00:00%2B03:00",
            "/api/analytics/incidents/open?timezone=Asia/Jerusalem",
            "/api/analytics/incidents/open?foo=bar",
            "/api/analytics/incidents/open/oldest?to=2026-09-01T00:00:00%2B03:00",
            "/api/analytics/incidents/open/oldest?foo=bar",
        ],
    )
    def test_a_forbidden_parameter_is_rejected_end_to_end(
        self, client: TestClient, url: str
    ) -> None:
        assert client.get(url).status_code == 422

    def test_a_rejected_request_never_reaches_the_database(self, client: TestClient) -> None:
        """A rejected range must not return data that ignores it."""
        response = client.get("/api/analytics/incidents/open?from=2026-08-01T00:00:00%2B03:00")
        assert response.status_code == 422
        assert "captured_at" not in response.text

    def test_the_snapshot_response_carries_no_applied_range(self, client: TestClient) -> None:
        body = client.get("/api/analytics/incidents/open").json()
        assert "applied_range" not in body


def day(number: int) -> datetime:
    """Noon UTC on a day of August 2026, well inside every August range here."""
    return datetime(2026, 8, number, 12, tzinfo=UTC)


A1, A2, B1, B2, B3 = ("1" * 32, "2" * 32, "3" * 32, "4" * 32, "5" * 32)


def two_teams(db: Session) -> None:
    """Two teams with different populations on every axis.

    Team A: two arrivals; one resolved in two days, one still open.
    Team B: three arrivals; one resolved in ten days, one open, and one whose
    ``active`` is unknown - so a count that ignored the team would be visibly off
    in every panel, not just one.
    """
    add_incident(
        db, A1, team=TEAM_A, opened_at=day(3), resolved_at=day(5), state=6, active=False, priority=2
    )
    add_incident(db, A2, team=TEAM_A, opened_at=day(10), state=2, active=True, priority=3)
    add_incident(
        db,
        B1,
        team=TEAM_B,
        opened_at=day(4),
        resolved_at=day(14),
        state=7,
        active=False,
        priority=1,
    )
    add_incident(db, B2, team=TEAM_B, opened_at=day(6), state=1, active=True, priority=1)
    add_incident(db, B3, team=TEAM_B, opened_at=day(7), state=2, active=None, priority=3)


class TestTeamNarrowing:
    """A team narrows every figure on the page, and the teams partition the whole."""

    def test_the_summary_counts_only_that_teams_incidents(self, db: Session) -> None:
        two_teams(db)

        a = incident_activity.summary(db, august(), team=TEAM_A)
        b = incident_activity.summary(db, august(), team=TEAM_B)

        assert (a["opened_count"], a["resolved_count"]) == (2, 1)
        assert (b["opened_count"], b["resolved_count"]) == (3, 1)
        assert a["resolution_duration"].average_seconds == pytest.approx(2 * 86400)
        assert b["resolution_duration"].average_seconds == pytest.approx(10 * 86400)

    def test_the_teams_add_back_up_to_the_whole(self, db: Session) -> None:
        """Narrowing is a partition, so no figure may gain or lose a record by it.

        Every panel, against the unnarrowed answer. A filter that dropped a row
        in one panel only would leave each team's page plausible and the sum
        wrong, and nothing on either page would reveal it.
        """
        two_teams(db)
        teams = (TEAM_A, TEAM_B)

        whole = incident_activity.summary(db, august())
        parts = [incident_activity.summary(db, august(), team=t) for t in teams]
        assert whole["opened_count"] == sum(p["opened_count"] for p in parts) == 5
        assert whole["resolved_count"] == sum(p["resolved_count"] for p in parts) == 2

        assert incident_activity.opened_by_team(db, august())[1] == sum(
            incident_activity.opened_by_team(db, august(), team=t)[1] for t in teams
        )
        assert incident_activity.opened_by_priority(db, august())[1] == sum(
            incident_activity.opened_by_priority(db, august(), team=t)[1] for t in teams
        )
        assert incident_activity.lifecycle(db, august())[1] == sum(
            incident_activity.lifecycle(db, august(), team=t)[1] for t in teams
        )
        trends = [incident_activity.opened_resolved_trend(db, august(), team=t) for t in teams]
        whole_trend = incident_activity.opened_resolved_trend(db, august())
        assert whole_trend["opened_total"] == sum(t["opened_total"] for t in trends)
        assert whole_trend["resolved_total"] == sum(t["resolved_total"] for t in trends)
        assert incident_activity.open_by_state(db)["total_open"] == sum(
            incident_activity.open_by_state(db, team=t)["total_open"] for t in teams
        )

    def test_the_team_breakdown_with_a_team_shows_only_that_team(self, db: Session) -> None:
        two_teams(db)

        teams, total = incident_activity.opened_by_team(db, august(), team=TEAM_A)

        assert [bucket["team_id"] for bucket in teams] == [TEAM_A]
        assert total == 2

    def test_the_priorities_with_a_team_count_only_that_team(self, db: Session) -> None:
        two_teams(db)

        buckets, total = incident_activity.opened_by_priority(db, august(), team=TEAM_A)

        assert total == 2
        assert {bucket["priority"]: bucket["count"] for bucket in buckets} == {2: 1, 3: 1}

    def test_the_trend_with_a_team_counts_each_axis_for_that_team(self, db: Session) -> None:
        two_teams(db)

        trend = incident_activity.opened_resolved_trend(db, august(), team=TEAM_B)

        assert (trend["opened_total"], trend["resolved_total"]) == (3, 1)

    def test_the_open_snapshot_counts_only_that_team_and_only_its_unknowns(
        self, db: Session
    ) -> None:
        """The totals CTE is narrowed too, not just the buckets.

        Team B owns the one incident whose ``active`` is unknown. If the unknown
        count ignored the team, team A would report a data fault it does not own.
        """
        two_teams(db)

        whole = incident_activity.open_by_state(db)
        a = incident_activity.open_by_state(db, team=TEAM_A)
        b = incident_activity.open_by_state(db, team=TEAM_B)

        assert (whole["total_open"], whole["unknown_active_count"]) == (2, 1)
        assert (a["total_open"], a["unknown_active_count"]) == (1, 0)
        assert (b["total_open"], b["unknown_active_count"]) == (1, 1)
        assert {s["state"]: s["count"] for s in a["states"]} == {2: 1}
        assert {s["state"]: s["count"] for s in b["states"]} == {1: 1}

    def test_the_oldest_list_lists_and_counts_only_that_team(self, db: Session) -> None:
        """Both the list and the data-quality counts above it."""
        two_teams(db)
        # A source fault owned by team B alone: an open incident with no opening.
        add_incident(db, "6" * 32, team=TEAM_B, opened_at=None, active=True)

        a = incident_activity.oldest_open(db, team=TEAM_A)
        b = incident_activity.oldest_open(db, team=TEAM_B)

        assert [record["sys_id"] for record in a["incidents"]] == [A2]
        assert a["missing_opened_at_count"] == 0
        assert [record["sys_id"] for record in b["incidents"]] == [B2]
        assert b["missing_opened_at_count"] == 1

    def test_the_lifecycle_counts_where_the_periods_arrivals_ended_up(self, db: Session) -> None:
        two_teams(db)
        # Opened before the window, so not an arrival of this period.
        add_incident(
            db, "7" * 32, team=TEAM_A, opened_at=datetime(2026, 7, 20, tzinfo=UTC), state=2
        )

        everyone, total = incident_activity.lifecycle(db, august())
        mine, mine_total = incident_activity.lifecycle(db, august(), team=TEAM_A)

        assert total == 5
        assert {bucket["state"]: bucket["count"] for bucket in everyone} == {1: 1, 2: 2, 6: 1, 7: 1}
        assert mine_total == 2
        assert {bucket["state"]: bucket["count"] for bucket in mine} == {2: 1, 6: 1}

    def test_the_lifecycle_total_is_the_opened_count(self, db: Session) -> None:
        """Same population as every arrival panel, so the two can be compared."""
        two_teams(db)

        for team in (None, TEAM_A, TEAM_B):
            _, total = incident_activity.lifecycle(db, august(), team=team)
            assert total == incident_activity.summary(db, august(), team=team)["opened_count"]

    def test_the_lifecycle_keeps_closed_incidents(self, db: Session) -> None:
        """ "Where did the arrivals end up" includes where they finished."""
        two_teams(db)

        buckets, _ = incident_activity.lifecycle(db, august())

        assert {bucket["state"] for bucket in buckets} >= {6, 7}
        assert next(b for b in buckets if b["state"] == 7)["display_value"] == "Closed"

    def test_the_longest_resolved_list_ranks_by_how_long_it_took(self, db: Session) -> None:
        two_teams(db)

        everyone = incident_activity.longest_resolution(db, august())
        mine = incident_activity.longest_resolution(db, august(), team=TEAM_A)

        assert [record["sys_id"] for record in everyone["incidents"]] == [B1, A1]
        assert everyone["incidents"][0]["resolution_seconds"] == pytest.approx(10 * 86400)
        assert [record["sys_id"] for record in mine["incidents"]] == [A1]

    def test_the_longest_resolved_list_follows_the_resolution_axis(self, db: Session) -> None:
        """Opened last month and resolved this month belongs; the reverse does not."""
        add_incident(
            db,
            "1" * 32,
            opened_at=datetime(2026, 7, 1, tzinfo=UTC),
            resolved_at=day(2),
            state=6,
            active=False,
        )
        add_incident(
            db,
            "2" * 32,
            opened_at=day(2),
            resolved_at=datetime(2026, 9, 5, tzinfo=UTC),
            state=6,
            active=False,
        )

        records = incident_activity.longest_resolution(db, august())["incidents"]

        assert [record["sys_id"] for record in records] == ["1" * 32]

    def test_what_cannot_be_measured_is_counted_for_its_own_team(self, db: Session) -> None:
        """Excluded and counted, never measured against a substitute timestamp."""
        two_teams(db)
        # Resolved before it was opened: an inverted interval, team A.
        add_incident(
            db, "8" * 32, team=TEAM_A, opened_at=day(20), resolved_at=day(19), state=6, active=False
        )
        # Resolved with no opening at all, team B.
        add_incident(
            db, "9" * 32, team=TEAM_B, opened_at=None, resolved_at=day(21), state=6, active=False
        )

        everyone = incident_activity.longest_resolution(db, august())
        a = incident_activity.longest_resolution(db, august(), team=TEAM_A)
        b = incident_activity.longest_resolution(db, august(), team=TEAM_B)

        assert (everyone["excluded_count"], a["excluded_count"], b["excluded_count"]) == (2, 1, 1)
        assert [record["sys_id"] for record in a["incidents"]] == [A1]
        assert [record["sys_id"] for record in b["incidents"]] == [B1]

    def test_identical_durations_order_by_identity(self, db: Session) -> None:
        for sys_id in ("c" * 32, "a" * 32, "b" * 32):
            add_incident(db, sys_id, opened_at=day(2), resolved_at=day(3), state=6, active=False)

        records = incident_activity.longest_resolution(db, august())["incidents"]

        assert [record["sys_id"] for record in records] == ["a" * 32, "b" * 32, "c" * 32]

    def test_the_longest_resolved_list_is_bounded(self, db: Session) -> None:
        for index in range(1, 6):
            add_incident(
                db,
                str(index) * 32,
                opened_at=day(2),
                resolved_at=day(2 + index),
                state=6,
                active=False,
            )

        records = incident_activity.longest_resolution(db, august(), limit=2)["incidents"]

        assert [record["sys_id"] for record in records] == ["5" * 32, "4" * 32]

    def test_the_longest_resolved_list_names_the_team_like_the_charts_do(self, db: Session) -> None:
        add_team(db, "platform", "פלטפורמה", TEAM_A)
        two_teams(db)

        records = incident_activity.longest_resolution(db, august())["incidents"]
        named = {record["sys_id"]: record for record in records}

        assert named[A1]["team_name"] == "פלטפורמה"
        assert named[A1]["mapping_status"] == "mapped"
        assert named[B1]["team_name"] is None
        assert named[B1]["mapping_status"] == "unmapped"

    def test_an_identity_nobody_owns_is_an_empty_answer_not_an_error(self, db: Session) -> None:
        """A team with no work in this population is a real, empty team."""
        two_teams(db)
        nobody = "9" * 32

        summary = incident_activity.summary(db, august(), team=nobody)
        assert (summary["opened_count"], summary["resolved_count"]) == (0, 0)
        assert summary["resolution_duration"].average_seconds is None
        assert incident_activity.opened_by_team(db, august(), team=nobody) == ([], 0)
        assert incident_activity.opened_by_priority(db, august(), team=nobody) == ([], 0)
        assert incident_activity.lifecycle(db, august(), team=nobody) == ([], 0)
        trend = incident_activity.opened_resolved_trend(db, august(), team=nobody)
        assert (trend["opened_total"], trend["resolved_total"]) == (0, 0)
        snapshot = incident_activity.open_by_state(db, team=nobody)
        assert (snapshot["total_open"], snapshot["states"]) == (0, [])
        assert incident_activity.oldest_open(db, team=nobody)["incidents"] == []
        longest = incident_activity.longest_resolution(db, august(), team=nobody)
        assert (longest["incidents"], longest["excluded_count"]) == ([], 0)

    def test_an_empty_team_is_every_team(self, db: Session) -> None:
        """A cleared selector may arrive as `team=`; it must not filter for a group
        whose identity is the empty string."""
        two_teams(db)

        assert incident_activity.summary(db, august(), team="")["opened_count"] == 5
        assert incident_activity.open_by_state(db, team="")["total_open"] == 2

    def test_a_group_nobody_can_name_is_still_a_team_you_can_isolate(self, db: Session) -> None:
        """Isolating by identity works for a group with no resolvable name."""
        add_incident(db, A1, team=TEAM_B, opened_at=day(3))

        assert incident_activity.summary(db, august(), team=TEAM_B)["opened_count"] == 1
        assert incident_activity.summary(db, august(), team=TEAM_A)["opened_count"] == 0

    def test_a_null_group_is_not_a_team_you_can_select(self, db: Session) -> None:
        """Unassigned is a bucket in the breakdown, not an identity to filter by."""
        add_incident(db, A1, team=None, opened_at=day(3))

        assert incident_activity.summary(db, august(), team="")["opened_count"] == 1
        assert incident_activity.summary(db, august(), team=TEAM_A)["opened_count"] == 0


class TestTeamOptions:
    """What the selector offers, and how each option is labelled."""

    def test_every_group_is_offered_with_how_it_is_named(self, db: Session) -> None:
        add_team(db, "platform", "פלטפורמה", TEAM_A)
        db.add(SysUserGroup(sys_id=TEAM_C, name="Network", sys_updated_on=NEVER_AN_AXIS))
        db.flush()
        add_incident(db, A1, team=TEAM_A, opened_at=day(3))
        add_incident(db, A2, team=TEAM_B, opened_at=day(3))
        add_incident(db, B1, team=TEAM_C, opened_at=day(3))

        options = team_options(db, Incident.assignment_group)

        assert options == [
            {"team_id": TEAM_C, "team_name": "Network", "mapping_status": "mapped"},
            {"team_id": TEAM_A, "team_name": "פלטפורמה", "mapping_status": "mapped"},
            {"team_id": TEAM_B, "team_name": None, "mapping_status": "unmapped"},
        ]

    def test_a_team_with_no_work_in_any_current_window_is_still_offered(self, db: Session) -> None:
        """Not range-scoped: choosing a team must stay possible when the range is
        narrow, because widening it to look for that team is the point."""
        add_incident(db, A1, team=TEAM_A, opened_at=datetime(2023, 1, 1, tzinfo=UTC))

        options = team_options(db, Incident.assignment_group)

        assert [option["team_id"] for option in options] == [TEAM_A]

    def test_a_group_is_offered_once_however_many_incidents_it_owns(self, db: Session) -> None:
        for sys_id in (A1, A2, B1):
            add_incident(db, sys_id, team=TEAM_A, opened_at=day(3))

        assert len(team_options(db, Incident.assignment_group)) == 1

    def test_unassigned_is_not_an_option(self, db: Session) -> None:
        add_incident(db, A1, team=None, opened_at=day(3))

        assert team_options(db, Incident.assignment_group) == []

    def test_an_ambiguous_group_is_offered_without_a_name(self, db: Session) -> None:
        add_team(db, "first", "ראשון", TEAM_A)
        add_team(db, "second", "שני", TEAM_A)
        add_incident(db, A1, team=TEAM_A, opened_at=day(3))

        [option] = team_options(db, Incident.assignment_group)

        assert option == {"team_id": TEAM_A, "team_name": None, "mapping_status": "ambiguous"}

    def test_named_groups_come_first_in_name_order_then_the_rest_by_identity(
        self, db: Session
    ) -> None:
        """A total order, so two requests can never disagree."""
        add_team(db, "zeta", "Zeta", TEAM_A)
        add_team(db, "alpha", "alpha", TEAM_C)
        add_incident(db, A1, team=TEAM_A, opened_at=day(3))
        add_incident(db, A2, team=TEAM_C, opened_at=day(3))
        add_incident(db, B1, team="e" * 32, opened_at=day(3))
        add_incident(db, B2, team="d" * 32, opened_at=day(3))

        options = team_options(db, Incident.assignment_group)

        # Case-insensitive, so "alpha" precedes "Zeta"; unnamed ones trail by identity.
        assert [option["team_id"] for option in options] == [TEAM_C, TEAM_A, "d" * 32, "e" * 32]


class TestTeamEndpointsOverHttp:
    """The same narrowing, through the routes a browser calls."""

    PREFIX = "/api/analytics/incidents"
    RANGE = {
        "from": "2026-08-01T00:00:00+00:00",
        "to": "2026-09-01T00:00:00+00:00",
        "timezone": TZ,
    }

    @pytest.fixture
    def client(self, db: Session) -> Iterator[TestClient]:
        app = create_app()
        app.dependency_overrides[get_db] = lambda: db
        with TestClient(app) as test_client:
            yield test_client
        app.dependency_overrides.clear()

    def test_the_teams_endpoint_lists_the_selectors_options(
        self, client: TestClient, db: Session
    ) -> None:
        add_team(db, "platform", "פלטפורמה", TEAM_A)
        two_teams(db)

        response = client.get(f"{self.PREFIX}/teams")

        assert response.status_code == 200
        assert response.json() == {
            "teams": [
                {"team_id": TEAM_A, "team_name": "פלטפורמה", "mapping_status": "mapped"},
                {"team_id": TEAM_B, "team_name": None, "mapping_status": "unmapped"},
            ]
        }

    def test_every_range_endpoint_narrows_by_team(self, client: TestClient, db: Session) -> None:
        two_teams(db)
        params = {**self.RANGE, "team": TEAM_A}

        summary = client.get(f"{self.PREFIX}/summary", params=params).json()
        assert (summary["opened"]["count"], summary["resolved"]["count"]) == (2, 1)

        by_team = client.get(f"{self.PREFIX}/by-team", params=params).json()
        assert [bucket["team_id"] for bucket in by_team["teams"]] == [TEAM_A]
        assert by_team["total"] == 2

        by_priority = client.get(f"{self.PREFIX}/by-priority", params=params).json()
        assert by_priority["total"] == 2

        trend = client.get(f"{self.PREFIX}/trend", params=params).json()
        assert [series["total"] for series in trend["series"]] == [2, 1]

        lifecycle = client.get(f"{self.PREFIX}/lifecycle", params=params).json()
        assert lifecycle["total"] == 2
        assert (lifecycle["time_axis"], lifecycle["axis_field"]) == ("opened", "opened_at")

        longest = client.get(f"{self.PREFIX}/resolved/longest", params=params).json()
        assert [record["sys_id"] for record in longest["incidents"]] == [A1]
        assert longest["time_axis"] == "resolved_current_mirror"
        assert longest["incidents"][0]["resolution_seconds"] == pytest.approx(2 * 86400)

    def test_the_snapshots_narrow_by_team_and_still_refuse_a_range(
        self, client: TestClient, db: Session
    ) -> None:
        two_teams(db)

        open_ = client.get(f"{self.PREFIX}/open", params={"team": TEAM_B})
        assert open_.status_code == 200
        assert open_.json()["total_open"] == 1
        assert open_.json()["unknown_active_count"] == 1

        oldest = client.get(f"{self.PREFIX}/open/oldest", params={"team": TEAM_A, "limit": 5})
        assert oldest.status_code == 200
        assert [record["sys_id"] for record in oldest.json()["incidents"]] == [A2]

        assert client.get(f"{self.PREFIX}/open", params={**self.RANGE}).status_code == 422

    def test_a_hostile_team_is_just_a_team_nobody_owns(
        self, client: TestClient, db: Session
    ) -> None:
        """Bound, never interpolated: the quote does nothing."""
        two_teams(db)
        params = {**self.RANGE, "team": "x' OR '1'='1"}

        summary = client.get(f"{self.PREFIX}/summary", params=params)

        assert summary.status_code == 200
        assert summary.json()["opened"]["count"] == 0

    def test_a_team_longer_than_an_identity_could_be_is_rejected(self, client: TestClient) -> None:
        response = client.get(f"{self.PREFIX}/summary", params={**self.RANGE, "team": "x" * 65})
        assert response.status_code == 422

    def test_the_narrowed_response_keeps_its_own_envelope(
        self, client: TestClient, db: Session
    ) -> None:
        """A team changes who is counted, never which axis counts them."""
        two_teams(db)

        plain = client.get(f"{self.PREFIX}/by-team", params=self.RANGE).json()
        narrowed = client.get(
            f"{self.PREFIX}/by-team", params={**self.RANGE, "team": TEAM_A}
        ).json()

        for key in ("applied_range", "time_axis", "axis_field"):
            assert plain[key] == narrowed[key]
