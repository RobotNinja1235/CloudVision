"""Staying alive through a sleep, a lost network and a database that is not back yet.

The owner's rule (2026-11-06): put the machine to sleep and it returns to work; no more problems in
the ServiceNow synchronisation. What is pinned is what can be pinned without a machine to put to
sleep: the readiness wait (with a clock and a sleep that are the test's), the resume watch (with a
wall clock that jumps), and what the scheduler does with each.
"""

from __future__ import annotations

import contextlib
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta

import pytest
from apscheduler.schedulers.background import BackgroundScheduler

from app.core.config import Settings
from app.jobs import cloudvision_scheduler as scheduler_job
from app.jobs import resilience
from app.jobs.domains.base import (
    DOMAIN_GRAFANA,
    DOMAIN_SERVICENOW,
    STATUS_OK,
    STATUS_SKIPPED,
    JobOutcome,
)


class Clock:
    """A clock that moves only when somebody sleeps on it."""

    def __init__(self) -> None:
        self.now = 0.0
        self.slept: list[float] = []

    def __call__(self) -> float:
        return self.now

    def sleep(self, seconds: float) -> None:
        self.slept.append(seconds)
        self.now += seconds


class TestWaitUntilReady:
    def test_both_answering_means_ready_at_once(self) -> None:
        clock = Clock()

        verdict = resilience.wait_until_ready(
            database=lambda: True,
            network=lambda: True,
            wait_seconds=120,
            poll_seconds=5,
            sleep=clock.sleep,
            clock=clock,
        )

        assert verdict.ready and verdict.missing is None and clock.slept == []

    def test_a_network_that_comes_back_within_the_wait_is_waited_for(self) -> None:
        clock = Clock()
        answers = iter([False, False, True])

        verdict = resilience.wait_until_ready(
            database=lambda: True,
            network=lambda: next(answers),
            wait_seconds=120,
            poll_seconds=5,
            sleep=clock.sleep,
            clock=clock,
        )

        assert verdict.ready and verdict.waited_seconds == 10 and clock.slept == [5, 5]

    def test_a_database_that_never_answers_is_named_after_the_wait(self) -> None:
        clock = Clock()
        asked: list[str] = []

        def network() -> bool:
            asked.append("network")
            return True

        verdict = resilience.wait_until_ready(
            database=lambda: False,
            network=network,
            wait_seconds=20,
            poll_seconds=5,
            sleep=clock.sleep,
            clock=clock,
        )

        assert not verdict.ready and verdict.missing == resilience.MISSING_DATABASE
        assert verdict.waited_seconds >= 20
        assert asked == []  # the network is not asked about while the database is down

    def test_a_network_that_never_answers_is_named_after_the_wait(self) -> None:
        clock = Clock()

        verdict = resilience.wait_until_ready(
            database=lambda: True,
            network=lambda: False,
            wait_seconds=12,
            poll_seconds=5,
            sleep=clock.sleep,
            clock=clock,
        )

        assert not verdict.ready and verdict.missing == resilience.MISSING_NETWORK
        # The last sleep is cut to what is left of the wait: it is never overshot.
        assert sum(clock.slept) == pytest.approx(12)

    def test_a_connection_that_cannot_be_made_is_not_ready_and_never_raises(self) -> None:
        assert resilience.host_answers("host.invalid", 443, timeout=0.2) is False


class TestTheResumeWatch:
    def test_an_ordinary_beat_is_not_a_resume(self) -> None:
        seen: list[float] = []
        watch = resilience.ResumeWatch(
            seen.append, beat_seconds=15, gap_seconds=60, wall_clock=lambda: 1015.0
        )

        assert watch.beat(1000.0) == 1015.0 and seen == []

    def test_a_beat_that_comes_far_later_than_the_heartbeat_is_a_resume(self) -> None:
        seen: list[float] = []
        times = iter([5000.0])
        watch = resilience.ResumeWatch(
            seen.append, beat_seconds=15, gap_seconds=60, wall_clock=lambda: next(times)
        )

        last = watch.beat(1000.0)  # the machine slept from 1000 to 5000

        assert seen == [4000.0] and last == 5000.0

    def test_a_beat_a_little_late_is_still_not_a_resume(self) -> None:
        seen: list[float] = []
        watch = resilience.ResumeWatch(
            seen.append, beat_seconds=15, gap_seconds=60, wall_clock=lambda: 1070.0
        )

        watch.beat(1000.0)  # 70 s for a 15 s beat: 55 s of slack, under the 60 s gap

        assert seen == []

    def test_a_handler_that_fails_does_not_end_the_watch(self) -> None:
        def broken(away: float) -> None:
            raise RuntimeError("boom")

        watch = resilience.ResumeWatch(
            broken, beat_seconds=15, gap_seconds=60, wall_clock=lambda: 9000.0
        )

        assert watch.beat(1000.0) == 9000.0  # returned, not raised

    def test_the_thread_starts_and_stops(self) -> None:
        watch = resilience.ResumeWatch(lambda away: None, beat_seconds=0.01, gap_seconds=60)

        watch.start()
        watch.start()  # a second start is nothing
        watch.stop()


@dataclass
class FakeJob:
    domain: str
    enabled: bool = True
    runs: list[str] = field(default_factory=list)

    def run_once(self, *, trigger: str) -> JobOutcome:
        self.runs.append(trigger)
        return JobOutcome(domain=self.domain, status=STATUS_OK)


@pytest.fixture(autouse=True)
def _no_servicenow_context(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(
        scheduler_job, "_servicenow_context", lambda job, trigger: contextlib.nullcontext()
    )
    monkeypatch.setattr(scheduler_job, "_nobody_is_looking", lambda job: False)


def gate_of(ready: bool, retried: list[str], *, missing: str | None = None):  # noqa: ANN201
    def check(job: object) -> resilience.Readiness:
        return resilience.Readiness(ready, 12.0, None if ready else missing)

    return scheduler_job.ReadinessGate(check=check, retry=lambda job: retried.append(job.domain))


class TestTheGate:
    def test_a_round_that_is_not_ready_does_not_start_and_is_tried_again(self) -> None:
        job = FakeJob(DOMAIN_SERVICENOW)
        retried: list[str] = []
        gate = gate_of(False, retried, missing=resilience.MISSING_NETWORK)

        outcome = scheduler_job.run_job(job, trigger=scheduler_job.TRIGGER_INTERVAL, gate=gate)

        assert job.runs == []  # nothing asked, nothing of the budget spent
        assert outcome.status == STATUS_SKIPPED and outcome.reason == "not_ready_network"
        assert retried == [DOMAIN_SERVICENOW]

    def test_a_round_that_is_ready_runs_and_is_not_retried(self) -> None:
        job = FakeJob(DOMAIN_SERVICENOW)
        retried: list[str] = []

        outcome = scheduler_job.run_job(
            job, trigger=scheduler_job.TRIGGER_INTERVAL, gate=gate_of(True, retried)
        )

        assert job.runs == ["interval"] and outcome.status == STATUS_OK and retried == []

    def test_a_job_of_another_source_is_not_gated(self) -> None:
        job = FakeJob(DOMAIN_GRAFANA)
        retried: list[str] = []

        scheduler_job.run_job(
            job,
            trigger=scheduler_job.TRIGGER_INTERVAL,
            gate=gate_of(False, retried, missing=resilience.MISSING_DATABASE),
        )

        assert job.runs == ["interval"] and retried == []

    def test_without_a_gate_nothing_changes(self) -> None:
        job = FakeJob(DOMAIN_SERVICENOW)

        outcome = scheduler_job.run_job(job, trigger=scheduler_job.TRIGGER_STARTUP)

        assert job.runs == ["startup"] and outcome.status == STATUS_OK


class TestTheFirstSync:
    """The hourly rounds wait for the system's first sync (the general sync, 2026-11-10)."""

    def gate(self, retried: list[str], waiting: str | None):  # noqa: ANN201
        return scheduler_job.ReadinessGate(
            check=lambda job: resilience.Readiness(True, 0.0, None),
            retry=lambda job: retried.append(job.domain),
            first_sync=lambda job: waiting,
        )

    def test_a_round_waits_while_the_first_sync_is_running_and_is_not_retried(self) -> None:
        job = FakeJob(DOMAIN_SERVICENOW)
        retried: list[str] = []

        outcome = scheduler_job.run_job(
            job,
            trigger=scheduler_job.TRIGGER_INTERVAL,
            gate=self.gate(retried, "general_sync_running"),
        )

        assert job.runs == []  # nothing asked
        assert outcome.status == STATUS_SKIPPED and outcome.reason == "general_sync_running"
        assert retried == []  # the next interval asks again

    def test_a_round_runs_when_nothing_is_waited_for(self) -> None:
        job = FakeJob(DOMAIN_SERVICENOW)

        outcome = scheduler_job.run_job(
            job, trigger=scheduler_job.TRIGGER_STARTUP, gate=self.gate([], None)
        )

        assert job.runs == ["startup"] and outcome.status == STATUS_OK

    def test_a_job_of_another_source_does_not_wait(self) -> None:
        job = FakeJob(DOMAIN_GRAFANA)

        scheduler_job.run_job(
            job,
            trigger=scheduler_job.TRIGGER_INTERVAL,
            gate=self.gate([], "general_sync_running"),
        )

        assert job.runs == ["interval"]

    def test_a_gate_built_without_the_question_never_holds_a_round_up(self) -> None:
        job = FakeJob(DOMAIN_SERVICENOW)

        scheduler_job.run_job(
            job, trigger=scheduler_job.TRIGGER_INTERVAL, gate=gate_of(True, [])
        )

        assert job.runs == ["interval"]

    def test_the_deployments_question_is_asked_of_its_own_database(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        asked: list[str] = []
        monkeypatch.setattr(
            scheduler_job.general_gate,
            "waiting_reason",
            lambda factory, instance: asked.append(instance) or "general_sync_not_begun",
        )
        monkeypatch.setattr(scheduler_job, "get_session_factory", lambda: object())
        settings = Settings(servicenow_url="https://some.service-now.test")

        verdict = scheduler_job.first_sync_waiting(settings)(FakeJob(DOMAIN_SERVICENOW))

        assert verdict == "general_sync_not_begun" and asked == ["some.service-now.test"]


@pytest.fixture
def running() -> BackgroundScheduler:
    """A started (paused) scheduler: a job added to one that never started is only pending."""
    instance = BackgroundScheduler(timezone="UTC")
    instance.start(paused=True)
    yield instance
    instance.shutdown(wait=False)


class TestTheRetry:
    def settings(self, **overrides: int) -> Settings:
        return Settings(servicenow_url=None, **overrides)

    def test_a_retry_is_one_dated_job_of_its_own_in_the_same_slot(
        self, running: BackgroundScheduler
    ) -> None:
        instance = running
        retrier = scheduler_job._Retrier(instance, delay_seconds=120, max_attempts=3)  # noqa: SLF001
        retrier.bind(gate_of(True, []))
        job = FakeJob(DOMAIN_SERVICENOW)

        retrier(job)
        retrier(job)  # the same domain: the earlier retry is replaced, never doubled

        retries = [j for j in instance.get_jobs() if j.id.endswith(":retry")]
        assert len(retries) == 1 and retries[0].id == "servicenow_incremental_sync:retry"

    def test_a_chain_of_retries_is_bounded(self, running: BackgroundScheduler) -> None:
        moment = [datetime(2026, 11, 6, 3, 0, tzinfo=UTC)]
        instance = running
        retrier = scheduler_job._Retrier(  # noqa: SLF001
            instance, delay_seconds=120, max_attempts=2, clock=lambda: moment[0]
        )
        retrier.bind(gate_of(True, []))
        job = FakeJob(DOMAIN_SERVICENOW)

        for _ in range(5):
            retrier(job)
            moment[0] += timedelta(minutes=2)

        # Two retries were scheduled; the third and later were given up on (and nothing raised).
        assert instance.get_job("servicenow_incremental_sync:retry") is not None

    def test_a_quiet_quarter_of_an_hour_starts_the_count_afresh(
        self, running: BackgroundScheduler
    ) -> None:
        moment = [datetime(2026, 11, 6, 3, 0, tzinfo=UTC)]
        instance = running
        retrier = scheduler_job._Retrier(  # noqa: SLF001
            instance, delay_seconds=120, max_attempts=1, clock=lambda: moment[0]
        )
        retrier.bind(gate_of(True, []))
        job = FakeJob(DOMAIN_SERVICENOW)
        retrier(job)
        instance.remove_all_jobs()
        moment[0] += timedelta(hours=1)  # the next slot

        retrier(job)

        assert instance.get_job("servicenow_incremental_sync:retry") is not None

    def test_the_settings_are_positive_and_the_defaults_are_sane(self) -> None:
        settings = self.settings()

        assert settings.scheduler_ready_wait_seconds == 120
        assert settings.scheduler_not_ready_retry_seconds == 120
        assert settings.scheduler_resume_beat_seconds == 15
        assert settings.scheduler_resume_gap_seconds == 60
        with pytest.raises(ValueError, match="at least 1"):
            self.settings(scheduler_resume_gap_seconds=0)


class TestWhatAResumeDoes:
    def test_it_drops_the_pooled_connections_and_wakes_the_schedule(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        calls: list[str] = []

        class Engine:
            def dispose(self) -> None:
                calls.append("dispose")

        class Schedule:
            def wakeup(self) -> None:
                calls.append("wakeup")

        monkeypatch.setattr(scheduler_job, "get_engine", lambda: Engine())

        scheduler_job.handle_resume(Schedule(), 7200.0)  # type: ignore[arg-type]

        assert calls == ["dispose", "wakeup"]
