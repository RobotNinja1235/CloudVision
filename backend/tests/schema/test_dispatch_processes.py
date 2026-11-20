"""The budget holds across processes, not only across threads (T04).

Two calls in one process prove nothing about a lock between processes. Here six separate Python
processes ask for the same claimed table at the same instant, each with a gate of its own and
each with its own far side that counts what actually reaches it. Exactly one request is sent
among them; the other five are refused before they leave. Real PostgreSQL, shared by all.
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
import time
from collections.abc import Iterator
from datetime import UTC, datetime
from pathlib import Path

import pytest
from sqlalchemy import Engine, text
from sqlalchemy.orm import Session, sessionmaker

from app.services.sync.slots import SlotBudget

pytestmark = pytest.mark.integration

HOST = "processes.service-now.test"
NOW = datetime(2026, 10, 19, 10, 20, 30, tzinfo=UTC)
BACKEND = Path(__file__).resolve().parents[2]
WORKERS = 6


@pytest.fixture(autouse=True)
def _clean(schema_engine: Engine) -> Iterator[None]:
    def empty() -> None:
        with schema_engine.begin() as connection:
            connection.execute(text("DELETE FROM servicenow_dispatches"))
            connection.execute(text("DELETE FROM servicenow_request_claims"))
            connection.execute(
                text("DELETE FROM sync_state WHERE source_name = 'servicenow_schedule'")
            )

    empty()
    yield
    empty()


def test_exactly_one_of_several_processes_sends(schema_engine: Engine) -> None:
    factory: sessionmaker[Session] = sessionmaker(schema_engine, expire_on_commit=False)
    budget = SlotBudget(factory, interval_seconds=3600, source_instance=HOST, clock=lambda: NOW)
    assert budget.claim("incident").granted
    start_at = time.time() + 6.0  # long enough for every interpreter to be up and waiting
    environment = {
        **os.environ,
        "DATABASE_URL": schema_engine.url.render_as_string(hide_password=False),
        "WORKER_HOST": HOST,
        "WORKER_NOW": NOW.isoformat(),
        "WORKER_START_AT": str(start_at),
    }

    workers = [
        subprocess.Popen(  # noqa: S603 - fixed argv, no shell
            [sys.executable, "-m", "tests.schema.dispatch_worker"],
            cwd=BACKEND,
            env=environment,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
        )
        for _ in range(WORKERS)
    ]
    answers = []
    for worker in workers:
        out, err = worker.communicate(timeout=120)
        assert worker.returncode == 0, err[-2000:]
        answers.append(json.loads(out.strip().splitlines()[-1]))

    assert sorted(item["outcome"] for item in answers) == sorted(
        ["sent"] + ["already_dispatched"] * (WORKERS - 1)
    )
    assert sum(item["reached"] for item in answers) == 1
    with schema_engine.connect() as connection:
        admitted = connection.execute(
            text("SELECT count(*) FROM servicenow_dispatches WHERE admitted")
        ).scalar_one()
        refused = connection.execute(
            text("SELECT count(*) FROM servicenow_dispatches WHERE NOT admitted")
        ).scalar_one()
        dispatched = connection.execute(
            text("SELECT dispatch_count FROM servicenow_request_claims")
        ).scalar_one()
    assert (admitted, refused, dispatched) == (1, WORKERS - 1, 1)
