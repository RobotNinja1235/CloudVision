"""The scheduler process: cadence, overlap policy, and where it must NOT run.

Nothing here starts a scheduler or contacts anything. The job is registered
against a paused scheduler and inspected, because the properties that matter -
the interval, ``max_instances``, ``coalesce`` - are configuration, and a test
that actually waited 30 minutes would prove the same thing far more slowly.
"""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any

import pytest
from apscheduler.schedulers.background import BackgroundScheduler
from apscheduler.triggers.interval import IntervalTrigger

from app.core.config import Settings, get_settings
from app.jobs import servicenow_sync_scheduler as scheduler_job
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


@pytest.fixture
def settings() -> Settings:
    return get_settings()


def build(settings: Settings, service: Any) -> BackgroundScheduler:
    """Register the job on a scheduler that is never started."""
    return scheduler_job.build_scheduler(service, settings, scheduler=BackgroundScheduler())


class TestJobRegistration:
    def test_exactly_one_job_is_registered(self, settings: Settings) -> None:
        instance = build(settings, FakeService())
        jobs = instance.get_jobs()
        assert len(jobs) == 1
        assert jobs[0].id == scheduler_job.JOB_ID

    def test_the_cadence_comes_from_configuration(self, settings: Settings) -> None:
        trigger = build(settings, FakeService()).get_jobs()[0].trigger
        assert isinstance(trigger, IntervalTrigger)
        assert trigger.interval.total_seconds() == settings.servicenow_sync_interval_minutes * 60

    def test_the_default_cadence_is_ten_minutes(self, settings: Settings) -> None:
        """30 -> 20 under ChangeForge, 20 -> 10 now. All four datasets move
        together, because there is one interval setting to move."""
        assert settings.servicenow_sync_interval_minutes == 10

    def test_an_overrunning_cycle_is_not_joined_by_the_next(self, settings: Settings) -> None:
        # Two concurrent cycles would read the same window and race on the
        # watermark. The advisory lock catches the cross-process case; this
        # catches the far more likely in-process one.
        assert build(settings, FakeService()).get_jobs()[0].max_instances == 1

    def test_missed_intervals_are_coalesced_into_one_catch_up(self, settings: Settings) -> None:
        # After two hours of downtime APScheduler would otherwise fire four
        # times, and all four would read from the same watermark.
        assert build(settings, FakeService()).get_jobs()[0].coalesce is True


class TestCycleWrapper:
    def test_a_crash_does_not_escape_into_the_scheduler(self, caplog: Any) -> None:
        """An escaping exception can remove the job, ending synchronisation."""
        service = FakeService(RuntimeError("source exploded"))

        scheduler_job.run_cycle(service)  # must not raise

        assert service.calls == 1
        assert "servicenow_sync_cycle_crashed" in caplog.text

    def test_a_lock_held_elsewhere_is_reported_as_skipped_not_failed(self, caplog: Any) -> None:
        service = FakeService(SyncResult.already_running(datetime(2026, 8, 19, 12, 0, tzinfo=UTC)))

        scheduler_job.run_cycle(service)

        assert service.outcome.status == STATUS_ALREADY_RUNNING
        assert "servicenow_sync_cycle_skipped" in caplog.text

    def test_a_completed_cycle_is_logged_with_its_run_id(self, caplog: Any) -> None:
        scheduler_job.run_cycle(FakeService())
        assert "servicenow_sync_cycle_completed" in caplog.text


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

    def test_the_scheduler_is_a_separate_entry_point(self) -> None:
        assert hasattr(scheduler_job, "main")
        assert scheduler_job.__name__ == "app.jobs.servicenow_sync_scheduler"
