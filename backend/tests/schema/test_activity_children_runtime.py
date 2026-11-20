"""One runner at a time, and how current the copy is - against real PostgreSQL.

The advisory lock is a database fact and so is the freshness read (it asks the
``sync_runs`` table what completed last), so neither can be shown honestly with a
mock.
"""

# ruff: noqa: F811 - the imported fixtures are used by name as test parameters

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy import Engine
from sqlalchemy.orm import Session, sessionmaker

from app.services.activity_children.freshness import Freshness, read_freshness
from app.services.activity_children.service import LOCK_KEY, ActivityChildrenSyncService
from app.services.sync.locking import advisory_lock

from .test_activity_children_sync import (  # noqa: F401 - fixtures
    EXECUTION,
    NOW,
    A,
    clean,
    full_world,
    service,
    session_factory,
    settings,
    step,
)

pytestmark = pytest.mark.integration


def test_a_second_runner_is_turned_away_by_the_lock(
    schema_engine: Engine, session_factory: sessionmaker[Session]
) -> None:
    fake = full_world(session_factory)
    svc = ActivityChildrenSyncService(
        fake.client(), session_factory, settings(), engine=schema_engine, clock=lambda: NOW
    )

    with advisory_lock(schema_engine, LOCK_KEY, component="test") as held:
        assert held
        cycle = svc.run_cycle()
        nightly = svc.run_reconcile(force=True)

    assert (cycle.status, cycle.reason) == ("already_running", "lock_held")
    assert nightly.status == "already_running"
    assert fake.requests == []  # a turned-away run touches nothing


class TestHowCurrentTheCopyIs:
    def read(self, session_factory: sessionmaker[Session], now: datetime) -> Freshness:
        with session_factory() as session:
            value = read_freshness(session, settings(), now=now)
            session.commit()
        return value

    def test_before_any_cycle_it_is_unknown_not_stale(
        self, session_factory: sessionmaker[Session]
    ) -> None:
        value = self.read(session_factory, NOW)

        assert value.state == "unknown"
        assert value.children_checked_at is None

    def test_a_recent_complete_cycle_is_fresh_and_an_old_one_is_stale(
        self, session_factory: sessionmaker[Session]
    ) -> None:
        fake = full_world(session_factory)
        assert service(fake, session_factory).run_cycle().status == "succeeded"

        soon = self.read(session_factory, datetime.now(UTC) + timedelta(minutes=2))
        later = self.read(session_factory, datetime.now(UTC) + timedelta(minutes=120))

        assert soon.state == "fresh"
        assert later.state == "stale"
        # Checked is not reconciled: nothing has compared deletions yet.
        assert soon.reconciled_at is None

    def test_the_last_problem_after_the_last_success_is_reported(
        self, session_factory: sessionmaker[Session]
    ) -> None:
        fake = full_world(session_factory)
        assert service(fake, session_factory).run_cycle().status == "succeeded"
        fake.failing["sys_attachment"] = 500
        fake.put(EXECUTION, step(8, A, "Another", updated="2026-10-06 12:06:00"))
        service(fake, session_factory, now=NOW + timedelta(minutes=10)).run_cycle()

        value = self.read(session_factory, datetime.now(UTC) + timedelta(minutes=2))

        assert value.last_error

    def test_a_failed_stream_is_named_and_a_failed_refresh_is_visible_on_the_record(
        self, session_factory: sessionmaker[Session]
    ) -> None:
        from app.services.activity_coordination import record_db

        fake = full_world(session_factory)
        assert service(fake, session_factory).run_cycle().status == "succeeded"
        fake.failing["sys_attachment"] = 500
        fake.put(EXECUTION, step(8, A, "Another", updated="2026-10-06 12:06:00"))
        service(fake, session_factory, now=NOW + timedelta(minutes=10)).run_cycle()

        value = self.read(session_factory, datetime.now(UTC) + timedelta(minutes=2))
        with session_factory() as session:
            publication = record_db.publications(session, [A, "f" * 32])

        assert value.failed_streams == ("sys_attachment",)
        # The record still shows what was published, and says the refresh failed.
        assert publication[A].published_at is not None
        assert publication[A].waiting and publication[A].refresh_failed
        # An activity nothing is known about is not "published", "waiting" or "failed".
        assert publication["f" * 32] == record_db.Publication(None, False, False)

    def test_a_clean_cycle_clears_the_failed_streams(
        self, session_factory: sessionmaker[Session]
    ) -> None:
        fake = full_world(session_factory)
        fake.failing["sys_attachment"] = 500
        service(fake, session_factory).run_cycle()
        fake.failing.clear()
        service(fake, session_factory, now=NOW + timedelta(minutes=3)).run_cycle()
        service(fake, session_factory, now=NOW + timedelta(minutes=13)).run_cycle()

        value = self.read(session_factory, datetime.now(UTC) + timedelta(minutes=2))

        assert value.failed_streams == ()
