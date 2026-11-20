"""What is stored is exactly what the source sent - or nothing - and what is served is one version.

Executed against real PostgreSQL, with committed transactions where visibility and races are
the point. What is pinned:

* the stored bytes are the source's bytes, byte for byte, and PostgreSQL itself rejects bytes
  that do not match their recorded length and SHA-256;
* a download that is cut short, mis-declared, over the limit, or whose version moved is never
  published, and the previous valid version keeps being served - described as what it is;
* the limit (25 MiB = 26,214,400 bytes) is enforced on the bytes that arrive: just below,
  exactly at and above it, with a header that lies, with none, and through compression;
* no transaction is open while a file downloads, a reader sees a whole version or the
  previous one, and two workers on one file leave one consistent result.
"""

from __future__ import annotations

import contextvars
import gzip
import hashlib
import io
import threading
from collections.abc import Iterator

import httpx
import pytest
from sqlalchemy import Engine, text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session, sessionmaker

from app.services.activity_children import content, refresh
from app.services.activity_children.service import ActivityChildrenSyncService
from app.services.activity_coordination import attachments as attachment_rules
from app.services.activity_coordination import detail, record_db

from .attachment_world import (
    INSTANCE,
    NOW,
    V2,
    A,
    change_file,
    downloads_of,
    put_file,
    service,
    stored_of,
    wipe,
    world,
)

pytestmark = pytest.mark.integration

MINUTE = 60
LIMIT = 10_000


@pytest.fixture
def session_factory(schema_engine: Engine) -> Iterator[sessionmaker[Session]]:
    yield sessionmaker(bind=schema_engine, expire_on_commit=False)


@pytest.fixture(autouse=True)
def clean(schema_engine: Engine) -> Iterator[None]:
    wipe(schema_engine)
    yield
    wipe(schema_engine)


@pytest.fixture
def small_limit(monkeypatch: pytest.MonkeyPatch) -> int:
    """The same code with a limit a test can step across cheaply."""
    for module in (attachment_rules, content, refresh):
        monkeypatch.setattr(module, "MAX_FILE_BYTES", LIMIT)
    return LIMIT


def sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def later(minutes: int):  # noqa: ANN201 - a datetime
    from datetime import timedelta

    return NOW + timedelta(minutes=minutes)


def the_record(session_factory: sessionmaker[Session]):  # noqa: ANN201
    with session_factory() as session:
        record = record_db.read_records_db(
            session, detail.read_summaries(session, [A]), instance=INSTANCE
        )[A]
        session.commit()
    return record


def shown(session_factory: sessionmaker[Session]):  # noqa: ANN201
    (only,) = [f for g in the_record(session_factory).attachments.groups for f in g.files]
    return only


class TestTheStoredBytes:
    def test_they_equal_the_source_bytes_byte_for_byte(
        self, session_factory: sessionmaker[Session], schema_engine: Engine
    ) -> None:
        fake = world(session_factory)
        body = (bytes(range(256)) + b"\x00\xff" * 50) * 97
        file_id = put_file(
            fake, 1, A, "all-bytes.bin", body, content_type="application/octet-stream"
        )

        service(fake, session_factory).run_cycle()

        _, stored = stored_of(session_factory, file_id)
        assert stored is not None and bytes(stored.content) == body
        with schema_engine.connect() as connection:
            length, digest = connection.execute(
                text(
                    "SELECT octet_length(content), encode(sha256(content), 'hex') "
                    "FROM activity_attachment_content WHERE sys_id = :id"
                ),
                {"id": file_id},
            ).one()
        assert (length, digest) == (len(body), sha(body)) == (stored.byte_count, stored.sha256)

    def test_an_empty_file_is_valid_content(self, session_factory: sessionmaker[Session]) -> None:
        fake = world(session_factory)
        file_id = put_file(fake, 1, A, "empty.txt", b"")

        result = service(fake, session_factory).run_cycle()

        file, stored = stored_of(session_factory, file_id)
        assert stored is not None and bytes(stored.content) == b""
        assert (stored.byte_count, stored.sha256) == (0, sha(b""))
        assert file is not None and file.content_status == "available"
        assert result.attachments is not None and result.attachments.downloaded_new == 1

    def test_postgresql_itself_rejects_bytes_that_do_not_match_their_digest_or_length(
        self, session_factory: sessionmaker[Session], schema_engine: Engine
    ) -> None:
        fake = world(session_factory)
        file_id = put_file(fake, 1, A, "perfect.txt", b"hello")
        service(fake, session_factory).run_cycle()

        for column, value in (("sha256", sha(b"other")), ("byte_count", 99)):
            with pytest.raises(IntegrityError), schema_engine.begin() as connection:
                connection.execute(
                    text(
                        f"UPDATE activity_attachment_content SET {column} = :v WHERE sys_id = :id"
                    ),  # noqa: S608
                    {"v": value, "id": file_id},
                )
        _, stored = stored_of(session_factory, file_id)
        assert stored is not None and bytes(stored.content) == b"hello"

    def test_the_content_of_a_file_goes_with_its_metadata_row(
        self, session_factory: sessionmaker[Session], schema_engine: Engine
    ) -> None:
        fake = world(session_factory)
        file_id = put_file(fake, 1, A, "perfect.txt", b"hello")
        service(fake, session_factory).run_cycle()

        with schema_engine.begin() as connection:
            connection.execute(
                text("DELETE FROM activity_attachment_files WHERE sys_id = :i"), {"i": file_id}
            )

        assert stored_of(session_factory, file_id) == (None, None)


class TestADownloadThatDoesNotComplete:
    @pytest.mark.parametrize(
        ("options", "classification"),
        [
            pytest.param({"declared": 5_000}, "truncated", id="shorter-than-declared"),
            pytest.param({"declared": 50}, "truncated", id="longer-than-declared"),
            pytest.param({"cut_after": 3_000}, "truncated", id="connection-closed-early"),
            pytest.param(
                {"cut_after": 3_000, "cut_with": httpx.ReadError},
                "connection",
                id="transport-failed-after-some-bytes",
            ),
            pytest.param({"status": 403}, "http_403", id="refused"),
            pytest.param({"status": 404}, "http_404", id="not-found"),
            pytest.param({"status": 429}, "http_429", id="rate-limited"),
            pytest.param({"status": 503}, "http_5xx", id="unavailable"),
        ],
    )
    def test_nothing_is_published_and_the_failure_is_a_word_not_a_message(
        self,
        session_factory: sessionmaker[Session],
        options: dict[str, object],
        classification: str,
    ) -> None:
        fake = world(session_factory)
        file_id = put_file(fake, 1, A, "perfect.bin", b"x" * 4_000, **options)

        result = service(fake, session_factory).run_cycle()

        file, stored = stored_of(session_factory, file_id)
        assert stored is None
        assert file is not None
        assert (file.content_status, file.content_failure) == ("failed", classification)
        assert file.content_failure_count == 1 and file.content_retry_after is not None
        assert result.attachments is not None and result.attachments.failed == 1
        assert result.attachments.failures == {classification: 1}
        # The activity is published all the same, with the file honestly marked.
        assert shown(session_factory).content_state == "failed"

    def test_a_size_the_source_did_not_report_for_these_bytes_is_not_published(
        self, session_factory: sessionmaker[Session]
    ) -> None:
        fake = world(session_factory)
        # The attachment record says 5 bytes; the download is 11. Which one is the file?
        file_id = put_file(fake, 1, A, "perfect.txt", b"hello world", size="5")

        service(fake, session_factory).run_cycle()

        file, stored = stored_of(session_factory, file_id)
        assert stored is None
        assert file is not None and file.content_failure == "size_mismatch"

    def test_a_file_the_source_stopped_listing_meanwhile_is_not_published_and_not_deleted(
        self, session_factory: sessionmaker[Session]
    ) -> None:
        fake = world(session_factory)
        file_id = put_file(fake, 1, A, "perfect.txt", b"hello")
        blob = fake.blobs[file_id]

        def vanish() -> None:
            blob.on_request = None
            fake.remove("sys_attachment", file_id)  # the record, not the bytes in flight

        blob.on_request = vanish

        service(fake, session_factory).run_cycle()

        file, stored = stored_of(session_factory, file_id)
        assert stored is None
        # One missing answer is a failed download - never a conclusion that it was deleted.
        assert file is not None and file.missing_at is None
        assert file.content_failure == "source_missing"

    def test_a_failed_revalidation_publishes_nothing(
        self, session_factory: sessionmaker[Session], monkeypatch: pytest.MonkeyPatch
    ) -> None:
        fake = world(session_factory)
        file_id = put_file(fake, 1, A, "perfect.txt", b"hello")
        monkeypatch.setattr(content, "_revalidate", lambda client, staged: None)

        service(fake, session_factory).run_cycle()

        file, stored = stored_of(session_factory, file_id)
        assert stored is None
        assert file is not None and file.content_failure == "revalidation_failed"

    def test_the_publication_is_one_transaction_so_a_failure_in_it_leaves_the_old_version(
        self, session_factory: sessionmaker[Session]
    ) -> None:
        fake = world(session_factory)
        file_id = put_file(fake, 1, A, "perfect.txt", b"version one")
        service(fake, session_factory).run_cycle()
        change_file(fake, file_id, body=b"version two", version=V2)
        service(fake, session_factory, now=later(10)).run_cycle()
        file_before, _ = stored_of(session_factory, file_id)
        assert file_before is not None

        # Bytes whose recorded digest is wrong: PostgreSQL's check rejects the write.
        work = content.Work(file_id, A, file_before.source_updated_at, V2, 3, "x", "text/plain", 0)  # type: ignore[arg-type]
        broken = content.Staged(work, io.BytesIO(b"abc"), 3, "0" * 64, "text/plain")
        with pytest.raises(IntegrityError):
            content.publish(session_factory, INSTANCE, broken, None, now=later(20))

        file, stored = stored_of(session_factory, file_id)
        assert stored is not None and bytes(stored.content) == b"version two"
        assert file is not None and file.content_status == "available"


class TestTheRecordIsHonestAboutWhatItServes:
    def test_a_failed_replacement_is_shown_as_the_old_version_with_the_new_one_pending(
        self, session_factory: sessionmaker[Session]
    ) -> None:
        fake = world(session_factory)
        file_id = put_file(fake, 1, A, "plan-v1.txt", b"first plan", content_type="text/plain")
        service(fake, session_factory).run_cycle()
        first = shown(session_factory)
        assert (first.content_state, first.file_name, first.size_bytes) == (
            "available",
            "plan-v1.txt",
            10,
        )

        # The source now has a renamed, retyped, bigger file whose bytes cannot be fetched.
        change_file(
            fake,
            file_id,
            name="plan-v2.pdf",
            version=V2,
            size="9000",
            content_type="application/pdf",
        )
        fake.blobs[file_id].status = 500
        service(fake, session_factory, now=later(10)).run_cycle()

        now_shown = shown(session_factory)
        # What the file *is* for a person is the version that would be served...
        assert (now_shown.file_name, now_shown.content_type, now_shown.size_bytes) == (
            "plan-v1.txt",
            "text/plain",
            10,
        )
        assert now_shown.version == first.version  # the URL does not move either
        # ...and the record says there is a newer one that failed.
        assert (now_shown.content_state, now_shown.update_state) == ("outdated", "failed")
        assert now_shown.source_updated_at > now_shown.stored_updated_at  # type: ignore[operator]
        _, stored = stored_of(session_factory, file_id)
        assert stored is not None and bytes(stored.content) == b"first plan"
        assert (stored.file_name, stored.content_type) == ("plan-v1.txt", "text/plain")

    def test_what_is_published_carries_the_metadata_of_the_bytes_it_belongs_to(
        self, session_factory: sessionmaker[Session]
    ) -> None:
        fake = world(session_factory)
        file_id = put_file(fake, 1, A, "plan-v1.txt", b"first plan")
        service(fake, session_factory).run_cycle()

        change_file(
            fake,
            file_id,
            name="plan-v2.pdf",
            body=b"second plan, a PDF",
            version=V2,
            content_type="application/pdf",
        )
        service(fake, session_factory, now=later(10)).run_cycle()

        _, stored = stored_of(session_factory, file_id)
        assert stored is not None
        assert (stored.file_name, stored.content_type, stored.source_size_bytes) == (
            "plan-v2.pdf",
            "application/pdf",
            18,
        )
        assert stored.byte_count == 18 and bytes(stored.content) == b"second plan, a PDF"
        now_shown = shown(session_factory)
        assert (now_shown.content_state, now_shown.file_name, now_shown.size_bytes) == (
            "available",
            "plan-v2.pdf",
            18,
        )


class TestTheLimit:
    def test_it_is_exactly_twenty_five_mebibytes(self) -> None:
        assert attachment_rules.MAX_FILE_BYTES == 25 * 1024 * 1024 == 26_214_400
        assert content.MAX_FILE_BYTES == refresh.MAX_FILE_BYTES == 26_214_400

    @pytest.mark.parametrize("size", [LIMIT - 1, LIMIT])
    def test_a_file_below_or_exactly_at_it_is_stored(
        self, session_factory: sessionmaker[Session], small_limit: int, size: int
    ) -> None:
        fake = world(session_factory)
        file_id = put_file(fake, 1, A, "big.bin", b"a" * size)

        service(fake, session_factory).run_cycle()

        file, stored = stored_of(session_factory, file_id)
        assert stored is not None and stored.byte_count == size
        assert file is not None and file.content_status == "available"

    def test_a_file_the_source_reports_above_it_is_never_fetched_and_is_explained(
        self, session_factory: sessionmaker[Session], small_limit: int
    ) -> None:
        fake = world(session_factory)
        file_id = put_file(fake, 1, A, "huge.bin", b"a" * (LIMIT + 1))

        result = service(fake, session_factory).run_cycle()

        file, stored = stored_of(session_factory, file_id)
        assert stored is None
        assert file is not None and file.content_status == "oversize"
        assert file.content_failure == "too_large" and file.content_retry_after is None
        assert downloads_of(fake, file_id) == 0  # not a byte was asked for
        assert result.attachments is not None and result.attachments.download_requests == 0
        # The record says what it is: a supported limit, not a failure to retry.
        assert shown(session_factory).content_state == "too_large"
        # And nothing retries it.
        service(fake, session_factory, now=later(600)).run_cycle()
        assert downloads_of(fake, file_id) == 0

    def test_a_record_that_understates_the_size_does_not_get_a_big_file_through(
        self, session_factory: sessionmaker[Session], small_limit: int
    ) -> None:
        fake = world(session_factory)
        body = b"a" * (LIMIT * 20)
        file_id = put_file(fake, 1, A, "liar.bin", body, size="100", declared=100, chunk=1_000)

        service(fake, session_factory).run_cycle()

        file, stored = stored_of(session_factory, file_id)
        assert stored is None
        assert file is not None and file.content_status == "oversize"
        # Abandoned within a chunk of the limit: the rest was never pulled.
        assert fake.blobs[file_id].pulled <= LIMIT + 2_000
        assert fake.blobs[file_id].pulled < len(body)
        # Terminal for that version: it is not asked for again...
        asked = downloads_of(fake, file_id)
        service(fake, session_factory, now=later(600)).run_cycle()
        assert downloads_of(fake, file_id) == asked
        # ...but a later, smaller version is a new file's worth of work. Written after the cycle
        # that has just run (at 22:00): a version stamped before it sits behind the closed position.
        written_after = "2026-10-06 22:30:00"
        change_file(fake, file_id, body=b"b" * 500, version=written_after)
        fake.blobs[file_id].declared = "actual"
        service(fake, session_factory, now=later(700)).run_cycle()
        _, stored = stored_of(session_factory, file_id)
        assert stored is not None and stored.byte_count == 500

    def test_a_response_without_a_length_is_counted_as_it_arrives(
        self, session_factory: sessionmaker[Session], small_limit: int
    ) -> None:
        fake = world(session_factory)
        fits = put_file(fake, 1, A, "fits.bin", b"a" * (LIMIT - 10), declared=None)
        over = put_file(
            fake, 2, A, "over.bin", b"b" * (LIMIT * 5), size="10", declared=None, chunk=1_000
        )

        service(fake, session_factory).run_cycle()

        assert stored_of(session_factory, fits)[1] is not None
        file, stored = stored_of(session_factory, over)
        assert stored is None and file is not None and file.content_status == "oversize"
        assert fake.blobs[over].pulled < LIMIT * 5

    def test_a_compressed_transfer_is_measured_by_the_file_not_by_the_wire(
        self, session_factory: sessionmaker[Session], small_limit: int
    ) -> None:
        fake = world(session_factory)
        # 40 KB of zeros compresses to a few dozen bytes: tiny on the wire, over the limit
        # as a file.
        big = put_file(fake, 1, A, "zeros.bin", b"\x00" * (LIMIT * 4), size="10", compressed=True)
        # And a file within the limit that travels compressed is stored decoded, whole.
        text_body = b"all work and no play makes a dull file\n" * 100
        fits = put_file(fake, 2, A, "notes.txt", text_body, compressed=True)
        assert len(gzip.compress(b"\x00" * (LIMIT * 4))) < LIMIT

        service(fake, session_factory).run_cycle()

        file, stored = stored_of(session_factory, big)
        assert stored is None and file is not None and file.content_status == "oversize"
        _, kept = stored_of(session_factory, fits)
        assert kept is not None and bytes(kept.content) == text_body
        assert kept.byte_count == len(text_body)  # the file's size, not the wire's

    def test_a_file_of_exactly_twenty_five_mebibytes_is_stored(
        self, session_factory: sessionmaker[Session]
    ) -> None:
        limit = 25 * 1024 * 1024
        fake = world(session_factory)
        file_id = put_file(fake, 1, A, "big.bin", b"\x07" * limit, chunk=1 << 20)

        service(fake, session_factory).run_cycle()

        file, stored = stored_of(session_factory, file_id)
        assert stored is not None and stored.byte_count == limit == 26_214_400
        assert stored.sha256 == sha(b"\x07" * limit)
        assert file is not None and file.content_status == "available"

    def test_one_byte_over_is_unsupported_whether_the_source_says_so_or_not(
        self, session_factory: sessionmaker[Session]
    ) -> None:
        limit = 25 * 1024 * 1024
        fake = world(session_factory)
        honest = put_file(fake, 1, A, "honest.bin", b"\x07" * (limit + 1), chunk=1 << 20)
        hiding = put_file(
            fake,
            2,
            A,
            "hiding.bin",
            b"\x08" * (limit + 1),
            size="100",
            declared=None,
            chunk=1 << 20,
        )

        service(fake, session_factory).run_cycle()

        for file_id in (honest, hiding):
            file, stored = stored_of(session_factory, file_id)
            assert stored is None
            assert file is not None and file.content_status == "oversize"
        assert downloads_of(fake, honest) == 0  # the record's size was enough
        # The other was abandoned at the limit, not read to its end.
        assert limit <= fake.blobs[hiding].pulled <= limit + (2 << 20)


class TestWhileAFileDownloads:
    def test_no_transaction_and_no_row_lock_is_held_during_the_network_wait(
        self,
        session_factory: sessionmaker[Session],
        schema_engine: Engine,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        fake = world(session_factory)
        file_id = put_file(fake, 1, A, "slow.txt", b"slow body")
        with monkeypatch.context() as patch:
            patch.setattr(
                ActivityChildrenSyncService,
                "_attachments",
                lambda self, **kw: content.ContentOutcome(),
            )
            service(fake, session_factory).run_cycle()

        in_flight, proceed = threading.Event(), threading.Event()

        def stall() -> None:
            in_flight.set()
            assert proceed.wait(timeout=30)

        fake.blobs[file_id].on_request = stall
        worker = threading.Thread(
            target=lambda: content.sync_attachment_content(
                fake.client(),
                session_factory,
                instance=INSTANCE,
                concurrency=1,
                round_files=4,
                budget_seconds=30,
                max_bytes=10_000_000,
                retry_cap_minutes=60,
                attempts_per_run=1,
                clock=lambda: NOW,
            ),
            context=contextvars.copy_context(),
        )
        worker.start()
        try:
            assert in_flight.wait(timeout=30)
            with schema_engine.connect() as connection:
                idle_in_transaction = connection.execute(
                    text(
                        "SELECT count(*) FROM pg_stat_activity WHERE datname = current_database() "
                        "AND pid <> pg_backend_pid() AND state LIKE 'idle in transaction%'"
                    )
                ).scalar_one()
                # The file's row can be locked by anyone, at once: the worker holds nothing.
                connection.execute(
                    text(
                        "SELECT 1 FROM activity_attachment_files "
                        "WHERE sys_id = :i FOR UPDATE NOWAIT"
                    ),
                    {"i": file_id},
                )
                connection.rollback()
            assert idle_in_transaction == 0
        finally:
            proceed.set()
            worker.join(timeout=60)
        _, stored = stored_of(session_factory, file_id)
        assert stored is not None and bytes(stored.content) == b"slow body"

    def test_a_reader_sees_a_whole_version_or_the_previous_one_never_a_mixture(
        self, session_factory: sessionmaker[Session], schema_engine: Engine
    ) -> None:
        fake = world(session_factory)
        file_id = put_file(fake, 1, A, "moving.bin", b"seed")
        service(fake, session_factory).run_cycle()
        _, seed = stored_of(session_factory, file_id)
        assert seed is not None

        stop = threading.Event()
        problems: list[str] = []
        seen: set[str] = set()

        def read() -> None:
            while not stop.is_set():
                with schema_engine.connect() as connection:
                    row = connection.execute(
                        text(
                            "SELECT content, sha256, byte_count, source_updated_at "
                            "FROM activity_attachment_content WHERE sys_id = :i"
                        ),
                        {"i": file_id},
                    ).one_or_none()
                if row is None:
                    problems.append("the content vanished during a replacement")
                    return
                data = bytes(row.content)
                if sha(data) != row.sha256 or len(data) != row.byte_count:
                    problems.append("bytes and their recorded version disagree")
                seen.add(row.sha256)

        reader = threading.Thread(target=read)
        reader.start()
        try:
            from datetime import timedelta

            base = seed.source_updated_at
            for number in range(1, 26):
                body = bytes([number % 251]) * (50_000 + number)
                version = base + timedelta(minutes=number)
                work = content.Work(
                    file_id,
                    A,
                    version,
                    version.strftime("%Y-%m-%d %H:%M:%S"),
                    len(body),
                    "m",
                    "x/y",
                    0,
                )
                staged = content.Staged(work, io.BytesIO(body), len(body), sha(body), "x/y")
                assert content.publish(session_factory, INSTANCE, staged, None, now=NOW) in (
                    content.STORED_UPDATED,
                    content.STORED_NEW,
                )
        finally:
            stop.set()
            reader.join(timeout=30)

        assert problems == []
        assert len(seen) >= 2  # the reader really did watch it change

    def test_two_workers_on_one_file_leave_one_consistent_result(
        self, session_factory: sessionmaker[Session], monkeypatch: pytest.MonkeyPatch
    ) -> None:
        fake = world(session_factory)
        file_id = put_file(fake, 1, A, "contended.txt", b"the same bytes for both")
        with monkeypatch.context() as patch:
            patch.setattr(
                ActivityChildrenSyncService,
                "_attachments",
                lambda self, **kw: content.ContentOutcome(),
            )
            service(fake, session_factory).run_cycle()

        # Both are in flight at once, so both will publish: the row lock serialises them.
        barrier = threading.Barrier(2, timeout=30)
        fake.blobs[file_id].on_request = lambda: barrier.wait()
        outcomes: list[content.ContentOutcome] = []

        def worker() -> None:
            outcomes.append(
                content.sync_attachment_content(
                    fake.client(),
                    session_factory,
                    instance=INSTANCE,
                    concurrency=1,
                    round_files=4,
                    budget_seconds=30,
                    max_bytes=10_000_000,
                    retry_cap_minutes=60,
                    attempts_per_run=1,
                    clock=lambda: NOW,
                )
            )

        threads = [
            threading.Thread(target=worker, context=contextvars.copy_context()) for _ in range(2)
        ]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join(timeout=60)

        assert len(outcomes) == 2
        assert sum(o.downloaded_new for o in outcomes) == 1  # one stored it...
        assert sum(o.identical_versions for o in outcomes) == 1  # ...the other found it there
        file, stored = stored_of(session_factory, file_id)
        assert stored is not None and bytes(stored.content) == b"the same bytes for both"
        assert file is not None and file.content_status == "available"


class TestAFileLeavesTheSource:
    def test_it_is_not_fetched_after_it_disappears_and_nothing_is_concluded_by_the_download(
        self, session_factory: sessionmaker[Session]
    ) -> None:
        fake = world(session_factory)
        file_id = put_file(fake, 1, A, "perfect.txt", b"hello", status=404)

        service(fake, session_factory).run_cycle()

        file, stored = stored_of(session_factory, file_id)
        # A 404 on the bytes is a failed download. Deletion is the nightly comparison's call.
        assert stored is None and file is not None and file.missing_at is None
        assert file.content_failure == "http_404"
