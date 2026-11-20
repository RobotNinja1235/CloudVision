"""The scheduler process: cadence, overlap policy, and where it must NOT run.

Nothing here starts a scheduler or contacts anything. Jobs are registered
against a scheduler that is never started and then inspected, because the
properties that matter - the interval, ``max_instances``, ``coalesce`` - are
configuration, and a test that actually waited ten minutes would prove the same
thing far more slowly.

Phase 17.1 moved scheduling from `servicenow_sync_scheduler` to
`cloudvision_scheduler`, which owns one job per domain instead of one job that
did ServiceNow work and then WhatsApp work inside the same cycle. Every
guarantee asserted here predates that move and had to survive it.
"""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any

import pytest
from apscheduler.schedulers.background import BackgroundScheduler
from apscheduler.triggers.interval import IntervalTrigger

from app.core.config import Settings, get_settings
from app.jobs import cloudvision_scheduler as scheduler_job
from app.jobs import servicenow_sync_scheduler as legacy_entry_point
from app.jobs.domains.base import (
    DOMAIN_GRAFANA,
    DOMAIN_SERVICENOW,
    DOMAIN_WHATSAPP,
    STATUS_DISABLED,
    STATUS_FAILED,
    STATUS_OK,
    STATUS_SKIPPED,
)
from app.jobs.domains.grafana_job import GrafanaDomainJob
from app.jobs.domains.servicenow_job import ServiceNowDomainJob
from app.jobs.domains.whatsapp_job import WhatsAppDomainJob
from app.services.dci.ingest import (
    OUTCOME_BUSY,
    OUTCOME_FAILED,
    OUTCOME_PUBLISHED,
    OUTCOME_REJECTED,
    IngestionOutcome,
)
from app.services.sync.results import STATUS_ALREADY_RUNNING, STATUS_SUCCEEDED, SyncResult


class FakeService:
    """Stands in for ServiceNowSyncService; records how it was called."""

    def __init__(self, outcome: Any = None) -> None:
        self.calls = 0
        self.outcome = outcome or SyncResult(
            started_at=datetime(2026, 8, 19, 12, 0, tzinfo=UTC), status=STATUS_SUCCEEDED
        )

    def run_cycle(self, **_kwargs: Any) -> SyncResult:
        self.calls += 1
        if isinstance(self.outcome, Exception):
            raise self.outcome
        return self.outcome


class FakeMonitorOutcome:
    def __init__(self, outcome: str, stage: str | None = None) -> None:
        self.outcome = outcome
        self.stage = stage
        self.elapsed_ms = 1


class FakeMonitor:
    def __init__(self, outcome: str = "unchanged") -> None:
        self.calls = 0
        self._outcome = outcome

    def run_cycle(self) -> FakeMonitorOutcome:
        self.calls += 1
        return FakeMonitorOutcome(self._outcome)


class FakeDciService:
    """Stands in for DciIngestionService."""

    def __init__(self, outcome: Any = None) -> None:
        self.calls = 0
        self.outcome = outcome or IngestionOutcome(OUTCOME_PUBLISHED, run_id=7, detail={"pairs": 5})

    def run(self, *, trigger: str) -> IngestionOutcome:
        del trigger
        self.calls += 1
        if isinstance(self.outcome, Exception):
            raise self.outcome
        return self.outcome


def grafana_settings() -> Settings:
    return Settings(
        grafana_url="https://grafana.example.test",
        grafana_service_account_token="test-token",
        grafana_dci_dashboard_uid="dci-dash",
        grafana_dci_panel_ids="1",
    )


@pytest.fixture
def settings() -> Settings:
    return get_settings()


def build(settings: Settings, service: Any, *, monitor: Any = None) -> BackgroundScheduler:
    """Register the domain jobs on a scheduler that is never started."""
    jobs = [
        ServiceNowDomainJob(service),
        WhatsAppDomainJob(monitor),
        GrafanaDomainJob(settings),
    ]
    return scheduler_job.build_scheduler(jobs, settings, scheduler=BackgroundScheduler())


class TestJobRegistration:
    def test_the_servicenow_job_is_registered(self, settings: Settings) -> None:
        instance = build(settings, FakeService())
        ids = {job.id for job in instance.get_jobs()}
        assert scheduler_job.JOB_IDS[DOMAIN_SERVICENOW] in ids

    def test_the_whatsapp_job_is_its_own_job(self, settings: Settings) -> None:
        """It used to run *inside* the ServiceNow cycle.

        Its own job is what lets it keep its own cadence, and what stops a held
        ServiceNow advisory lock from also skipping the export check.
        """
        instance = build(settings, FakeService(), monitor=FakeMonitor())
        ids = {job.id for job in instance.get_jobs()}
        assert scheduler_job.JOB_IDS[DOMAIN_WHATSAPP] in ids

    def test_a_disabled_domain_registers_no_job(self, settings: Settings) -> None:
        """Grafana is not configured in the test settings, so it gets no entry.

        A job firing on an interval to report that nothing is configured is
        noise; the status is reported once at startup, where it is useful.
        """
        instance = build(settings, FakeService())
        ids = {job.id for job in instance.get_jobs()}
        assert scheduler_job.JOB_IDS[DOMAIN_GRAFANA] not in ids

    def test_a_configured_grafana_domain_is_scheduled_on_its_own_cadence(self) -> None:
        configured = grafana_settings()
        jobs = [GrafanaDomainJob(configured, service_factory=lambda _: FakeDciService())]
        instance = scheduler_job.build_scheduler(jobs, configured, scheduler=BackgroundScheduler())
        job = instance.get_job(scheduler_job.JOB_IDS[DOMAIN_GRAFANA])

        assert job is not None
        assert job.trigger.interval.total_seconds() == 5 * 60
        assert job.max_instances == 1

    def test_a_missing_export_directory_registers_no_whatsapp_job(self, settings: Settings) -> None:
        instance = build(settings, FakeService(), monitor=None)
        ids = {job.id for job in instance.get_jobs()}
        assert scheduler_job.JOB_IDS[DOMAIN_WHATSAPP] not in ids

    def test_each_domain_is_registered_at_most_once(self, settings: Settings) -> None:
        """Two loops doing the same work is the failure this refactor prevents."""
        instance = build(settings, FakeService(), monitor=FakeMonitor())
        ids = [job.id for job in instance.get_jobs()]
        assert len(ids) == len(set(ids))

    def test_the_cadence_comes_from_configuration(self, settings: Settings) -> None:
        instance = build(settings, FakeService())
        job = instance.get_job(scheduler_job.JOB_IDS[DOMAIN_SERVICENOW])
        assert isinstance(job.trigger, IntervalTrigger)
        assert job.trigger.interval.total_seconds() == (
            settings.servicenow_sync_interval_minutes * 60
        )

    def test_the_default_cadence_is_one_hour(self, settings: Settings) -> None:
        """One round an hour: every source table is asked for once per round, so the instance
        sees one request per table per hour. (It was every ten minutes before.)"""
        assert settings.servicenow_sync_interval_minutes == 60

    def test_whatsapp_keeps_the_cadence_it_effectively_had(self, settings: Settings) -> None:
        """Moving it out of the ServiceNow cycle is not also a frequency change."""
        instance = build(settings, FakeService(), monitor=FakeMonitor())
        job = instance.get_job(scheduler_job.JOB_IDS[DOMAIN_WHATSAPP])
        assert job.trigger.interval.total_seconds() == (
            settings.whatsapp_monitor_interval_minutes * 60
        )

    def test_an_overrunning_cycle_is_not_joined_by_the_next(self, settings: Settings) -> None:
        # Two concurrent cycles would read the same window and race on the
        # watermark. The advisory lock catches the cross-process case; this
        # catches the far more likely in-process one.
        instance = build(settings, FakeService(), monitor=FakeMonitor())
        assert all(job.max_instances == 1 for job in instance.get_jobs())

    def test_missed_intervals_are_coalesced_into_one_catch_up(self, settings: Settings) -> None:
        # After two hours of downtime APScheduler would otherwise fire twelve
        # times, and all twelve would read from the same watermark.
        instance = build(settings, FakeService(), monitor=FakeMonitor())
        assert all(job.coalesce is True for job in instance.get_jobs())


class TestCycleWrapper:
    def test_a_crash_does_not_escape_into_the_scheduler(self, caplog: Any) -> None:
        """An escaping exception can remove the job, ending synchronisation."""
        service = FakeService(RuntimeError("source exploded"))

        outcome = scheduler_job.run_job(
            ServiceNowDomainJob(service), trigger=scheduler_job.TRIGGER_INTERVAL
        )  # must not raise

        assert service.calls == 1
        assert outcome.status == STATUS_FAILED

    def test_a_lock_held_elsewhere_is_reported_as_skipped_not_failed(self) -> None:
        service = FakeService(SyncResult.already_running(datetime(2026, 8, 19, 12, 0, tzinfo=UTC)))

        outcome = scheduler_job.run_job(
            ServiceNowDomainJob(service), trigger=scheduler_job.TRIGGER_INTERVAL
        )

        assert service.outcome.status == STATUS_ALREADY_RUNNING
        assert outcome.status == STATUS_SKIPPED
        assert outcome.reason == "lock_held"

    def test_a_completed_cycle_is_logged_with_its_run_id(self, caplog: Any) -> None:
        outcome = scheduler_job.run_job(
            ServiceNowDomainJob(FakeService()), trigger=scheduler_job.TRIGGER_INTERVAL
        )
        assert outcome.status == STATUS_OK
        assert "cloudvision_job_completed" in caplog.text


class TestDomainsAreIndependent:
    """One source failing must not affect another."""

    def test_a_whatsapp_crash_does_not_touch_the_servicenow_job(self) -> None:
        class Exploding:
            def run_cycle(self) -> Any:
                raise RuntimeError("bad export")

        service = FakeService()
        servicenow = scheduler_job.run_job(
            ServiceNowDomainJob(service), trigger=scheduler_job.TRIGGER_INTERVAL
        )
        whatsapp = scheduler_job.run_job(
            WhatsAppDomainJob(Exploding()), trigger=scheduler_job.TRIGGER_INTERVAL
        )

        assert servicenow.status == STATUS_OK
        assert whatsapp.status == STATUS_FAILED
        assert service.calls == 1

    def test_a_servicenow_failure_does_not_stop_the_whatsapp_job(self) -> None:
        monitor = FakeMonitor()
        scheduler_job.run_job(
            ServiceNowDomainJob(FakeService(RuntimeError("down"))),
            trigger=scheduler_job.TRIGGER_INTERVAL,
        )
        whatsapp = scheduler_job.run_job(
            WhatsAppDomainJob(monitor), trigger=scheduler_job.TRIGGER_INTERVAL
        )

        assert whatsapp.status == STATUS_OK
        assert monitor.calls == 1

    def test_a_disabled_grafana_domain_never_reports_success(self, settings: Settings) -> None:
        outcome = scheduler_job.run_job(
            GrafanaDomainJob(settings), trigger=scheduler_job.TRIGGER_INTERVAL
        )

        assert outcome.status == STATUS_DISABLED
        assert outcome.status != STATUS_OK
        assert "GRAFANA_DCI_DASHBOARD_UID" in outcome.detail["missing"]

    def test_credentials_alone_do_not_enable_grafana(self) -> None:
        """A token with nothing to read is not a pipeline."""
        partial = Settings(
            grafana_url="https://grafana.example.test", grafana_service_account_token="t"
        )
        job = GrafanaDomainJob(partial)

        assert not job.enabled
        assert job.run_once(trigger="t").detail["missing"] == [
            "GRAFANA_DCI_DASHBOARD_UID",
            "GRAFANA_DCI_PANEL_IDS",
        ]

    @pytest.mark.parametrize(
        ("outcome", "status", "reason"),
        [
            (IngestionOutcome(OUTCOME_PUBLISHED, run_id=1), STATUS_OK, OUTCOME_PUBLISHED),
            (IngestionOutcome(OUTCOME_BUSY, reason="lock_held"), STATUS_SKIPPED, "lock_held"),
            (
                IngestionOutcome(OUTCOME_FAILED, reason="authentication_failed", run_id=2),
                STATUS_FAILED,
                "authentication_failed",
            ),
            (
                IngestionOutcome(OUTCOME_REJECTED, reason="site_count_invalid", run_id=3),
                STATUS_FAILED,
                "site_count_invalid",
            ),
        ],
    )
    def test_grafana_outcomes_are_reported_truthfully(
        self, outcome: IngestionOutcome, status: str, reason: str
    ) -> None:
        job = GrafanaDomainJob(
            grafana_settings(), service_factory=lambda _: FakeDciService(outcome)
        )
        result = scheduler_job.run_job(job, trigger=scheduler_job.TRIGGER_INTERVAL)

        assert (result.status, result.reason) == (status, reason)

    def test_a_grafana_crash_does_not_touch_the_servicenow_job(self) -> None:
        service = FakeService()
        grafana = scheduler_job.run_job(
            GrafanaDomainJob(
                grafana_settings(),
                service_factory=lambda _: FakeDciService(RuntimeError("grafana exploded")),
            ),
            trigger=scheduler_job.TRIGGER_INTERVAL,
        )
        servicenow = scheduler_job.run_job(
            ServiceNowDomainJob(service), trigger=scheduler_job.TRIGGER_INTERVAL
        )

        assert grafana.status == STATUS_FAILED
        assert servicenow.status == STATUS_OK
        assert service.calls == 1

    def test_an_unchanged_export_is_success_not_failure(self) -> None:
        """ "Nothing to do" is the outcome the incremental design exists to make
        cheap. Reporting it as a failure would make a healthy system look sick."""
        outcome = scheduler_job.run_job(
            WhatsAppDomainJob(FakeMonitor("unchanged")), trigger=scheduler_job.TRIGGER_INTERVAL
        )

        assert outcome.status == STATUS_OK
        assert outcome.reason == "unchanged"


class TestApplicationDoesNotSchedule:
    def test_creating_the_fastapi_app_registers_no_scheduler(self, monkeypatch: Any) -> None:
        """Uvicorn with N workers would otherwise run N schedulers.

        Each would hold its own APScheduler state, and only the database
        advisory lock would stand between them and overlapping cycles.
        """
        started: list[str] = []
        monkeypatch.setattr(
            BackgroundScheduler, "start", lambda self, *a, **k: started.append("started")
        )

        from app.main import create_app

        create_app(get_settings())

        assert started == []

    def test_the_application_module_does_not_import_the_scheduler(self) -> None:
        import inspect

        from app import main

        source = inspect.getsource(main)
        assert "apscheduler" not in source.lower()
        assert "servicenow_sync_scheduler" not in source
        assert "cloudvision_scheduler" not in source

    def test_the_scheduler_is_a_separate_entry_point(self) -> None:
        assert hasattr(scheduler_job, "main")
        assert scheduler_job.__name__ == "app.jobs.cloudvision_scheduler"


class TestTheLegacyEntryPointIsAWrapper:
    """The old command must keep working, without being a second scheduler."""

    def test_it_still_exposes_main(self) -> None:
        assert hasattr(legacy_entry_point, "main")

    def test_it_delegates_rather_than_scheduling(self) -> None:
        """No second loop, no second job registry, no second cadence."""
        import inspect

        source = inspect.getsource(legacy_entry_point)
        assert "BlockingScheduler" not in source
        assert "add_job" not in source

    def test_the_monitored_filename_is_not_duplicated(self) -> None:
        assert legacy_entry_point.MONITORED_EXPORT_NAME is scheduler_job.MONITORED_EXPORT_NAME
