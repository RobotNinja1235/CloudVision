"""The DCI read model and API, against real PostgreSQL.

Topology and pair detail are evaluated at an explicit clock, so freshness is
tested at the instant it changes rather than by waiting for it.
"""

from __future__ import annotations

from collections.abc import Iterator
from datetime import UTC, datetime, timedelta
from zoneinfo import ZoneInfo

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import func, select, text
from sqlalchemy.orm import Session

from app.core.config import Settings, get_settings
from app.db.session import get_snapshot_db
from app.models.dci import DciLink, DciSite
from app.schemas.time_range import TimeRange
from app.services.dci import contract, identity, read
from tests.schema.dci_support import clear, publish_rows
from tests.services.dci.builders import (
    EAST,
    NORTH,
    SITES,
    SOUTH,
    T0,
    TOKEN,
    WEST,
    both_ways,
    sparse_rows,
)

pytestmark = pytest.mark.integration

ZONE = "Asia/Jerusalem"
NS = identity.pair_id(NORTH, SOUTH)
NE = identity.pair_id(NORTH, EAST)
SW = identity.pair_id(SOUTH, WEST)


@pytest.fixture(autouse=True)
def _empty(db: Session) -> None:
    clear(db)


def topology(db: Session, now: datetime) -> read.Topology:
    return read.topology(db, now=now, freshness_seconds=900, expected_site_count=4, configured=True)


def pairs_by_id(result: read.Topology) -> dict[str, read.PairSummary]:
    return {pair.id: pair for pair in result.pairs}


def outage_sequence(db: Session) -> None:
    """D-1 goes down at the second poll and recovers at the fourth."""
    publish_rows(db, sparse_rows(), T0)
    publish_rows(db, sparse_rows(down={"D-1"}), T0 + timedelta(minutes=5))
    publish_rows(db, sparse_rows(down={"D-1"}), T0 + timedelta(minutes=10))
    publish_rows(db, sparse_rows(), T0 + timedelta(minutes=15))


class TestTopology:
    def test_only_connected_pairs_are_returned(self, db: Session) -> None:
        publish_rows(db, sparse_rows(), T0)
        result = topology(db, T0 + timedelta(minutes=1))

        assert [site.key for site in result.sites] == sorted(SITES)
        assert set(pairs_by_id(result)) == {NS, NE, SW}
        assert identity.pair_id(EAST, WEST) not in pairs_by_id(result)

    def test_counts_reconcile_across_topology_and_detail(self, db: Session) -> None:
        publish_rows(db, sparse_rows(down={"O-1"}), T0)
        now = T0 + timedelta(minutes=1)
        result = topology(db, now)
        site_keys = {site.key for site in result.sites}

        seen_pairs = set()
        for pair in result.pairs:
            assert pair.line_count >= 1
            assert pair.data_count + pair.oob_count == pair.line_count
            assert {pair.site_a, pair.site_b} <= site_keys
            assert (pair.site_a, pair.site_b) not in seen_pairs
            seen_pairs.add((pair.site_a, pair.site_b))
            detail = read.pair_detail(
                db, pair.id, now=now, freshness_seconds=900, expected_site_count=4, configured=True
            )
            assert len(detail.lines) == pair.line_count
            assert sum(1 for line in detail.lines if line.family == "DATA") == pair.data_count
        active = db.scalar(
            select(func.count()).select_from(DciLink).where(DciLink.active.is_(True))
        )
        assert sum(pair.line_count for pair in result.pairs) == active

    def test_health_is_computed_per_pair(self, db: Session) -> None:
        publish_rows(db, sparse_rows(down={"D-1", "D-3"}), T0)
        pairs = pairs_by_id(topology(db, T0 + timedelta(minutes=1)))

        # north<->south: one of two DATA down, OOB up. The other DATA line is the
        # last one - redundancy is gone, and the next failure is an outage.
        assert (pairs[NS].state, pairs[NS].reason) == (
            "AT_RISK",
            contract.REASON_DATA_FAMILY_LAST_LINE,
        )
        # north<->east: its only family, DATA, is completely down.
        assert (pairs[NE].state, pairs[NE].reason) == (
            "CRITICAL",
            contract.REASON_DATA_FAMILY_DOWN,
        )
        # south<->west has no DATA at all - absent is not down.
        assert pairs[SW].state == "HEALTHY"
        assert pairs[SW].families["DATA"].state == contract.FAMILY_ABSENT

    def test_a_projection_that_stopped_updating_turns_unknown(self, db: Session) -> None:
        publish_rows(db, sparse_rows(), T0)
        result = topology(db, T0 + timedelta(seconds=901))

        assert result.source.is_stale
        assert {pair.state for pair in result.pairs} == {"UNKNOWN"}
        assert all(pair.is_stale for pair in result.pairs)

    def test_the_source_status_reports_the_last_attempt_separately(self, db: Session) -> None:
        good = publish_rows(db, sparse_rows(), T0)
        bad = publish_rows(db, [], T0 + timedelta(minutes=5))
        status = topology(db, T0 + timedelta(minutes=6)).source

        assert status.published_run_id == good.run_id
        assert status.last_attempt.run_id == bad.run_id
        assert status.last_attempt.status == "failed"
        assert status.last_attempt.error_kind == contract.ERROR_SITE_COUNT_INVALID

    def test_nothing_published_yet(self, db: Session) -> None:
        result = topology(db, T0)
        assert (result.sites, result.pairs) == ([], [])
        assert result.source.published_at is None
        assert result.source.is_stale


class TestPairDetail:
    def test_lines_are_grouped_data_first_with_their_last_change(self, db: Session) -> None:
        outage_sequence(db)
        detail = read.pair_detail(
            db,
            NS,
            now=T0 + timedelta(minutes=16),
            freshness_seconds=900,
            expected_site_count=4,
            configured=True,
        )

        assert [line.family for line in detail.lines] == ["DATA", "DATA", "OOB"]
        d1 = next(line for line in detail.lines if line.display_name == "D-1")
        assert d1.state == "UP"
        assert (d1.last_change.from_state, d1.last_change.to_state) == ("DOWN", "UP")
        assert d1.last_change.not_before == T0 + timedelta(minutes=10)
        assert d1.last_change.at == T0 + timedelta(minutes=15)
        o1 = next(line for line in detail.lines if line.display_name == "O-1")
        assert o1.last_change is None

    def test_an_unknown_pair_is_not_found(self, db: Session) -> None:
        publish_rows(db, sparse_rows(), T0)
        with pytest.raises(read.PairNotFound):
            read.pair_detail(
                db,
                identity.pair_id(EAST, WEST),
                now=T0,
                freshness_seconds=900,
                expected_site_count=4,
                configured=True,
            )


def day_range(start: datetime, end: datetime) -> TimeRange:
    return TimeRange(start=start, end=end, timezone=ZONE)


class TestHistory:
    def test_hourly_buckets_count_observations_and_derive_the_outage(self, db: Session) -> None:
        outage_sequence(db)
        result = read.history(
            db,
            day_range(T0 - timedelta(hours=1), T0 + timedelta(hours=23)),
            pair=None,
            freshness_seconds=900,
        )

        assert result.bucket == "hour"
        assert len(result.series) == 24
        busy = next(bucket for bucket in result.series if bucket.start == T0)
        assert busy.observations == 20
        assert (busy.down, busy.lines_down, busy.outage_starts) == (2, 1, 1)
        assert sum(bucket.observations for bucket in result.series) == 20

        [outage] = result.outages
        assert outage.line == "D-1"
        assert outage.pair_id == NS
        assert (outage.start_confirmed, outage.recovery_confirmed) == (True, True)
        assert (outage.duration_seconds_at_least, outage.duration_seconds_at_most) == (300, 900)

    def test_a_range_of_up_to_three_hours_is_read_in_five_minute_buckets(self, db: Session) -> None:
        """ "The last hour" as one or two hourly bars said nothing.

        The source is read every five minutes, so five minutes is the finest
        bucket that can hold an observation. The totals are the hourly ones - the
        same observations, filed more finely - and an outage start is counted once.
        """
        outage_sequence(db)
        result = read.history(
            db,
            day_range(T0 - timedelta(minutes=30), T0 + timedelta(minutes=30)),
            pair=None,
            freshness_seconds=900,
        )

        assert result.bucket == "five_minutes"
        assert len(result.series) == 12
        assert sum(bucket.observations for bucket in result.series) == 20
        assert sum(bucket.outage_starts for bucket in result.series) == 1
        # Aligned to the clock, so a bucket is the same five minutes in every zone.
        assert all(
            bucket.start.timestamp() % 300 == 0
            for bucket in result.series
            if bucket.start > result.range.start_utc
        )
        assert all((bucket.end - bucket.start) <= timedelta(minutes=5) for bucket in result.series)
        # The buckets tile the range: each begins where the one before it ended.
        assert [b.end for b in result.series[:-1]] == [b.start for b in result.series[1:]]
        assert result.series[0].start == result.range.start_utc
        assert result.series[-1].end == result.range.end_utc

    def test_a_range_of_up_to_twelve_hours_is_read_in_quarter_hour_buckets(
        self, db: Session
    ) -> None:
        outage_sequence(db)
        result = read.history(
            db,
            day_range(T0 - timedelta(hours=1), T0 + timedelta(hours=5)),
            pair=None,
            freshness_seconds=900,
        )

        assert result.bucket == "fifteen_minutes"
        assert len(result.series) == 24
        assert sum(bucket.observations for bucket in result.series) == 20
        assert sum(bucket.outage_starts for bucket in result.series) == 1
        busy = [bucket for bucket in result.series if bucket.observations]
        assert all(bucket.start.timestamp() % 900 == 0 for bucket in busy)

    @pytest.mark.parametrize(
        ("span", "bucket"),
        [
            (timedelta(minutes=1), "five_minutes"),
            (timedelta(hours=3), "five_minutes"),
            (timedelta(hours=3, minutes=1), "fifteen_minutes"),
            (timedelta(hours=12), "fifteen_minutes"),
            (timedelta(hours=12, minutes=1), "hour"),
            (timedelta(days=3), "hour"),
            (timedelta(days=3, hours=1), "day"),
        ],
    )
    def test_where_each_bucket_size_stops(self, db: Session, span: timedelta, bucket: str) -> None:
        # Elapsed time for the three finer sizes, local days for the hourly one.
        start = datetime(2026, 7, 1, 6, tzinfo=ZoneInfo(ZONE))
        result = read.history(db, day_range(start, start + span), pair=None, freshness_seconds=900)

        assert result.bucket == bucket

    def test_a_range_that_starts_mid_bucket_keeps_the_bucket_grid(self, db: Session) -> None:
        outage_sequence(db)
        start = T0 + timedelta(minutes=2)
        result = read.history(
            db, day_range(start, start + timedelta(minutes=20)), pair=None, freshness_seconds=900
        )

        # The first bucket is the one the range starts in, clipped to the range;
        # every later one starts on the five-minute grid.
        assert result.series[0].start == start
        assert result.series[0].end == T0 + timedelta(minutes=5)
        assert all(bucket.start.timestamp() % 300 == 0 for bucket in result.series[1:])

    def test_the_range_is_half_open(self, db: Session) -> None:
        outage_sequence(db)
        before = read.history(
            db, day_range(T0, T0 + timedelta(minutes=15)), pair=None, freshness_seconds=900
        )
        assert sum(bucket.observations for bucket in before.series) == 15

    def test_daily_buckets_are_local_days_across_the_clock_change(self, db: Session) -> None:
        zone = ZoneInfo(ZONE)
        # Local 25 October 00:30 is 24 October 21:30 UTC: a UTC-day bucket
        # would file it under the wrong date.
        sample = datetime(2026, 10, 25, 0, 30, tzinfo=zone).astimezone(UTC)
        publish_rows(db, sparse_rows(), sample)
        result = read.history(
            db,
            day_range(datetime(2026, 10, 24, tzinfo=zone), datetime(2026, 10, 27, 12, tzinfo=zone)),
            pair=None,
            freshness_seconds=900,
        )

        assert result.bucket == "day"
        lengths = [(b.end - b.start).total_seconds() / 3600 for b in result.series]
        assert lengths[:3] == [24, 25, 24]
        assert result.series[1].observations == 5
        assert result.series[0].observations == 0

    def test_a_pair_scope_counts_only_that_pair(self, db: Session) -> None:
        outage_sequence(db)
        result = read.history(
            db, day_range(T0, T0 + timedelta(hours=1)), pair=NE, freshness_seconds=900
        )
        assert sum(bucket.observations for bucket in result.series) == 4
        assert result.outages == []

    def test_a_decommissioned_line_is_still_history(self, db: Session) -> None:
        publish_rows(db, sparse_rows(), T0)
        without = [r for r in sparse_rows() if r["line"] != "D-3"]
        for minute in (5, 10, 15):
            publish_rows(db, without, T0 + timedelta(minutes=minute))
        result = read.history(
            db, day_range(T0, T0 + timedelta(hours=1)), pair=NE, freshness_seconds=900
        )
        assert sum(bucket.observations for bucket in result.series) == 1

    def test_the_range_is_bounded(self, db: Session) -> None:
        with pytest.raises(read.HistoryRangeTooLong):
            read.history(
                db, day_range(T0, T0 + timedelta(days=94)), pair=None, freshness_seconds=900
            )

    def test_no_metric_is_claimed(self, db: Session) -> None:
        result = read.history(
            db, day_range(T0, T0 + timedelta(hours=1)), pair=None, freshness_seconds=900
        )
        assert result.available_metrics == []
        assert set(result.unavailable_metrics) == set(contract.METRIC_KEYS)

    def test_an_outage_that_began_before_the_range_and_ended_inside_it(self, db: Session) -> None:
        """CV-19-005: the window starting mid-outage must not erase it."""
        publish_rows(db, sparse_rows(down={"D-1"}), T0)
        publish_rows(db, sparse_rows(), T0 + timedelta(minutes=10))
        result = read.history(
            db,
            day_range(T0 + timedelta(minutes=5), T0 + timedelta(minutes=15)),
            pair=None,
            freshness_seconds=900,
        )

        [outage] = result.outages
        assert outage.line == "D-1"
        assert outage.started_before_range and outage.started_at is None
        assert outage.recovery_confirmed
        assert outage.recovered_at == T0 + timedelta(minutes=10)
        # It started before the range, so no bucket in the range counts a start.
        assert sum(bucket.outage_starts for bucket in result.series) == 0

    def test_a_down_line_with_no_sample_inside_the_range_still_had_an_outage(
        self, db: Session
    ) -> None:
        publish_rows(db, sparse_rows(down={"D-1"}), T0)
        result = read.history(
            db,
            day_range(T0 + timedelta(minutes=5), T0 + timedelta(minutes=10)),
            pair=None,
            freshness_seconds=900,
        )
        assert [(o.line, o.started_before_range) for o in result.outages] == [("D-1", True)]


def alternate(db: Session, line: str, samples: int, *, start: datetime, step_minutes: int) -> None:
    """``samples`` observations of one line, UP and DOWN in turn, starting UP."""
    link_id = db.scalars(select(DciLink.id).where(DciLink.display_name == line)).one()
    db.execute(
        text(
            """
            INSERT INTO dci_observations (dci_link_id, observed_at, status, source_name, metadata)
            SELECT :link, :start + i * make_interval(mins => :step),
                   CASE WHEN i % 2 = 0 THEN 'up' ELSE 'down' END, 'grafana', '{}'::jsonb
            FROM generate_series(0, :last) AS i
            """
        ),
        {"link": link_id, "start": start, "step": step_minutes, "last": samples - 1},
    )


class TestTotalsDoNotDependOnCaps:
    """CV-19-006: capping the outage list must not shrink the chart."""

    def test_more_outages_than_the_list_carries(self, db: Session) -> None:
        publish_rows(db, sparse_rows(), T0)
        start = T0 + timedelta(hours=1)
        alternate(db, "D-1", 1002, start=start, step_minutes=5)
        result = read.history(
            db,
            day_range(start, start + timedelta(minutes=5 * 1002)),
            pair=None,
            freshness_seconds=900,
        )

        assert sum(bucket.outage_starts for bucket in result.series) == 501
        assert len(result.outages) == read.MAX_OUTAGES == 500
        assert result.outages_truncated

    def test_more_history_than_one_request_reads(
        self, db: Session, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setattr(read, "MAX_EVENTS", 50)
        publish_rows(db, sparse_rows(), T0)
        start = T0 + timedelta(hours=1)
        alternate(db, "D-1", 200, start=start, step_minutes=5)
        result = read.history(
            db,
            day_range(start, start + timedelta(minutes=5 * 200)),
            pair=None,
            freshness_seconds=900,
        )

        assert sum(bucket.outage_starts for bucket in result.series) == 100
        assert result.outages_truncated
        # The partly-read line contributes no outage objects at all rather than
        # outages derived from half its history.
        assert result.outages == []


def publish(db: Session, rows: list[dict[str, object]], when: datetime) -> None:
    """Publish with all four sites declared, as the source's site variable does.

    These pairs touch two sites, and the ingest rejects an inventory that defines
    fewer than the four it expects - the same rule that makes `sparse_rows` carry
    every site name.
    """
    publish_rows(db, rows, when, site_values=SITES)


def redundant_rows(*, down: set[str] | None = None) -> list[dict[str, object]]:
    """One pair with three DATA lines and two OOB lines: enough to count what is left."""
    down = down or set()

    def status(line: str) -> str:
        return "down" if line in down else "up"

    rows: list[dict[str, object]] = []
    for line in ("D-1", "D-2", "D-3"):
        rows += both_ways(NORTH, SOUTH, line, "data", status(line))
    for line in ("O-1", "O-2"):
        rows += both_ways(NORTH, SOUTH, line, "OOB", status(line))
    return rows


class TestRedundancy:
    """Lines rarely fail, so how bad a failure is depends on how many are left."""

    def pair(self, db: Session, *, down: set[str]) -> read.PairSummary:
        publish(db, redundant_rows(down=down), T0)
        return pairs_by_id(topology(db, T0 + timedelta(minutes=1)))[NS]

    def test_nothing_down_is_healthy(self, db: Session) -> None:
        assert self.pair(db, down=set()).state == "HEALTHY"

    def test_one_of_three_down_leaves_redundancy(self, db: Session) -> None:
        pair = self.pair(db, down={"D-1"})

        assert (pair.state, pair.reason) == ("PARTIAL", contract.REASON_FAMILY_PARTIAL)
        assert pair.families["DATA"].state == contract.FAMILY_PARTIAL
        assert (pair.families["DATA"].up, pair.families["DATA"].down) == (2, 1)

    def test_two_of_three_down_leaves_one_line_and_is_at_risk(self, db: Session) -> None:
        pair = self.pair(db, down={"D-1", "D-2"})

        assert (pair.state, pair.reason) == ("AT_RISK", contract.REASON_DATA_FAMILY_LAST_LINE)
        assert pair.families["DATA"].state == contract.FAMILY_AT_RISK
        assert pair.families["OOB"].state == contract.FAMILY_UP

    def test_the_last_line_of_the_other_family_is_at_risk_too(self, db: Session) -> None:
        pair = self.pair(db, down={"O-1"})

        assert (pair.state, pair.reason) == ("AT_RISK", contract.REASON_OOB_FAMILY_LAST_LINE)

    def test_both_families_on_their_last_line(self, db: Session) -> None:
        pair = self.pair(db, down={"D-1", "D-2", "O-1"})

        assert (pair.state, pair.reason) == ("AT_RISK", contract.REASON_ALL_FAMILIES_LAST_LINE)

    def test_every_line_of_a_family_down_is_an_outage(self, db: Session) -> None:
        pair = self.pair(db, down={"D-1", "D-2", "D-3"})

        assert (pair.state, pair.reason) == ("CRITICAL", contract.REASON_DATA_FAMILY_DOWN)

    def test_an_outage_outranks_a_last_line_elsewhere(self, db: Session) -> None:
        # DATA is gone entirely; OOB is down to its last line.
        pair = self.pair(db, down={"D-1", "D-2", "D-3", "O-1"})

        assert (pair.state, pair.reason) == ("CRITICAL", contract.REASON_DATA_FAMILY_DOWN)

    def test_the_counts_say_how_many_are_left(self, db: Session) -> None:
        """What the page shows on a tile: lines up out of lines in the family."""
        pair = self.pair(db, down={"D-1", "D-2"})

        assert [(f, s.up, s.line_count) for f, s in sorted(pair.families.items())] == [
            ("DATA", 1, 3),
            ("OOB", 2, 2),
        ]

    def test_a_stale_projection_is_unknown_not_at_risk(self, db: Session) -> None:
        """No redundancy is claimed from readings nobody can vouch for any more."""
        publish(db, redundant_rows(down={"D-1", "D-2"}), T0)
        pair = pairs_by_id(topology(db, T0 + timedelta(seconds=901)))[NS]

        assert pair.state == "UNKNOWN"
        assert pair.down_lines == ()


class TestDownLines:
    """A line that fell shows when - and nothing of the flapping before that."""

    def down(self, db: Session, now: datetime) -> tuple[read.DownLine, ...]:
        return pairs_by_id(topology(db, now))[NS].down_lines

    def test_a_line_that_is_up_is_not_listed(self, db: Session) -> None:
        publish(db, redundant_rows(), T0)

        assert self.down(db, T0 + timedelta(minutes=1)) == ()

    def test_a_down_line_says_when_it_fell(self, db: Session) -> None:
        publish(db, redundant_rows(), T0)
        publish(db, redundant_rows(down={"D-1"}), T0 + timedelta(minutes=5))
        publish(db, redundant_rows(down={"D-1"}), T0 + timedelta(minutes=10))

        [line] = self.down(db, T0 + timedelta(minutes=11))

        assert (line.display_name, line.family) == ("D-1", "DATA")
        # The first DOWN report of the current run - not the latest one.
        assert line.since == T0 + timedelta(minutes=5)
        # An earlier report had it up, so the fall was observed.
        assert line.since_confirmed is True

    def test_a_line_that_flaps_shows_only_its_last_fall(self, db: Session) -> None:
        for minute, down in ((0, set()), (5, {"D-1"}), (10, set()), (15, {"D-1"}), (20, {"D-1"})):
            publish(db, redundant_rows(down=down), T0 + timedelta(minutes=minute))

        [line] = self.down(db, T0 + timedelta(minutes=21))

        # Not minute 5: that fall ended at minute 10, and is history.
        assert line.since == T0 + timedelta(minutes=15)
        assert line.since_confirmed is True

    def test_a_line_first_seen_down_is_not_a_confirmed_fall(self, db: Session) -> None:
        publish(db, redundant_rows(down={"D-1"}), T0)

        [line] = self.down(db, T0 + timedelta(minutes=1))

        assert line.since == T0
        # Nobody saw it up, so this is when it was first *seen* down - no more.
        assert line.since_confirmed is False

    def test_lines_come_data_first_then_by_name(self, db: Session) -> None:
        publish(db, redundant_rows(down={"O-1", "D-2", "D-1"}), T0)

        lines = self.down(db, T0 + timedelta(minutes=1))

        assert [(line.family, line.display_name) for line in lines] == [
            ("DATA", "D-1"),
            ("DATA", "D-2"),
            ("OOB", "O-1"),
        ]

    def test_the_list_and_the_family_counts_agree(self, db: Session) -> None:
        publish(db, redundant_rows(down={"D-1", "O-2"}), T0)
        pair = pairs_by_id(topology(db, T0 + timedelta(minutes=1)))[NS]

        for family in ("DATA", "OOB"):
            listed = [line for line in pair.down_lines if line.family == family]
            assert len(listed) == pair.families[family].down

    def test_a_recovered_line_leaves_the_list(self, db: Session) -> None:
        publish(db, redundant_rows(down={"D-1"}), T0)
        publish(db, redundant_rows(), T0 + timedelta(minutes=5))

        assert self.down(db, T0 + timedelta(minutes=6)) == ()

    def test_pair_detail_carries_the_same_list(self, db: Session) -> None:
        publish(db, redundant_rows(), T0)
        publish(db, redundant_rows(down={"D-3"}), T0 + timedelta(minutes=5))
        now = T0 + timedelta(minutes=6)

        detail = read.pair_detail(
            db, NS, now=now, freshness_seconds=900, expected_site_count=4, configured=True
        )

        assert detail.pair.down_lines == self.down(db, now)

    def test_a_line_that_never_fell_costs_no_lookup(self, db: Session) -> None:
        """The lookup asks only about lines that are down now. With none, it is
        never issued - the topology of a healthy network pays nothing for this."""
        publish(db, redundant_rows(), T0)

        assert read._down_runs(db, []) == {}


class TestMissingFromInventory:
    """CV-19-001: kept through the grace period, but not vouched for."""

    def line(self, db: Session, name: str, now: datetime) -> read.LineDetail:
        link = db.scalars(select(DciLink).where(DciLink.display_name == name)).one()
        site_keys = {site.id: site.site_key for site in db.scalars(select(DciSite))}
        pair = identity.pair_id(site_keys[link.site_a_id], site_keys[link.site_b_id])
        detail = read.pair_detail(
            db, pair, now=now, freshness_seconds=900, expected_site_count=4, configured=True
        )
        return next(line for line in detail.lines if line.display_name == name)

    def test_a_missing_up_line_is_unknown_and_its_pair_is_not_healthy(self, db: Session) -> None:
        publish_rows(db, sparse_rows(), T0)
        without = [r for r in sparse_rows() if r["line"] != "D-2"]

        for minute in (5, 10):
            publish_rows(db, without, T0 + timedelta(minutes=minute))
            now = T0 + timedelta(minutes=minute + 1)
            d2 = self.line(db, "D-2", now)
            assert (d2.state, d2.unknown_reason, d2.reported_state) == (
                "UNKNOWN",
                contract.UNKNOWN_MISSING,
                "UP",
            )
            pair = pairs_by_id(topology(db, now))[NS]
            assert (pair.state, pair.reason) == ("UNKNOWN", contract.REASON_FAMILY_UNRESOLVED)

        # The third absence deactivates it; the pair is judged on what remains.
        publish_rows(db, without, T0 + timedelta(minutes=15))
        pair = pairs_by_id(topology(db, T0 + timedelta(minutes=16)))[NS]
        assert (pair.state, pair.line_count) == ("HEALTHY", 2)

    def test_a_missing_down_line_is_not_still_down(self, db: Session) -> None:
        # D-3 is east's only line; the site variable keeps east in the
        # inventory when the line goes missing.
        publish_rows(db, sparse_rows(down={"D-3"}), T0, site_values=SITES)
        assert pairs_by_id(topology(db, T0 + timedelta(minutes=1)))[NE].state == "CRITICAL"

        without = [r for r in sparse_rows() if r["line"] != "D-3"]
        assert (
            publish_rows(db, without, T0 + timedelta(minutes=5), site_values=SITES).outcome
            == "published"
        )
        pair = pairs_by_id(topology(db, T0 + timedelta(minutes=6)))[NE]
        assert pair.state == "UNKNOWN"

    def test_a_failed_poll_does_not_make_a_missing_line_current(self, db: Session) -> None:
        publish_rows(db, sparse_rows(), T0)
        publish_rows(
            db, [r for r in sparse_rows() if r["line"] != "D-2"], T0 + timedelta(minutes=5)
        )
        rejected = publish_rows(db, [], T0 + timedelta(minutes=10))
        assert rejected.outcome == "rejected"

        d2 = self.line(db, "D-2", T0 + timedelta(minutes=11))
        assert (d2.state, d2.unknown_reason) == ("UNKNOWN", contract.UNKNOWN_MISSING)

    def test_a_line_that_returns_is_current_again(self, db: Session) -> None:
        publish_rows(db, sparse_rows(), T0)
        publish_rows(
            db, [r for r in sparse_rows() if r["line"] != "D-2"], T0 + timedelta(minutes=5)
        )
        publish_rows(db, sparse_rows(), T0 + timedelta(minutes=10))

        now = T0 + timedelta(minutes=11)
        assert self.line(db, "D-2", now).state == "UP"
        assert pairs_by_id(topology(db, now))[NS].state == "HEALTHY"


# --- the HTTP contract ------------------------------------------------------------


@pytest.fixture
def api(app: FastAPI, db: Session) -> Iterator[TestClient]:
    # The test transaction is already one snapshot; the real dependency's
    # isolation is exercised against committed data in test_dci_committed.py.
    app.dependency_overrides[get_snapshot_db] = lambda: db
    app.dependency_overrides[get_settings] = lambda: Settings(
        grafana_url="https://grafana.example.test",
        grafana_service_account_token=TOKEN,
        grafana_dci_dashboard_uid="dci-dash",
        grafana_dci_panel_ids="7",
    )
    with TestClient(app) as client:
        yield client
    app.dependency_overrides.clear()


class TestApi:
    def test_topology(self, api: TestClient, db: Session) -> None:
        publish_rows(db, sparse_rows(down={"D-3"}), datetime.now(UTC) - timedelta(minutes=1))
        response = api.get("/api/dci/topology")
        body = response.json()

        assert response.status_code == 200
        assert body["source"]["configured"] is True
        assert body["source"]["is_stale"] is False
        assert {pair["id"] for pair in body["pairs"]} == {NS, NE, SW}
        critical = next(pair for pair in body["pairs"] if pair["id"] == NE)
        assert critical["state"] == "CRITICAL"
        # The line that fell is named, with when - the one thing the page keeps of it.
        assert [line["display_name"] for line in critical["down_lines"]] == ["D-3"]
        assert set(critical["down_lines"][0]) == {
            "key",
            "display_name",
            "family",
            "since",
            "since_confirmed",
        }
        assert critical["throughput"] is None and critical["latency"] is None
        assert body["available_metrics"] == []
        assert TOKEN not in response.text

    def test_pair_detail(self, api: TestClient, db: Session) -> None:
        publish_rows(db, sparse_rows(), datetime.now(UTC) - timedelta(minutes=1))
        body = api.get(f"/api/dci/pairs/{NS}").json()

        assert body["pair"]["line_count"] == len(body["lines"]) == 3
        assert {line["family"] for line in body["lines"]} == {"DATA", "OOB"}
        assert all(line["latency"] is None for line in body["lines"])

    @pytest.mark.parametrize("pair", ["not-a-pair", "0" * 16])
    def test_an_unknown_or_malformed_pair_is_404(self, api: TestClient, pair: str) -> None:
        assert api.get(f"/api/dci/pairs/{pair}").status_code == 404

    def test_history_on_the_shared_range_contract(self, api: TestClient, db: Session) -> None:
        outage_sequence(db)
        response = api.get(
            "/api/dci/history",
            params={
                "from": (T0 - timedelta(hours=1)).isoformat(),
                "to": (T0 + timedelta(hours=1)).isoformat(),
                "timezone": ZONE,
                "pair": NS,
            },
        )
        body = response.json()

        assert response.status_code == 200
        # Two hours: five-minute buckets, which a client has to be able to name.
        assert body["bucket"] == "five_minutes"
        assert body["pair_id"] == NS
        assert len(body["outages"]) == 1

    @pytest.mark.parametrize(
        ("start", "end"),
        [(T0, T0 + timedelta(days=100)), (T0 + timedelta(hours=1), T0)],
    )
    def test_history_rejects_an_unbounded_or_reversed_range(
        self, api: TestClient, start: datetime, end: datetime
    ) -> None:
        response = api.get(
            "/api/dci/history",
            params={"from": start.isoformat(), "to": end.isoformat(), "timezone": ZONE},
        )
        assert response.status_code == 422
