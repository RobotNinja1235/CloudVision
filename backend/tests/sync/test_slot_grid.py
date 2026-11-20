"""The hourly grid: which slot a moment is in, and when the next one starts.

A slot is ``[anchor + k * interval, anchor + (k + 1) * interval)`` in UTC. Pure arithmetic - the
durable part (the anchor row, the claims) is in ``tests/schema/test_slot_budget.py``.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta, timezone

import pytest
from apscheduler.triggers.interval import IntervalTrigger

from app.core.config import Settings
from app.jobs import cloudvision_scheduler as scheduler_job
from app.jobs.domains.base import (
    DOMAIN_ACTIVITY_CHILDREN,
    DOMAIN_GRAFANA,
    DOMAIN_RECORD_FACTS,
    DOMAIN_SERVICENOW,
    DOMAIN_WHATSAPP,
)
from app.services.sync.slots import Slot, next_slot_start, slot_of

ANCHOR = datetime(2026, 10, 15, 8, 17, 42, tzinfo=UTC)
HOUR = timedelta(hours=1)
DATABASE = "postgresql+psycopg://u:p@127.0.0.1:5432/db"


class TestTheSlotOfAMoment:
    def test_a_moment_is_in_the_slot_that_starts_at_or_before_it(self) -> None:
        slot = slot_of(ANCHOR + timedelta(minutes=25), ANCHOR, HOUR)

        assert slot == Slot(start=ANCHOR, end=ANCHOR + HOUR)

    def test_the_anchor_itself_starts_its_slot_and_the_next_grid_point_starts_the_next(
        self,
    ) -> None:
        assert slot_of(ANCHOR, ANCHOR, HOUR).start == ANCHOR
        assert slot_of(ANCHOR + HOUR, ANCHOR, HOUR).start == ANCHOR + HOUR
        assert slot_of(ANCHOR + HOUR - timedelta(microseconds=1), ANCHOR, HOUR).start == ANCHOR

    def test_the_grid_extends_before_the_anchor(self) -> None:
        slot = slot_of(ANCHOR - timedelta(minutes=10), ANCHOR, HOUR)

        assert slot.start == ANCHOR - HOUR and slot.end == ANCHOR

    def test_a_long_gap_lands_on_the_grid_not_on_the_moment(self) -> None:
        moment = ANCHOR + timedelta(days=40, minutes=33)

        slot = slot_of(moment, ANCHOR, HOUR)

        assert (slot.start - ANCHOR) % HOUR == timedelta(0)
        assert slot.start <= moment < slot.end

    def test_a_slot_does_not_depend_on_the_zone_the_moment_is_written_in(self) -> None:
        moment = ANCHOR + timedelta(minutes=25)
        jerusalem = moment.astimezone(timezone(timedelta(hours=3)))

        assert slot_of(jerusalem, ANCHOR, HOUR) == slot_of(moment, ANCHOR, HOUR)

    def test_summer_and_winter_time_do_not_move_the_grid(self) -> None:
        """The grid is UTC: a clock change in Israel is not a slot that is skipped or repeated."""
        before = datetime(2026, 10, 24, 22, 30, tzinfo=UTC)
        after = before + timedelta(hours=2)

        assert slot_of(after, ANCHOR, HOUR).start - slot_of(before, ANCHOR, HOUR).start == 2 * HOUR

    def test_a_slot_contains_its_start_and_not_its_end(self) -> None:
        slot = slot_of(ANCHOR, ANCHOR, HOUR)

        assert ANCHOR in slot and slot.end not in slot and ANCHOR - timedelta(seconds=1) not in slot

    def test_any_positive_interval_works(self) -> None:
        interval = timedelta(minutes=45)

        slot = slot_of(ANCHOR + timedelta(minutes=100), ANCHOR, interval)

        assert slot.start == ANCHOR + timedelta(minutes=90) and slot.end - slot.start == interval

    def test_a_time_without_a_zone_is_refused(self) -> None:
        with pytest.raises(ValueError, match="timezone-aware"):
            slot_of(datetime(2026, 10, 15, 9, 0), ANCHOR, HOUR)
        with pytest.raises(ValueError, match="timezone-aware"):
            slot_of(ANCHOR, datetime(2026, 10, 15, 8, 0), HOUR)

    def test_a_non_positive_interval_is_refused(self) -> None:
        for interval in (timedelta(0), timedelta(minutes=-5)):
            with pytest.raises(ValueError, match="positive"):
                slot_of(ANCHOR, ANCHOR, interval)


class TestTheNextSlot:
    def test_it_is_the_first_grid_point_strictly_after_the_moment(self) -> None:
        assert next_slot_start(ANCHOR + timedelta(minutes=25), ANCHOR, HOUR) == ANCHOR + HOUR
        assert next_slot_start(ANCHOR, ANCHOR, HOUR) == ANCHOR + HOUR
        assert next_slot_start(ANCHOR + HOUR, ANCHOR, HOUR) == ANCHOR + 2 * HOUR

    def test_a_restart_does_not_shift_the_next_round(self) -> None:
        """Whenever inside the hour the process starts, the next round is the same instant."""
        starts = [ANCHOR + timedelta(minutes=minute) for minute in (1, 17, 41, 59)]

        assert {next_slot_start(moment, ANCHOR, HOUR) for moment in starts} == {ANCHOR + HOUR}


class TestTheSchedulerFiresOnTheGrid:
    def settings(self, minutes: int = 60) -> Settings:
        return Settings(database_url=DATABASE, servicenow_sync_interval_minutes=minutes)

    def start_of(self, trigger: IntervalTrigger) -> datetime:
        return trigger.start_date

    @pytest.mark.parametrize(
        "domain", [DOMAIN_SERVICENOW, DOMAIN_ACTIVITY_CHILDREN, DOMAIN_RECORD_FACTS]
    )
    def test_every_servicenow_reader_starts_on_the_grid_plus_its_own_head_start(
        self, domain: str
    ) -> None:
        before = datetime.now(UTC)
        trigger = scheduler_job._interval_trigger(self.settings(), domain, ANCHOR)
        after = datetime.now(UTC)

        offset = scheduler_job.start_offset(domain)
        start = self.start_of(trigger) - offset
        assert (start - ANCHOR) % HOUR == timedelta(0)
        assert before < start <= after + HOUR
        assert trigger.interval == HOUR

    def test_the_mirror_fires_on_the_grid_itself_and_the_others_a_head_start_behind(self) -> None:
        mirror = scheduler_job.start_offset(DOMAIN_SERVICENOW)
        children = scheduler_job.start_offset(DOMAIN_ACTIVITY_CHILDREN)
        facts = scheduler_job.start_offset(DOMAIN_RECORD_FACTS)

        assert mirror == timedelta(0)
        assert children > mirror and facts > children
        # All inside the same slot: the offsets are seconds, not a second cycle.
        assert facts < timedelta(minutes=10)

    def test_two_processes_with_the_same_anchor_agree_on_the_first_fire_time(self) -> None:
        first = scheduler_job._interval_trigger(self.settings(), DOMAIN_SERVICENOW, ANCHOR)
        second = scheduler_job._interval_trigger(self.settings(), DOMAIN_SERVICENOW, ANCHOR)

        assert self.start_of(first) == self.start_of(second)

    def test_without_an_anchor_the_trigger_keeps_its_old_behaviour(self) -> None:
        before = datetime.now(UTC)

        trigger = scheduler_job._interval_trigger(self.settings(), DOMAIN_RECORD_FACTS, None)

        offset = scheduler_job.start_offset(DOMAIN_RECORD_FACTS)
        assert trigger.start_date >= before + HOUR + offset

    @pytest.mark.parametrize("domain", [DOMAIN_WHATSAPP, DOMAIN_GRAFANA])
    def test_a_domain_that_does_not_read_servicenow_is_not_put_on_its_grid(
        self, domain: str
    ) -> None:
        trigger = scheduler_job._interval_trigger(self.settings(), domain, ANCHOR)

        interval = timedelta(minutes=scheduler_job.interval_minutes(self.settings(), domain))
        # The default: one interval from now, whatever the anchor says.
        drift = trigger.start_date - (datetime.now(UTC) + interval)
        assert abs(drift) < timedelta(seconds=5)

    def test_the_interval_follows_the_one_setting(self) -> None:
        trigger = scheduler_job._interval_trigger(self.settings(45), DOMAIN_SERVICENOW, ANCHOR)

        assert trigger.interval == timedelta(minutes=45)
        assert (self.start_of(trigger) - ANCHOR) % timedelta(minutes=45) == timedelta(0)
