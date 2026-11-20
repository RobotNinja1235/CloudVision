"""Which version of a file is stored, and when the bytes are fetched again.

Executed against real PostgreSQL and an in-memory ServiceNow that honours the queries the
synchronisation really sends and serves each file's bytes. What is pinned is the version
logic, which is easy to get quietly wrong:

* the source's ``sys_updated_on`` - and nothing the copy invents - says that a file
  changed; an unchanged file whose bytes are stored is not fetched again, whatever else
  happens (a replayed cursor, a restart, the nightly comparison);
* a file whose bytes are missing is fetched even though its metadata is old, and a
  download that failed stays work after the cursor has moved on;
* a file is its instance and its ``sys_id`` - not its name: the same name is two files,
  a re-upload under a new ``sys_id`` is a new file;
* what is stored is only ever replaced by what was received whole, and an older version
  never replaces a newer one.
"""

from __future__ import annotations

import contextvars
import hashlib
import io
import threading
from collections.abc import Iterator
from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy import Engine, select
from sqlalchemy.orm import Session, sessionmaker

from app.models.activity_children import ActivityChildState
from app.services.activity_children import content
from app.services.activity_children.mapping import SOURCE_NAME
from app.services.activity_children.service import ActivityChildrenSyncService
from app.services.activity_coordination import detail, record_db
from app.services.sync.watermark import get_watermark

from .attachment_world import (
    INSTANCE,
    NOW,
    V1,
    V2,
    V3,
    A,
    B,
    C,
    change_file,
    downloads_of,
    put_file,
    remove_file,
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


def sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def when(text: str) -> datetime:
    return datetime.strptime(text, "%Y-%m-%d %H:%M:%S").replace(tzinfo=UTC)


class TestANewFile:
    def test_its_bytes_are_stored_whole_with_the_version_they_belong_to(
        self, session_factory: sessionmaker[Session]
    ) -> None:
        fake = world(session_factory)
        body = bytes(range(256)) * 40  # every byte value, 10 KiB
        file_id = put_file(fake, 1, A, "perfect.bin", body, content_type="application/octet-stream")

        result = service(fake, session_factory).run_cycle()

        assert result.status == "succeeded"
        file, stored = stored_of(session_factory, file_id)
        assert file is not None and stored is not None
        assert bytes(stored.content) == body
        assert (stored.byte_count, stored.sha256) == (len(body), sha(body))
        # The version is the *source's* - its sys_updated_on, as parsed and as written.
        assert stored.source_updated_at == when(V1) and stored.source_updated_raw == V1
        assert (stored.file_name, stored.content_type) == (
            "perfect.bin",
            "application/octet-stream",
        )
        assert (file.content_status, file.content_failure, file.content_failure_count) == (
            "available",
            None,
            0,
        )
        assert file.source_instance == INSTANCE == stored.source_instance
        assert result.attachments is not None
        assert (result.attachments.downloaded_new, result.attachments.failed) == (1, 0)
        assert downloads_of(fake, file_id) == 1

    def test_the_download_is_one_get_per_file_and_one_read_for_the_whole_round(
        self, session_factory: sessionmaker[Session]
    ) -> None:
        fake = world(session_factory)
        for n, activity in enumerate((A, A, B, C), start=1):
            put_file(fake, n, activity, f"f{n}.txt", f"body {n}".encode())

        result = service(fake, session_factory).run_cycle()

        assert result.attachments is not None
        # Four downloads, and ONE revalidation of the four versions - not four.
        assert result.attachments.download_requests == 4
        assert result.attachments.revalidation_requests == 1
        assert {r.method for r in fake.requests} == {"GET"}


class TestAnUnchangedFile:
    def test_it_is_not_downloaded_again_by_any_later_cycle(
        self, session_factory: sessionmaker[Session]
    ) -> None:
        fake = world(session_factory)
        file_id = put_file(fake, 1, A, "perfect.txt", b"hello")
        service(fake, session_factory).run_cycle()
        _, first = stored_of(session_factory, file_id)
        assert first is not None

        for minutes in (10, 20, 30):
            later = service(fake, session_factory, now=NOW + minutes * MINUTE).run_cycle()
            assert later.attachments is not None and later.attachments.examined == 0
            # The run says what it left alone: one file, current, skipped as unchanged.
            assert (
                later.attachments.files_total,
                later.attachments.files_current,
                later.attachments.unchanged_skipped,
            ) == (1, 1, 1)

        assert downloads_of(fake) == 1
        _, again = stored_of(session_factory, file_id)
        assert again is not None and again.published_at == first.published_at

    def test_a_replayed_cursor_does_not_download_it_either(
        self, session_factory: sessionmaker[Session]
    ) -> None:
        fake = world(session_factory)
        service(fake, session_factory).run_cycle()
        # Created after the first cycle, so the next cycle finds it by its own timestamp.
        file_id = put_file(fake, 1, B, "late.txt", b"late", version=V2)
        service(fake, session_factory, now=NOW + 10 * MINUTE).run_cycle()
        assert downloads_of(fake, file_id) == 1

        # A restart replays the cursor's overlap: the same row is seen again.
        for seconds in (1, 2):
            replay = service(
                fake, session_factory, now=NOW + 10 * MINUTE + timedelta(seconds=seconds)
            ).run_cycle()
            assert replay.attachments is not None and replay.attachments.examined == 0

        assert downloads_of(fake, file_id) == 1

    def test_the_nightly_comparison_does_not_download_it_either(
        self, session_factory: sessionmaker[Session]
    ) -> None:
        fake = world(session_factory)
        file_id = put_file(fake, 1, A, "perfect.txt", b"hello")
        service(fake, session_factory).run_cycle()

        night = service(fake, session_factory, now=NOW + 15 * 60 * MINUTE).run_reconcile(force=True)

        assert night.status == "succeeded"
        assert night.attachments is not None and night.attachments.examined == 0
        assert downloads_of(fake, file_id) == 1


class TestANewerVersion:
    def test_a_newer_sys_updated_on_replaces_the_bytes(
        self, session_factory: sessionmaker[Session]
    ) -> None:
        fake = world(session_factory)
        file_id = put_file(fake, 1, A, "perfect.txt", b"version one")
        service(fake, session_factory).run_cycle()

        change_file(fake, file_id, body=b"version two, longer", version=V2)
        result = service(fake, session_factory, now=NOW + 10 * MINUTE).run_cycle()

        file, stored = stored_of(session_factory, file_id)
        assert file is not None and stored is not None
        assert bytes(stored.content) == b"version two, longer"
        assert (stored.byte_count, stored.sha256) == (19, sha(b"version two, longer"))
        assert stored.source_updated_at == when(V2) and file.source_updated_at == when(V2)
        assert file.content_status == "available"
        assert result.attachments is not None and result.attachments.downloaded_updated == 1
        assert downloads_of(fake, file_id) == 2

    def test_the_same_name_with_a_newer_timestamp_is_still_a_newer_version(
        self, session_factory: sessionmaker[Session]
    ) -> None:
        fake = world(session_factory)
        file_id = put_file(fake, 1, A, "report.txt", b"old report")
        service(fake, session_factory).run_cycle()

        change_file(fake, file_id, body=b"new report", version=V2)  # name untouched
        service(fake, session_factory, now=NOW + 10 * MINUTE).run_cycle()

        _, stored = stored_of(session_factory, file_id)
        assert stored is not None and bytes(stored.content) == b"new report"

    def test_a_rename_is_carried_with_the_version_it_belongs_to(
        self, session_factory: sessionmaker[Session]
    ) -> None:
        fake = world(session_factory)
        file_id = put_file(fake, 1, A, "draft.txt", b"text")
        service(fake, session_factory).run_cycle()

        change_file(fake, file_id, name="final.txt", version=V2)
        service(fake, session_factory, now=NOW + 10 * MINUTE).run_cycle()

        file, stored = stored_of(session_factory, file_id)
        assert file is not None and stored is not None
        assert (file.file_name, stored.file_name) == ("final.txt", "final.txt")

    def test_identical_bytes_under_a_newer_version_advance_the_version_without_a_rewrite(
        self, session_factory: sessionmaker[Session], schema_engine: Engine
    ) -> None:
        from sqlalchemy import event

        fake = world(session_factory)
        file_id = put_file(fake, 1, A, "same.txt", b"unchanged bytes")
        service(fake, session_factory).run_cycle()

        statements: list[str] = []

        def capture(conn, cursor, statement, parameters, context, executemany) -> None:  # noqa: ANN001
            statements.append(statement)

        event.listen(schema_engine, "before_cursor_execute", capture)
        try:
            change_file(fake, file_id, version=V2)  # touched, bytes the same
            result = service(fake, session_factory, now=NOW + 10 * MINUTE).run_cycle()
        finally:
            event.remove(schema_engine, "before_cursor_execute", capture)

        file, stored = stored_of(session_factory, file_id)
        assert file is not None and stored is not None
        # The version advanced...
        assert stored.source_updated_at == when(V2) and file.content_status == "available"
        assert result.attachments is not None and result.attachments.identical_versions == 1
        # ...and the bytes were not written again: no statement sets the content column.
        import re

        rewrites = [
            s
            for s in statements
            if s.lstrip()
            .upper()
            .startswith(
                ("UPDATE ACTIVITY_ATTACHMENT_CONTENT", "INSERT INTO ACTIVITY_ATTACHMENT_CONTENT")
            )
            and re.search(r"(?<![a-z_])content\s*=", s, re.IGNORECASE)
        ]
        assert rewrites == []

    def test_a_parent_that_did_not_change_while_its_file_did_is_still_caught(
        self, session_factory: sessionmaker[Session]
    ) -> None:
        fake = world(session_factory)
        file_id = put_file(fake, 1, B, "perfect.txt", b"one")
        service(fake, session_factory).run_cycle()
        with session_factory() as session:
            parent_before = session.execute(
                select(detail.ChangeRequest.sys_updated_on).where(detail.ChangeRequest.sys_id == B)
            ).scalar_one()

        change_file(fake, file_id, body=b"two", version=V2)
        service(fake, session_factory, now=NOW + 10 * MINUTE).run_cycle()

        with session_factory() as session:
            parent_after = session.execute(
                select(detail.ChangeRequest.sys_updated_on).where(detail.ChangeRequest.sys_id == B)
            ).scalar_one()
        _, stored = stored_of(session_factory, file_id)
        assert parent_after == parent_before  # the Change itself was never touched
        assert stored is not None and bytes(stored.content) == b"two"


class TestWhatAFileIs:
    def test_two_files_with_one_name_are_two_files(
        self, session_factory: sessionmaker[Session]
    ) -> None:
        fake = world(session_factory)
        first = put_file(fake, 1, A, "report.txt", b"first")
        second = put_file(fake, 2, A, "report.txt", b"second")
        third = put_file(fake, 3, B, "report.txt", b"third")

        service(fake, session_factory).run_cycle()

        bodies = {
            i: bytes(stored_of(session_factory, i)[1].content) for i in (first, second, third)
        }  # type: ignore[union-attr]
        assert bodies == {first: b"first", second: b"second", third: b"third"}

    def test_a_reupload_under_a_new_identity_is_a_new_file_and_the_old_one_is_not_dropped_at_once(
        self, session_factory: sessionmaker[Session]
    ) -> None:
        fake = world(session_factory)
        old = put_file(fake, 1, A, "report.txt", b"old upload")
        service(fake, session_factory).run_cycle()

        remove_file(fake, old)
        new = put_file(fake, 2, A, "report.txt", b"new upload", version=V2)
        service(fake, session_factory, now=NOW + 10 * MINUTE).run_cycle()

        _, new_stored = stored_of(session_factory, new)
        old_file, old_stored = stored_of(session_factory, old)
        assert new_stored is not None and bytes(new_stored.content) == b"new upload"
        # The activity's only previous file vanished: that looks like a read problem as
        # much as a deletion, so it is held for confirmation, bytes and all.
        assert old_file is not None and old_file.missing_at is None
        assert old_stored is not None and bytes(old_stored.content) == b"old upload"
        with session_factory() as session:
            state = session.get(ActivityChildState, A)
            assert state is not None and "files" in state.pending_removals

        # Confirmed by a later complete read, long enough after the first.
        service(fake, session_factory, now=NOW + 7 * 60 * MINUTE).run_cycle()

        old_file, old_stored = stored_of(session_factory, old)
        assert old_file is not None and old_file.missing_at is not None
        assert old_stored is None  # the bytes of a deleted file are not kept
        _, new_stored = stored_of(session_factory, new)
        assert new_stored is not None

    def test_a_file_moved_to_another_activity_keeps_its_bytes_and_both_activities_refresh(
        self, session_factory: sessionmaker[Session]
    ) -> None:
        fake = world(session_factory)
        file_id = put_file(fake, 1, A, "moved.txt", b"travelling")
        service(fake, session_factory).run_cycle()

        change_file(fake, file_id, activity=B, version=V2)
        result = service(fake, session_factory, now=NOW + 10 * MINUTE).run_cycle()

        file, stored = stored_of(session_factory, file_id)
        assert file is not None and file.activity_sys_id == B
        assert stored is not None and bytes(stored.content) == b"travelling"
        assert result.attachments is not None and result.attachments.identical_versions == 1
        with session_factory() as session:
            states = {
                s.activity_sys_id: s for s in session.execute(select(ActivityChildState)).scalars()
            }
        assert states[A].dirty_since is None and states[B].dirty_since is None
        # A no longer lists it; B does.
        with session_factory() as session:
            records = record_db.read_records_db(
                session, detail.read_summaries(session, [A, B]), instance=INSTANCE
            )
        names = {
            key: [f.file_name for g in r.attachments.groups for f in g.files]
            for key, r in records.items()
        }
        assert names == {A: [], B: ["moved.txt"]}


class TestMissingBytes:
    def test_old_metadata_without_bytes_is_fetched_without_moving_any_watermark(
        self, session_factory: sessionmaker[Session], schema_engine: Engine
    ) -> None:
        from sqlalchemy import text

        fake = world(session_factory)
        ids = [put_file(fake, n, A, f"f{n}.txt", f"body {n}".encode()) for n in (1, 2)]
        service(fake, session_factory).run_cycle()
        # What a mirror that existed before the bytes did looks like: metadata, no content.
        with schema_engine.begin() as connection:
            connection.execute(text("DELETE FROM activity_attachment_content"))
            connection.execute(
                text(
                    "UPDATE activity_attachment_files SET content_status = 'pending', "
                    "content_failure = NULL, content_failure_count = 0, content_retry_after = NULL"
                )
            )
        with session_factory() as session:
            before = get_watermark(session, source_table="sys_attachment", source_name=SOURCE_NAME)
        asked = len(fake.requests)

        run = service(fake, session_factory, now=NOW + 20 * MINUTE).run_attachments()

        assert run.status == "succeeded"
        assert run.attachments is not None and run.attachments.downloaded_new == 2
        for file_id in ids:
            _, stored = stored_of(session_factory, file_id)
            assert stored is not None
        # No discovery was made and no cursor moved: the backfill is over the files, not
        # over a scan, and it asked for the two files and their one revalidation only.
        with session_factory() as session:
            after = get_watermark(session, source_table="sys_attachment", source_name=SOURCE_NAME)
        assert before == after
        assert len(fake.requests) - asked == 3
        assert not fake.calls_to("sys_dictionary")[asked:]


class TestAFailedDownload:
    def test_it_stays_work_after_the_cursor_has_moved_on_and_is_retried_when_the_backoff_ends(
        self, session_factory: sessionmaker[Session]
    ) -> None:
        fake = world(session_factory)
        file_id = put_file(fake, 1, A, "perfect.txt", b"hello", status=500)

        first = service(fake, session_factory).run_cycle()

        file, stored = stored_of(session_factory, file_id)
        assert stored is None
        assert file is not None
        assert (file.content_status, file.content_failure) == ("failed", "http_5xx")
        assert file.content_failure_count == 1 and file.content_retry_after is not None
        assert first.attachments is not None and first.attachments.failed == 1
        # The discovery cursor is past the file: nothing will "find" it again...
        with session_factory() as session:
            assert get_watermark(session, source_table="sys_attachment", source_name=SOURCE_NAME)
        # ...and within the back-off nothing is asked, either.
        asked = downloads_of(fake)
        service(fake, session_factory, now=NOW + 1 * MINUTE).run_cycle()
        assert downloads_of(fake) == asked

        # The source recovers; a *new process* (a new service object) finishes the job.
        fake.blobs[file_id].status = 200
        later = service(fake, session_factory, now=NOW + 10 * MINUTE).run_cycle()

        file, stored = stored_of(session_factory, file_id)
        assert stored is not None and bytes(stored.content) == b"hello"
        assert file is not None and file.content_status == "available"
        assert (file.content_failure, file.content_failure_count) == (None, 0)
        assert later.attachments is not None and later.attachments.downloaded_new == 1

    def test_the_backoff_grows_and_is_capped(self, session_factory: sessionmaker[Session]) -> None:
        fake = world(session_factory)
        file_id = put_file(fake, 1, A, "perfect.txt", b"hello", status=503)
        service(fake, session_factory).run_cycle()

        gaps: list[timedelta] = []
        clock = NOW
        for _ in range(8):
            file, _ = stored_of(session_factory, file_id)
            assert file is not None and file.content_retry_after is not None
            gaps.append(file.content_retry_after - clock)
            clock = file.content_retry_after
            service(
                fake, session_factory, now=clock, activity_attachments_retry_cap_minutes=30
            ).run_cycle()

        assert gaps[0] == 2 * MINUTE and gaps[1] == 4 * MINUTE
        assert max(gaps) == 30 * MINUTE  # capped
        assert gaps == sorted(gaps)

    def test_a_file_that_keeps_failing_does_not_stop_the_others_or_the_publication(
        self, session_factory: sessionmaker[Session]
    ) -> None:
        fake = world(session_factory)
        bad = put_file(fake, 1, A, "bad.txt", b"never", status=500)
        good = put_file(fake, 2, A, "good.txt", b"fine")

        result = service(fake, session_factory).run_cycle()

        assert result.status == "succeeded"
        _, good_stored = stored_of(session_factory, good)
        bad_file, bad_stored = stored_of(session_factory, bad)
        assert good_stored is not None and bad_stored is None
        assert bad_file is not None and bad_file.content_status == "failed"
        # The activity itself is published: its record is usable, with the file marked.
        with session_factory() as session:
            records = record_db.read_records_db(
                session, detail.read_summaries(session, [A]), instance=INSTANCE
            )
        states = {
            f.file_name: f.content_state for g in records[A].attachments.groups for f in g.files
        }
        assert states == {"bad.txt": "failed", "good.txt": "available"}


class TestFilesThatShareASecond:
    def test_every_file_of_a_shared_timestamp_is_found_across_pages(
        self, session_factory: sessionmaker[Session]
    ) -> None:
        fake = world(session_factory)
        service(fake, session_factory).run_cycle()
        ids = [
            put_file(
                fake, n, activity, f"f{n}.txt", f"body {n}".encode(), version="2026-10-06 12:05:00"
            )
            for n, activity in enumerate((A, B, C, A, B, C), start=1)
        ]

        result = service(
            fake, session_factory, now=NOW + 10 * MINUTE, activity_children_page_size=2
        ).run_cycle()

        assert result.status == "succeeded"
        for file_id in ids:
            file, stored = stored_of(session_factory, file_id)
            assert stored is not None and file is not None, file_id
            assert file.content_status == "available"
        assert sorted(fake.downloads()) == sorted(ids)  # each once


class TestAFileOfAnActivityNotMirroredYet:
    def test_it_is_not_lost_when_the_activity_arrives_after_the_cursor_passed_it(
        self, session_factory: sessionmaker[Session]
    ) -> None:
        late = "d" * 32
        fake = world(session_factory)
        fake.store["change_request"].append({"sys_id": late, "u_previous_a": ""})
        file_id = put_file(fake, 1, late, "waiting.txt", b"still here", version=V1)
        service(fake, session_factory).run_cycle()
        # The file is in the source and the cursor is past it, but its activity is not in
        # the mirror, so there is nothing to attach it to yet.
        assert stored_of(session_factory, file_id) == (None, None)

        from datetime import timedelta as _td

        from app.models.servicenow import ChangeRequest

        with session_factory() as session:
            session.add(
                ChangeRequest(
                    sys_id=late,
                    number="CHG0009999",
                    short_description="arrived late",
                    sys_created_on=NOW,
                    sys_updated_on=NOW,
                    u_state=-3,
                    u_type=0,
                    start_date=NOW + _td(days=1),
                    end_date=NOW + _td(days=1, hours=1),
                )
            )
            session.commit()
        service(fake, session_factory, now=NOW + 10 * MINUTE).run_cycle()

        file, stored = stored_of(session_factory, file_id)
        assert file is not None and stored is not None and bytes(stored.content) == b"still here"


class TestAnOlderWorkerCannotOverwriteANewerVersion:
    def _staged(self, work: content.Work, body: bytes) -> content.Staged:
        return content.Staged(work, io.BytesIO(body), len(body), sha(body), "text/plain")

    def test_publishing_an_older_version_over_a_newer_one_is_refused(
        self, session_factory: sessionmaker[Session]
    ) -> None:
        fake = world(session_factory)
        file_id = put_file(fake, 1, A, "perfect.txt", b"version one")
        service(fake, session_factory).run_cycle()
        change_file(fake, file_id, body=b"version two", version=V2)
        service(fake, session_factory, now=NOW + 10 * MINUTE).run_cycle()

        older = content.Work(file_id, A, when(V1), V1, 11, "perfect.txt", "text/plain", 0)
        outcome = content.publish(
            session_factory, INSTANCE, self._staged(older, b"version one"), None, now=NOW
        )

        assert outcome == content.STALE
        file, stored = stored_of(session_factory, file_id)
        assert stored is not None and bytes(stored.content) == b"version two"
        assert stored.source_updated_at == when(V2)
        assert file is not None and file.content_status == "available"

    def test_a_download_that_was_slow_while_a_newer_version_was_published_is_discarded(
        self, session_factory: sessionmaker[Session], monkeypatch: pytest.MonkeyPatch
    ) -> None:
        fake = world(session_factory)
        file_id = put_file(fake, 1, A, "perfect.txt", b"version one")
        # Metadata only: the file is known (observed at version one), its bytes are not.
        with monkeypatch.context() as patch:
            patch.setattr(
                ActivityChildrenSyncService,
                "_attachments",
                lambda self, **kw: content.ContentOutcome(),
            )
            service(fake, session_factory).run_cycle()
        assert stored_of(session_factory, file_id)[1] is None

        def run(attempts: int) -> content.ContentOutcome:
            return content.sync_attachment_content(
                fake.client(),
                session_factory,
                instance=INSTANCE,
                concurrency=1,
                round_files=4,
                budget_seconds=30,
                max_bytes=10_000_000,
                retry_cap_minutes=60,
                attempts_per_run=attempts,
                clock=lambda: NOW,
            )

        # Worker one has its request in flight when the source moves on and worker two
        # finishes first.
        in_flight, proceed = threading.Event(), threading.Event()

        def stall() -> None:
            in_flight.set()
            assert proceed.wait(timeout=30)

        fake.blobs[file_id].on_request = stall
        slow: dict[str, content.ContentOutcome] = {}
        thread = threading.Thread(
            target=lambda: slow.update(outcome=run(1)), context=contextvars.copy_context()
        )
        thread.start()
        try:
            assert in_flight.wait(timeout=30)
            change_file(fake, file_id, body=b"version two", version=V2)
            fake.blobs[file_id].on_request = None
            fast = run(2)
            assert fast.changed_during_download == 1 and fast.downloaded_new == 1
        finally:
            proceed.set()
            thread.join(timeout=60)

        # The slow worker received version one's bytes and found the source on version two.
        assert slow["outcome"].changed_during_download == 1
        assert slow["outcome"].downloaded == 0
        _, stored = stored_of(session_factory, file_id)
        assert stored is not None and bytes(stored.content) == b"version two"
        assert stored.source_updated_at == when(V2)


class TestTheSourceMovesDuringADownload:
    def test_nothing_mismatched_is_published_and_the_newer_version_follows_in_the_same_run(
        self, session_factory: sessionmaker[Session]
    ) -> None:
        fake = world(session_factory)
        file_id = put_file(fake, 1, A, "perfect.txt", b"version one")
        blob = fake.blobs[file_id]

        def edit_meanwhile() -> None:
            blob.on_request = None  # one edit
            change_file(fake, file_id, body=b"version two!", version=V2)

        blob.on_request = edit_meanwhile

        result = service(fake, session_factory).run_cycle()

        assert result.attachments is not None
        assert result.attachments.changed_during_download == 1
        file, stored = stored_of(session_factory, file_id)
        assert stored is not None and file is not None
        # Version one's bytes were received but never published under version two's name.
        assert bytes(stored.content) == b"version two!"
        assert stored.source_updated_at == when(V2) and file.source_updated_at == when(V2)
        assert downloads_of(fake, file_id) == 2

    def test_the_previous_valid_version_keeps_being_served_when_the_new_one_cannot_be_completed(
        self, session_factory: sessionmaker[Session]
    ) -> None:
        fake = world(session_factory)
        file_id = put_file(fake, 1, A, "perfect.txt", b"version one")
        service(fake, session_factory).run_cycle()
        blob = fake.blobs[file_id]

        change_file(fake, file_id, body=b"version two", version=V2)

        def edit_meanwhile() -> None:
            blob.on_request = None
            change_file(fake, file_id, body=b"version three", version=V3)

        blob.on_request = edit_meanwhile
        # One attempt per run: the run ends with the file still waiting for version three.
        result = service(
            fake,
            session_factory,
            now=NOW + 10 * MINUTE,
            activity_attachments_attempts_per_run=1,
        ).run_cycle()

        file, stored = stored_of(session_factory, file_id)
        assert result.attachments is not None and result.attachments.changed_during_download == 1
        assert stored is not None and bytes(stored.content) == b"version one"  # preserved
        assert stored.source_updated_at == when(V1)
        assert file is not None and file.source_updated_at == when(V3)
        assert file.content_status == "pending"
        with session_factory() as session:
            record = record_db.read_records_db(
                session, detail.read_summaries(session, [A]), instance=INSTANCE
            )[A]
        (shown,) = [f for g in record.attachments.groups for f in g.files]
        assert (shown.content_state, shown.update_state) == ("outdated", "pending")
        assert shown.stored_updated_at == when(V1) and shown.source_updated_at == when(V3)

        # The next permitted execution completes it.
        service(fake, session_factory, now=NOW + 20 * MINUTE).run_cycle()
        _, stored = stored_of(session_factory, file_id)
        assert stored is not None and bytes(stored.content) == b"version three"


class TestTheBytesCanBeSwitchedOff:
    """Keeping the files' bytes or not is the owner's choice, so it is a setting."""

    def test_no_download_request_is_made_and_the_metadata_is_still_kept(
        self, session_factory: sessionmaker[Session]
    ) -> None:
        fake = world(session_factory)
        file_id = put_file(fake, 1, A, "perfect.bin", b"hello")

        result = service(
            fake, session_factory, activity_attachments_download_enabled=False
        ).run_cycle()

        assert result.status == "succeeded"
        assert downloads_of(fake, file_id) == 0
        file, stored = stored_of(session_factory, file_id)
        assert file is not None and stored is None
        assert result.attachments is not None
        assert result.attachments.download_requests == 0
        assert result.attachments.stopped_by == "download_disabled"

    def test_switching_it_on_again_fetches_what_was_owed(
        self, session_factory: sessionmaker[Session]
    ) -> None:
        fake = world(session_factory)
        file_id = put_file(fake, 1, A, "perfect.bin", b"hello")
        service(fake, session_factory, activity_attachments_download_enabled=False).run_cycle()

        service(fake, session_factory).run_cycle()

        _file, stored = stored_of(session_factory, file_id)
        assert stored is not None and bytes(stored.content) == b"hello"
