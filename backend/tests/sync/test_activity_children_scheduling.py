"""When the activity children jobs run, and what the nightly one must never do.

Nothing here starts a scheduler or contacts anything: jobs are registered against a
scheduler that is never started and then inspected, as in ``test_scheduler.py``.

What matters about the nightly comparison is a property of its *schedule*:

* it is 03:00 on the clock in Israel - ``Asia/Jerusalem`` - and not "every 24 hours
  from whenever the process started", not the host's own zone, and not the zone of a
  browser; so it follows summer and winter time;
* a start-up in the middle of the day does not make it due - the catch-up that runs
  every other job once at start leaves it out;
* one that was missed by more than the grace is skipped rather than run late.
"""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any
from zoneinfo import ZoneInfo

from apscheduler.schedulers.background import BackgroundScheduler
from apscheduler.triggers.cron import CronTrigger
from apscheduler.triggers.interval import IntervalTrigger

from app.core.config import Settings
from app.jobs import cloudvision_scheduler as scheduler_job
from app.jobs.domains.activity_children_job import (
    ActivityChildrenDomainJob,
    ActivityChildrenReconcileJob,
)
from app.jobs.domains.base import (
    DOMAIN_ACTIVITY_CHILDREN,
    DOMAIN_ACTIVITY_CHILDREN_RECONCILE,
    STATUS_FAILED,
    STATUS_OK,
    STATUS_SKIPPED,
)
from app.services.activity_children import service as children

JERUSALEM = ZoneInfo("Asia/Jerusalem")


class FakeChildren:
    def __init__(self, cycle: Any = None, reconcile: Any = None) -> None:
        self.cycle = cycle or children.CycleResult(status="succeeded", run_id=1)
        self.reconcile = reconcile or children.ReconcileResult(
            status="succeeded", run_id=2, local_date="2026-10-06"
        )
        self.calls: list[str] = []

    def run_cycle(self, *, trigger: str) -> Any:
        self.calls.append(f"cycle:{trigger}")
        if isinstance(self.cycle, Exception):
            raise self.cycle
        return self.cycle

    def run_reconcile(self, *, trigger: str) -> Any:
        self.calls.append(f"reconcile:{trigger}")
        if isinstance(self.reconcile, Exception):
            raise self.reconcile
        return self.reconcile


def registered() -> BackgroundScheduler:
    service = FakeChildren()
    jobs = [ActivityChildrenDomainJob(service), ActivityChildrenReconcileJob(service)]  # type: ignore[arg-type]
    scheduler = BackgroundScheduler(timezone="UTC")
    scheduler_job.build_scheduler(jobs, Settings(servicenow_url=None), scheduler=scheduler)
    return scheduler


class TestTheSchedule:
    def test_the_cycle_is_an_interval_job_on_the_servicenow_cadence(self) -> None:
        job = registered().get_job(scheduler_job.JOB_IDS[DOMAIN_ACTIVITY_CHILDREN])

        assert isinstance(job.trigger, IntervalTrigger)
        assert job.trigger.interval.total_seconds() == 3600
        assert job.max_instances == 1 and job.coalesce is True

    def test_the_nightly_comparison_is_a_cron_job_at_three_in_israel(self) -> None:
        job = registered().get_job(scheduler_job.JOB_IDS[DOMAIN_ACTIVITY_CHILDREN_RECONCILE])

        assert isinstance(job.trigger, CronTrigger)
        assert str(job.trigger.timezone) == "Asia/Jerusalem"
        fields = {field.name: str(field) for field in job.trigger.fields}
        assert (fields["hour"], fields["minute"]) == ("3", "0")
        assert job.max_instances == 1 and job.coalesce is True

    def test_it_fires_at_three_on_the_wall_clock_in_summer_and_in_winter(self) -> None:
        job = registered().get_job(scheduler_job.JOB_IDS[DOMAIN_ACTIVITY_CHILDREN_RECONCILE])
        trigger: CronTrigger = job.trigger

        summer = trigger.get_next_fire_time(None, datetime(2026, 10, 1, 12, 0, tzinfo=UTC))
        winter = trigger.get_next_fire_time(None, datetime(2026, 12, 1, 12, 0, tzinfo=UTC))

        assert summer is not None and winter is not None
        # 03:00 in Israel is 00:00 UTC in summer time and 01:00 UTC in winter time.
        assert summer.astimezone(JERUSALEM).hour == 3
        assert winter.astimezone(JERUSALEM).hour == 3
        assert summer.astimezone(UTC).hour == 0
        assert winter.astimezone(UTC).hour == 1

    def test_the_night_the_clocks_go_back_is_still_three_in_the_morning(self) -> None:
        trigger: CronTrigger = (
            registered().get_job(scheduler_job.JOB_IDS[DOMAIN_ACTIVITY_CHILDREN_RECONCILE]).trigger
        )

        after = trigger.get_next_fire_time(None, datetime(2026, 10, 24, 12, 0, tzinfo=UTC))

        # 25 October 2026: clocks go back at 01:00 UTC. Three o'clock is still three.
        assert after is not None
        assert after.astimezone(JERUSALEM).date().isoformat() == "2026-10-25"
        assert after.astimezone(JERUSALEM).hour == 3

    def test_a_missed_night_is_skipped_when_it_is_late_by_more_than_the_grace(self) -> None:
        job = registered().get_job(scheduler_job.JOB_IDS[DOMAIN_ACTIVITY_CHILDREN_RECONCILE])

        assert job.misfire_grace_time == scheduler_job.NIGHTLY_MISFIRE_GRACE_SECONDS
        assert 0 < job.misfire_grace_time <= 3 * 3600


class TestThereIsOneWorkflow:
    """The files' bytes ride on the two jobs above; nothing else polls ServiceNow."""

    def test_the_only_jobs_of_this_domain_are_the_cycle_and_the_nightly_comparison(self) -> None:
        scheduler = registered()

        ids = sorted(job.id for job in scheduler.get_jobs())

        assert ids == sorted(
            [
                scheduler_job.JOB_IDS[DOMAIN_ACTIVITY_CHILDREN],
                scheduler_job.JOB_IDS[DOMAIN_ACTIVITY_CHILDREN_RECONCILE],
            ]
        )
        # No attachment poller, no per-minute check, no backfill job.
        assert not [i for i in ids if "attach" in i or "file" in i or "backfill" in i]

    def test_no_job_of_the_scheduler_runs_more_often_than_the_servicenow_cadence(self) -> None:
        scheduler = registered()

        for job in scheduler.get_jobs():
            if isinstance(job.trigger, IntervalTrigger):
                assert job.trigger.interval.total_seconds() >= 600

    def test_the_cycle_job_reports_what_the_files_did(self) -> None:
        from app.services.activity_children.content import ContentOutcome

        files_done = ContentOutcome(downloaded_new=2, downloaded_updated=1, bytes_downloaded=900)
        service = FakeChildren(
            cycle=children.CycleResult(status="succeeded", run_id=3, attachments=files_done)
        )

        outcome = ActivityChildrenDomainJob(service).run_once(trigger="interval")  # type: ignore[arg-type]

        files = outcome.detail["files"]
        assert (files["downloaded_new"], files["downloaded_updated"]) == (2, 1)
        assert files["bytes_downloaded"] == 900
        # Counters and classifications only: nothing in it is a name or a byte.
        assert all(isinstance(value, int | str | dict | type(None)) for value in files.values())

    def test_the_nightly_job_reports_the_repair_it_made(self) -> None:
        from app.services.activity_children.content import ContentOutcome

        service = FakeChildren(
            reconcile=children.ReconcileResult(
                status="succeeded",
                run_id=4,
                local_date="2026-10-07",
                attachments=ContentOutcome(downloaded_new=5, remaining=0),
            )
        )

        outcome = ActivityChildrenReconcileJob(service).run_once(trigger="nightly")  # type: ignore[arg-type]

        assert outcome.detail["files"]["downloaded_new"] == 5


class TestTheStartUpCatchUp:
    def test_the_cycle_is_caught_up_and_the_nightly_comparison_is_not(self) -> None:
        service = FakeChildren()
        jobs = [ActivityChildrenDomainJob(service), ActivityChildrenReconcileJob(service)]  # type: ignore[arg-type]
        scheduler = BackgroundScheduler(timezone="UTC")

        scheduler_job.schedule_startup_catch_up(scheduler, jobs)  # type: ignore[arg-type]

        ids = [job.id for job in scheduler.get_jobs()]
        assert ids == [f"{scheduler_job.JOB_IDS[DOMAIN_ACTIVITY_CHILDREN]}:startup"]


class TestWhatTheJobsReport:
    def test_a_cycle_that_succeeded_is_ok(self) -> None:
        service = FakeChildren(
            cycle=children.CycleResult(status="succeeded", run_id=3, refreshed=4, remaining=0)
        )

        outcome = ActivityChildrenDomainJob(service).run_once(trigger="interval")  # type: ignore[arg-type]

        assert outcome.status == STATUS_OK
        assert outcome.detail["activities_refreshed"] == 4

    def test_a_partial_cycle_is_a_failure_and_says_which_status_it_was(self) -> None:
        service = FakeChildren(cycle=children.CycleResult(status="partial", run_id=3))

        outcome = ActivityChildrenDomainJob(service).run_once(trigger="interval")  # type: ignore[arg-type]

        assert (outcome.status, outcome.reason) == (STATUS_FAILED, "partial")

    def test_a_held_lock_is_a_skip_not_a_failure(self) -> None:
        service = FakeChildren(
            cycle=children.CycleResult(status=children.STATUS_ALREADY_RUNNING, reason="lock_held")
        )

        outcome = ActivityChildrenDomainJob(service).run_once(trigger="interval")  # type: ignore[arg-type]

        assert (outcome.status, outcome.reason) == (STATUS_SKIPPED, "lock_held")

    def test_an_exception_never_escapes_the_job(self) -> None:
        service = FakeChildren(cycle=RuntimeError("boom"))

        outcome = ActivityChildrenDomainJob(service).run_once(trigger="interval")  # type: ignore[arg-type]

        assert (outcome.status, outcome.reason) == (STATUS_FAILED, "exception")

    def test_a_night_that_is_not_due_is_a_skip_with_its_reason(self) -> None:
        service = FakeChildren(
            reconcile=children.ReconcileResult(
                status=children.STATUS_NOT_DUE, reason="outside_window", local_date="2026-10-06"
            )
        )

        outcome = ActivityChildrenReconcileJob(service).run_once(trigger="nightly")  # type: ignore[arg-type]

        assert (outcome.status, outcome.reason) == (STATUS_SKIPPED, "outside_window")
        assert outcome.detail == {"local_date": "2026-10-06"}

    def test_a_nightly_run_is_labelled_as_nightly(self) -> None:
        service = FakeChildren()

        ActivityChildrenReconcileJob(service).run_once(trigger=scheduler_job.TRIGGER_NIGHTLY)  # type: ignore[arg-type]

        assert service.calls == ["reconcile:nightly"]


class TestAnUnconfiguredInstance:
    def test_it_disables_both_jobs_and_nothing_else(self) -> None:
        import contextlib

        with contextlib.ExitStack() as stack:
            jobs = scheduler_job.build_activity_children_jobs(stack, Settings(servicenow_url=None))

        assert [job.domain for job in jobs] == [
            DOMAIN_ACTIVITY_CHILDREN,
            DOMAIN_ACTIVITY_CHILDREN_RECONCILE,
        ]
        assert not any(job.enabled for job in jobs)
        assert jobs[0].run_once(trigger="startup").reason == "not_configured"
