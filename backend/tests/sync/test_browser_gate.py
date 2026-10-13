"""The interval synchronisations of ServiceNow run only while a browser has CloudVision open.

What is pinned: the interval run of a ServiceNow job is skipped - and asks nothing - when no browser
was seen lately; the nightly comparison and the run at start-up do not wait for one; jobs of other
sources are not affected; and a check that cannot be made never stops a synchronisation.
"""

from __future__ import annotations

from dataclasses import dataclass, field

import pytest

from app.core.config import Settings
from app.jobs import cloudvision_scheduler as scheduler
from app.jobs.domains.base import (
    DOMAIN_ACTIVITY_CHILDREN,
    DOMAIN_GRAFANA,
    DOMAIN_SERVICENOW,
    STATUS_OK,
    STATUS_SKIPPED,
    JobOutcome,
)


@dataclass
class FakeJob:
    domain: str
    enabled: bool = True
    runs: list[str] = field(default_factory=list)

    def run_once(self, *, trigger: str) -> JobOutcome:
        self.runs.append(trigger)
        return JobOutcome(domain=self.domain, status=STATUS_OK)


@pytest.fixture
def looking(monkeypatch: pytest.MonkeyPatch):  # noqa: ANN201
    """Say whether a browser is open, and what was asked."""
    state = {"open": False, "asked": []}

    def fake(session_factory: object, *, grace_seconds: int, now: object = None) -> bool:
        state["asked"].append(grace_seconds)
        return bool(state["open"])

    monkeypatch.setattr(scheduler.presence, "browser_open", fake)
    monkeypatch.setattr(scheduler, "get_session_factory", lambda: object())
    return state


@pytest.fixture(autouse=True)
def required(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(
        scheduler,
        "get_settings",
        lambda: Settings(
            servicenow_url=None,
            servicenow_sync_requires_browser=True,
            servicenow_sync_browser_grace_seconds=180,
        ),
    )


class TestWithNobodyLooking:
    @pytest.mark.parametrize("domain", [DOMAIN_SERVICENOW, DOMAIN_ACTIVITY_CHILDREN])
    def test_an_interval_run_of_a_servicenow_job_is_skipped_and_asks_nothing(
        self, looking: dict, domain: str
    ) -> None:
        job = FakeJob(domain)

        outcome = scheduler.run_job(job, trigger=scheduler.TRIGGER_INTERVAL)

        assert (outcome.status, outcome.reason) == (STATUS_SKIPPED, "no_browser_open")
        assert job.runs == []  # not run at all: not one request

    def test_the_run_at_start_up_does_not_wait_for_a_browser(self, looking: dict) -> None:
        job = FakeJob(DOMAIN_SERVICENOW)

        outcome = scheduler.run_job(job, trigger=scheduler.TRIGGER_STARTUP)

        assert outcome.status == STATUS_OK and job.runs == ["startup"]
        assert looking["asked"] == []

    def test_the_nightly_comparison_runs_with_the_browser_closed(self, looking: dict) -> None:
        job = FakeJob(DOMAIN_ACTIVITY_CHILDREN)

        outcome = scheduler.run_job(job, trigger=scheduler.TRIGGER_NIGHTLY)

        assert outcome.status == STATUS_OK and job.runs == ["nightly"]
        assert looking["asked"] == []

    def test_a_job_of_another_source_is_not_held(self, looking: dict) -> None:
        job = FakeJob(DOMAIN_GRAFANA)

        outcome = scheduler.run_job(job, trigger=scheduler.TRIGGER_INTERVAL)

        assert outcome.status == STATUS_OK and job.runs == ["interval"]


class TestWithABrowserOpen:
    def test_the_interval_run_goes_ahead(self, looking: dict) -> None:
        looking["open"] = True
        job = FakeJob(DOMAIN_SERVICENOW)

        outcome = scheduler.run_job(job, trigger=scheduler.TRIGGER_INTERVAL)

        assert outcome.status == STATUS_OK and job.runs == ["interval"]
        assert looking["asked"] == [180]  # the configured grace


class TestTheSwitch:
    def test_it_can_be_turned_off(self, looking: dict, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setattr(
            scheduler,
            "get_settings",
            lambda: Settings(servicenow_url=None, servicenow_sync_requires_browser=False),
        )
        job = FakeJob(DOMAIN_SERVICENOW)

        outcome = scheduler.run_job(job, trigger=scheduler.TRIGGER_INTERVAL)

        assert outcome.status == STATUS_OK and job.runs == ["interval"]
        assert looking["asked"] == []

    def test_a_check_that_cannot_be_made_never_stops_a_synchronisation(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        def broken(*_a: object, **_k: object) -> bool:
            raise RuntimeError("the database is away")

        monkeypatch.setattr(scheduler.presence, "browser_open", broken)
        monkeypatch.setattr(scheduler, "get_session_factory", lambda: object())
        job = FakeJob(DOMAIN_SERVICENOW)

        outcome = scheduler.run_job(job, trigger=scheduler.TRIGGER_INTERVAL)

        assert outcome.status == STATUS_OK and job.runs == ["interval"]
