"""Request analytics, against real PostgreSQL.

These pin the decisions that become invisible once a chart renders: which
timestamp decided membership, whether a request that has since closed still
counts as having opened, whether a sampled label quietly became authoritative.

The recurring theme is that every one of these failure modes produces a
*plausible* dashboard. Intake filtered by `active IS TRUE` still draws bars, and
simply under-reports. A trend bucketed in UTC still renders. A state map built
from three sampled values still names most of what it sees. So the assertions
below are about meaning, not shape.
"""

from __future__ import annotations

from collections.abc import Iterator
from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy import Engine, text
from sqlalchemy.orm import Session

from app.models.organization import Team
from app.models.servicenow import RequestItem, SysUserGroup
from app.schemas.time_range import TimeRange
from app.services.analytics import request_activity

pytestmark = pytest.mark.integration

TZ = "Asia/Jerusalem"
TEAM_A = "a" * 32
TEAM_B = "b" * 32

#: Sunday 9 August 2026, 00:00 Jerusalem = 21:00 UTC on the 8th.
WEEK_START = datetime(2026, 8, 8, 21, 0, tzinfo=UTC)

AUGUST = (datetime(2026, 8, 1, tzinfo=UTC), datetime(2026, 9, 1, tzinfo=UTC))

#: The three values Phase 02 discovery sampled, with the display strings it
#: recorded. They are here so the tests can prove those strings never reach a
#: response - not so they can be used.
SAMPLED_STATES = {-5: "Pending", 1: "Open", 2: "Work in Progress"}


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
                text("TRUNCATE sc_req_item, sys_user_group, teams RESTART IDENTITY CASCADE")
            )

    empty()
    try:
        yield
    finally:
        empty()


def add_request(
    db: Session,
    sys_id: str,
    *,
    opened_at: datetime | None = None,
    state: int | None = 1,
    active: bool | None = True,
    priority: int | None = 4,
    urgency: int | None = 3,
    team: str | None = TEAM_A,
    number: str | None = None,
    title: str = "request",
    created_on: datetime | None = None,
    updated_on: datetime | None = None,
) -> RequestItem:
    row = RequestItem(
        sys_id=sys_id,
        number=number or f"RITM{sys_id[:7]}",
        short_description=title,
        # Never a business axis. Defaulted to a fixed instant far from every
        # range boundary these tests use, so a metric that mistakenly read it
        # would produce visibly wrong answers rather than accidentally right
        # ones.
        sys_updated_on=updated_on or datetime(2026, 12, 31, tzinfo=UTC),
        sys_created_on=created_on,
        state=state,
        active=active,
        priority=priority,
        urgency=urgency,
        assignment_group=team,
        opened_at=opened_at,
    )
    db.add(row)
    db.flush()
    return row


def add_team(db: Session, key: str, name: str, group: str | None, *, active: bool = True) -> None:
    team = Team(team_key=key, display_name=name, servicenow_group_sys_id=group)
    team.active = active
    db.add(team)
    db.flush()


class TestOpenedAtIsTheOnlyAxis:
    """`opened_at`, never a synchronisation or mirror-creation timestamp."""

    def test_sys_updated_on_does_not_decide_membership(self, db: Session) -> None:
        """The watermark moves on any edit; the business fact does not.

        The row opened in August and was last synchronised in December. A query
        reading `sys_updated_on` finds nothing in August and one row in
        December, so the two implementations cannot both pass.
        """
        add_request(
            db,
            "1" * 32,
            opened_at=datetime(2026, 8, 10, tzinfo=UTC),
            updated_on=datetime(2026, 12, 31, tzinfo=UTC),
        )
        assert request_activity.summary(db, august())["opened_count"] == 1
        december = window(datetime(2026, 12, 1, tzinfo=UTC), datetime(2027, 1, 1, tzinfo=UTC))
        assert request_activity.summary(db, december)["opened_count"] == 0

    def test_sys_created_on_does_not_decide_membership(self, db: Session) -> None:
        """Mirrored source-record creation is a real fact, and a different one.

        This row was created in ServiceNow in July and opened in August. They
        are usually close, which is exactly why the fixture separates them.
        """
        add_request(
            db,
            "2" * 32,
            opened_at=datetime(2026, 8, 10, tzinfo=UTC),
            created_on=datetime(2026, 7, 1, tzinfo=UTC),
        )
        assert request_activity.summary(db, august())["opened_count"] == 1
        july = window(datetime(2026, 7, 1, tzinfo=UTC), datetime(2026, 8, 1, tzinfo=UTC))
        assert request_activity.summary(db, july)["opened_count"] == 0

    def test_null_opened_at_is_in_no_window(self, db: Session) -> None:
        """No position on the axis, so no window contains it - and it is not
        reported as a range exclusion either (CV-13-002)."""
        add_request(db, "3" * 32, opened_at=None)
        assert request_activity.summary(db, august())["opened_count"] == 0

    @pytest.mark.parametrize(
        ("moment", "counted"),
        [
            (datetime(2026, 8, 1, tzinfo=UTC), 1),  # exactly `from` - included
            (datetime(2026, 9, 1, tzinfo=UTC), 0),  # exactly `to` - excluded
        ],
    )
    def test_the_range_is_half_open(self, db: Session, moment: datetime, counted: int) -> None:
        add_request(db, "4" * 32, opened_at=moment)
        assert request_activity.summary(db, august())["opened_count"] == counted


class TestRangeMetricsIgnoreCurrentState:
    """The boundary that makes intake a historical fact.

    A request that has since closed did still open during the period. Filtering
    R1-R5 by what is open *now* is invisible: the numbers stay plausible and
    simply under-report. So every range metric must count all three `active`
    values, and a hardcoded "open state" list must not narrow them either.
    """

    @staticmethod
    def _seed(db: Session) -> None:
        opened = datetime(2026, 8, 10, tzinfo=UTC)
        # State values chosen to tempt a "closed/canceled" filter.
        add_request(db, "a" * 32, opened_at=opened, active=True, state=1, urgency=1, priority=1)
        add_request(db, "b" * 32, opened_at=opened, active=False, state=3, urgency=2, priority=2)
        add_request(db, "c" * 32, opened_at=opened, active=None, state=7, urgency=3, priority=3)

    def test_r1_counts_active_true_false_and_null(self, db: Session) -> None:
        self._seed(db)
        assert request_activity.summary(db, august())["opened_count"] == 3

    def test_r2_counts_active_true_false_and_null(self, db: Session) -> None:
        self._seed(db)
        _, total = request_activity.opened_by_team(db, august())
        assert total == 3

    def test_r3_counts_active_true_false_and_null(self, db: Session) -> None:
        self._seed(db)
        buckets, total = request_activity.opened_by_urgency(db, august())
        assert total == 3
        assert [bucket["urgency"] for bucket in buckets] == [1, 2, 3]

    def test_r4_counts_active_true_false_and_null(self, db: Session) -> None:
        self._seed(db)
        buckets, total = request_activity.opened_by_priority(db, august())
        assert total == 3
        assert [bucket["priority"] for bucket in buckets] == [1, 2, 3]

    def test_r5_counts_active_true_false_and_null(self, db: Session) -> None:
        self._seed(db)
        assert request_activity.opened_trend(db, august())["opened_total"] == 3

    def test_the_snapshot_still_sees_only_the_open_one(self, db: Session) -> None:
        """Proof the two populations are genuinely different.

        If this returned three, the range tests above would pass for the wrong
        reason - because nothing was ever filtered anywhere.
        """
        self._seed(db)
        assert request_activity.open_by_state(db)["total_open"] == 1


class TestNeutralLabels:
    """Sampled observations never become authority."""

    def test_the_sampled_states_render_as_numbers(self, db: Session) -> None:
        """`-5`, `1` and `2` are the values discovery sampled.

        They are the ones an implementation would be most tempted to name,
        because a display string exists for each. None of those strings may
        appear.
        """
        for index, state in enumerate(SAMPLED_STATES):
            add_request(
                db,
                str(index) * 32,
                opened_at=datetime(2026, 8, 2, tzinfo=UTC),
                state=state,
            )

        buckets = request_activity.open_by_state(db)["states"]
        labels = [bucket["label"] for bucket in buckets]
        assert labels == ["מצב -5", "מצב 1", "מצב 2"]
        for sampled in SAMPLED_STATES.values():
            assert not any(sampled in label for label in labels)

    def test_an_unsampled_state_survives_as_its_number(self, db: Session) -> None:
        """No state is recognised here, so none is a special case."""
        add_request(db, "9" * 32, opened_at=datetime(2026, 8, 2, tzinfo=UTC), state=99)
        [bucket] = request_activity.open_by_state(db)["states"]
        assert bucket == {"state": 99, "label": "מצב 99", "count": 1}

    def test_null_values_carry_their_own_labels(self, db: Session) -> None:
        add_request(
            db,
            "0" * 32,
            opened_at=datetime(2026, 8, 2, tzinfo=UTC),
            state=None,
            urgency=None,
            priority=None,
        )
        [state] = request_activity.open_by_state(db)["states"]
        assert state["label"] == "ללא מצב"
        [urgency], _ = request_activity.opened_by_urgency(db, august())
        assert urgency["label"] == "ללא דחיפות"
        [priority], _ = request_activity.opened_by_priority(db, august())
        assert priority["label"] == "ללא עדיפות"

    @pytest.mark.parametrize("value", [-5, 1, 2, 99, 2_147_483_647])
    def test_the_label_is_the_number_including_sign(self, db: Session, value: int) -> None:
        add_request(
            db,
            "5" * 32,
            opened_at=datetime(2026, 8, 2, tzinfo=UTC),
            urgency=value,
            priority=value,
        )
        [urgency], _ = request_activity.opened_by_urgency(db, august())
        [priority], _ = request_activity.opened_by_priority(db, august())
        assert urgency["label"] == f"דחיפות {value}"
        assert priority["label"] == f"עדיפות {value}"


class TestRawValueOrdering:
    """Numeric ascending, NULL structurally last, across the whole domain."""

    @pytest.mark.parametrize("field", ["urgency", "priority"])
    def test_values_sort_numerically_not_lexically(self, db: Session, field: str) -> None:
        for index, value in enumerate([10, None, 2_000_000_000, 1]):
            add_request(
                db,
                str(index) * 32,
                opened_at=datetime(2026, 8, 2, tzinfo=UTC),
                **{field: value},  # type: ignore[arg-type]
            )
        call = (
            request_activity.opened_by_urgency
            if field == "urgency"
            else request_activity.opened_by_priority
        )
        buckets, _ = call(db, august())
        assert [bucket[field] for bucket in buckets] == [1, 10, 2_000_000_000, None]

    @pytest.mark.parametrize("field", ["urgency", "priority"])
    def test_the_maximum_integer_still_sorts_before_null(self, db: Session, field: str) -> None:
        """`2147483647` is a legal value, not a NULL sentinel.

        Any sentinel chosen from inside the signed 32-bit domain collides with
        a real value eventually, and this is the value it collides with first.
        """
        opened = datetime(2026, 8, 2, tzinfo=UTC)
        add_request(db, "1" * 32, opened_at=opened, **{field: 2_147_483_647})  # type: ignore[arg-type]
        add_request(db, "2" * 32, opened_at=opened, **{field: None})  # type: ignore[arg-type]
        call = (
            request_activity.opened_by_urgency
            if field == "urgency"
            else request_activity.opened_by_priority
        )
        buckets, _ = call(db, august())
        assert [bucket[field] for bucket in buckets] == [2_147_483_647, None]

    @pytest.mark.parametrize("field", ["urgency", "priority"])
    def test_sort_order_is_a_display_index_not_the_value(self, db: Session, field: str) -> None:
        for index, value in enumerate([5, 900, None]):
            add_request(
                db,
                str(index) * 32,
                opened_at=datetime(2026, 8, 2, tzinfo=UTC),
                **{field: value},  # type: ignore[arg-type]
            )
        call = (
            request_activity.opened_by_urgency
            if field == "urgency"
            else request_activity.opened_by_priority
        )
        buckets, _ = call(db, august())
        assert [bucket["sort_order"] for bucket in buckets] == [0, 1, 2]


class TestGroupedTotalsAreExact:
    """R2, R3 and R4 partition R1 exhaustively."""

    @staticmethod
    def _seed(db: Session) -> None:
        opened = datetime(2026, 8, 10, tzinfo=UTC)
        add_request(db, "1" * 32, opened_at=opened, team=TEAM_A, urgency=1, priority=1)
        add_request(db, "2" * 32, opened_at=opened, team=None, urgency=None, priority=None)
        add_request(db, "3" * 32, opened_at=opened, team=TEAM_B, urgency=2, priority=2)

    def test_team_buckets_sum_to_the_total(self, db: Session) -> None:
        self._seed(db)
        buckets, total = request_activity.opened_by_team(db, august())
        assert sum(bucket["count"] for bucket in buckets) == total == 3

    def test_urgency_buckets_sum_to_the_total(self, db: Session) -> None:
        self._seed(db)
        buckets, total = request_activity.opened_by_urgency(db, august())
        assert sum(bucket["count"] for bucket in buckets) == total == 3

    def test_priority_buckets_sum_to_the_total(self, db: Session) -> None:
        self._seed(db)
        buckets, total = request_activity.opened_by_priority(db, august())
        assert sum(bucket["count"] for bucket in buckets) == total == 3

    def test_an_ambiguous_mapping_does_not_drop_its_rows(self, db: Session) -> None:
        """Mapping decides a label, never membership."""
        add_team(db, "one", "צוות א", TEAM_A)
        add_team(db, "two", "צוות ב", TEAM_A)
        self._seed(db)
        buckets, total = request_activity.opened_by_team(db, august())
        assert sum(bucket["count"] for bucket in buckets) == total == 3
        ambiguous = [b for b in buckets if b["mapping_status"] == "ambiguous"]
        assert ambiguous and ambiguous[0]["team_name"] is None


class TestTeamResolution:
    """Aggregate first, name afterwards."""

    def test_duplicate_mappings_do_not_multiply_counts(self, db: Session) -> None:
        """Two team rows on one group must not double the request count.

        This is what joining before grouping would do, and the resulting number
        is perfectly believable.
        """
        add_team(db, "one", "צוות א", TEAM_A)
        add_team(db, "two", "צוות א", TEAM_A)
        add_request(db, "1" * 32, opened_at=datetime(2026, 8, 5, tzinfo=UTC), team=TEAM_A)
        buckets, total = request_activity.opened_by_team(db, august())
        assert total == 1
        assert buckets[0]["count"] == 1

    def test_identical_names_collapse_to_the_shared_name(self, db: Session) -> None:
        """No ambiguity, because the answer does not depend on the row chosen."""
        add_team(db, "one", "צוות א", TEAM_A)
        add_team(db, "two", "צוות א", TEAM_A)
        add_request(db, "1" * 32, opened_at=datetime(2026, 8, 5, tzinfo=UTC), team=TEAM_A)
        [bucket], _ = request_activity.opened_by_team(db, august())
        assert bucket["mapping_status"] == "mapped"
        assert bucket["team_name"] == "צוות א"

    def test_conflicting_names_are_ambiguous_with_no_name(self, db: Session) -> None:
        add_team(db, "one", "צוות א", TEAM_A)
        add_team(db, "two", "צוות ב", TEAM_A)
        add_request(db, "1" * 32, opened_at=datetime(2026, 8, 5, tzinfo=UTC), team=TEAM_A)
        [bucket], _ = request_activity.opened_by_team(db, august())
        assert bucket["mapping_status"] == "ambiguous"
        assert bucket["team_name"] is None

    def test_an_inactive_mapping_does_not_claim_the_group(self, db: Session) -> None:
        add_team(db, "one", "צוות א", TEAM_A, active=False)
        add_request(db, "1" * 32, opened_at=datetime(2026, 8, 5, tzinfo=UTC), team=TEAM_A)
        [bucket], _ = request_activity.opened_by_team(db, august())
        assert bucket["mapping_status"] == "unmapped"
        assert bucket["team_name"] is None

    def test_a_null_group_is_none_not_unmapped(self, db: Session) -> None:
        """Work ServiceNow never assigned is not a mapping failure."""
        add_request(db, "1" * 32, opened_at=datetime(2026, 8, 5, tzinfo=UTC), team=None)
        [bucket], _ = request_activity.opened_by_team(db, august())
        assert bucket["mapping_status"] == "none"
        assert bucket["team_id"] is None


class TestAuthoritativeGroupNames:
    """Phase 17.1: the Requests page names its owning teams too.

    Same resolver, same authority, asserted here because "we fixed it on one
    page" is exactly the kind of change that turns out to have been fixed on
    one page.
    """

    @staticmethod
    def _group(db: Session, sys_id: str, name: str | None) -> None:
        db.add(
            SysUserGroup(
                sys_id=sys_id, name=name, sys_updated_on=datetime(2026, 12, 31, tzinfo=UTC)
            )
        )
        db.flush()

    def test_a_group_in_the_source_mirror_is_named(self, db: Session) -> None:
        self._group(db, TEAM_A, "Compute")
        add_request(db, "1" * 32, opened_at=datetime(2026, 8, 5, tzinfo=UTC), team=TEAM_A)

        [bucket], _ = request_activity.opened_by_team(db, august())
        assert bucket["mapping_status"] == "mapped"
        assert bucket["team_name"] == "Compute"

    def test_a_local_conflict_still_wins_over_the_source(self, db: Session) -> None:
        add_team(db, "one", "צוות א", TEAM_A)
        add_team(db, "two", "צוות ב", TEAM_A)
        self._group(db, TEAM_A, "Compute")
        add_request(db, "1" * 32, opened_at=datetime(2026, 8, 5, tzinfo=UTC), team=TEAM_A)

        [bucket], _ = request_activity.opened_by_team(db, august())
        assert bucket["mapping_status"] == "ambiguous"
        assert bucket["team_name"] is None

    def test_naming_leaves_the_totals_alone(self, db: Session) -> None:
        self._group(db, TEAM_A, "Compute")
        add_request(db, "1" * 32, opened_at=datetime(2026, 8, 5, tzinfo=UTC), team=TEAM_A)
        add_request(db, "2" * 32, opened_at=datetime(2026, 8, 5, tzinfo=UTC), team=TEAM_A)

        buckets, total = request_activity.opened_by_team(db, august())
        assert total == 2
        assert buckets[0]["count"] == 2
        assert buckets[0]["team_id"] == TEAM_A


class TestTrend:
    """Calendar semantics, in the application timezone."""

    def test_buckets_use_the_application_timezone_not_utc(self, db: Session) -> None:
        """22:30 UTC on the 4th is 01:30 Jerusalem on the 5th.

        A UTC implementation puts this in the 4th's bucket.
        """
        add_request(db, "1" * 32, opened_at=datetime(2026, 8, 4, 22, 30, tzinfo=UTC))
        data = request_activity.opened_trend(
            db, window(datetime(2026, 8, 1, tzinfo=UTC), datetime(2026, 8, 8, tzinfo=UTC))
        )
        nonzero = [p for p in data["points"] if p["opened"]]
        assert len(nonzero) == 1
        assert nonzero[0]["bucket_start"].startswith("2026-08-05")

    def test_weeks_start_on_sunday(self, db: Session) -> None:
        add_request(db, "1" * 32, opened_at=WEEK_START + timedelta(hours=2))
        data = request_activity.opened_trend(
            db, window(datetime(2026, 7, 1, tzinfo=UTC), datetime(2026, 9, 1, tzinfo=UTC))
        )
        assert data["bucket"] == "week"
        nonzero = [p for p in data["points"] if p["opened"]]
        assert nonzero[0]["bucket_start"].startswith("2026-08-09")

    @pytest.mark.parametrize(
        ("days", "expected"),
        [(31, "day"), (32, "week"), (184, "week"), (185, "month")],
    )
    def test_bucket_thresholds(self, db: Session, days: int, expected: int) -> None:
        start = datetime(2026, 1, 1, tzinfo=UTC)
        data = request_activity.opened_trend(db, window(start, start + timedelta(days=days)))
        assert data["bucket"] == expected

    def test_interior_buckets_are_zero_filled(self, db: Session) -> None:
        """A quiet day is a visible zero, not a gap the chart interpolates."""
        add_request(db, "1" * 32, opened_at=datetime(2026, 8, 1, 6, tzinfo=UTC))
        add_request(db, "2" * 32, opened_at=datetime(2026, 8, 3, 6, tzinfo=UTC))
        data = request_activity.opened_trend(
            db, window(datetime(2026, 8, 1, tzinfo=UTC), datetime(2026, 8, 4, tzinfo=UTC))
        )
        counts = [p["opened"] for p in data["points"]]
        # The window covers four local days once converted, so the shape that
        # matters is the interior zero *between* the two active days rather
        # than the list length.
        assert counts[:3] == [1, 0, 1]
        assert sum(counts) == 2

    def test_the_total_equals_the_sum_of_the_points(self, db: Session) -> None:
        for index in range(3):
            add_request(db, str(index) * 32, opened_at=datetime(2026, 8, 2 + index, 6, tzinfo=UTC))
        data = request_activity.opened_trend(db, august())
        assert data["opened_total"] == sum(p["opened"] for p in data["points"]) == 3


class TestOpenSnapshot:
    """S1 - membership from `active`, never from a state guess."""

    def test_membership_is_active_is_true(self, db: Session) -> None:
        add_request(db, "1" * 32, active=True, state=1)
        add_request(db, "2" * 32, active=False, state=1)
        data = request_activity.open_by_state(db)
        assert data["total_open"] == 1

    def test_active_null_is_unknown_not_open(self, db: Session) -> None:
        """Neither open nor closed, and never silently counted as either.

        The two rows share a state on purpose. `total_open` alone cannot
        catch a bucket query that widened to `active IS NOT FALSE` - that
        predicate is true for NULL too, so the unknown row would join the
        bucket while the total stayed right. The bucket count is what exposes
        it.
        """
        add_request(db, "1" * 32, active=True, state=1)
        add_request(db, "2" * 32, active=None, state=1)
        data = request_activity.open_by_state(db)
        assert data["total_open"] == 1
        assert data["unknown_active_count"] == 1
        assert [b["count"] for b in data["states"]] == [1]
        assert sum(b["count"] for b in data["states"]) == data["total_open"]

    def test_an_unknown_active_row_never_joins_a_state_bucket(self, db: Session) -> None:
        """The buckets and the total must agree on who is open.

        A widened bucket predicate keeps `total_open` correct and inflates
        the chart beside it - two numbers from two populations, presented as
        one.
        """
        add_request(db, "1" * 32, active=True, state=1)
        add_request(db, "2" * 32, active=None, state=2)
        add_request(db, "3" * 32, active=False, state=3)
        data = request_activity.open_by_state(db)
        assert [b["state"] for b in data["states"]] == [1]
        assert sum(b["count"] for b in data["states"]) == data["total_open"] == 1

    def test_state_counts_sum_to_total_open(self, db: Session) -> None:
        add_request(db, "1" * 32, active=True, state=1)
        add_request(db, "2" * 32, active=True, state=2)
        add_request(db, "3" * 32, active=True, state=None)
        data = request_activity.open_by_state(db)
        assert sum(b["count"] for b in data["states"]) == data["total_open"] == 3

    def test_an_empty_table_still_returns_a_capture_instant(self, db: Session) -> None:
        """The outer join's placeholder must not swallow the whole response."""
        data = request_activity.open_by_state(db)
        assert data["states"] == []
        assert data["total_open"] == 0
        assert data["captured_at"] is not None


class TestOldestOpenSnapshot:
    """S2 - bounded, deterministic, and honest about what it left out."""

    def test_missing_opened_at_is_excluded_and_counted(self, db: Session) -> None:
        add_request(db, "1" * 32, active=True, opened_at=None)
        data = request_activity.oldest_open(db)
        assert data["requests"] == []
        assert data["missing_opened_at_count"] == 1

    def test_future_opened_at_is_excluded_and_counted_never_clamped(self, db: Session) -> None:
        """Clamping a negative age to zero would present a fault as a new row."""
        add_request(db, "1" * 32, active=True, opened_at=datetime(2099, 1, 1, tzinfo=UTC))
        data = request_activity.oldest_open(db)
        assert data["requests"] == []
        assert data["invalid_future_opened_at_count"] == 1

    def test_age_comes_from_the_database_capture_clock(self, db: Session) -> None:
        opened = datetime(2026, 8, 1, tzinfo=UTC)
        add_request(db, "1" * 32, active=True, opened_at=opened)
        data = request_activity.oldest_open(db)
        [record] = data["requests"]
        expected = (data["captured_at"] - opened).total_seconds()
        assert record["age_seconds"] == pytest.approx(expected, abs=1.0)

    def test_identical_timestamps_order_deterministically(self, db: Session) -> None:
        """Without the sys_id tie-break the "oldest ten" can reshuffle.

        The rows are inserted in **descending** sys_id order on purpose. With
        every `opened_at` identical, the only thing left to order by is the
        tie-break, and physical row order runs the other way - so a query
        missing the tie-break returns them reversed and this fails. Inserting
        them already sorted would let the storage order supply the right answer.
        """
        opened = datetime(2026, 8, 1, tzinfo=UTC)
        for value in ("4", "3", "2", "1"):
            add_request(db, value * 32, active=True, opened_at=opened)
        first = [r["sys_id"] for r in request_activity.oldest_open(db, limit=4)["requests"]]
        second = [r["sys_id"] for r in request_activity.oldest_open(db, limit=4)["requests"]]
        assert first == second
        assert first == sorted(first), "the oldest list is not deterministically ordered"

    def test_the_oldest_comes_first(self, db: Session) -> None:
        add_request(db, "1" * 32, active=True, opened_at=datetime(2026, 8, 20, tzinfo=UTC))
        add_request(db, "2" * 32, active=True, opened_at=datetime(2026, 8, 2, tzinfo=UTC))
        records = request_activity.oldest_open(db)["requests"]
        assert records[0]["sys_id"] == "2" * 32

    @pytest.mark.parametrize(("asked", "expected"), [(0, 1), (1, 1), (60, 50)])
    def test_the_limit_is_clamped(self, db: Session, asked: int, expected: int) -> None:
        for index in range(60):
            add_request(
                db,
                f"{index:032d}",
                active=True,
                opened_at=datetime(2026, 8, 1, tzinfo=UTC) + timedelta(minutes=index),
            )
        assert len(request_activity.oldest_open(db, limit=asked)["requests"]) == expected

    def test_a_duplicate_mapping_does_not_multiply_a_request(self, db: Session) -> None:
        """The lateral aggregates names; it must not fan the row out."""
        add_team(db, "one", "צוות א", TEAM_A)
        add_team(db, "two", "צוות א", TEAM_A)
        add_request(db, "1" * 32, active=True, opened_at=datetime(2026, 8, 1, tzinfo=UTC))
        records = request_activity.oldest_open(db)["requests"]
        assert len(records) == 1
        assert records[0]["mapping_status"] == "mapped"

    def test_conflicting_mappings_are_ambiguous_in_the_list(self, db: Session) -> None:
        add_team(db, "one", "צוות א", TEAM_A)
        add_team(db, "two", "צוות ב", TEAM_A)
        add_request(db, "1" * 32, active=True, opened_at=datetime(2026, 8, 1, tzinfo=UTC))
        [record] = request_activity.oldest_open(db)["requests"]
        assert record["mapping_status"] == "ambiguous"
        assert record["team_name"] is None

    def test_an_empty_table_still_returns_a_capture_instant(self, db: Session) -> None:
        data = request_activity.oldest_open(db)
        assert data["requests"] == []
        assert data["captured_at"] is not None
