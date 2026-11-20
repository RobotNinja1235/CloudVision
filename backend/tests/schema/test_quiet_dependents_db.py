"""The activity cycle does not ask a dependent table that its parent gives no reason to ask.

The owner's rule (2026-11-07): when the parent table's output is empty - no activity was updated -
the requests to the tables that hang on the activities, the six related tables and the files list,
are not made at all, however long that lasts. The rule is
:mod:`app.services.sync.quiet` (pure, pinned in ``tests/sync/test_quiet_dependents.py``); here it is
run through the real strict hourly cycle, on real PostgreSQL and the in-memory instance, counted at
the transport. What is pinned:

* a quiet hour sends **nothing** to the skipped tables, spends **no claim** on them, leaves their
  **positions** where they were, and is not a failure - and the run record says why;
* skipping only waits: the first read that is sent after it asks for **the whole gap**, so a change
  made only on a dependent (the case a quiet parent cannot see) is learned when the parent moves -
  never lost, and never forced by an age;
* only the parent (or a correctness reason: a first look, a failed read to retry, the switch off)
  sends a read - not a table that returned rows last time, not an activity planned around now,
  not a position that is old - and the explicit catch-up, which is not the strict cycle, asks
  everything.
"""

from __future__ import annotations

from collections.abc import Iterator
from datetime import datetime, timedelta

import pytest
from sqlalchemy import Engine, delete
from sqlalchemy.orm import Session, sessionmaker

from app.models.servicenow import ChangeRequest
from app.models.sync import SyncState
from app.services.activity_children import window_files
from app.services.activity_children.mapping import SOURCE_NAME
from app.services.activity_children.service import CycleResult
from app.services.sync import quiet, watermark

from .activity_children_support import sys_id
from .attachment_world import CHANGE, EXECUTION, NOW, A, B, C, wipe
from .strict_cycle_world import (
    FILES,
    SECOND,
    asked,
    child_rows,
    claims,
    client_that_alters,
    client_that_alters_the_walk,
    cursor_of_stream,
    detections,
    last_run_metadata,
    run,
    step,
    stream,
    synced,
    wipe_budget,
)
from .strict_cycle_world import (
    budgeted as budgeted_without_waiting,
)

pytestmark = pytest.mark.integration

HOUR = timedelta(hours=1)


def budgeted(*args: object, **kwargs: object) -> object:
    """The cycle with the waiting rule on - these tests are about it."""
    kwargs.setdefault("dependent_quiet_enabled", True)
    return budgeted_without_waiting(*args, **kwargs)  # type: ignore[arg-type]


@pytest.fixture
def session_factory(schema_engine: Engine) -> Iterator[sessionmaker[Session]]:
    yield sessionmaker(bind=schema_engine, expire_on_commit=False)


@pytest.fixture(autouse=True)
def clean(schema_engine: Engine) -> Iterator[None]:
    def wipe_all() -> None:
        wipe(schema_engine)
        wipe_budget(schema_engine)
        with schema_engine.begin() as connection:
            connection.execute(
                delete(SyncState).where(
                    SyncState.source_name == "servicenow",
                    SyncState.source_table == "change_request",
                )
            )

    wipe_all()
    yield
    wipe_all()


def at(hours: float) -> datetime:
    """A round ``hours`` after the first slot's start (the first slot is ``SECOND``)."""
    return SECOND + timedelta(hours=hours)


def decisions(result: CycleResult) -> dict[str, str | None]:
    assert result.detect is not None
    return {s.stream: s.decision for s in result.detect.streams}


class TestAQuietHourSendsNothing:
    def test_a_stream_nothing_gives_a_reason_for_is_not_asked_and_keeps_its_position(
        self, session_factory: sessionmaker[Session], schema_engine: Engine
    ) -> None:
        fake = synced(session_factory, activity_files_window_enabled=False)
        before = asked(fake)
        position = cursor_of_stream(session_factory, EXECUTION)

        result = run(budgeted(fake, session_factory, activity_files_window_enabled=False))

        assert result.status == "succeeded"
        assert asked(fake) == before  # not one request: the Change, the stream, the files
        skipped = stream(result, EXECUTION)
        assert skipped.status == "skipped"
        assert skipped.blockage == quiet.QUIET_DEPENDENT
        assert skipped.decision == quiet.SKIP_QUIET
        assert cursor_of_stream(session_factory, EXECUTION) == position
        # No claim was spent on a request that was not made.
        assert EXECUTION not in claims(schema_engine)

    def test_the_run_record_says_why(
        self, session_factory: sessionmaker[Session], schema_engine: Engine
    ) -> None:
        fake = synced(session_factory, activity_files_window_enabled=False)

        run(budgeted(fake, session_factory, activity_files_window_enabled=False))

        recorded = {s["stream"]: s for s in last_run_metadata(schema_engine)["streams"]}
        assert recorded[EXECUTION]["status"] == "skipped"
        assert recorded[EXECUTION]["blockage"] == quiet.QUIET_DEPENDENT
        assert recorded[EXECUTION]["decision"] == quiet.SKIP_QUIET

    def test_the_files_list_is_not_asked_either(
        self, session_factory: sessionmaker[Session], schema_engine: Engine
    ) -> None:
        fake = synced(session_factory, activity_files_window_enabled=True)
        with session_factory() as session:
            for table in (window_files.COHORT_POSITION, window_files.FILES_POSITION):
                watermark.set_watermark(
                    session, source_table=table, watermark=NOW, source_name=SOURCE_NAME
                )
            session.commit()
        before = asked(fake)

        result = run(budgeted(fake, session_factory, activity_files_window_enabled=True))

        assert asked(fake)[FILES] == before[FILES]
        assert result.files_decision == quiet.SKIP_QUIET
        assert result.files_window is None  # no outcome: the page keeps speaking of the last list
        assert FILES not in claims(schema_engine)
        assert last_run_metadata(schema_engine)["files_decision"] == quiet.SKIP_QUIET


class TestSkippingOnlyWaits:
    def test_a_change_made_only_on_a_dependent_waits_for_the_parent_however_long(
        self, session_factory: sessionmaker[Session]
    ) -> None:
        """A child row changing says nothing about its parent: only the parent moving finds it."""
        fake = synced(session_factory, activity_files_window_enabled=False)
        position = cursor_of_stream(session_factory, EXECUTION)
        options = {"activity_files_window_enabled": False}

        run(budgeted(fake, session_factory, now=at(0), **options))
        fake.put(EXECUTION, step(2, A, "Verify", updated="2026-10-06 12:30:00"))
        for hours in (1, 2, 30, 24 * 14):  # an hour, a day, two weeks: no age sends the read
            waiting = run(budgeted(fake, session_factory, now=at(hours), **options))
            assert stream(waiting, EXECUTION).status == "skipped", hours
            assert stream(waiting, EXECUTION).decision == quiet.SKIP_QUIET, hours
        assert sys_id("e", 2) not in child_rows(session_factory)
        assert cursor_of_stream(session_factory, EXECUTION) == position

        with session_factory() as session:
            session.get(ChangeRequest, B).sys_updated_on = at(24 * 14 - 1)  # type: ignore[union-attr]
            session.commit()
        read = run(budgeted(fake, session_factory, now=at(24 * 14 + 1), **options))

        got = stream(read, EXECUTION)
        assert got.status == "succeeded" and got.decision == quiet.READ_PARENT_MOVED
        assert got.rows_applied == 1
        # The whole gap was asked for, from where the position had stayed (less the overlap).
        walk = detections(fake, EXECUTION)[-1]
        assert "sys_updated_on>=" in walk
        assert position is not None
        assert cursor_of_stream(session_factory, EXECUTION) != position  # and it moved on
        assert sys_id("e", 2) in child_rows(session_factory)

    def test_a_dependent_that_returned_rows_last_time_waits_too_when_the_parent_is_quiet(
        self, session_factory: sessionmaker[Session]
    ) -> None:
        fake = synced(session_factory, activity_files_window_enabled=False)
        options = {"activity_files_window_enabled": False}
        fake.put(EXECUTION, step(2, A, "Verify", updated="2026-10-06 12:05:00"))
        with session_factory() as session:
            session.get(ChangeRequest, B).sys_updated_on = at(0) - timedelta(minutes=10)  # type: ignore[union-attr]
            session.commit()
        first = run(budgeted(fake, session_factory, now=at(0), **options))
        assert stream(first, EXECUTION).rows_applied >= 1

        after = run(budgeted(fake, session_factory, now=at(1), **options))

        assert stream(after, EXECUTION).status == "skipped"
        assert stream(after, EXECUTION).decision == quiet.SKIP_QUIET


class TestAFailureIsTriedAgainAtTheNextSlot:
    """The runbook's rule (section 5): a failed request is not repeated in its round, and the next
    slot asks again from the position the table kept - whatever the parent says by then."""

    def test_a_stream_whose_last_read_failed_is_sent_again_though_the_parent_is_quiet(
        self, session_factory: sessionmaker[Session]
    ) -> None:
        fake = synced(session_factory, activity_files_window_enabled=False)
        options = {"activity_files_window_enabled": False}
        with session_factory() as session:  # the parent moved, so the first read is sent ...
            session.get(ChangeRequest, B).sys_updated_on = SECOND - timedelta(minutes=2)  # type: ignore[union-attr]
            session.commit()
        broken = client_that_alters_the_walk(fake, lambda r: r.headers.pop("X-Total-Count", None))
        failed = run(budgeted(fake, session_factory, client=broken, now=at(0), **options))
        assert stream(failed, EXECUTION).status == "failed"
        assert decisions(failed)[EXECUTION] == quiet.READ_PARENT_MOVED

        # ... and an hour on the parent is quiet again: nothing but the failure asks for the read.
        with session_factory() as session:
            session.get(ChangeRequest, B).sys_updated_on = SECOND - timedelta(days=30)  # type: ignore[union-attr]
            session.commit()
        again = run(budgeted(fake, session_factory, now=at(1), **options))

        assert decisions(again)[EXECUTION] == quiet.READ_RETRY
        assert stream(again, EXECUTION).status == "succeeded"

    def test_a_files_list_that_failed_is_sent_again_at_the_next_slot(
        self, session_factory: sessionmaker[Session]
    ) -> None:
        fake = synced(session_factory, activity_files_window_enabled=True)
        with session_factory() as session:
            for table in (window_files.COHORT_POSITION, window_files.FILES_POSITION):
                watermark.set_watermark(
                    session, source_table=table, watermark=NOW, source_name=SOURCE_NAME
                )
            session.get(ChangeRequest, B).sys_updated_on = NOW  # type: ignore[union-attr]
            session.commit()
        broken = client_that_alters(fake, FILES, lambda r: r.headers.pop("X-Total-Count", None))
        failed = run(
            budgeted(
                fake, session_factory, client=broken, now=at(0), activity_files_window_enabled=True
            )
        )
        assert failed.files_decision == quiet.READ_PARENT_MOVED
        assert failed.files_window is not None and failed.files_window.state == "failed"

        with session_factory() as session:
            session.get(ChangeRequest, B).sys_updated_on = NOW - timedelta(days=30)  # type: ignore[union-attr]
            session.commit()
        again = run(budgeted(fake, session_factory, now=at(1), activity_files_window_enabled=True))

        assert again.files_decision == quiet.READ_RETRY
        assert again.files_window is not None and again.files_window.state == "ok"


class TestOnlyTheParentOrACorrectnessReasonSendsTheRead:
    def test_an_activity_that_moved_since_the_position_sends_every_read(
        self, session_factory: sessionmaker[Session]
    ) -> None:
        fake = synced(session_factory, activity_files_window_enabled=False)
        with session_factory() as session:
            session.get(ChangeRequest, B).sys_updated_on = SECOND - timedelta(minutes=2)  # type: ignore[union-attr]
            session.commit()

        result = run(budgeted(fake, session_factory, activity_files_window_enabled=False))

        assert decisions(result)[EXECUTION] == quiet.READ_PARENT_MOVED
        assert stream(result, EXECUTION).status == "succeeded"

    def test_an_activity_planned_around_now_no_longer_keeps_the_hourly_rhythm(
        self, session_factory: sessionmaker[Session]
    ) -> None:
        # The world's first activity starts a day from NOW: the old guard sent the read for it.
        fake = synced(session_factory, activity_files_window_enabled=False)

        result = run(budgeted(fake, session_factory, activity_files_window_enabled=False))

        assert decisions(result)[EXECUTION] == quiet.SKIP_QUIET
        assert stream(result, EXECUTION).status == "skipped"

    def test_the_switch_off_asks_every_hour_as_before(
        self, session_factory: sessionmaker[Session]
    ) -> None:
        fake = synced(session_factory, activity_files_window_enabled=False)

        result = run(
            budgeted(
                fake,
                session_factory,
                activity_files_window_enabled=False,
                dependent_quiet_enabled=False,
            )
        )

        assert decisions(result)[EXECUTION] == quiet.READ_OFF
        assert stream(result, EXECUTION).status == "succeeded"

    def test_the_explicit_catch_up_is_not_the_strict_cycle_and_asks_everything(
        self, session_factory: sessionmaker[Session]
    ) -> None:
        fake = synced(session_factory, activity_files_window_enabled=False)
        before = len(detections(fake, EXECUTION))

        result = run(
            budgeted(fake, session_factory, strict=False, activity_files_window_enabled=False)
        )

        assert stream(result, EXECUTION).status == "succeeded"
        assert stream(result, EXECUTION).decision is None  # no decision was made
        assert len(detections(fake, EXECUTION)) == before + 1

    def test_a_stream_that_never_started_is_read(
        self, session_factory: sessionmaker[Session]
    ) -> None:
        """No cursor yet: the first look starts it, whatever the parent says."""
        fake = synced(session_factory, activity_files_window_enabled=False)
        with session_factory() as session:
            session.execute(delete(SyncState).where(SyncState.source_table == EXECUTION))
            session.commit()

        result = run(budgeted(fake, session_factory, activity_files_window_enabled=False))

        assert decisions(result)[EXECUTION] == quiet.READ_NEVER


def test_the_names_the_tests_use_exist() -> None:
    assert {CHANGE, EXECUTION, FILES} == {"change_request", "u_perform_change", "sys_attachment"}
    assert {A, B, C}
