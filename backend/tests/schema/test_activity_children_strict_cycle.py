"""What one strict slot costs each table, and what it still teaches the copy.

A deployment runs the children cycle in the strict single-request mode (the default): a table is
asked once per hourly slot. A changed related row used to cost a second request - the refresh read
the same table again after the detection had already spent its budget - and a slot in which 129
child rows changed sent 20 requests where an idle one sends 13. The strict cycle now learns a
changed row from the one request its table gets, and these tests pin the whole cycle for that:

* each table is asked once; the Change table is not asked at all; the run record says so;
* the rows of the answer are stored complete, a row that moved is filed under its new activity,
  and no activity is left waiting for a refresh nothing would do;
* an activity created after the streams started is published with its rows once every stream has
  read through the cycle - never by a stream that was blocked - and an older one is counted, not
  guessed;
* the files window is one list: no halves, no pages, farther activities counted as not listed;
* a file's bytes are stored without a second request to the files table, for the version the list
  observed, and replaced by the next slot's list if the file changed meanwhile.

Real PostgreSQL and the in-memory instance of :mod:`activity_children_support`, which honours the
queries it is sent. What this proves is what CloudVision asks and stores - not what a particular
ServiceNow instance does.
"""

from __future__ import annotations

from collections.abc import Iterator
from datetime import timedelta

import pytest
from sqlalchemy import Engine, delete, update
from sqlalchemy.orm import Session, sessionmaker

from app.models.activity_children import ActivityChildState
from app.models.servicenow import ChangeRequest
from app.models.servicenow_plans import CLAIM_FAILED
from app.models.sync import SyncState
from app.services.activity_children import window_files
from app.services.activity_children.mapping import SOURCE_NAME
from app.services.sync import watermark
from app.services.sync.results import BLOCKED_CAPACITY

from .activity_children_support import sys_id
from .attachment_world import (
    CHANGE,
    EXECUTION,
    V1,
    V2,
    V3,
    A,
    B,
    C,
    change_file,
    put_file,
    service,
    stored_of,
    wipe,
    world,
)
from .strict_cycle_world import (
    FILES,
    SECOND,
    add_activity,
    asked,
    budgeted,
    child_rows,
    claims,
    client_that_alters,
    last_run_metadata,
    run,
    states,
    step,
    stream,
    synced,
    wipe_budget,
)

pytestmark = pytest.mark.integration

HOUR = timedelta(hours=1)
#: A file version older than any position of the files read: only its activity's being pulled
#: finds it.
UNSEEN = "2026-10-03 09:00:00"
D = sys_id("d")
E = sys_id("1")


@pytest.fixture
def session_factory(schema_engine: Engine) -> Iterator[sessionmaker[Session]]:
    yield sessionmaker(bind=schema_engine, expire_on_commit=False)


@pytest.fixture(autouse=True)
def clean(schema_engine: Engine) -> Iterator[None]:
    def wipe_all() -> None:
        wipe(schema_engine)
        wipe_budget(schema_engine)
        # The Change mirror's own position, which `pulled` writes: another module's test must not
        # find it (the watermark table ships empty).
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


def pulled(
    session_factory: sessionmaker[Session], moments: dict[str, timedelta], *, before: timedelta
) -> None:
    """The Change mirror pulled these activities (each at ``SECOND + offset``); the files read's two
    positions stand ``before`` earlier, as after the previous slot."""
    with session_factory() as session:
        for activity, offset in moments.items():
            session.get(ChangeRequest, activity).sys_updated_on = SECOND + offset  # type: ignore[union-attr]
        newest = SECOND + max(moments.values())
        watermark.set_watermark(session, source_table="change_request", watermark=newest)
        for table in (window_files.COHORT_POSITION, window_files.FILES_POSITION):
            watermark.set_watermark(
                session, source_table=table, watermark=SECOND - before, source_name=SOURCE_NAME
            )
        session.commit()


def stamp(offset: timedelta) -> str:
    """A ``sys_updated_on`` as the instance writes it, ``offset`` after the first slot."""
    return (SECOND + offset).strftime("%Y-%m-%d %H:%M:%S")


class TestAChangedRowCostsNoExtraRequest:
    @pytest.mark.parametrize("window", [False, True], ids=["files-stream", "files-window"])
    def test_each_table_is_asked_once_and_the_change_is_not_read(
        self, session_factory: sessionmaker[Session], schema_engine: Engine, window: bool
    ) -> None:
        fake = synced(session_factory)
        fake.put(EXECUTION, step(2, A, "Verify", updated="2026-10-06 12:06:00"))
        fake.put(EXECUTION, step(3, B, "Cut over", updated="2026-10-06 12:07:00"))
        put_file(fake, 1, A, "plan.txt", b"the plan", version=V2)
        before = asked(fake)

        result = run(budgeted(fake, session_factory, activity_files_window_enabled=window))

        after = asked(fake)
        assert result.status == "succeeded"
        assert {table: after[table] - before[table] for table in after} == {
            CHANGE: 0,
            EXECUTION: 1,
            FILES: 1,
        }
        # The run says the same, from what the transport saw rather than from the claims.
        assert last_run_metadata(schema_engine)["requests_by_table"] == {EXECUTION: 1, FILES: 1}

    def test_the_rows_are_stored_complete_and_nothing_is_left_waiting(
        self, session_factory: sessionmaker[Session]
    ) -> None:
        fake = synced(session_factory)
        fake.put(EXECUTION, step(2, A, "Verify", updated="2026-10-06 12:06:00"))
        fake.put(EXECUTION, step(3, B, "Cut over", updated="2026-10-06 12:07:00"))

        result = run(budgeted(fake, session_factory))

        held = child_rows(session_factory)
        assert held[sys_id("e", 2)].activity_sys_id == A
        assert held[sys_id("e", 2)].values["u_subject"]["value"] == "Verify"
        assert held[sys_id("e", 3)].values["u_subject"]["value"] == "Cut over"
        assert held[sys_id("e", 3)].collected_at == SECOND
        assert stream(result, EXECUTION).rows_applied == 2
        assert (result.refreshed, result.failed) == (0, 0)
        # Nothing was marked to be read again: no activity is waiting for a refresh.
        assert all(state.dirty_since is None for state in states(session_factory).values())
        assert result.remaining == 0

    def test_a_row_that_moved_is_filed_under_its_new_activity_by_itself(
        self, session_factory: sessionmaker[Session]
    ) -> None:
        fake = synced(session_factory)
        fake.put(EXECUTION, step(2, A, "Verify", updated="2026-10-06 12:06:00"))
        run(budgeted(fake, session_factory))
        assert child_rows(session_factory)[sys_id("e", 2)].activity_sys_id == A

        fake.put(EXECUTION, step(2, C, "Verify", updated=stamp(HOUR)))
        run(budgeted(fake, session_factory, now=SECOND + HOUR))

        held = child_rows(session_factory)
        assert held[sys_id("e", 2)].activity_sys_id == C
        assert sum(1 for r in held.values() if r.activity_sys_id == A) == 1  # only step 1 is left

    def test_a_row_applied_from_the_delta_is_the_row_a_refresh_would_store(
        self, session_factory: sessionmaker[Session]
    ) -> None:
        fake = synced(session_factory)
        fake.put(EXECUTION, step(2, A, "Verify", updated="2026-10-06 12:06:00"))
        run(budgeted(fake, session_factory))
        applied = child_rows(session_factory)[sys_id("e", 2)]

        # The authoritative path - the catch-up's refresh - reads the same row again.
        with session_factory() as session, session.begin():
            session.execute(
                update(ActivityChildState)
                .where(ActivityChildState.activity_sys_id == A)
                .values(dirty_since=SECOND)
            )
        run(budgeted(fake, session_factory, now=SECOND + HOUR, strict=False))

        refreshed = child_rows(session_factory)[sys_id("e", 2)]
        assert refreshed.collected_at == SECOND + HOUR  # it was read again, not kept
        for attribute in (
            "section_key",
            "activity_sys_id",
            "values",
            "source_created_at",
            "source_updated_at",
            "mapping_version",
            "missing_at",
        ):
            assert getattr(refreshed, attribute) == getattr(applied, attribute), attribute

    def test_a_slot_with_no_change_applies_nothing_and_still_asks_once(
        self, session_factory: sessionmaker[Session]
    ) -> None:
        fake = synced(session_factory)
        before = asked(fake)

        result = run(budgeted(fake, session_factory))

        assert result.status == "succeeded"
        assert stream(result, EXECUTION).rows_applied == 0
        assert asked(fake)[EXECUTION] - before[EXECUTION] == 1
        assert asked(fake)[CHANGE] == before[CHANGE]


class TestARowThatBecameVisibleLate:
    def test_the_overlap_recovers_a_row_behind_the_position(
        self, session_factory: sessionmaker[Session]
    ) -> None:
        fake = synced(session_factory)
        fake.put(EXECUTION, step(2, A, "Verify", updated="2026-10-06 12:06:00"))
        run(budgeted(fake, session_factory))
        assert sys_id("e", 2) in child_rows(session_factory)

        # A transaction that committed after the timestamp it stamped: the row carries 12:05 and
        # appears only now, behind the position the first slot left at 12:06.
        fake.put(EXECUTION, step(3, A, "Committed late", updated="2026-10-06 12:05:00"))
        result = run(budgeted(fake, session_factory, now=SECOND + HOUR))

        assert result.status == "succeeded"
        assert sys_id("e", 3) in child_rows(session_factory)

    def test_a_replayed_row_changes_nothing(self, session_factory: sessionmaker[Session]) -> None:
        fake = synced(session_factory)
        fake.put(EXECUTION, step(2, A, "Verify", updated="2026-10-06 12:06:00"))
        run(budgeted(fake, session_factory))
        held = child_rows(session_factory)[sys_id("e", 2)]

        later = run(budgeted(fake, session_factory, now=SECOND + HOUR))

        again = child_rows(session_factory)[sys_id("e", 2)]
        assert later.status == "succeeded"
        assert (again.values, again.source_updated_at, again.activity_sys_id) == (
            held.values,
            held.source_updated_at,
            held.activity_sys_id,
        )
        assert all(state.dirty_since is None for state in states(session_factory).values())


class TestAnActivityCreatedAfterTheStreamsStarted:
    def test_it_is_published_with_its_rows_by_the_cycle_that_read_them(
        self, session_factory: sessionmaker[Session]
    ) -> None:
        fake = synced(session_factory)
        run(budgeted(fake, session_factory))  # the first slot that is strict: records the start
        add_activity(session_factory, D, created=SECOND + timedelta(minutes=20))
        fake.put(EXECUTION, step(9, D, "Prepare", updated=stamp(timedelta(minutes=25))))
        assert D not in states(session_factory)

        result = run(budgeted(fake, session_factory, now=SECOND + HOUR))

        held = states(session_factory)[D]
        assert result.published_new == 1
        assert held.synced_at == SECOND + HOUR and held.dirty_since is None
        assert child_rows(session_factory)[sys_id("e", 9)].activity_sys_id == D
        assert result.remaining == 0

    def test_an_older_activity_is_counted_and_never_published_by_a_delta(
        self, session_factory: sessionmaker[Session]
    ) -> None:
        fake = synced(session_factory)
        add_activity(session_factory, E, created=SECOND - timedelta(days=3))

        first = run(budgeted(fake, session_factory))
        later = run(budgeted(fake, session_factory, now=SECOND + HOUR))

        assert (first.published_new, later.published_new) == (0, 0)
        assert E not in states(session_factory)
        assert later.remaining == 1  # the status says there is one waiting for the catch-up

    def test_a_blocked_stream_publishes_nothing_and_the_next_slot_does(
        self, session_factory: sessionmaker[Session]
    ) -> None:
        fake = synced(session_factory)
        run(budgeted(fake, session_factory))
        add_activity(session_factory, D, created=SECOND + timedelta(minutes=20))
        for n in range(10, 14):
            fake.put(EXECUTION, step(n, D, f"step {n}", updated=stamp(timedelta(minutes=30))))

        blocked = run(budgeted(fake, session_factory, now=SECOND + HOUR, limit=3))

        assert stream(blocked, EXECUTION).blockage == BLOCKED_CAPACITY
        assert blocked.published_new == 0 and D not in states(session_factory)
        assert not any(r.activity_sys_id == D for r in child_rows(session_factory).values())

        later = run(budgeted(fake, session_factory, now=SECOND + 2 * HOUR, limit=50))

        assert later.published_new == 1 and states(session_factory)[D].synced_at is not None
        assert sum(1 for r in child_rows(session_factory).values() if r.activity_sys_id == D) == 4

    def test_a_row_that_arrives_before_its_activity_is_kept_until_the_activity_comes(
        self, session_factory: sessionmaker[Session]
    ) -> None:
        fake = synced(session_factory)
        run(budgeted(fake, session_factory))
        fake.put(EXECUTION, step(9, D, "Prepare", updated=stamp(timedelta(minutes=25))))

        early = run(budgeted(fake, session_factory, now=SECOND + HOUR))

        assert child_rows(session_factory)[sys_id("e", 9)].activity_sys_id == D
        assert early.published_new == 0  # the mirror does not hold D yet

        add_activity(session_factory, D, created=SECOND + timedelta(minutes=20))
        later = run(budgeted(fake, session_factory, now=SECOND + 2 * HOUR))

        assert later.published_new == 1 and states(session_factory)[D].synced_at is not None


class TestTheFilesWindowIsOneList:
    def test_more_activities_than_one_list_may_name_wait_for_the_next_slot_and_are_not_read_now(
        self, session_factory: sessionmaker[Session]
    ) -> None:
        fake = world(session_factory)
        files = {activity: put_file(fake, n, activity, f"f{n}.txt", b"x", version=V1)
                 for n, activity in enumerate((A, B, C), start=1)}  # fmt: skip
        assert service(fake, session_factory).run_cycle().status == "succeeded"
        for n, activity in enumerate((A, B, C), start=1):
            # A version older than the files read's own window: only its activity being pulled
            # finds it.
            change_file(fake, files[activity], name=f"renamed {n}.txt", version=UNSEEN)
        # The round pulled all three, A first and C last.
        pulled(
            session_factory,
            {A: -timedelta(minutes=30), B: -timedelta(minutes=20), C: -timedelta(minutes=10)},
            before=HOUR,
        )
        before = asked(fake)

        result = run(
            budgeted(
                fake,
                session_factory,
                activity_files_window_enabled=True,
                activity_files_window_max_activities=2,
            )
        )

        window = result.files_window
        assert window is not None and window.complete is False
        assert (window.listed_activities, window.truncated, window.list_requests) == (2, 1, 1)
        assert asked(fake)[FILES] - before[FILES] == 1
        # The two oldest were listed and refreshed; the newest is the next slot's - nothing is lost.
        names = {
            activity: stored_of(session_factory, files[activity])[0].file_name  # type: ignore[union-attr]
            for activity in (A, B, C)
        }
        assert names == {A: "renamed 1.txt", B: "renamed 2.txt", C: "f3.txt"}

        later = run(
            budgeted(
                fake,
                session_factory,
                now=SECOND + HOUR,
                activity_files_window_enabled=True,
                activity_files_window_max_activities=2,
            )
        )

        assert later.files_window is not None and later.files_window.truncated == 0
        assert stored_of(session_factory, files[C])[0].file_name == "renamed 3.txt"  # type: ignore[union-attr]

    def test_a_list_that_is_not_shown_to_be_complete_is_not_split_and_changes_nothing(
        self, session_factory: sessionmaker[Session], schema_engine: Engine
    ) -> None:
        fake = world(session_factory)
        file_id = put_file(fake, 1, A, "plan.txt", b"x", version=V1)
        assert service(fake, session_factory).run_cycle().status == "succeeded"
        change_file(fake, file_id, name="renamed.txt", version=V2)
        # The round pulled all three activities.
        pulled(
            session_factory,
            {A: -timedelta(minutes=30), B: -timedelta(minutes=20), C: -timedelta(minutes=10)},
            before=HOUR,
        )
        before = asked(fake)
        client = client_that_alters(fake, FILES, lambda r: r.headers.pop("X-Total-Count", None))

        result = run(
            budgeted(fake, session_factory, client=client, activity_files_window_enabled=True)
        )

        window = result.files_window
        assert window is not None and window.state == "failed"
        assert (window.list_requests, window.incomplete_activities) == (1, 3)
        assert asked(fake)[FILES] - before[FILES] == 1  # not halves, not a second try
        assert stored_of(session_factory, file_id)[0].file_name == "plan.txt"  # type: ignore[union-attr]
        assert claims(schema_engine)[FILES] == CLAIM_FAILED
        # No position moved: the next slot asks for the same activities again.
        with session_factory() as session:
            assert (
                watermark.get_watermark(
                    session, source_table=window_files.COHORT_POSITION, source_name=SOURCE_NAME
                )
                == SECOND - HOUR
            )
            session.commit()

    def test_an_activity_a_file_moved_away_from_is_not_marked_to_be_read_again(
        self, session_factory: sessionmaker[Session]
    ) -> None:
        fake = world(session_factory)
        file_id = put_file(fake, 1, A, "plan.txt", b"x", version=V1)
        assert service(fake, session_factory).run_cycle().status == "succeeded"
        change_file(fake, file_id, activity=B, version=V2)

        result = run(budgeted(fake, session_factory, activity_files_window_enabled=True))

        assert stored_of(session_factory, file_id)[0].activity_sys_id == B  # type: ignore[union-attr]
        # Nothing in a strict cycle would read A again; a mark would only stay for ever.
        assert all(state.dirty_since is None for state in states(session_factory).values())
        assert result.remaining == 0


class TestTheBytesNeedNoSecondRequest:
    def test_a_new_file_is_stored_for_the_version_the_list_saw(
        self, session_factory: sessionmaker[Session]
    ) -> None:
        fake = synced(session_factory)
        file_id = put_file(fake, 1, A, "plan.txt", b"the plan", version=V2)
        before = asked(fake)

        result = run(budgeted(fake, session_factory, activity_files_window_enabled=True))

        file, stored = stored_of(session_factory, file_id)
        assert file is not None and stored is not None
        assert bytes(stored.content) == b"the plan"
        assert stored.source_updated_raw == V2 and file.content_status == "available"
        assert result.attachments is not None
        assert (result.attachments.download_requests, result.attachments.revalidation_requests) == (
            1,
            0,
        )
        # The list is the files table's one request; the version check was never a second one.
        assert asked(fake)[FILES] - before[FILES] == 1

    def test_an_operators_catch_up_still_checks_the_versions_after_the_downloads(
        self, session_factory: sessionmaker[Session]
    ) -> None:
        fake = synced(session_factory)
        put_file(fake, 1, A, "plan.txt", b"the plan", version=V2)

        result = run(budgeted(fake, session_factory, strict=False))

        assert result.attachments is not None
        assert result.attachments.revalidation_requests == 1

    def test_a_file_edited_during_its_download_is_replaced_by_the_next_slot(
        self, session_factory: sessionmaker[Session]
    ) -> None:
        fake = synced(session_factory)
        file_id = sys_id("f", 1)

        def edit_meanwhile() -> None:
            change_file(fake, file_id, body=b"the new plan", version=V3)
            fake.blobs[file_id].on_request = None

        put_file(fake, 1, A, "plan.txt", b"the plan", version=V2, on_request=edit_meanwhile)

        first = run(budgeted(fake, session_factory, activity_files_window_enabled=True))

        _, stored = stored_of(session_factory, file_id)
        assert first.attachments is not None and first.attachments.changed_during_download == 0
        assert stored is not None and stored.source_updated_raw == V2  # what the list observed
        assert bytes(stored.content) == b"the plan"

        second = run(
            budgeted(fake, session_factory, now=SECOND + HOUR, activity_files_window_enabled=True)
        )

        file, stored = stored_of(session_factory, file_id)
        assert second.status == "succeeded"
        assert file is not None and stored is not None
        assert stored.source_updated_raw == V3 and bytes(stored.content) == b"the new plan"
        assert file.content_status == "available"
