"""When the files' bytes are fetched: at start-up, every ten minutes, at night, or by hand.

Executed against real PostgreSQL. There is one synchronisation workflow, and these tests pin
how the files' bytes ride on it:

* the work is *data*, not a scan: whatever a run did not finish - because it was out of time
  or bytes, or because the process died - is simply still the same query next time, and
  nothing starts over after a restart;
* an unchanged start-up downloads nothing, and the nightly comparison downloads only what is
  missing or older, with a larger budget than a ten-minute cycle;
* two executions never overlap: the one that does not get the lock reports it and asks
  ServiceNow nothing;
* the nightly comparison runs once per local date, in its early-morning window, and a missed
  one is not made up by day - no request is made for it.
"""

from __future__ import annotations

import contextvars
import threading
import time
from collections.abc import Iterator
from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy import Engine, select
from sqlalchemy.orm import Session, sessionmaker

from app.models.sync import SyncRun
from app.services.activity_children import content
from app.services.activity_children.mapping import SOURCE_NAME
from app.services.activity_children.service import LOCK_KEY
from app.services.sync.locking import advisory_lock

from .attachment_world import (
    INSTANCE,
    NOW,
    A,
    B,
    downloads_of,
    put_file,
    service,
    stored_of,
    wipe,
    world,
)

pytestmark = pytest.mark.integration

MINUTE = timedelta(minutes=1)


@pytest.fixture
def session_factory(schema_engine: Engine) -> Iterator[sessionmaker[Session]]:
    yield sessionmaker(bind=schema_engine, expire_on_commit=False)


@pytest.fixture(autouse=True)
def clean(schema_engine: Engine) -> Iterator[None]:
    wipe(schema_engine)
    yield
    wipe(schema_engine)


def later(minutes: float) -> datetime:
    return NOW + timedelta(minutes=minutes)


def runs(session_factory: sessionmaker[Session]) -> list[SyncRun]:
    with session_factory() as session:
        rows = list(
            session.execute(
                select(SyncRun).where(SyncRun.source_name == SOURCE_NAME).order_by(SyncRun.id)
            ).scalars()
        )
        session.expunge_all()
        session.commit()
    return rows


class TestTheBackfill:
    def test_it_is_bounded_resumes_after_a_restart_and_never_starts_over(
        self, session_factory: sessionmaker[Session]
    ) -> None:
        fake = world(session_factory)
        ids = [put_file(fake, n, A, f"f{n}.bin", bytes([n]) * 100) for n in range(1, 8)]
        # A budget of 250 bytes and a round of two files: each run takes what it may.
        limits = {
            "activity_attachments_cycle_max_bytes": 250,
            "activity_attachments_round_files": 2,
        }

        first = service(fake, session_factory, **limits).run_cycle()

        assert first.attachments is not None
        assert first.attachments.stopped_by == "bytes"
        assert first.attachments.downloaded_new == 4  # two rounds, the second crossing 250
        assert first.attachments.remaining == 3
        done = {i for i in ids if stored_of(session_factory, i)[1] is not None}
        assert len(done) == 4

        # Every later run is a new process with a new service: the same query, the next files.
        seen = set(done)
        for minutes in (10, 20, 30):
            result = service(fake, session_factory, now=later(minutes), **limits).run_cycle()
            assert result.attachments is not None
            finished = {i for i in ids if stored_of(session_factory, i)[1] is not None}
            assert finished >= seen
            seen = finished
            if len(seen) == len(ids):
                break

        assert seen == set(ids)
        # Not one file was fetched twice, from the first run to the last.
        assert sorted(fake.downloads()) == sorted(ids)
        # And once complete, a cycle is a lightweight check.
        quiet = service(fake, session_factory, now=later(60), **limits).run_cycle()
        assert quiet.attachments is not None and quiet.attachments.examined == 0
        assert sorted(fake.downloads()) == sorted(ids)

    def test_a_run_that_is_out_of_time_says_it_is_behind_instead_of_running_on(
        self, session_factory: sessionmaker[Session]
    ) -> None:
        fake = world(session_factory)
        ids = [put_file(fake, n, A, f"slow{n}.bin", b"s" * 50) for n in range(1, 5)]
        for file_id in ids:
            fake.blobs[file_id].on_request = lambda: time.sleep(0.7)

        started = time.monotonic()
        result = service(
            fake,
            session_factory,
            activity_attachments_cycle_budget_seconds=1,
            activity_attachments_round_files=1,
            activity_attachments_concurrency=1,
        ).run_cycle()
        took = time.monotonic() - started

        assert result.attachments is not None
        assert result.attachments.stopped_by == "time"
        assert 0 < result.attachments.downloaded_new < 4
        assert result.attachments.remaining == 4 - result.attachments.downloaded_new
        assert result.attachments.oldest_remaining_seconds is not None
        assert took < 6  # bounded, not "until it is done"
        # The run record says it too - where an operator looks.
        (cycle,) = [r for r in runs(session_factory) if r.run_type == "activity_children_sync"]
        assert cycle.extra["attachments"]["stopped_by"] == "time"
        assert cycle.extra["attachments"]["remaining"] == result.attachments.remaining

    def test_files_added_changed_and_removed_while_it_runs_are_all_handled(
        self, session_factory: sessionmaker[Session]
    ) -> None:
        from .attachment_world import V2, change_file, remove_file

        fake = world(session_factory)
        ids = [put_file(fake, n, A, f"f{n}.bin", bytes([n]) * 100) for n in range(1, 7)]
        limits = {
            "activity_attachments_cycle_max_bytes": 150,
            "activity_attachments_round_files": 2,
        }
        service(fake, session_factory, **limits).run_cycle()

        # Between runs of the backfill: one more arrives, one is edited, one is deleted.
        added = put_file(fake, 7, B, "added.bin", b"\x07" * 100, version=V2)
        pending = [i for i in ids if stored_of(session_factory, i)[1] is None]
        change_file(fake, pending[0], body=b"edited while waiting", version=V2)
        remove_file(fake, pending[1])
        for minutes in (10, 20, 30, 40, 50):
            service(fake, session_factory, now=later(minutes), **limits).run_cycle()

        for file_id in ids + [added]:
            file, stored = stored_of(session_factory, file_id)
            assert file is not None
            if file_id == pending[1]:
                continue  # the only one of its siblings to vanish: applied, or held, never half
            assert stored is not None, file_id
        _, edited = stored_of(session_factory, pending[0])
        assert edited is not None and bytes(edited.content) == b"edited while waiting"


class TestStartUp:
    def test_an_unchanged_start_up_downloads_nothing(
        self, session_factory: sessionmaker[Session]
    ) -> None:
        fake = world(session_factory)
        for n in range(1, 4):
            put_file(fake, n, A, f"f{n}.txt", f"body {n}".encode())
        service(fake, session_factory).run_cycle()
        asked = downloads_of(fake)

        # The process restarts: a new service, the same database - the start-up cycle.
        start_up = service(fake, session_factory, now=later(3)).run_cycle(trigger="startup")

        assert start_up.status == "succeeded"
        assert start_up.attachments is not None and start_up.attachments.examined == 0
        assert downloads_of(fake) == asked

    def test_a_process_that_died_mid_publication_leaves_work_the_next_start_completes(
        self, session_factory: sessionmaker[Session], monkeypatch: pytest.MonkeyPatch
    ) -> None:
        class Killed(BaseException):
            """What a terminated process looks like to the code it interrupts."""

        fake = world(session_factory)
        ids = [put_file(fake, n, A, f"f{n}.txt", f"body {n}".encode()) for n in range(1, 4)]
        real = content.publish
        calls: list[str] = []

        def dies_on_the_second(*args: object, **kwargs: object) -> str:
            calls.append("publish")
            if len(calls) == 2:
                raise Killed
            return real(*args, **kwargs)  # type: ignore[arg-type]

        monkeypatch.setattr(content, "publish", dies_on_the_second)
        with pytest.raises(Killed):
            service(fake, session_factory, activity_attachments_round_files=1).run_cycle()
        monkeypatch.undo()

        # One file made it, the run is still marked running, the metadata of all is published.
        assert sum(1 for i in ids if stored_of(session_factory, i)[1] is not None) == 1
        assert [r.status for r in runs(session_factory)] == ["running"]

        # Much later - past the abandonment time - a new process starts. The dead run was
        # opened by the *real* clock (the audit row stamps its own start), so "much later"
        # is measured from the real now, not from the fixed NOW the rest of the world uses.
        restarted = service(
            fake, session_factory, now=datetime.now(UTC) + timedelta(hours=3)
        ).run_cycle(trigger="startup")

        assert restarted.status == "succeeded"
        assert all(stored_of(session_factory, i)[1] is not None for i in ids)
        statuses = [r.status for r in runs(session_factory)]
        assert statuses[0] == "failed" and statuses[-1] == "succeeded"  # the dead run was closed
        assert "abandoned" in (runs(session_factory)[0].error_summary or "")


class TestNoOverlap:
    def test_a_run_that_does_not_get_the_lock_says_so_and_asks_servicenow_nothing(
        self, session_factory: sessionmaker[Session], schema_engine: Engine
    ) -> None:
        fake = world(session_factory)
        put_file(fake, 1, A, "f.txt", b"body")

        with advisory_lock(schema_engine, LOCK_KEY, component="test") as held:
            assert held
            other = service(fake, session_factory, engine=schema_engine)
            results = [
                other.run_cycle(),
                other.run_attachments(),
                other.run_reconcile(force=True),
            ]

        assert [r.status for r in results] == ["already_running"] * 3
        assert fake.requests == []

    def test_a_manual_run_during_a_scheduled_one_does_not_duplicate_the_work(
        self, session_factory: sessionmaker[Session], schema_engine: Engine
    ) -> None:
        fake = world(session_factory)
        file_id = put_file(fake, 1, A, "f.txt", b"body")
        in_flight, proceed = threading.Event(), threading.Event()

        def stall() -> None:
            in_flight.set()
            assert proceed.wait(timeout=30)

        fake.blobs[file_id].on_request = stall
        scheduled: dict[str, object] = {}
        thread = threading.Thread(
            target=lambda: scheduled.update(
                result=service(fake, session_factory, engine=schema_engine).run_cycle(
                    trigger="schedule"
                )
            ),
            context=contextvars.copy_context(),
        )
        thread.start()
        try:
            assert in_flight.wait(timeout=30)
            manual = service(fake, session_factory, engine=schema_engine).run_attachments()
            assert manual.status == "already_running"
        finally:
            proceed.set()
            thread.join(timeout=60)

        assert scheduled["result"].status == "succeeded"  # type: ignore[attr-defined]
        assert downloads_of(fake, file_id) == 1  # one download, by the one that held the lock
        _, stored = stored_of(session_factory, file_id)
        assert stored is not None and bytes(stored.content) == b"body"


class TestTheNightlyComparison:
    JERUSALEM_NIGHT = datetime(2026, 10, 7, 0, 30, tzinfo=UTC)  # 03:30 in Jerusalem (UTC+3)

    def test_it_repairs_what_is_missing_with_a_larger_budget_and_skips_what_is_complete(
        self, session_factory: sessionmaker[Session]
    ) -> None:
        fake = world(session_factory)
        ids = [put_file(fake, n, A, f"f{n}.bin", bytes([n]) * 100) for n in range(1, 9)]
        limits = {
            "activity_attachments_cycle_max_bytes": 250,
            "activity_attachments_round_files": 1,
        }
        day = service(fake, session_factory, **limits).run_cycle()
        assert day.attachments is not None and day.attachments.remaining == 5
        asked = list(fake.downloads())

        night = service(fake, session_factory, now=self.JERUSALEM_NIGHT, **limits).run_reconcile(
            trigger="schedule"
        )

        assert night.status == "succeeded"
        assert night.attachments is not None and night.attachments.remaining == 0
        assert night.attachments.downloaded_new == 5  # only what was missing
        assert sorted(fake.downloads()) == sorted(ids)  # and nothing was fetched twice
        assert len(fake.downloads()) == len(asked) + 5

    def test_it_runs_once_per_local_date_and_a_missed_night_is_not_made_up_by_day(
        self, session_factory: sessionmaker[Session]
    ) -> None:
        fake = world(session_factory)
        put_file(fake, 1, A, "f.txt", b"body")
        night = self.JERUSALEM_NIGHT

        first = service(fake, session_factory, now=night).run_reconcile(trigger="schedule")
        again = service(fake, session_factory, now=night + timedelta(hours=1)).run_reconcile(
            trigger="schedule"
        )
        next_night = service(fake, session_factory, now=night + timedelta(days=1)).run_reconcile(
            trigger="schedule"
        )
        asked = len(fake.requests)
        # Day after, at noon in Jerusalem, when the night was missed: not run, and not asked.
        missed = service(
            fake, session_factory, now=night + timedelta(days=2, hours=9)
        ).run_reconcile(trigger="schedule")

        assert (first.status, first.local_date) == ("succeeded", "2026-10-07")
        assert (again.status, again.reason) == ("not_due", "already_done_today")
        assert (next_night.status, next_night.local_date) == ("succeeded", "2026-10-08")
        assert (missed.status, missed.reason) == ("not_due", "outside_window")
        assert len(fake.requests) == asked

    def test_it_keeps_its_date_across_the_night_the_clocks_go_back(
        self, session_factory: sessionmaker[Session]
    ) -> None:
        fake = world(session_factory)
        put_file(fake, 1, A, "f.txt", b"body")
        # 2026-10-25: Israel moves to standard time. 03:30 that morning is 01:30Z.
        before = datetime(2026, 10, 24, 0, 30, tzinfo=UTC)  # 03:30 IDT on the 24th
        after = datetime(2026, 10, 25, 1, 30, tzinfo=UTC)  # 03:30 IST on the 25th

        one = service(fake, session_factory, now=before).run_reconcile(trigger="schedule")
        two = service(fake, session_factory, now=after).run_reconcile(trigger="schedule")

        assert (one.local_date, two.local_date) == ("2026-10-24", "2026-10-25")
        assert (one.status, two.status) == ("succeeded", "succeeded")

    def test_a_night_whose_inventory_failed_removes_nothing_and_is_retried_in_the_window(
        self, session_factory: sessionmaker[Session]
    ) -> None:
        fake = world(session_factory)
        file_id = put_file(fake, 1, A, "only.txt", b"body")
        service(fake, session_factory).run_cycle()
        fake.store["sys_attachment"] = []  # the account sees nothing...
        fake.failing["sys_attachment"] = 403  # ...and is refused besides

        failed = service(fake, session_factory, now=self.JERUSALEM_NIGHT).run_reconcile(
            trigger="schedule"
        )
        file, stored = stored_of(session_factory, file_id)
        assert failed.status != "succeeded"
        assert file is not None and file.missing_at is None and stored is not None

        # The retry, still inside the window, once the source answers (and still empty).
        del fake.failing["sys_attachment"]
        retry = service(
            fake, session_factory, now=self.JERUSALEM_NIGHT + timedelta(minutes=40)
        ).run_reconcile(trigger="schedule")
        file, stored = stored_of(session_factory, file_id)
        assert retry.status in {"succeeded", "partial"}
        # An empty answer for a file the activity held is *held back*, not applied.
        assert file is not None and file.missing_at is None and stored is not None


class TestTheStatusIsReadable:
    def test_what_waits_and_for_how_long_is_counted_in_one_cheap_read(
        self, session_factory: sessionmaker[Session]
    ) -> None:
        fake = world(session_factory)
        for n in range(1, 4):
            put_file(fake, n, A, f"f{n}.txt", f"b{n}".encode(), status=500 if n == 3 else 200)
        put_file(fake, 9, B, "huge.bin", b"h", size=str(26_214_401))
        service(fake, session_factory).run_cycle()

        counts = content.content_counts(session_factory, INSTANCE)
        outstanding, oldest = content.backlog(session_factory, INSTANCE, later(30))

        assert counts.files == 4
        assert (counts.available, counts.failed, counts.oversize, counts.pending) == (2, 1, 1, 0)
        assert counts.stored_bytes == 4
        assert outstanding == 1  # the failed one; the oversize one is not work
        assert oldest is not None and oldest >= 0
