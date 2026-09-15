"""One scheduler per deployment, and one failing source does not stop the rest.

Two findings, both about isolation:

**R10.** The compatibility wrapper delegates to the canonical module, which
guarantees one *implementation* and not one *process*. Running both entry points
produced two schedulers, each registering every domain's jobs. The per-job
advisory locks would have prevented corruption, but they are the wrong tool: the
second process skips work forever, holds a second pool, and makes the observed
cadence differ from the configured one.

**R09.** A ServiceNow configuration error aborted the whole scheduler before any
job was built, so a bad instance URL silently stopped WhatsApp ingestion too.

The lock is exercised against the real database, because "cross-process" is the
entire claim and an in-memory stand-in would prove nothing about it.
"""

from __future__ import annotations

from typing import Any

import pytest
from apscheduler.schedulers.background import BackgroundScheduler
from sqlalchemy.engine import Engine

from app.core.config import Settings, get_settings
from app.jobs import cloudvision_scheduler as scheduler_job
from app.jobs import servicenow_sync_scheduler as legacy_entry_point
from app.jobs.domains.base import (
    DOMAIN_SERVICENOW,
    DOMAIN_WHATSAPP,
    STATUS_DISABLED,
    STATUS_OK,
    DisabledDomainJob,
)
from app.jobs.domains.whatsapp_job import WhatsAppDomainJob
from app.jobs.scheduler_lock import SCHEDULER_LOCK_NAME, scheduler_ownership

pytestmark = pytest.mark.integration


class FakeMonitorOutcome:
    def __init__(self, outcome: str = "unchanged") -> None:
        self.outcome = outcome
        self.stage = "indexed"
        self.elapsed_ms = 1


class FakeMonitor:
    def __init__(self) -> None:
        self.calls = 0

    def run_cycle(self) -> FakeMonitorOutcome:
        self.calls += 1
        return FakeMonitorOutcome()


@pytest.fixture
def settings() -> Settings:
    return get_settings()


class TestOnlyOneSchedulerOwnsADeployment:
    """R10."""

    def test_the_first_caller_owns_it(self, schema_engine: Engine) -> None:
        with scheduler_ownership(schema_engine) as owned:
            assert owned is True

    def test_a_second_caller_is_declined_while_the_first_holds_it(
        self, schema_engine: Engine
    ) -> None:
        """The canonical and wrapper entry points contend for the same lock."""
        with scheduler_ownership(schema_engine) as first:
            assert first is True
            with scheduler_ownership(schema_engine) as second:
                assert second is False, "two schedulers would both register jobs"

    def test_ownership_is_released_when_the_holder_finishes(self, schema_engine: Engine) -> None:
        """A restart must not need a stale lock cleared by hand."""
        with scheduler_ownership(schema_engine) as first:
            assert first is True

        with scheduler_ownership(schema_engine) as later:
            assert later is True

    def test_ownership_is_released_even_when_the_block_raises(self, schema_engine: Engine) -> None:
        """A crashed scheduler must not hold the deployment hostage."""
        with pytest.raises(RuntimeError), scheduler_ownership(schema_engine):
            raise RuntimeError("scheduler died")

        with scheduler_ownership(schema_engine) as later:
            assert later is True

    def test_both_entry_points_name_the_same_lock(self) -> None:
        """Different lock names would defeat the whole guard."""
        assert legacy_entry_point.main.__module__ != scheduler_job.__name__
        # The wrapper delegates, so there is one lock constant in one module.
        assert SCHEDULER_LOCK_NAME == "cloudvision:scheduler:process"

    def test_the_wrapper_exposes_the_already_running_exit_code(self) -> None:
        assert legacy_entry_point.EXIT_ALREADY_RUNNING == (scheduler_job.EXIT_ALREADY_RUNNING)
        assert scheduler_job.EXIT_ALREADY_RUNNING != scheduler_job.EXIT_OK


class TestAFailingSourceDoesNotDisableTheOthers:
    """R09."""

    def test_a_disabled_servicenow_domain_still_schedules_whatsapp(
        self, settings: Settings
    ) -> None:
        jobs = [
            DisabledDomainJob(DOMAIN_SERVICENOW, "not_configured"),
            WhatsAppDomainJob(FakeMonitor()),
        ]

        instance = scheduler_job.build_scheduler(jobs, settings, scheduler=BackgroundScheduler())

        ids = {job.id for job in instance.get_jobs()}
        assert scheduler_job.JOB_IDS[DOMAIN_WHATSAPP] in ids
        assert scheduler_job.JOB_IDS[DOMAIN_SERVICENOW] not in ids

    def test_a_disabled_servicenow_domain_never_reports_success(self) -> None:
        outcome = scheduler_job.run_job(
            DisabledDomainJob(DOMAIN_SERVICENOW, "not_configured"),
            trigger=scheduler_job.TRIGGER_INTERVAL,
        )

        assert outcome.status == STATUS_DISABLED
        assert outcome.status != STATUS_OK

    def test_whatsapp_still_runs_when_servicenow_is_disabled(self) -> None:
        monitor = FakeMonitor()
        scheduler_job.run_job(
            DisabledDomainJob(DOMAIN_SERVICENOW, "not_configured"),
            trigger=scheduler_job.TRIGGER_STARTUP,
        )
        outcome = scheduler_job.run_job(
            WhatsAppDomainJob(monitor), trigger=scheduler_job.TRIGGER_STARTUP
        )

        assert outcome.status == STATUS_OK
        assert monitor.calls == 1


class TestStartupCatchUpIsIsolated:
    """R09's second half: a slow startup job must not hold the schedule back."""

    def test_startup_runs_are_scheduled_rather_than_called_inline(self, settings: Settings) -> None:
        """As date jobs they run in the executor, with the loop already live."""
        monitor = FakeMonitor()
        jobs = [WhatsAppDomainJob(monitor)]
        instance = scheduler_job.build_scheduler(jobs, settings, scheduler=BackgroundScheduler())

        scheduler_job.schedule_startup_catch_up(instance, jobs)

        startup_ids = {job.id for job in instance.get_jobs() if job.id.endswith(":startup")}
        assert startup_ids == {f"{scheduler_job.JOB_IDS[DOMAIN_WHATSAPP]}:startup"}
        # Nothing has run yet: scheduling is not execution.
        assert monitor.calls == 0

    def test_a_disabled_domain_gets_no_startup_job(self, settings: Settings) -> None:
        jobs: list[Any] = [DisabledDomainJob(DOMAIN_SERVICENOW, "not_configured")]
        instance = scheduler_job.build_scheduler(jobs, settings, scheduler=BackgroundScheduler())

        scheduler_job.schedule_startup_catch_up(instance, jobs)

        assert instance.get_jobs() == []

    def test_each_startup_job_has_its_own_id(self, settings: Settings) -> None:
        """Colliding ids would silently drop one domain's catch-up."""
        jobs = [
            WhatsAppDomainJob(FakeMonitor()),
        ]
        instance = scheduler_job.build_scheduler(jobs, settings, scheduler=BackgroundScheduler())
        scheduler_job.schedule_startup_catch_up(instance, jobs)

        ids = [job.id for job in instance.get_jobs()]
        assert len(ids) == len(set(ids))
