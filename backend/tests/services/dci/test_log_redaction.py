"""CV-19-009: an unanticipated DCI failure must not print the Grafana token.

Reproduces the review's case through the production job and scheduler paths:
an exception that quotes the configured token, rendered by both formatters,
traceback included. The service path, which needs a database, is pinned in
`tests/schema/test_dci_ingestion.py`.
"""

from __future__ import annotations

import io
import logging
from collections.abc import Iterator
from contextlib import contextmanager
from typing import Any

from app.core.config import Settings
from app.core.logging import HumanFormatter, JsonFormatter
from app.jobs import cloudvision_scheduler as scheduler_job
from app.jobs.domains.base import STATUS_FAILED, JobOutcome
from app.jobs.domains.grafana_job import GrafanaDomainJob

FAKE_TOKEN = "cv-fake-configured-token-for-cv-19-009"


@contextmanager
def captured(logger_name: str) -> Iterator[io.StringIO]:
    """Everything the named logger emits, through both production formatters."""
    stream = io.StringIO()
    logger = logging.getLogger(logger_name)
    handlers = []
    for formatter in (JsonFormatter(), HumanFormatter()):
        handler = logging.StreamHandler(stream)
        handler.setFormatter(formatter)
        logger.addHandler(handler)
        handlers.append(handler)
    try:
        yield stream
    finally:
        for handler in handlers:
            logger.removeHandler(handler)


def configured() -> Settings:
    return Settings(
        grafana_url="https://grafana.example.test",
        grafana_service_account_token=FAKE_TOKEN,
        grafana_dci_dashboard_uid="dci-dash",
        grafana_dci_panel_ids="1",
    )


def test_a_crash_inside_the_grafana_job_logs_a_traceback_without_the_token() -> None:
    def exploding_factory(config: Any) -> Any:
        raise RuntimeError(f"could not build the client with token {config.token}")

    job = GrafanaDomainJob(configured(), service_factory=exploding_factory)
    with captured("app.jobs.domains.grafana_job") as stream:
        outcome = scheduler_job.run_job(job, trigger=scheduler_job.TRIGGER_INTERVAL)

    output = stream.getvalue()
    assert outcome.status == STATUS_FAILED
    assert "grafana_job_crashed" in output
    assert "Traceback" in output
    assert FAKE_TOKEN not in output


def test_the_scheduler_fallback_does_not_print_it_either() -> None:
    """A job that raises past its own handler reaches `run_job`'s traceback."""
    GrafanaDomainJob(configured())  # a configured job registers its token

    class Escaping:
        domain = "grafana"
        enabled = True

        def run_once(self, *, trigger: str) -> JobOutcome:
            raise RuntimeError(f"escaped with Authorization: Bearer {FAKE_TOKEN}")

    with captured("app.jobs.cloudvision_scheduler") as stream:
        outcome = scheduler_job.run_job(Escaping(), trigger=scheduler_job.TRIGGER_INTERVAL)

    output = stream.getvalue()
    assert outcome.status == STATUS_FAILED
    assert "cloudvision_job_crashed" in output
    assert "Traceback" in output
    assert FAKE_TOKEN not in output
