"""Storing the files' bytes in PostgreSQL.

The record serves a file from ``activity_attachment_content``. This module is the only
thing that writes it, and it runs only inside a synchronisation execution - the
scheduled cycle, the nightly comparison, or an explicit manual command. A user opening,
previewing or downloading a file never reaches here, and cannot cause it to run.

**What is work.** A file's *observed* version (``activity_attachment_files``: the
source's ``sys_updated_on``, kept as written and parsed) against the version whose bytes
are *stored* (``activity_attachment_content.source_updated_at``). Work is every file
that is not removed, is not larger than the supported limit, whose stored version is
absent or older than the observed one, and whose back-off has passed. That is a
property of the data, not of a scan: it survives a cursor that moved on, a worker that
died, a restart and a half-finished cycle, and a file that failed once is simply still
the same kind of row next time. An unchanged file with complete content is not work, so
an unchanged cycle makes no download at all; a first backfill is the same query over
files that have no content yet, resumed by the next cycle.

**How a file is replaced - the new version is received before anything is touched.**

1. The version to fetch is captured from the observed metadata.
2. The bytes are streamed (GET only) into a temporary file, counted and hashed as they
   arrive; the limit is enforced on the bytes received, never on what a header or a
   record claimed. Memory is a chunk; a few files are staged on disk at once.
3. A *round* of staged files is **revalidated with one batched read** of the source's
   current ``sys_updated_on`` and size. A file whose version moved while it was being
   downloaded is not published (the bytes cannot be shown to belong to the version the
   metadata names); the newer version is recorded as the work and retried at once, a
   bounded number of times, then in a later run. The scheduled cycle in the strict
   single-request mode skips this read (``revalidate=False``): it would be a second request
   to ``sys_attachment`` in a slot the files list has already spent. The bytes are then
   stored for the version the list observed, the received length is still compared with the
   size that list reported, and a file edited meanwhile is replaced by the next slot's list.
4. Each validated file is published in a **short transaction** that locks its row,
   refuses to replace newer stored content with older (an older worker cannot overwrite
   a newer version), writes the bytes and the metadata of the version they belong to
   together, and moves the file to ``available`` - or, if a still newer version was
   observed meanwhile, leaves it ``pending`` for that one. Identical bytes under a newer
   version advance the version without rewriting the bytes.
5. No transaction or lock is held while a download is in progress.

If any step fails, the previous stored version is untouched, nothing partial is
published, the failure is classified (a short, non-sensitive word) and the file waits
out a back-off (2^failures minutes, capped). A file the source reports as larger than the
limit - or whose body turns out larger - is ``oversize``: terminal for that version, with
no retry loop, and local from then on in the sense that opening it never goes to the
source.

**What this does not do:** it does not conclude that anything was deleted. A 403, a
timeout or a missing answer is a failure of *this download*; removal is decided by the
nightly comparison and its confirmation (:mod:`.reconcile`, :mod:`.refresh`), and when a
removal is confirmed the stored bytes are deleted there.

Everything read is GET, through the client whose transport refuses every other verb.
"""

from __future__ import annotations

import tempfile
import time
from collections import defaultdict
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from typing import BinaryIO

from sqlalchemy import and_, case, func, literal, or_, select, update
from sqlalchemy.orm import Session, sessionmaker
from sqlalchemy.sql.elements import ColumnElement

from app.core.logging import get_logger
from app.models.activity_children import (
    CONTENT_AVAILABLE,
    CONTENT_FAILED,
    CONTENT_OVERSIZE,
    CONTENT_PENDING,
    ActivityAttachmentContent,
    ActivityAttachmentFile,
)
from app.services.activity_children import streams
from app.services.activity_coordination.attachments import MAX_FILE_BYTES
from app.services.activity_coordination.related import identity
from app.services.servicenow import access
from app.services.servicenow.client import ServiceNowClient
from app.services.servicenow.exceptions import (
    ServiceNowAuthenticationError,
    ServiceNowAuthorizationError,
    ServiceNowConnectionError,
    ServiceNowError,
    ServiceNowNotFoundError,
    ServiceNowRateLimitError,
    ServiceNowResponseTooLargeError,
    ServiceNowTimeoutError,
    ServiceNowTruncatedResponseError,
    ServiceNowUnavailableError,
)

logger = get_logger(__name__)

# --- failure classifications: short, non-sensitive, stored on the file ------------------
FAIL_TIMEOUT = "timeout"
FAIL_CONNECTION = "connection"
FAIL_TRUNCATED = "truncated"
FAIL_TOO_LARGE = "too_large"
FAIL_SIZE_MISMATCH = "size_mismatch"
FAIL_CHANGED = "changed_during_download"
FAIL_SOURCE_MISSING = "source_missing"
FAIL_REVALIDATION = "revalidation_failed"
FAIL_NO_VERSION = "no_source_version"
FAIL_HTTP_401 = "http_401"
FAIL_HTTP_403 = "http_403"
FAIL_HTTP_404 = "http_404"
FAIL_HTTP_429 = "http_429"
FAIL_HTTP_5XX = "http_5xx"
FAIL_ERROR = "error"

#: Published results.
STORED_NEW = "stored_new"
STORED_UPDATED = "stored_updated"
STORED_IDENTICAL = "identical"
UNCHANGED = "unchanged"
STALE = "stale"
GONE = "gone"


def classify(error: Exception) -> str:
    """A short, non-sensitive word for why a download failed. Never the message."""
    if isinstance(error, ServiceNowResponseTooLargeError):
        return FAIL_TOO_LARGE
    if isinstance(error, ServiceNowTruncatedResponseError):
        return FAIL_TRUNCATED
    if isinstance(error, ServiceNowTimeoutError):
        return FAIL_TIMEOUT
    if isinstance(error, ServiceNowConnectionError):
        return FAIL_CONNECTION
    if isinstance(error, ServiceNowAuthenticationError):
        return FAIL_HTTP_401
    if isinstance(error, ServiceNowAuthorizationError):
        return FAIL_HTTP_403
    if isinstance(error, ServiceNowNotFoundError):
        return FAIL_HTTP_404
    if isinstance(error, ServiceNowRateLimitError):
        return FAIL_HTTP_429
    if isinstance(error, ServiceNowUnavailableError):
        return FAIL_HTTP_5XX
    return FAIL_ERROR


@dataclass(frozen=True)
class Work:
    """One file's observed version, as it was when the download was decided on."""

    sys_id: str
    activity_sys_id: str
    version: datetime
    raw_version: str | None
    size_bytes: int | None
    file_name: str | None
    content_type: str | None
    failure_count: int


@dataclass
class Staged:
    """A file's bytes, received and hashed, waiting to be validated and published."""

    work: Work
    file: BinaryIO
    byte_count: int
    sha256: str
    content_type: str | None

    def close(self) -> None:
        self.file.close()


@dataclass
class Failed:
    work: Work
    classification: str


@dataclass
class ContentOutcome:
    """What one execution did to the files' bytes: counts and sizes only."""

    examined: int = 0
    downloaded_new: int = 0
    downloaded_updated: int = 0
    #: A newer version whose bytes are identical to the stored ones: the version moved,
    #: the bytes were not rewritten.
    identical_versions: int = 0
    failed: int = 0
    oversize: int = 0
    changed_during_download: int = 0
    stale_discarded: int = 0
    gone_discarded: int = 0
    bytes_downloaded: int = 0
    bytes_stored: int = 0
    revalidation_requests: int = 0
    download_requests: int = 0
    rounds: int = 0
    #: Why the run stopped before the work ran out: ``time``, ``bytes`` or None.
    stopped_by: str | None = None
    failures: dict[str, int] = field(default_factory=dict)
    #: Work left when the run ended, and how long the oldest of it has waited.
    remaining: int = 0
    oldest_remaining_seconds: int | None = None
    elapsed_ms: int = 0
    #: Where the files stood when the run ended: how many are live, and how many of those
    #: have their current version stored.
    files_total: int = 0
    files_current: int = 0

    @property
    def downloaded(self) -> int:
        return self.downloaded_new + self.downloaded_updated + self.identical_versions

    @property
    def unchanged_skipped(self) -> int:
        """Files whose current version was already stored and which this run did not touch."""
        return max(0, self.files_current - self.downloaded)

    def as_dict(self) -> dict[str, object]:
        """Counts and sizes, for a run's record and a log line. Never a name or a byte."""
        return {
            "examined": self.examined,
            "downloaded_new": self.downloaded_new,
            "downloaded_updated": self.downloaded_updated,
            "identical_versions": self.identical_versions,
            "failed": self.failed,
            "oversize": self.oversize,
            "changed_during_download": self.changed_during_download,
            "stale_discarded": self.stale_discarded,
            "gone_discarded": self.gone_discarded,
            "bytes_downloaded": self.bytes_downloaded,
            "bytes_stored": self.bytes_stored,
            "download_requests": self.download_requests,
            "revalidation_requests": self.revalidation_requests,
            "rounds": self.rounds,
            "stopped_by": self.stopped_by,
            "failures": dict(self.failures),
            "remaining": self.remaining,
            "oldest_remaining_seconds": self.oldest_remaining_seconds,
            "files_total": self.files_total,
            "files_current": self.files_current,
            "unchanged_skipped": self.unchanged_skipped,
            "elapsed_ms": self.elapsed_ms,
        }

    def count_failure(self, classification: str) -> None:
        self.failed += 1
        self.failures[classification] = self.failures.get(classification, 0) + 1


# --- what is work -----------------------------------------------------------------------


def _eligibility(instance: str, now: datetime):  # noqa: ANN202 - a SQLAlchemy clause list
    f, c = ActivityAttachmentFile, ActivityAttachmentContent
    return (
        f.source_instance == instance,
        f.missing_at.is_(None),
        f.content_status != CONTENT_OVERSIZE,
        or_(c.sys_id.is_(None), c.source_updated_at < f.source_updated_at),
        or_(f.content_retry_after.is_(None), f.content_retry_after <= now),
    )


def _joined(instance: str):  # noqa: ANN202
    f, c = ActivityAttachmentFile, ActivityAttachmentContent
    return select(f).outerjoin(
        c, and_(c.source_instance == f.source_instance, c.sys_id == f.sys_id)
    )


def eligible_files(
    session_factory: sessionmaker[Session],
    instance: str,
    now: datetime,
    limit: int,
    *,
    skip: set[str] | None = None,
    prefer: ColumnElement[bool] | None = None,
) -> tuple[list[Work], list[ActivityAttachmentFile]]:
    """The next files to fetch, oldest observed first - and the ones with no version.

    ``prefer`` puts the files it holds for ahead of the rest (the files of the activities in
    the files window: what a person is about to look at comes first, and a backlog of older
    files cannot keep it waiting). It changes the order only - never which files are work.

    Returns ``(work, unversioned)``. A file whose source gave no ``sys_updated_on`` has no
    version to download *for* and cannot be published safely; it is reported, not fetched.
    """
    f = ActivityAttachmentFile
    first = case((prefer, 0), else_=1) if prefer is not None else literal(0)
    with session_factory() as session:
        statement = (
            _joined(instance)
            .where(*_eligibility(instance, now))
            .order_by(first, f.collected_at, f.sys_id)
            .limit(limit + len(skip or ()))
        )
        rows = list(session.execute(statement).scalars())
        session.expunge_all()
        session.commit()
    work: list[Work] = []
    unversioned: list[ActivityAttachmentFile] = []
    for row in rows:
        if skip and row.sys_id in skip:
            continue
        if row.source_updated_at is None:
            unversioned.append(row)
            continue
        work.append(
            Work(
                sys_id=row.sys_id,
                activity_sys_id=row.activity_sys_id,
                version=row.source_updated_at,
                raw_version=row.source_updated_raw,
                size_bytes=row.size_bytes,
                file_name=row.file_name,
                content_type=row.content_type,
                failure_count=row.content_failure_count,
            )
        )
        if len(work) >= limit:
            break
    return work, unversioned


@dataclass(frozen=True)
class ContentCounts:
    """Where the files of one instance stand, for ``--status`` and the run record."""

    files: int
    available: int
    outdated: int
    pending: int
    failed: int
    oversize: int
    removed: int
    stored_bytes: int


def content_counts(session_factory: sessionmaker[Session], instance: str) -> ContentCounts:
    """Counts of the files by what is stored for them: one statement, no bytes read."""
    f, c = ActivityAttachmentFile, ActivityAttachmentContent
    live = f.missing_at.is_(None)
    stored = c.sys_id.is_not(None)
    current = and_(
        stored, or_(f.source_updated_at.is_(None), c.source_updated_at >= f.source_updated_at)
    )
    with session_factory() as session:
        row = session.execute(
            select(
                func.count().filter(live),
                func.count().filter(and_(live, current)),
                func.count().filter(and_(live, stored, ~current)),
                func.count().filter(
                    and_(
                        live,
                        ~stored,
                        f.content_status != CONTENT_FAILED,
                        f.content_status != CONTENT_OVERSIZE,
                    )
                ),
                func.count().filter(and_(live, f.content_status == CONTENT_FAILED)),
                func.count().filter(and_(live, f.content_status == CONTENT_OVERSIZE)),
                func.count().filter(~live),
                func.coalesce(func.sum(c.byte_count), 0),
            )
            .select_from(f)
            .outerjoin(c, and_(c.source_instance == f.source_instance, c.sys_id == f.sys_id))
            .where(f.source_instance == instance)
        ).one()
        session.commit()
    return ContentCounts(*(int(value) for value in row))


def backlog(
    session_factory: sessionmaker[Session], instance: str, now: datetime
) -> tuple[int, int | None]:
    """How many files wait for bytes (ready or backing off), and the oldest wait in seconds."""
    f, c = ActivityAttachmentFile, ActivityAttachmentContent
    with session_factory() as session:
        count, oldest = session.execute(
            select(func.count(), func.min(f.collected_at))
            .select_from(f)
            .outerjoin(c, and_(c.source_instance == f.source_instance, c.sys_id == f.sys_id))
            .where(
                f.source_instance == instance,
                f.missing_at.is_(None),
                f.content_status != CONTENT_OVERSIZE,
                or_(c.sys_id.is_(None), c.source_updated_at < f.source_updated_at),
            )
        ).one()
        session.commit()
    age = None if oldest is None else max(0, int((now - oldest).total_seconds()))
    return int(count), age


# --- recording what happened to the work --------------------------------------------------


def _retry_after(count: int, now: datetime, cap_minutes: int) -> datetime:
    return now + timedelta(minutes=min(cap_minutes, 2 ** max(1, count)))


def record_failure(
    session_factory: sessionmaker[Session],
    instance: str,
    work: Work,
    classification: str,
    *,
    now: datetime,
    cap_minutes: int,
    terminal: bool = False,
) -> None:
    """Remember that fetching *this version* failed, and when to try again.

    Guarded by the version: a failure of an older version is not stamped on a file whose
    newer version has not been tried.
    """
    f = ActivityAttachmentFile
    with session_factory() as session:
        row = session.execute(
            select(f)
            .where(f.source_instance == instance, f.sys_id == work.sys_id)
            .with_for_update()
        ).scalar_one_or_none()
        if row is None or row.source_updated_at != work.version:
            session.commit()
            return
        row.content_failure = classification
        row.content_attempted_at = now
        if terminal:
            row.content_status = CONTENT_OVERSIZE
            row.content_retry_after = None
        else:
            row.content_status = CONTENT_FAILED
            row.content_failure_count = (row.content_failure_count or 0) + 1
            row.content_retry_after = _retry_after(row.content_failure_count, now, cap_minutes)
        session.commit()


def mark_unversioned(
    session_factory: sessionmaker[Session],
    instance: str,
    sys_ids: list[str],
    *,
    now: datetime,
    cap_minutes: int,
) -> None:
    """Files the source gave no ``sys_updated_on`` for: failed, with a back-off."""
    f = ActivityAttachmentFile
    with session_factory() as session:
        for row in session.execute(
            select(f).where(f.source_instance == instance, f.sys_id.in_(sys_ids)).with_for_update()
        ).scalars():
            row.content_status = CONTENT_FAILED
            row.content_failure = FAIL_NO_VERSION
            row.content_attempted_at = now
            row.content_failure_count = (row.content_failure_count or 0) + 1
            row.content_retry_after = _retry_after(row.content_failure_count, now, cap_minutes)
        session.commit()


def observe_newer_version(
    session_factory: sessionmaker[Session],
    instance: str,
    fresh: dict[str, object],
    *,
    now: datetime,
) -> bool:
    """Record a version the source reported while a download was in progress.

    The file's observed metadata moves to it - and its download work with it: ``pending``,
    failures cleared, no back-off. Only ever forward; the stored content is untouched.
    """
    f = ActivityAttachmentFile
    sys_id = identity(fresh.get("sys_id"))
    raw = identity(fresh.get("sys_updated_on")) or None
    version = streams.instant(fresh.get("sys_updated_on"))
    size_text = identity(fresh.get("size_bytes"))
    with session_factory() as session:
        row = session.execute(
            select(f).where(f.source_instance == instance, f.sys_id == sys_id).with_for_update()
        ).scalar_one_or_none()
        moved = (
            row is not None
            and version is not None
            and (row.source_updated_at is None or version > row.source_updated_at)
        )
        if row is not None and moved:
            row.source_updated_at = version
            row.source_updated_raw = raw
            row.size_bytes = int(size_text) if size_text.isdigit() else None
            row.file_name = identity(fresh.get("file_name")) or row.file_name
            row.content_type = identity(fresh.get("content_type")) or row.content_type
            row.collected_at = now
            row.content_status = CONTENT_PENDING
            row.content_failure = FAIL_CHANGED
            row.content_failure_count = 0
            row.content_retry_after = None
            if row.size_bytes is not None and row.size_bytes > MAX_FILE_BYTES:
                row.content_status = CONTENT_OVERSIZE
                row.content_failure = FAIL_TOO_LARGE
        session.commit()
        return bool(moved)


def publish(
    session_factory: sessionmaker[Session],
    instance: str,
    staged: Staged,
    fresh: dict[str, object] | None,
    *,
    now: datetime,
) -> str:
    """Write validated bytes and the version they belong to, in one short transaction.

    The row is locked, so two workers on one file are serialised, and the decision is made
    on what is stored *at that moment*: an older version never replaces a newer one. No
    network is involved; the bytes come from the staging file.
    """
    work = staged.work
    staged.file.seek(0)
    data = staged.file.read()
    f, c = ActivityAttachmentFile, ActivityAttachmentContent
    name = (identity(fresh.get("file_name")) if fresh else "") or work.file_name
    served_type = (identity(fresh.get("content_type")) if fresh else "") or work.content_type
    with session_factory() as session:
        row = session.execute(
            select(f)
            .where(f.source_instance == instance, f.sys_id == work.sys_id)
            .with_for_update()
        ).scalar_one_or_none()
        if row is None or row.missing_at is not None:
            session.commit()
            return GONE
        stored = session.execute(
            select(c.source_updated_at, c.sha256, c.byte_count).where(
                c.source_instance == instance, c.sys_id == work.sys_id
            )
        ).one_or_none()
        if stored is not None and stored.source_updated_at > work.version:
            session.commit()
            return STALE

        version_values = {
            "source_updated_at": work.version,
            "source_updated_raw": work.raw_version,
            "file_name": name,
            "content_type": served_type or staged.content_type,
            "source_size_bytes": work.size_bytes,
            "published_at": now,
        }
        if stored is None:
            session.add(
                ActivityAttachmentContent(
                    source_instance=instance,
                    sys_id=work.sys_id,
                    content=data,
                    byte_count=staged.byte_count,
                    sha256=staged.sha256,
                    **version_values,
                )
            )
            result = STORED_NEW
        elif stored.sha256 == staged.sha256 and stored.byte_count == staged.byte_count:
            # The same bytes under a newer (or the same) version: the version moves, the
            # bytes are not written again.
            session.execute(
                update(c)
                .where(c.source_instance == instance, c.sys_id == work.sys_id)
                .values(**version_values)
            )
            result = UNCHANGED if stored.source_updated_at == work.version else STORED_IDENTICAL
        else:
            session.execute(
                update(c)
                .where(c.source_instance == instance, c.sys_id == work.sys_id)
                .values(
                    content=data,
                    byte_count=staged.byte_count,
                    sha256=staged.sha256,
                    **version_values,
                )
            )
            result = STORED_UPDATED

        row.content_failure = None
        row.content_failure_count = 0
        row.content_retry_after = None
        row.content_attempted_at = now
        if row.source_updated_at is None or row.source_updated_at <= work.version:
            row.content_status = CONTENT_AVAILABLE
        else:
            # A newer version was observed while these bytes were being fetched: they are
            # the version they are, and the newer one is still to come.
            row.content_status = CONTENT_PENDING
        session.commit()
    return result


# --- the downloads -----------------------------------------------------------------------


def _download(client: ServiceNowClient, work: Work) -> Staged | Failed:
    staging = tempfile.TemporaryFile()  # noqa: SIM115 - closed by the caller, deleted on close
    try:
        with access.purpose(access.PURPOSE_ATTACHMENT_DOWNLOAD):
            received = client.download_attachment(work.sys_id, staging, max_bytes=MAX_FILE_BYTES)
    except ServiceNowError as error:
        staging.close()
        return Failed(work, classify(error))
    except BaseException:
        staging.close()
        raise
    return Staged(work, staging, received.byte_count, received.sha256, received.content_type)


def _revalidate(
    client: ServiceNowClient, staged: list[Staged]
) -> dict[str, dict[str, object]] | None:
    """The source's current version of every staged file, in one read. None if it failed."""
    try:
        with access.purpose(access.PURPOSE_VERSION_REVALIDATION):
            return streams.read_attachment_versions(client, [s.work.sys_id for s in staged])
    except ServiceNowError:
        return None


def _same_version(work: Work, fresh: dict[str, object]) -> bool:
    raw = identity(fresh.get("sys_updated_on"))
    size = identity(fresh.get("size_bytes"))
    same_time = (
        raw == work.raw_version
        if work.raw_version is not None
        else streams.instant(fresh.get("sys_updated_on")) == work.version
    )
    same_size = work.size_bytes is None or not size.isdigit() or int(size) == work.size_bytes
    return same_time and same_size


def sync_attachment_content(
    client: ServiceNowClient,
    session_factory: sessionmaker[Session],
    *,
    instance: str,
    concurrency: int,
    round_files: int,
    budget_seconds: float,
    max_bytes: int,
    retry_cap_minutes: int,
    attempts_per_run: int,
    clock: Callable[[], datetime] = lambda: datetime.now(UTC),
    prefer: ColumnElement[bool] | None = None,
    revalidate: bool = True,
) -> ContentOutcome:
    """Fetch the bytes of every file whose current version is not stored yet.

    Bounded by time and by bytes; resumable (the next call starts from the same query);
    idempotent. See the module notes for the replacement protocol. ``revalidate`` False skips the
    one read of the files' current versions after a round of downloads (the single-request mode:
    it would be a second request to ``sys_attachment`` in the slot); the bytes are then stored for
    the version the file list observed.
    """
    outcome = ContentOutcome()
    started = time.monotonic()
    attempts: dict[str, int] = defaultdict(int)
    exhausted: set[str] = set()

    while True:
        if time.monotonic() - started >= budget_seconds:
            outcome.stopped_by = "time"
            break
        if outcome.bytes_downloaded >= max_bytes:
            outcome.stopped_by = "bytes"
            break
        now = clock()
        work, unversioned = eligible_files(
            session_factory, instance, now, round_files, skip=exhausted, prefer=prefer
        )
        if unversioned:
            # No version to fetch *for*: recorded, backed off, never downloaded.
            mark_unversioned(
                session_factory, instance, [row.sys_id for row in unversioned],
                now=now, cap_minutes=retry_cap_minutes,
            )  # fmt: skip
            outcome.failed += len(unversioned)
            outcome.failures[FAIL_NO_VERSION] = outcome.failures.get(FAIL_NO_VERSION, 0) + len(
                unversioned
            )
            exhausted.update(row.sys_id for row in unversioned)
        if not work:
            break
        outcome.rounds += 1
        outcome.examined += len(work)

        # Files the source reports as larger than the limit are not fetched at all.
        fetch: list[Work] = []
        for item in work:
            if item.size_bytes is not None and item.size_bytes > MAX_FILE_BYTES:
                record_failure(
                    session_factory, instance, item, FAIL_TOO_LARGE,
                    now=now, cap_minutes=retry_cap_minutes, terminal=True,
                )  # fmt: skip
                outcome.oversize += 1
                exhausted.add(item.sys_id)
                continue
            attempts[item.sys_id] += 1
            if attempts[item.sys_id] >= attempts_per_run:
                exhausted.add(item.sys_id)
            fetch.append(item)
        if not fetch:
            continue

        staged: list[Staged] = []
        results: list[Staged | Failed] = []
        try:
            with ThreadPoolExecutor(max_workers=concurrency) as pool:
                futures = [access.submit(pool, _download, client, item) for item in fetch]
                for future in futures:
                    results.append(future.result())
            outcome.download_requests += len(fetch)
            for result in results:
                if isinstance(result, Failed):
                    if result.classification == FAIL_TOO_LARGE:
                        record_failure(
                            session_factory, instance, result.work, FAIL_TOO_LARGE,
                            now=now, cap_minutes=retry_cap_minutes, terminal=True,
                        )  # fmt: skip
                        outcome.oversize += 1
                    else:
                        record_failure(
                            session_factory, instance, result.work, result.classification,
                            now=now, cap_minutes=retry_cap_minutes,
                        )  # fmt: skip
                        outcome.count_failure(result.classification)
                else:
                    outcome.bytes_downloaded += result.byte_count
                    staged.append(result)
            if not staged:
                continue

            # One read for the whole round: is each file still the version it was fetched for?
            # Not in the single-request mode: that read is a second request to ``sys_attachment``
            # in a slot whose budget the files list has already spent. The bytes are then stored
            # for the version the list observed; a file edited between the list and the download
            # is seen as changed by the next slot's list and its bytes are fetched again.
            fresh_by_id: dict[str, dict[str, object]] | None = {}
            if revalidate:
                outcome.revalidation_requests += 1
                fresh_by_id = _revalidate(client, staged)
            for item in staged:
                work_item = item.work
                fresh: dict[str, object] | None = None
                if revalidate:
                    if fresh_by_id is None:
                        record_failure(
                            session_factory, instance, work_item, FAIL_REVALIDATION,
                            now=now, cap_minutes=retry_cap_minutes,
                        )  # fmt: skip
                        outcome.count_failure(FAIL_REVALIDATION)
                        continue
                    fresh = fresh_by_id.get(work_item.sys_id)
                    if fresh is None:
                        # Not returned: gone, or hidden from this account. Either way these bytes
                        # are not published, and nothing is concluded about deletion here.
                        record_failure(
                            session_factory, instance, work_item, FAIL_SOURCE_MISSING,
                            now=now, cap_minutes=retry_cap_minutes,
                        )  # fmt: skip
                        outcome.count_failure(FAIL_SOURCE_MISSING)
                        continue
                    if not _same_version(work_item, fresh):
                        observe_newer_version(session_factory, instance, fresh, now=now)
                        outcome.changed_during_download += 1
                        continue
                if work_item.size_bytes is not None and item.byte_count != work_item.size_bytes:
                    record_failure(
                        session_factory, instance, work_item, FAIL_SIZE_MISMATCH,
                        now=now, cap_minutes=retry_cap_minutes,
                    )  # fmt: skip
                    outcome.count_failure(FAIL_SIZE_MISMATCH)
                    continue
                result_name = publish(session_factory, instance, item, fresh, now=now)
                if result_name == STORED_NEW:
                    outcome.downloaded_new += 1
                    outcome.bytes_stored += item.byte_count
                elif result_name == STORED_UPDATED:
                    outcome.downloaded_updated += 1
                    outcome.bytes_stored += item.byte_count
                elif result_name in (STORED_IDENTICAL, UNCHANGED):
                    outcome.identical_versions += 1
                elif result_name == STALE:
                    outcome.stale_discarded += 1
                elif result_name == GONE:
                    outcome.gone_discarded += 1
        finally:
            for received in results:
                if isinstance(received, Staged):
                    received.close()

    outcome.remaining, outcome.oldest_remaining_seconds = backlog(
        session_factory, instance, clock()
    )
    counts = content_counts(session_factory, instance)
    outcome.files_total, outcome.files_current = counts.files, counts.available
    outcome.elapsed_ms = int((time.monotonic() - started) * 1000)
    logger.info(
        "activity_attachments_synchronised",
        extra={
            "component": "activity_children",
            "examined": outcome.examined,
            "downloaded_new": outcome.downloaded_new,
            "downloaded_updated": outcome.downloaded_updated,
            "identical_versions": outcome.identical_versions,
            "failed": outcome.failed,
            "oversize": outcome.oversize,
            "changed_during_download": outcome.changed_during_download,
            "bytes_downloaded": outcome.bytes_downloaded,
            "remaining": outcome.remaining,
            "unchanged_skipped": outcome.unchanged_skipped,
            "stopped_by": outcome.stopped_by,
            "elapsed_ms": outcome.elapsed_ms,
        },
    )
    return outcome


__all__ = [
    "ContentCounts",
    "ContentOutcome",
    "Failed",
    "Staged",
    "Work",
    "backlog",
    "classify",
    "content_counts",
    "eligible_files",
    "mark_unversioned",
    "observe_newer_version",
    "publish",
    "record_failure",
    "sync_attachment_content",
]
