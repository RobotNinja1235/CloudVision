"""The scheduler is the only thing that decides *which* authorized context a job runs in.

A job does not choose its own: ``run_job`` enters the context its trigger names - ``startup``
for the catch-up at start, ``scheduled`` for the ten-minute cycle, ``nightly`` for the
03:00 comparison - and only for the domains that read ServiceNow. WhatsApp and Grafana get
none, so a ServiceNow request from them would be refused like any other.

Nothing here starts a scheduler or contacts anything.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest
from apscheduler.schedulers.background import BackgroundScheduler
from apscheduler.triggers.date import DateTrigger
from apscheduler.triggers.interval import IntervalTrigger

from app.core.config import Settings
from app.jobs import cloudvision_scheduler as scheduler_job
from app.jobs.domains.base import (
    DOMAIN_ACTIVITY_CHILDREN,
    DOMAIN_ACTIVITY_CHILDREN_RECONCILE,
    DOMAIN_GRAFANA,
    DOMAIN_SERVICENOW,
    DOMAIN_WHATSAPP,
    STATUS_OK,
    JobOutcome,
)
from app.services.servicenow import access


@pytest.fixture(autouse=True)
def _servicenow_manual_context() -> None:
    """Override the suite-wide fixture: the scheduler must supply its own context."""
    assert access.current() is None


class Probe:
    """A job that records the context it ran in."""

    def __init__(self, domain: str, *, nightly: bool = False) -> None:
        self.domain = domain
        self.enabled = True
        self.nightly = nightly
        self.seen: list[str | None] = []

    def run_once(self, *, trigger: str) -> JobOutcome:
        context = access.current()
        self.seen.append(context.name if context else None)
        return JobOutcome(domain=self.domain, status=STATUS_OK, reason="probe")


class TestEachTriggerEntersItsOwnContext:
    @pytest.mark.parametrize(
        ("trigger", "context"),
        [
            (scheduler_job.TRIGGER_STARTUP, access.CONTEXT_STARTUP),
            (scheduler_job.TRIGGER_INTERVAL, access.CONTEXT_SCHEDULED),
            (scheduler_job.TRIGGER_NIGHTLY, access.CONTEXT_NIGHTLY),
        ],
    )
    @pytest.mark.parametrize(
        "domain", [DOMAIN_SERVICENOW, DOMAIN_ACTIVITY_CHILDREN, DOMAIN_ACTIVITY_CHILDREN_RECONCILE]
    )
    def test_a_servicenow_job_runs_in_the_context_its_trigger_names(
        self, domain: str, trigger: str, context: str
    ) -> None:
        job = Probe(domain)

        scheduler_job.run_job(job, trigger=trigger)  # type: ignore[arg-type]

        assert job.seen == [context]
        assert access.current() is None  # and it does not outlive the run

    @pytest.mark.parametrize("domain", [DOMAIN_WHATSAPP, DOMAIN_GRAFANA])
    def test_a_job_that_does_not_read_servicenow_gets_no_context(self, domain: str) -> None:
        job = Probe(domain)

        scheduler_job.run_job(job, trigger=scheduler_job.TRIGGER_INTERVAL)  # type: ignore[arg-type]

        assert job.seen == [None]

    def test_a_crashing_job_still_leaves_no_context_behind(self) -> None:
        class Crashes(Probe):
            def run_once(self, *, trigger: str) -> JobOutcome:
                raise RuntimeError("boom")

        outcome = scheduler_job.run_job(  # type: ignore[arg-type]
            Crashes(DOMAIN_SERVICENOW), trigger=scheduler_job.TRIGGER_INTERVAL
        )

        assert outcome.reason == "exception"
        assert access.current() is None


class TestTheChildrenJobTakesItsTurnAfterTheMirror:
    """A Change the mirror publishes this cycle is read by the children job in the same one."""

    def registered(self) -> BackgroundScheduler:
        jobs = [Probe(DOMAIN_SERVICENOW), Probe(DOMAIN_ACTIVITY_CHILDREN)]
        scheduler = BackgroundScheduler(timezone="UTC")
        scheduler_job.build_scheduler(
            jobs,  # type: ignore[arg-type]
            Settings(servicenow_url=None),
            scheduler=scheduler,
        )
        return scheduler

    def test_the_cadence_is_the_same_and_only_the_start_differs(self) -> None:
        scheduler = self.registered()
        mirror = scheduler.get_job(scheduler_job.JOB_IDS[DOMAIN_SERVICENOW])
        children = scheduler.get_job(scheduler_job.JOB_IDS[DOMAIN_ACTIVITY_CHILDREN])

        assert isinstance(mirror.trigger, IntervalTrigger)
        assert isinstance(children.trigger, IntervalTrigger)
        assert mirror.trigger.interval == children.trigger.interval == timedelta(minutes=60)
        offset = children.trigger.start_date - mirror.trigger.start_date
        # A head start of about the configured offset (the two were registered a moment apart).
        assert (
            scheduler_job.ACTIVITY_CHILDREN_OFFSET - timedelta(seconds=5)
            <= offset
            <= (scheduler_job.ACTIVITY_CHILDREN_OFFSET + timedelta(seconds=5))
        )

    def test_the_offset_is_far_shorter_than_the_interval_and_longer_than_a_cycle(self) -> None:
        assert (
            timedelta(seconds=30) <= scheduler_job.ACTIVITY_CHILDREN_OFFSET <= timedelta(minutes=3)
        )

    def test_the_startup_catch_up_keeps_the_same_order(self) -> None:
        jobs = [Probe(DOMAIN_SERVICENOW), Probe(DOMAIN_ACTIVITY_CHILDREN)]
        scheduler = BackgroundScheduler(timezone="UTC")
        before = datetime.now(UTC)

        scheduler_job.schedule_startup_catch_up(scheduler, jobs)  # type: ignore[arg-type]

        runs = {job.id: job.trigger for job in scheduler.get_jobs()}
        mirror = runs[f"{scheduler_job.JOB_IDS[DOMAIN_SERVICENOW]}:startup"]
        children = runs[f"{scheduler_job.JOB_IDS[DOMAIN_ACTIVITY_CHILDREN]}:startup"]
        assert isinstance(mirror, DateTrigger) and isinstance(children, DateTrigger)
        assert mirror.run_date >= before
        assert children.run_date - mirror.run_date >= scheduler_job.ACTIVITY_CHILDREN_OFFSET - (
            timedelta(seconds=5)
        )
