"""Why a cycle ran must survive into the log.

Every automatic run reported ``trigger="manual"``. The service accepted the
value and defaulted it; the scheduler never passed one. Nothing failed - the
field was present, spelled correctly, and wrong on every line, which is the
shape of defect that outlives several readings of the code.

These tests inspect the value that actually reaches the service and the value
that actually reaches the log record, rather than the scheduler's
configuration. A job registered with the right lambda still proves nothing
about what the lambda passes.
"""

from __future__ import annotations

import logging
from typing import Any

import pytest

from app.core.config import Settings
from app.jobs import servicenow_sync_scheduler as scheduler
from app.jobs.servicenow_sync_scheduler import (
    TRIGGER_INTERVAL,
    TRIGGER_STARTUP,
    build_scheduler,
    run_cycle,
)
from app.services.sync.results import STATUS_ALREADY_RUNNING, STATUS_SUCCEEDED
from app.services.sync.servicenow_sync import ServiceNowSyncService


class RecordingService:
    """A stand-in that remembers how it was asked to run."""

    def __init__(self, status: str = STATUS_SUCCEEDED) -> None:
        self.triggers: list[str] = []
        self._status = status

    def run_cycle(self, **kwargs: Any) -> Any:
        self.triggers.append(kwargs.get("trigger", "<not passed>"))

        class Result:
            status = self._status
            run_id = 1
            error_summary = None

            class counts:  # noqa: N801 - mirrors the real attribute shape
                seen = 0
                inserted = 0
                updated = 0
                unchanged = 0
                stale = 0

            tables: list[Any] = []
            transitions_recorded = 0

        return Result()


def settings() -> Settings:
    return Settings(database_url="postgresql+psycopg://u:p@127.0.0.1:5432/db")


class TestTheServiceIsToldWhy:
    def test_the_startup_catch_up_says_startup(self) -> None:
        """The run that used to be mislabelled.

        It is a direct call rather than a job, so APScheduler never sees it and
        nothing else could have labelled it.
        """
        service = RecordingService()

        run_cycle(service, trigger=TRIGGER_STARTUP)  # type: ignore[arg-type]

        assert service.triggers == [TRIGGER_STARTUP]

    def test_a_scheduled_fire_says_interval(self) -> None:
        """Invoked through the registered job, not by calling `run_cycle`.

        The job is a lambda; testing `run_cycle` directly would skip the part
        that was actually wrong.
        """
        service = RecordingService()
        instance = build_scheduler(service, settings(), scheduler=_InertScheduler())  # type: ignore[arg-type]

        job = instance.jobs[0]
        job["func"]()

        assert service.triggers == [TRIGGER_INTERVAL]

    def test_the_service_carries_it_the_rest_of_the_way(self) -> None:
        """Past the entry point, to the method that writes the log lines.

        `run_cycle` used to take no trigger at all: it called `sync_all` with
        no argument, so `sync_all`'s "manual" default was the only value an
        automatic cycle could ever produce. Asserting on the scheduler alone
        would have missed that entirely - the scheduler was passing a value
        into a parameter that did not exist.
        """
        service = _ForwardingService()

        service.run_cycle(trigger=TRIGGER_STARTUP)

        assert service.forwarded == [TRIGGER_STARTUP]

    def test_an_explicit_call_stays_manual(self) -> None:
        """A caller outside this module - a repair run, a shell - is manual.

        The default is unchanged, which is the point: the fix added a way to
        say something else, it did not relabel the runs that really are
        typed by hand.
        """
        service = _ForwardingService()

        service.run_cycle()

        assert service.forwarded == ["manual"]


class _ForwardingService(ServiceNowSyncService):
    """The real `run_cycle`, with `sync_all` replaced by a recorder.

    Constructed without the real dependencies because `run_cycle` touches only
    `_engine` on this path: a client, a session factory and a resolved schema
    would all be scenery.
    """

    def __init__(self) -> None:  # noqa: D107 - deliberately not the real one
        self._engine = None
        self.forwarded: list[str] = []

    def sync_all(self, **kwargs: Any) -> Any:  # type: ignore[override]
        self.forwarded.append(kwargs.get("trigger", "<not passed>"))
        return None


class _InertScheduler:
    """Captures `add_job` without APScheduler's validation or a running loop."""

    def __init__(self) -> None:
        self.jobs: list[dict[str, Any]] = []

    def add_job(self, func: Any, **kwargs: Any) -> None:
        self.jobs.append({"func": func, **kwargs})


class TestTheLogSaysWhy:
    @pytest.mark.parametrize("trigger", [TRIGGER_STARTUP, TRIGGER_INTERVAL])
    def test_the_completed_event_carries_the_trigger(
        self, caplog: pytest.LogCaptureFixture, trigger: str
    ) -> None:
        service = RecordingService()

        with caplog.at_level(logging.INFO, logger=scheduler.logger.name):
            run_cycle(service, trigger=trigger)  # type: ignore[arg-type]

        completed = [r for r in caplog.records if r.msg == "servicenow_sync_cycle_completed"]
        assert completed, "the cycle event was not emitted"
        assert getattr(completed[0], "trigger", None) == trigger

    def test_a_skipped_cycle_still_says_why_it_was_attempted(
        self, caplog: pytest.LogCaptureFixture
    ) -> None:
        """A cycle skipped for the lock is still an automatic one.

        Losing the trigger here would make a contended schedule look like
        somebody repeatedly running the job by hand.
        """
        service = RecordingService(status=STATUS_ALREADY_RUNNING)

        with caplog.at_level(logging.INFO, logger=scheduler.logger.name):
            run_cycle(service, trigger=TRIGGER_INTERVAL)  # type: ignore[arg-type]

        skipped = [r for r in caplog.records if r.msg == "servicenow_sync_cycle_skipped"]
        assert skipped
        assert getattr(skipped[0], "trigger", None) == TRIGGER_INTERVAL

    def test_a_crashed_cycle_still_says_why_it_was_attempted(
        self, caplog: pytest.LogCaptureFixture
    ) -> None:
        class Exploding:
            def run_cycle(self, **_: Any) -> Any:
                raise RuntimeError("boom")

        with caplog.at_level(logging.ERROR, logger=scheduler.logger.name):
            run_cycle(Exploding(), trigger=TRIGGER_STARTUP)  # type: ignore[arg-type]

        crashed = [r for r in caplog.records if r.msg == "servicenow_sync_cycle_crashed"]
        assert crashed
        assert getattr(crashed[0], "trigger", None) == TRIGGER_STARTUP


class TestTheCadenceIsWhatTheDocumentSays:
    def test_the_job_prevents_overlap_rather_than_deferring_the_schedule(self) -> None:
        """The fact the runbook now states.

        `max_instances=1` is what stops two cycles running at once. The
        interval is not measured from completion, and the documentation used to
        claim it was.
        """
        instance = build_scheduler(RecordingService(), settings(), scheduler=_InertScheduler())  # type: ignore[arg-type]
        job = instance.jobs[0]

        assert job["max_instances"] == 1
        assert job["coalesce"] is True
        assert job["misfire_grace_time"] is None

    def test_the_interval_is_ten_minutes(self) -> None:
        instance = build_scheduler(RecordingService(), settings(), scheduler=_InertScheduler())  # type: ignore[arg-type]

        assert instance.jobs[0]["trigger"].interval.total_seconds() == 600
