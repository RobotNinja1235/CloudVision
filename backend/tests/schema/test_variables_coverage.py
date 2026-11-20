"""Can the form a request's dialog shows be believed as it is?

An empty "form fields" section means the request has no answers - or that nobody has read its form.
The dialog says which, from the database alone: the hourly plan reads the catalogue variables from
a baseline, up to its last complete answer, and a request outside that (or read while the instance's
answer was cut off) can have a form the dialog does not hold.
"""

from __future__ import annotations

import dataclasses
from collections.abc import Iterator
from datetime import UTC, datetime, timedelta
from typing import Any

import pytest
from sqlalchemy import Engine, text
from sqlalchemy.orm import Session, sessionmaker

from app.models.sync import SyncRun
from app.services.dashboards import details, variables_coverage
from app.services.servicenow import registry
from tests.schema.test_record_facts import request_item
from tests.schema.test_record_facts_local import MTOM, cover

pytestmark = [pytest.mark.integration, pytest.mark.usefixtures("variables_plan_on")]

NOW = datetime(2026, 10, 18, 12, 0, tzinfo=UTC)
BASELINE = NOW - timedelta(days=10)
READ_THROUGH = NOW - timedelta(hours=1)


@pytest.fixture(autouse=True)
def _clean(schema_engine: Engine) -> Iterator[None]:
    def empty() -> None:
        with schema_engine.begin() as connection:
            database = connection.execute(text("SELECT current_database()")).scalar_one()
            if "test" not in database.lower():
                raise RuntimeError(f"refusing to delete from {database!r}")
            connection.execute(
                text("TRUNCATE sc_req_item, request_item_variables, request_variables CASCADE")
            )
            connection.execute(text("DELETE FROM servicenow_feed_rows"))
            connection.execute(text("DELETE FROM servicenow_feed_baselines"))
            connection.execute(text("DELETE FROM sync_state WHERE source_name = 'servicenow_feed'"))
            connection.execute(text("DELETE FROM sync_runs WHERE run_type = 'variables_sync'"))

    empty()
    yield
    empty()


@pytest.fixture
def factory(schema_engine: Engine) -> sessionmaker[Session]:
    return sessionmaker(schema_engine, expire_on_commit=False)


def state_of(factory: sessionmaker[Session], opened_at: datetime | None) -> dict[str, Any]:
    with factory() as session:
        return variables_coverage.variables_coverage(session, opened_at=opened_at)


def run(factory: sessionmaker[Session], status: str, **extra: object) -> None:
    with factory() as session, session.begin():
        session.add(
            SyncRun(
                source_name="servicenow_feed",
                source_table=MTOM,
                run_type="variables_sync",
                status=status,
                started_at=NOW,
                extra=dict(extra),
            )
        )


class TestWhatTheDialogCanSayAboutTheForm:
    def test_without_a_baseline_nothing_is_read_and_it_says_so(
        self, factory: sessionmaker[Session]
    ) -> None:
        assert state_of(factory, NOW)["state"] == variables_coverage.STATE_NO_BASELINE

    def test_a_request_the_plan_reads_is_covered(self, factory: sessionmaker[Session]) -> None:
        cover(factory, MTOM, baseline=BASELINE, read_through=READ_THROUGH)

        found = state_of(factory, NOW - timedelta(days=2))

        assert found["state"] == variables_coverage.STATE_COVERED
        assert found["blockage"] is None

    def test_a_request_older_than_the_baseline_may_be_missing_fields(
        self, factory: sessionmaker[Session]
    ) -> None:
        cover(factory, MTOM, baseline=BASELINE, read_through=READ_THROUGH)

        found = state_of(factory, BASELINE - timedelta(days=1))

        assert found["state"] == variables_coverage.STATE_BEFORE_BASELINE
        assert found["baseline"] == BASELINE.isoformat()

    def test_a_request_newer_than_what_has_been_read_is_not_read_yet(
        self, factory: sessionmaker[Session]
    ) -> None:
        cover(factory, MTOM, baseline=BASELINE, read_through=READ_THROUGH)

        assert (
            state_of(factory, READ_THROUGH + timedelta(minutes=5))["state"]
            == variables_coverage.STATE_NOT_READ_YET
        )

    def test_the_last_attempt_that_did_not_complete_is_said(
        self, factory: sessionmaker[Session]
    ) -> None:
        cover(factory, MTOM, baseline=BASELINE, read_through=READ_THROUGH)
        run(factory, "failed", blockage="incomplete_response")

        found = state_of(factory, NOW - timedelta(days=2))

        assert found["state"] == variables_coverage.STATE_BLOCKED
        assert found["blockage"] == "incomplete_response"

    def test_a_later_complete_attempt_clears_it(self, factory: sessionmaker[Session]) -> None:
        cover(factory, MTOM, baseline=BASELINE, read_through=READ_THROUGH)
        run(factory, "failed", blockage="blocked_capacity")
        run(factory, "succeeded", blockage=None)

        assert (
            state_of(factory, NOW - timedelta(days=2))["state"] == variables_coverage.STATE_COVERED
        )

    def test_a_source_the_registry_switches_off_says_nothing_at_all(
        self, factory: sessionmaker[Session]
    ) -> None:
        """With the plan off the variables ride the request's own read: there is no second read
        whose coverage could be doubted, so no state and no note (the old 'off' note is false)."""
        cover(factory, MTOM, baseline=BASELINE, read_through=READ_THROUGH)
        off = dataclasses.replace(
            registry.get_registry().source("request_variables"), enabled=False
        )

        with registry.use_registry(request_variables=off):
            found = state_of(factory, NOW - timedelta(days=2))

        assert found is None

    def test_a_request_with_no_open_time_is_not_judged_out_of_range(
        self, factory: sessionmaker[Session]
    ) -> None:
        cover(factory, MTOM, baseline=BASELINE, read_through=READ_THROUGH)

        assert state_of(factory, None)["state"] == variables_coverage.STATE_COVERED


class TestTheDialogCarriesIt:
    def test_a_request_detail_has_the_coverage(
        self, factory: sessionmaker[Session], schema_engine: Engine
    ) -> None:
        with factory() as session:
            request_item(session, "a" * 32, opened_at=NOW - timedelta(days=1))
            session.commit()

        with factory() as session:
            detail = details.request_item(session, "a" * 32)

        assert detail is not None
        assert detail["variables"] == []
        assert detail["variables_coverage"]["state"] == variables_coverage.STATE_NO_BASELINE
