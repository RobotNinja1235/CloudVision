"""The watched-export monitor, against real PostgreSQL.

The state row is the point of this feature - it is what makes "has this file
changed since we last looked" survive a restart - so it is exercised against the
database rather than a stub. Everything around it is injected: a real parse, a
real projection and a real embedding backend would make these tests about
something else, and the state machine is what can go wrong.

The failure this module exists to prevent is the quiet one. A monitor that
acknowledges work it did not do looks exactly like a monitor that is working:
the file stops being re-read, the logs go quiet, and the projection everybody is
reading is the old one. So most of what follows asserts what is *not* recorded.
"""

from __future__ import annotations

import os
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest
from sqlalchemy import select, text
from sqlalchemy.orm import Session

from app.models.sync import SourceImport
from app.models.whatsapp import (
    MONITOR_STAGE_IMPORTED,
    MONITOR_STAGE_INDEXED,
    MONITOR_STAGE_PROJECTED,
    WhatsAppMonitorState,
)
from app.services.search.indexing import IndexCounters
from app.services.search.reconciliation import ReconciliationCounters
from app.services.search.service import RefreshOutcome
from app.services.whatsapp import monitor as monitor_rules
from app.services.whatsapp import repository as ingestion
from app.services.whatsapp.exceptions import ExportDecodeError
from app.services.whatsapp.monitor import (
    MonitorConfig,
    WhatsAppExportMonitor,
)
from app.services.whatsapp.types import FINGERPRINT_VERSION, PARSER_VERSION, ExportFile

pytestmark = pytest.mark.integration

NOW = datetime(2026, 9, 14, 12, tzinfo=UTC)

#: Distinguishes "no result configured" from a deliberately configured `None`,
#: which is itself one of the failure shapes under test.
_UNSET = object()


# -- fakes ------------------------------------------------------------------


@dataclass
class FakeStats:
    canonical_inserted: int = 2
    canonical_reused: int = 0
    occurrences_inserted: int = 2


@dataclass
class FakeImportResult:
    """What the real importer returns, minus the parsing.

    `source_import_id` is filled in by `build` with a *real* `source_imports`
    row: the monitor state carries a foreign key to it, and a fabricated id
    would exercise a code path the database would never allow.
    """

    source_import_id: int | None = None
    succeeded: bool = True
    already_imported: bool = False
    stats: FakeStats = field(default_factory=FakeStats)


class FakeImporter:
    """Records what it was asked to import, and can be told to fail."""

    def __init__(self, *, result: Any = None, raises: Exception | None = None) -> None:
        self.calls: list[ExportFile] = []
        self._result = result if result is not None else FakeImportResult()
        self._raises = raises

    def import_export(self, export: ExportFile, *, dry_run: bool = False) -> Any:
        del dry_run
        self.calls.append(export)
        if self._raises is not None:
            raise self._raises
        return self._result


@dataclass
class FakePublishOutcome:
    groups: int = 1


class FakePublisher:
    def __init__(self, *, raises: Exception | None = None) -> None:
        self.calls: list[int | None] = []
        self._raises = raises

    def run(self, *, dry_run: bool = False, source_import_id: int | None = None) -> Any:
        del dry_run
        self.calls.append(source_import_id)
        if self._raises is not None:
            raise self._raises
        return FakePublishOutcome()


class FakeIndexer:
    """A publication that returns what the real one returns.

    It used to return ``None``, which is precisely the hole the independent
    review found: the monitor advanced to `indexed` on the absence of an
    exception, so a fake that returned nothing "passed" every test while the
    real `DocumentIndexer` - which catches per-document failures and returns
    `RefreshOutcome(counters=IndexCounters(failed=1))` calmly - would have been
    acknowledged as a completed publication.

    So the default is now a *real* `RefreshOutcome` with clean forward counters
    and reverse-pass counters present, and `failed` / `reverse` make the two
    failure shapes expressible.
    """

    def __init__(
        self,
        *,
        raises: Exception | None = None,
        failed: int = 0,
        reverse: bool = True,
        result: Any = _UNSET,
    ) -> None:
        self.calls = 0
        self._raises = raises
        self._failed = failed
        self._reverse = reverse
        self._result = result

    def refresh_whatsapp(self) -> Any:
        self.calls += 1
        if self._raises is not None:
            raise self._raises
        if self._result is not _UNSET:
            return self._result
        return RefreshOutcome(
            generation_id=5,
            counters=IndexCounters(scanned=1 + self._failed, indexed=1, failed=self._failed),
            reconciliation=ReconciliationCounters(retired=0) if self._reverse else None,
        )


# -- helpers ----------------------------------------------------------------


@pytest.fixture(autouse=True)
def _clean(db: Session) -> Any:
    def empty() -> None:
        db.rollback()
        db.execute(text("DELETE FROM whatsapp_monitor_state"))
        db.execute(text("DELETE FROM source_imports WHERE source_name = 'whatsapp'"))
        db.commit()

    empty()
    yield
    empty()


def ensure_import(db: Session) -> int:
    """The id of a real `source_imports` row, creating one if needed.

    `whatsapp_monitor_state.source_import_id` carries a foreign key, so the id a
    fake importer reports has to exist - a fabricated one would exercise a path
    the database would never allow. Idempotent, so two monitors built inside one
    test (a restart, a resumed stage) agree about which import they describe.
    """
    existing = db.execute(
        select(SourceImport.id).where(SourceImport.source_name == ingestion.SOURCE_WHATSAPP)
    ).scalar_one_or_none()
    if existing is not None:
        return int(existing)

    record = SourceImport(
        source_name=ingestion.SOURCE_WHATSAPP,
        source_identifier=(
            f"{ingestion.source_identifier_prefix(PARSER_VERSION, FINGERPRINT_VERSION)}monitor-test"
        ),
        status=ingestion.STATUS_SUCCEEDED,
        finished_at=NOW,
    )
    db.add(record)
    db.commit()
    return int(record.id)


def build(
    db: Session,
    path: Path,
    *,
    importer: Any = None,
    publisher: Any = None,
    indexer: Any = None,
    now: datetime = NOW,
    rehash_after: timedelta = timedelta(hours=6),
    source_import_id: int | None = None,
) -> tuple[WhatsAppExportMonitor, FakeImporter, FakePublisher]:
    """A monitor wired to one session, with fakes for everything it calls.

    The session factory returns the *same* session the test holds, so a test can
    read the state row the monitor just wrote without a second connection
    disagreeing about what is committed.
    """
    real_importer = importer
    if real_importer is None:
        resolved = source_import_id if source_import_id is not None else ensure_import(db)
        real_importer = FakeImporter(result=FakeImportResult(source_import_id=resolved))
    real_publisher = publisher if publisher is not None else FakePublisher()

    class _Factory:
        def __call__(self) -> Session:
            return _NonClosing(db)

    instance = WhatsAppExportMonitor(
        _Factory(),  # type: ignore[arg-type]
        MonitorConfig(monitored_path=path, rehash_after=rehash_after),
        importer=real_importer,
        publisher=real_publisher,
        indexer=indexer,
        engine=None,
        clock=lambda: now,
    )
    return instance, real_importer, real_publisher


class _NonClosing:
    """Hands the test's session to the monitor without letting it be closed."""

    def __init__(self, session: Session) -> None:
        self._session = session

    def __enter__(self) -> Session:
        return self._session

    def __exit__(self, *exc: object) -> None:
        return None


def state_of(db: Session, path: Path) -> WhatsAppMonitorState | None:
    return db.execute(
        select(WhatsAppMonitorState).where(WhatsAppMonitorState.monitored_path == str(path))
    ).scalar_one_or_none()


def write(path: Path, body: str) -> None:
    path.write_text(body, encoding="utf-8")


EXPORT = "[10/06/2026, 09:00:00] דנה: הפרויקט הגדול יצא לדרך\n"
OTHER = "[10/06/2026, 09:05:00] רועי: עדכון נוסף על הפרויקט הגדול\n"


# -- the states -------------------------------------------------------------


class TestAbsentInput:
    def test_a_missing_file_is_no_input_not_a_failure(self, db: Session, tmp_path: Path) -> None:
        path = tmp_path / "_chat.txt"
        instance, importer, publisher = build(db, path)

        outcome = instance.run_cycle()

        assert outcome.outcome == monitor_rules.OUTCOME_NO_INPUT
        assert importer.calls == []
        assert publisher.calls == []

    def test_an_empty_file_is_treated_as_no_input(self, db: Session, tmp_path: Path) -> None:
        """An empty export is almost always an interrupted copy.

        Importing it would store zero messages and mark itself successful,
        retiring a perfectly good projection in favour of nothing.
        """
        path = tmp_path / "_chat.txt"
        write(path, "")
        instance, importer, _ = build(db, path)

        assert instance.run_cycle().outcome == monitor_rules.OUTCOME_NO_INPUT
        assert importer.calls == []

    def test_a_file_removed_after_a_successful_import_does_not_retract_it(
        self, db: Session, tmp_path: Path
    ) -> None:
        path = tmp_path / "_chat.txt"
        write(path, EXPORT)
        instance, _, _ = build(db, path, indexer=FakeIndexer())
        instance.run_cycle()
        recorded = state_of(db, path)
        assert recorded is not None
        digest = recorded.content_hash

        path.unlink()
        outcome = instance.run_cycle()

        assert outcome.outcome == monitor_rules.OUTCOME_NO_INPUT
        after = state_of(db, path)
        assert after is not None
        # The hash and stage survive, so restoring the file is not a new import.
        assert after.content_hash == digest
        assert after.stage == MONITOR_STAGE_INDEXED


class TestFirstSight:
    def test_a_new_file_is_imported_and_published(self, db: Session, tmp_path: Path) -> None:
        path = tmp_path / "_chat.txt"
        write(path, EXPORT)
        indexer = FakeIndexer()
        instance, importer, publisher = build(db, path, indexer=indexer)

        outcome = instance.run_cycle()

        assert outcome.outcome == monitor_rules.OUTCOME_IMPORTED
        assert len(importer.calls) == 1
        assert publisher.calls == [ensure_import(db)]
        assert indexer.calls == 1

        recorded = state_of(db, path)
        assert recorded is not None
        assert recorded.stage == MONITOR_STAGE_INDEXED
        assert recorded.content_hash == importer.calls[0].sha256
        assert recorded.semantics == monitor_rules.current_semantics()
        assert recorded.source_import_id == ensure_import(db)

    def test_the_recorded_signature_matches_the_file(self, db: Session, tmp_path: Path) -> None:
        path = tmp_path / "_chat.txt"
        write(path, EXPORT)
        instance, _, _ = build(db, path, indexer=FakeIndexer())
        instance.run_cycle()

        stat = path.stat()
        recorded = state_of(db, path)
        assert recorded is not None
        assert (recorded.signature_mtime_ns, recorded.signature_size) == (
            stat.st_mtime_ns,
            stat.st_size,
        )


class TestUnchanged:
    def test_an_unchanged_file_does_no_work_at_all(self, db: Session, tmp_path: Path) -> None:
        """The property that makes this safe to run every ten minutes forever."""
        path = tmp_path / "_chat.txt"
        write(path, EXPORT)
        instance, importer, publisher = build(db, path, indexer=FakeIndexer())
        instance.run_cycle()

        outcome = instance.run_cycle()

        assert outcome.outcome == monitor_rules.OUTCOME_UNCHANGED
        assert outcome.hashed is False, "an unchanged signature must not cost a read"
        assert len(importer.calls) == 1
        assert publisher.calls == [ensure_import(db)]

    def test_metadata_only_change_hashes_once_and_imports_nothing(
        self, db: Session, tmp_path: Path
    ) -> None:
        """A touch, or a re-copy of identical bytes.

        The signature moved, so the file is read - but the bytes did not, so
        nothing is imported and the new signature is recorded to make the next
        cycle cheap again.
        """
        path = tmp_path / "_chat.txt"
        write(path, EXPORT)
        instance, importer, publisher = build(db, path, indexer=FakeIndexer())
        instance.run_cycle()
        first = state_of(db, path)
        assert first is not None
        # Copied out, not held as attributes: `state_of` returns the identity
        # mapped ORM object, so reading `first.signature_mtime_ns` after the
        # second cycle would read the *new* value and compare it to itself.
        first_signature = first.signature_mtime_ns
        first_hash = first.content_hash

        # Same bytes, new mtime. Set explicitly rather than by rewriting: the
        # filesystem's timestamp resolution is coarser than this test runs, so
        # a rewrite can legitimately produce the identical `mtime_ns` and the
        # test would be asserting nothing.
        stat = path.stat()
        touched = stat.st_mtime_ns + 5_000_000_000
        os.utime(path, ns=(touched, touched))
        outcome = instance.run_cycle()

        assert outcome.outcome == monitor_rules.OUTCOME_UNCHANGED
        assert outcome.hashed is True
        assert len(importer.calls) == 1, "identical bytes must not be re-imported"
        assert publisher.calls == [ensure_import(db)]
        after = state_of(db, path)
        assert after is not None
        assert after.signature_mtime_ns != first_signature
        assert after.content_hash == first_hash

    def test_a_stale_hash_is_reverified_even_with_an_unchanged_signature(
        self, db: Session, tmp_path: Path
    ) -> None:
        """A timestamp-preserving replacement of the same length is invisible.

        So an unchanged signature is trusted only for a bounded time. Past that,
        the file is read regardless - which is the only thing standing between
        this design and a silently stale projection.
        """
        path = tmp_path / "_chat.txt"
        write(path, EXPORT)
        instance, importer, _ = build(db, path, indexer=FakeIndexer(), now=NOW)
        instance.run_cycle()

        later, _, _ = build(
            db,
            path,
            importer=importer,
            indexer=FakeIndexer(),
            now=NOW + timedelta(hours=7),
        )
        outcome = later.run_cycle()

        assert outcome.hashed is True, "the hash must be re-verified once it is stale"
        assert outcome.outcome == monitor_rules.OUTCOME_UNCHANGED


class TestChangedContent:
    def test_the_same_path_with_new_bytes_is_imported(self, db: Session, tmp_path: Path) -> None:
        """The workflow this feature exists for: replacement in place.

        No new filename, no new directory entry, no operator command.
        """
        path = tmp_path / "_chat.txt"
        write(path, EXPORT)
        instance, importer, publisher = build(db, path, indexer=FakeIndexer())
        instance.run_cycle()

        write(path, EXPORT + OTHER)
        outcome = instance.run_cycle()

        assert outcome.outcome == monitor_rules.OUTCOME_IMPORTED
        assert len(importer.calls) == 2
        assert importer.calls[1].sha256 != importer.calls[0].sha256
        assert publisher.calls == [ensure_import(db), ensure_import(db)]

    def test_a_semantics_bump_defeats_an_unchanged_signature(
        self, db: Session, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """The same bytes read under a new parser are a different import.

        Without this the one mechanism whose job is to notice change would be
        blind to the change that alters how everything is read.
        """
        path = tmp_path / "_chat.txt"
        write(path, EXPORT)
        instance, importer, _ = build(db, path, indexer=FakeIndexer())
        instance.run_cycle()
        assert len(importer.calls) == 1

        monkeypatch.setattr(monitor_rules, "PARSER_VERSION", "whatsapp-parser-v3")
        outcome = instance.run_cycle()

        assert outcome.outcome == monitor_rules.OUTCOME_IMPORTED
        assert len(importer.calls) == 2
        recorded = state_of(db, path)
        assert recorded is not None
        assert "whatsapp-parser-v3" in (recorded.semantics or "")


class TestRestart:
    def test_a_fresh_process_revalidates_rather_than_trusting_memory(
        self, db: Session, tmp_path: Path
    ) -> None:
        """State survives a restart, and so does the obligation to check it.

        A second monitor instance - a new process - reads the row the first one
        wrote and reaches the same conclusion without re-importing.
        """
        path = tmp_path / "_chat.txt"
        write(path, EXPORT)
        first, importer, _ = build(db, path, indexer=FakeIndexer())
        first.run_cycle()

        second, _, _ = build(db, path, importer=importer, indexer=FakeIndexer())
        outcome = second.run_cycle()

        assert outcome.outcome == monitor_rules.OUTCOME_UNCHANGED
        assert len(importer.calls) == 1

    def test_a_restart_after_a_changed_file_still_imports(
        self, db: Session, tmp_path: Path
    ) -> None:
        path = tmp_path / "_chat.txt"
        write(path, EXPORT)
        first, importer, _ = build(db, path, indexer=FakeIndexer())
        first.run_cycle()

        write(path, EXPORT + OTHER)
        second, _, _ = build(db, path, importer=importer, indexer=FakeIndexer())

        assert second.run_cycle().outcome == monitor_rules.OUTCOME_IMPORTED
        assert len(importer.calls) == 2


class TestStageRecovery:
    """ "Unchanged" must never mean "nothing to do"."""

    def test_a_failed_projection_leaves_the_stage_owed(self, db: Session, tmp_path: Path) -> None:
        path = tmp_path / "_chat.txt"
        write(path, EXPORT)
        publisher = FakePublisher(raises=RuntimeError("projection exploded"))
        instance, _, _ = build(db, path, publisher=publisher, indexer=FakeIndexer())

        instance.run_cycle()

        recorded = state_of(db, path)
        assert recorded is not None
        assert recorded.stage == MONITOR_STAGE_IMPORTED, "a failed projection must stay owed"

    def test_the_next_cycle_resumes_the_owed_projection_without_reimporting(
        self, db: Session, tmp_path: Path
    ) -> None:
        path = tmp_path / "_chat.txt"
        write(path, EXPORT)
        failing = FakePublisher(raises=RuntimeError("projection exploded"))
        instance, importer, _ = build(db, path, publisher=failing, indexer=FakeIndexer())
        instance.run_cycle()
        assert len(importer.calls) == 1

        working = FakePublisher()
        resumed, _, _ = build(db, path, importer=importer, publisher=working, indexer=FakeIndexer())
        outcome = resumed.run_cycle()

        assert outcome.outcome == monitor_rules.OUTCOME_RESUMED
        assert len(importer.calls) == 1, "the bytes were already imported"
        assert working.calls == [ensure_import(db)]
        recorded = state_of(db, path)
        assert recorded is not None
        assert recorded.stage == MONITOR_STAGE_INDEXED

    def test_a_failed_index_refresh_leaves_a_projected_but_unindexed_state(
        self, db: Session, tmp_path: Path
    ) -> None:
        """Searchable-later is a correct state, not a broken one."""
        path = tmp_path / "_chat.txt"
        write(path, EXPORT)
        indexer = FakeIndexer(raises=RuntimeError("embedding backend down"))
        instance, _, publisher = build(db, path, indexer=indexer)

        instance.run_cycle()

        recorded = state_of(db, path)
        assert recorded is not None
        assert recorded.stage == MONITOR_STAGE_PROJECTED
        assert publisher.calls == [ensure_import(db)]

    def test_without_an_indexer_the_refresh_stays_owed(self, db: Session, tmp_path: Path) -> None:
        """`indexer=None` is the default and must not look like success.

        Reconciliation will find the document later by asking the index what it
        is missing; recording `indexed` here would claim work nobody did.
        """
        path = tmp_path / "_chat.txt"
        write(path, EXPORT)
        instance, _, _ = build(db, path, indexer=None)

        instance.run_cycle()

        recorded = state_of(db, path)
        assert recorded is not None
        assert recorded.stage == MONITOR_STAGE_PROJECTED


class TestARestartRevalidatesTheSource:
    """R08. A persisted signature was written by a process that is not this one.

    `(mtime_ns, size)` is a cheap proxy, not proof: a file can be replaced with
    different content of the same size inside one nanosecond-resolution window,
    and a restart is precisely when this process has no idea what happened while
    it was not running. A newly constructed monitor that trusted a recent
    persisted signature would report `unchanged` for a file it had never read.
    """

    def test_a_fresh_monitor_hashes_on_its_first_cycle(self, db: Session, tmp_path: Path) -> None:
        path = tmp_path / "_chat.txt"
        write(path, EXPORT)
        first, importer, publisher = build(db, path, indexer=FakeIndexer())
        first.run_cycle()

        # A restart: same file, same recorded state, brand new monitor object.
        second, _, _ = build(
            db, path, importer=importer, publisher=publisher, indexer=FakeIndexer()
        )
        outcome = second.run_cycle()

        assert outcome.hashed is True, "a restarted monitor trusted a signature it never verified"

    def test_the_same_instance_still_uses_the_cheap_path(self, db: Session, tmp_path: Path) -> None:
        """The control: the first-cycle rule must not disable the optimisation."""
        path = tmp_path / "_chat.txt"
        write(path, EXPORT)
        monitor, _, _ = build(db, path, indexer=FakeIndexer())

        monitor.run_cycle()
        second = monitor.run_cycle()

        assert second.hashed is False
        assert second.outcome == monitor_rules.OUTCOME_UNCHANGED

    def test_a_restart_on_an_unchanged_file_still_imports_nothing(
        self, db: Session, tmp_path: Path
    ) -> None:
        """Revalidation is a read, not a reimport."""
        path = tmp_path / "_chat.txt"
        write(path, EXPORT)
        first, importer, publisher = build(db, path, indexer=FakeIndexer())
        first.run_cycle()
        imports_after_first = len(importer.calls)

        second, _, _ = build(
            db, path, importer=importer, publisher=publisher, indexer=FakeIndexer()
        )
        second.run_cycle()

        assert len(importer.calls) == imports_after_first


class TestAFailureThatDoesNotRaise:
    """R02. The publication contract's whole point.

    `DocumentIndexer` catches per-document failures and returns a result
    reporting them rather than raising. The monitor used to advance on the
    absence of an exception, so this exact shape was recorded as `indexed` -
    and because the stage was then complete, unchanged bytes on every later
    cycle meant "nothing owed" and the work was never retried.
    """

    def test_a_failed_document_does_not_become_indexed(self, db: Session, tmp_path: Path) -> None:
        path = tmp_path / "_chat.txt"
        write(path, EXPORT)
        instance, _, _ = build(db, path, indexer=FakeIndexer(failed=1))

        instance.run_cycle()

        recorded = state_of(db, path)
        assert recorded is not None
        assert recorded.stage == MONITOR_STAGE_PROJECTED, (
            "a publication reporting failures was acknowledged as complete"
        )

    def test_the_cycle_reports_the_failure(self, db: Session, tmp_path: Path) -> None:
        """The domain job must not read this as a healthy cycle."""
        path = tmp_path / "_chat.txt"
        write(path, EXPORT)
        instance, _, _ = build(db, path, indexer=FakeIndexer(failed=1))

        instance.run_cycle()

        recorded = state_of(db, path)
        assert recorded is not None
        assert recorded.last_outcome == monitor_rules.OUTCOME_FAILED

    def test_unchanged_bytes_still_retry_the_owed_publication(
        self, db: Session, tmp_path: Path
    ) -> None:
        """The consequence that made the defect permanent rather than transient."""
        path = tmp_path / "_chat.txt"
        write(path, EXPORT)
        failing = FakeIndexer(failed=1)
        first, importer, publisher = build(db, path, indexer=failing)
        first.run_cycle()

        # Nothing on disk changed. The work is still owed.
        working = FakeIndexer()
        second, _, _ = build(db, path, importer=importer, publisher=publisher, indexer=working)
        second.run_cycle()

        assert working.calls == 1, "owed publication was not retried"
        recorded = state_of(db, path)
        assert recorded is not None
        assert recorded.stage == MONITOR_STAGE_INDEXED

    def test_a_result_of_none_is_not_success(self, db: Session, tmp_path: Path) -> None:
        """The shape the old fake used, which is why the old tests passed."""
        path = tmp_path / "_chat.txt"
        write(path, EXPORT)
        instance, _, _ = build(db, path, indexer=FakeIndexer(result=None))

        instance.run_cycle()

        recorded = state_of(db, path)
        assert recorded is not None
        assert recorded.stage == MONITOR_STAGE_PROJECTED

    def test_a_forward_only_publication_is_not_acknowledged(
        self, db: Session, tmp_path: Path
    ) -> None:
        """R03. A forward-only pass cannot have retired the superseded projection.

        This is what left import 4's conversation live in the index while
        import 5 was the selected projection.
        """
        path = tmp_path / "_chat.txt"
        write(path, EXPORT)
        instance, _, _ = build(db, path, indexer=FakeIndexer(reverse=False))

        instance.run_cycle()

        recorded = state_of(db, path)
        assert recorded is not None
        assert recorded.stage == MONITOR_STAGE_PROJECTED

    def test_a_clean_forward_and_reverse_pass_is_acknowledged(
        self, db: Session, tmp_path: Path
    ) -> None:
        """The control: the corrected contract must still accept real success."""
        path = tmp_path / "_chat.txt"
        write(path, EXPORT)
        instance, _, _ = build(db, path, indexer=FakeIndexer())

        instance.run_cycle()

        recorded = state_of(db, path)
        assert recorded is not None
        assert recorded.stage == MONITOR_STAGE_INDEXED


class TestFailuresAreNotAcknowledged:
    def test_a_parser_failure_records_no_hash(self, db: Session, tmp_path: Path) -> None:
        """The next cycle must retry this file, not treat it as processed."""
        path = tmp_path / "_chat.txt"
        write(path, EXPORT)
        importer = FakeImporter(raises=ExportDecodeError("not valid UTF-8"))
        instance, _, publisher = build(db, path, importer=importer, indexer=FakeIndexer())

        outcome = instance.run_cycle()

        assert outcome.outcome == monitor_rules.OUTCOME_FAILED
        assert publisher.calls == []
        recorded = state_of(db, path)
        assert recorded is not None
        assert recorded.content_hash is None, "a failed parse must not be recorded as processed"

    def test_a_failed_import_is_retried_on_the_next_cycle(
        self, db: Session, tmp_path: Path
    ) -> None:
        path = tmp_path / "_chat.txt"
        write(path, EXPORT)
        failing = FakeImporter(raises=ExportDecodeError("not valid UTF-8"))
        instance, _, _ = build(db, path, importer=failing, indexer=FakeIndexer())
        instance.run_cycle()

        working = FakeImporter()
        retried, _, publisher = build(db, path, importer=working, indexer=FakeIndexer())
        outcome = retried.run_cycle()

        assert outcome.outcome == monitor_rules.OUTCOME_IMPORTED
        assert len(working.calls) == 1

    def test_an_unsuccessful_import_result_is_not_recorded_as_done(
        self, db: Session, tmp_path: Path
    ) -> None:
        """A result object saying it failed is as binding as an exception."""
        path = tmp_path / "_chat.txt"
        write(path, EXPORT)
        importer = FakeImporter(result=FakeImportResult(succeeded=False))
        instance, _, publisher = build(db, path, importer=importer, indexer=FakeIndexer())

        outcome = instance.run_cycle()

        assert outcome.outcome == monitor_rules.OUTCOME_FAILED
        assert publisher.calls == []
        recorded = state_of(db, path)
        assert recorded is not None
        assert recorded.content_hash is None


class TestUnsupportedInput:
    def test_a_non_text_export_is_refused_rather_than_parsed(
        self, db: Session, tmp_path: Path
    ) -> None:
        path = tmp_path / "_chat.zip"
        write(path, "not really a zip, but the suffix is what is checked")
        instance, importer, _ = build(db, path)

        outcome = instance.run_cycle()

        assert outcome.outcome == monitor_rules.OUTCOME_FAILED
        assert importer.calls == []


class TestLogsCarryNoContent:
    def test_the_outcome_never_carries_the_message_body(self, db: Session, tmp_path: Path) -> None:
        """An export is customer conversation; an outcome ends up in logs."""
        path = tmp_path / "_chat.txt"
        write(path, EXPORT)
        instance, _, _ = build(db, path, indexer=FakeIndexer())

        outcome = instance.run_cycle()

        rendered = repr(outcome)
        assert "הפרויקט הגדול" not in rendered
        assert "דנה" not in rendered
        # The hash is a prefix, not the whole digest and not the file.
        assert outcome.content_hash_prefix is not None
        assert len(outcome.content_hash_prefix) == 12
