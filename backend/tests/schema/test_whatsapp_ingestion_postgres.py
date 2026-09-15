"""WhatsApp ingestion against real PostgreSQL.

Real files on a temporary disk, a real database, and no network at all. The
guarantees under test - unique canonical messages, one occurrence per
appearance, exact-file reruns, resumable failures - are database behaviour,
so a mocked repository would prove nothing about them.
"""

from __future__ import annotations

import shutil
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
from sqlalchemy import Engine, text
from sqlalchemy.orm import Session, sessionmaker

from app.services.whatsapp import repository, selector
from app.services.whatsapp.exceptions import (
    ExportChangedError,
    ExportDecodeError,
    FingerprintVersionMismatchError,
    NoEligibleExportError,
    UnsupportedExportError,
)
from app.services.whatsapp.importer import WhatsAppExportImporter
from app.services.whatsapp.noise import NOISE_VERSION
from app.services.whatsapp.types import FINGERPRINT_VERSION, PARSER_VERSION

pytestmark = pytest.mark.integration

#: Semantic versions this build does not use, for the bump scenarios below.
#:
#: Derived from the live constants rather than written as the next literal in
#: the sequence. These tests are about what happens when parsing or fingerprint
#: semantics *move*, and naming the destination whatsapp-parser-v2 meant that
#: the moment the parser actually reached v2 - Phase 15.4, where stripping the
#: edit marker changed canonicalisation - every one of these scenarios quietly
#: became reprocessing under the version already in use, and stopped testing
#: the thing it was written for. A derivation cannot go stale that way.
NEXT_PARSER_VERSION = f"{PARSER_VERSION}-next"
NEXT_FINGERPRINT_VERSION = f"{FINGERPRINT_VERSION}-next"

JERUSALEM = "Asia/Jerusalem"

M1 = "13/08/2026, 09:00 - Alice: starting the upgrade"
M2 = "13/08/2026, 09:05 - Dana Levi: מתחילים בשדרוג 🚀"
M3 = "13/08/2026, 09:10 - Bob: CHG0012345 is now in Implement"
M4 = "13/08/2026, 10:00 - Alice: upgrade finished"
M5 = "13/08/2026, 10:05 - Bob: closing CHG0012345"


@pytest.fixture
def export_dir(tmp_path: Path) -> Path:
    directory = tmp_path / "input-export"
    directory.mkdir()
    return directory


@pytest.fixture
def session_factory(schema_engine: Engine) -> Iterator[sessionmaker[Session]]:
    yield sessionmaker(bind=schema_engine, expire_on_commit=False)


@pytest.fixture(autouse=True)
def clean_tables(schema_engine: Engine) -> Iterator[None]:
    def wipe() -> None:
        with schema_engine.begin() as connection:
            connection.execute(text("DELETE FROM whatsapp_message_occurrences"))
            connection.execute(text("DELETE FROM whatsapp_messages"))
            connection.execute(text("DELETE FROM source_imports WHERE source_name = 'whatsapp'"))

    wipe()
    yield
    wipe()


def write_export(directory: Path, name: str, lines: list[str], *, newline: str = "\n") -> Path:
    path = directory / name
    path.write_text(newline.join(lines) + newline, encoding="utf-8")
    return path


def make_importer(
    session_factory: sessionmaker[Session],
    *,
    batch_size: int = 500,
    parser_version: str = PARSER_VERSION,
    fingerprint_version: str = FINGERPRINT_VERSION,
    allow_fingerprint_migration: bool = False,
) -> WhatsAppExportImporter:
    return WhatsAppExportImporter(
        session_factory,
        date_order="DMY",
        timezone=JERUSALEM,
        batch_size=batch_size,
        parser_version=parser_version,
        fingerprint_version=fingerprint_version,
        allow_fingerprint_migration=allow_fingerprint_migration,
    )


def ingest(
    session_factory: sessionmaker[Session],
    path: Path,
    *,
    dry_run: bool = False,
    batch_size: int = 500,
    parser_version: str = PARSER_VERSION,
    fingerprint_version: str = FINGERPRINT_VERSION,
    allow_fingerprint_migration: bool = False,
) -> Any:
    export = selector.describe(path)
    importer = make_importer(
        session_factory,
        batch_size=batch_size,
        parser_version=parser_version,
        fingerprint_version=fingerprint_version,
        allow_fingerprint_migration=allow_fingerprint_migration,
    )
    return importer.import_export(export, dry_run=dry_run)


def count(db: Session, table: str, where: str = "") -> int:
    clause = f" WHERE {where}" if where else ""
    return db.execute(text(f"SELECT count(*) FROM {table}{clause}")).scalar_one()  # noqa: S608


def messages(db: Session) -> list[Any]:
    return db.execute(
        text(
            "SELECT fingerprint, kind, sender_raw, sender_normalized, message_text, "
            "normalized_text, message_timestamp, fingerprint_version "
            "FROM whatsapp_messages ORDER BY message_timestamp, id"
        )
    ).all()


def occurrences(db: Session) -> list[Any]:
    return db.execute(
        text(
            "SELECT source_import_id, source_message_index, source_line_start, "
            "source_line_end, raw_timestamp_text, raw_sender_text, whatsapp_message_id "
            "FROM whatsapp_message_occurrences "
            "ORDER BY source_import_id, source_message_index"
        )
    ).all()


def imports(db: Session) -> list[Any]:
    return db.execute(
        text(
            "SELECT id, source_identifier, content_hash, status, file_name, file_size, "
            "metadata FROM source_imports WHERE source_name = 'whatsapp' ORDER BY id"
        )
    ).all()


# --------------------------------------------------------------------------
# A - E: basic ingestion
# --------------------------------------------------------------------------


class TestBasicIngestion:
    def test_three_messages_become_three_canonical_and_three_occurrences(
        self, session_factory: sessionmaker[Session], export_dir: Path, db: Session
    ) -> None:
        result = ingest(session_factory, write_export(export_dir, "chat.txt", [M1, M2, M3]))

        assert result.succeeded
        assert count(db, "whatsapp_messages") == 3
        assert count(db, "whatsapp_message_occurrences") == 3
        assert count(db, "source_imports", "source_name = 'whatsapp' AND status = 'succeeded'") == 1
        assert result.stats.parser.logical_messages == 3
        assert result.stats.reconciles()

    def test_a_multiline_message_stays_one_canonical_row(
        self, session_factory: sessionmaker[Session], export_dir: Path, db: Session
    ) -> None:
        path = write_export(export_dir, "chat.txt", [M1, "second line", "", "third paragraph", M4])
        ingest(session_factory, path)

        assert count(db, "whatsapp_messages") == 2
        stored = messages(db)[0]
        assert stored.message_text == "starting the upgrade\nsecond line\n\nthird paragraph"

    def test_hebrew_and_emoji_round_trip(
        self, session_factory: sessionmaker[Session], export_dir: Path, db: Session
    ) -> None:
        ingest(session_factory, write_export(export_dir, "chat.txt", [M2]))

        stored = messages(db)[0]
        assert stored.message_text == "מתחילים בשדרוג 🚀"
        assert stored.sender_raw == "Dana Levi"

    @pytest.mark.parametrize(
        "line",
        [
            "13/08/2026, 09:14 - Alice: Hi",
            "13/08/2026, 09:14:22 - Alice: Hi",
            "[13/08/2026, 09:14] Alice: Hi",
            "[13/08/2026, 09:14:22] Alice: Hi",
        ],
    )
    def test_every_supported_header_variant_imports(
        self, session_factory: sessionmaker[Session], export_dir: Path, db: Session, line: str
    ) -> None:
        ingest(session_factory, write_export(export_dir, "chat.txt", [line]))
        assert count(db, "whatsapp_messages") == 1
        assert messages(db)[0].sender_raw == "Alice"

    def test_a_system_event_has_no_sender(
        self, session_factory: sessionmaker[Session], export_dir: Path, db: Session
    ) -> None:
        """A line the parser read with the system grammar keeps no sender.

        The fixture used to be "Alice added Carol". Phase 17.1's ingestion noise
        policy refuses to store membership notices at all, so that line no longer
        produces a row - see `TestIngestionNoise` below, which pins that
        directly. This one needs a system event that is *not* noise, because the
        rule it exists for is about senders rather than about membership.
        """
        ingest(
            session_factory,
            write_export(export_dir, "chat.txt", ["[13/08/2026, 10:05] Alice pinned a message"]),
        )

        stored = messages(db)[0]
        assert stored.kind == "system"
        assert stored.sender_raw is None
        assert stored.sender_normalized is None

    def test_provenance_records_position_and_raw_header(
        self, session_factory: sessionmaker[Session], export_dir: Path, db: Session
    ) -> None:
        ingest(session_factory, write_export(export_dir, "chat.txt", [M1, "cont", M4]))

        rows = occurrences(db)
        assert [row.source_message_index for row in rows] == [0, 1]
        assert (rows[0].source_line_start, rows[0].source_line_end) == (1, 2)
        assert rows[0].raw_timestamp_text == "13/08/2026, 09:00"
        assert rows[0].raw_sender_text == "Alice"


class TestIngestionNoise:
    """Three classes of line that are artefacts of the medium, not messages.

    Filtered before canonical persistence, because a row that exists is a row a
    group membership, a correlation or the search index can already point at.

    The other half of this contract - and the one that is easy to get wrong - is
    everything that must **not** be filtered. Operational routine is evidence:
    "we are starting", "the activity ended", a bridge notice, a NOC roll-call
    and any authored sentence containing left/removed/added are real things real
    people wrote, and the Big Project page shows them.
    """

    NOISE = (
        ("[13/08/2026, 10:05] Alice added Carol", "membership"),
        ("[13/08/2026, 10:05] Carol left", "membership"),
        ("[13/08/2026, 10:05] Dana joined using this group's invite link", "membership"),
        ("[13/08/2026, 10:05] You deleted this message", "deleted"),
        (
            "[13/08/2026, 10:05] Messages and calls are end-to-end encrypted. "
            "No one outside of this chat can read them.",
            "banner",
        ),
    )

    KEPT = (
        ("[13/08/2026, 10:05] Alice: מתחילים בפעילות הפרויקט הגדול", "routine operational"),
        ("[13/08/2026, 10:05] Alice: הפעילות הסתיימה - הפרויקט הגדול", "routine operational"),
        ("[13/08/2026, 10:05] Alice: I left the bridge, handing over to Roi", "authored"),
        ("[13/08/2026, 10:05] Alice: Roi removed the stale ACL rule", "authored"),
        ("[13/08/2026, 10:05] Alice: נשמח לפתיחת ציר", "routine operational"),
        ("[13/08/2026, 10:05] Alice: צוות NOC כתבו: השירות הועבר", "NOC evidence"),
    )

    @pytest.mark.parametrize(("line", "category"), NOISE, ids=[c for _, c in NOISE])
    def test_noise_is_not_stored(
        self,
        session_factory: sessionmaker[Session],
        export_dir: Path,
        db: Session,
        line: str,
        category: str,
    ) -> None:
        ingest(session_factory, write_export(export_dir, "chat.txt", [line]))

        assert count(db, "whatsapp_messages") == 0, f"{category} noise was stored"
        assert count(db, "whatsapp_message_occurrences") == 0

    @pytest.mark.parametrize(("line", "reason"), KEPT, ids=[r for _, r in KEPT])
    def test_real_messages_survive_the_filter(
        self,
        session_factory: sessionmaker[Session],
        export_dir: Path,
        db: Session,
        line: str,
        reason: str,
    ) -> None:
        """The over-filtering direction, which has no visible symptom."""
        ingest(session_factory, write_export(export_dir, "chat.txt", [line]))

        assert count(db, "whatsapp_messages") == 1, f"a {reason} message was filtered away"

    def test_the_arithmetic_is_recorded(
        self, session_factory: sessionmaker[Session], export_dir: Path, db: Session
    ) -> None:
        """parsed = retained + filtered, answerable from the audit row alone."""
        result = ingest(
            session_factory,
            write_export(
                export_dir,
                "chat.txt",
                [M1, "[13/08/2026, 10:05] Alice added Carol", M2],
            ),
        )

        assert result.stats.parser.logical_messages == 3
        assert result.stats.filtered_total == 1
        assert result.stats.filtered == {"membership_notice": 1}
        assert result.stats.occurrences_total == 2
        assert result.stats.reconciles(), "every parsed line must be stored or counted"

        # `imports` selects the raw columns, so the JSONB payload arrives under
        # its database name `metadata` rather than the ORM's `extra`.
        stored = imports(db)[0].metadata
        assert stored["filtered_total"] == 1
        assert stored["filtered_by_category"] == {"membership_notice": 1}
        assert stored["noise_version"] == NOISE_VERSION


# --------------------------------------------------------------------------
# F - I: identity and overlap
# --------------------------------------------------------------------------


class TestExactFileIdentity:
    def test_re_importing_the_same_file_is_a_no_op(
        self, session_factory: sessionmaker[Session], export_dir: Path, db: Session
    ) -> None:
        path = write_export(export_dir, "chat.txt", [M1, M2, M3])
        ingest(session_factory, path)

        second = ingest(session_factory, path)

        assert second.already_imported is True
        assert count(db, "whatsapp_messages") == 3
        assert count(db, "whatsapp_message_occurrences") == 3
        assert len(imports(db)) == 1

    def test_a_renamed_identical_file_is_still_the_same_content(
        self, session_factory: sessionmaker[Session], export_dir: Path, db: Session
    ) -> None:
        """Identity is the bytes, never the filename.

        Exports are routinely re-downloaded under a new name; treating that
        as new content would duplicate every occurrence in the conversation.
        """
        original = write_export(export_dir, "chat.txt", [M1, M2, M3])
        renamed = export_dir / "chat (1).txt"
        shutil.copy2(original, renamed)

        ingest(session_factory, original)
        second = ingest(session_factory, renamed)

        assert second.already_imported is True
        assert count(db, "whatsapp_messages") == 3
        assert count(db, "whatsapp_message_occurrences") == 3
        assert len(imports(db)) == 1

    def test_the_stored_identity_separates_content_from_interpretation(
        self, session_factory: sessionmaker[Session], export_dir: Path, db: Session
    ) -> None:
        path = write_export(export_dir, "chat.txt", [M1])
        result = ingest(session_factory, path)

        row = imports(db)[0]
        # content_hash is the raw bytes; source_identifier adds the parser
        # version, so a future semantic bump is not blocked forever.
        assert row.content_hash == result.export.sha256
        assert row.source_identifier == (
            f"{PARSER_VERSION}+{FINGERPRINT_VERSION}+{NOISE_VERSION}:{result.export.sha256}"
        )
        assert row.file_name == "chat.txt"

    def test_a_new_parser_version_may_reprocess_the_same_bytes(
        self, session_factory: sessionmaker[Session], export_dir: Path, db: Session
    ) -> None:
        """The reason the identifier is versioned at all.

        Keyed on the digest alone, a success under v1 would permanently
        prevent ever reinterpreting the file under v2 - the versioning would
        exist but could never be acted on.
        """
        path = write_export(export_dir, "chat.txt", [M1, M2])
        ingest(session_factory, path)

        second = ingest(session_factory, path, parser_version=NEXT_PARSER_VERSION)

        assert second.already_imported is False
        assert second.succeeded
        rows = imports(db)
        assert len(rows) == 2
        assert {row.content_hash for row in rows} == {second.export.sha256}
        # Same messages, so no new canonical rows - only new provenance.
        assert count(db, "whatsapp_messages") == 2
        assert count(db, "whatsapp_message_occurrences") == 4

    def test_both_parser_versions_are_findable_by_content(
        self, session_factory: sessionmaker[Session], export_dir: Path
    ) -> None:
        path = write_export(export_dir, "chat.txt", [M1])
        first = ingest(session_factory, path)
        ingest(session_factory, path, parser_version=NEXT_PARSER_VERSION)

        with session_factory() as session:
            found = repository.find_imports_for_content(session, first.export.sha256)
        assert len(found) == 2


class TestOverlappingExports:
    def test_overlapping_exports_reuse_canonical_rows(
        self, session_factory: sessionmaker[Session], export_dir: Path, db: Session
    ) -> None:
        """The central guarantee of the phase.

        Export A has three messages; export B is the same conversation with
        two more. Five real messages, eight appearances.
        """
        export_a = write_export(export_dir, "a.txt", [M1, M2, M3])
        export_b = write_export(export_dir, "b.txt", [M1, M2, M3, M4, M5])

        ingest(session_factory, export_a)
        ingest(session_factory, export_b)

        assert count(db, "whatsapp_messages") == 5
        assert count(db, "whatsapp_message_occurrences") == 8
        assert count(db, "source_imports", "source_name = 'whatsapp' AND status = 'succeeded'") == 2

    def test_a_shared_message_has_one_row_and_one_occurrence_per_import(
        self, session_factory: sessionmaker[Session], export_dir: Path, db: Session
    ) -> None:
        # The two exports must differ in content, or they would be the same
        # export: identical bytes are one file however they are named.
        ingest(session_factory, write_export(export_dir, "a.txt", [M1]))
        ingest(session_factory, write_export(export_dir, "b.txt", [M1, M4]))

        assert count(db, "whatsapp_messages") == 2
        shared = [row for row in occurrences(db) if row.raw_timestamp_text == "13/08/2026, 09:00"]
        assert len(shared) == 2
        assert shared[0].whatsapp_message_id == shared[1].whatsapp_message_id
        assert shared[0].source_import_id != shared[1].source_import_id

    def test_the_second_import_reports_reuse_rather_than_insertion(
        self, session_factory: sessionmaker[Session], export_dir: Path
    ) -> None:
        ingest(session_factory, write_export(export_dir, "a.txt", [M1, M2, M3]))
        second = ingest(session_factory, write_export(export_dir, "b.txt", [M1, M2, M3, M4]))

        assert second.stats.canonical_reused == 3
        assert second.stats.canonical_inserted == 1
        assert second.stats.occurrences_inserted == 4


# --------------------------------------------------------------------------
# J - O: fingerprint discrimination
# --------------------------------------------------------------------------


class TestFingerprintDiscrimination:
    def test_the_same_message_twice_in_one_export_keeps_both_positions(
        self, session_factory: sessionmaker[Session], export_dir: Path, db: Session
    ) -> None:
        """Minute-precision exports make this genuinely ambiguous.

        One canonical row because the content is identical; two occurrences
        because the positions differ and provenance must not be discarded.
        """
        result = ingest(session_factory, write_export(export_dir, "chat.txt", [M1, M1]))

        assert count(db, "whatsapp_messages") == 1
        assert count(db, "whatsapp_message_occurrences") == 2
        assert result.stats.same_import_fingerprint_repeats == 1
        assert result.stats.reconciles()

    @pytest.mark.parametrize(
        ("first", "second"),
        [
            # Same timestamp, different body.
            ("13/08/2026, 09:00 - A: one", "13/08/2026, 09:00 - A: two"),
            # Same body, different timestamp.
            ("13/08/2026, 09:00 - A: one", "13/08/2026, 09:01 - A: one"),
            # Same body and timestamp, different sender.
            ("13/08/2026, 09:00 - A: one", "13/08/2026, 09:00 - B: one"),
            # Emoji, punctuation and record numbers are meaning.
            ("13/08/2026, 09:00 - A: done", "13/08/2026, 09:01 - A: done 🚀"),
            ("13/08/2026, 09:00 - A: CHG0012345", "13/08/2026, 09:01 - A: CHG0012346"),
        ],
    )
    def test_meaningful_differences_stay_distinct(
        self,
        session_factory: sessionmaker[Session],
        export_dir: Path,
        db: Session,
        first: str,
        second: str,
    ) -> None:
        ingest(session_factory, write_export(export_dir, "chat.txt", [first, second]))
        assert count(db, "whatsapp_messages") == 2

    def test_line_ending_differences_do_not_create_a_second_message(
        self, session_factory: sessionmaker[Session], export_dir: Path, db: Session
    ) -> None:
        # CRLF versus LF is an exporting-platform artefact, not content.
        ingest(session_factory, write_export(export_dir, "unix.txt", [M1], newline="\n"))
        ingest(session_factory, write_export(export_dir, "dos.txt", [M1], newline="\r\n"))

        assert count(db, "whatsapp_messages") == 1
        assert count(db, "whatsapp_message_occurrences") == 2


# --------------------------------------------------------------------------
# P - V: operational behaviour
# --------------------------------------------------------------------------


class TestDryRun:
    def test_it_parses_and_reports_but_writes_nothing(
        self, session_factory: sessionmaker[Session], export_dir: Path, db: Session
    ) -> None:
        result = ingest(
            session_factory, write_export(export_dir, "chat.txt", [M1, M2, M3]), dry_run=True
        )

        assert result.stats.parser.logical_messages == 3
        assert count(db, "whatsapp_messages") == 0
        assert count(db, "whatsapp_message_occurrences") == 0
        assert count(db, "source_imports", "source_name = 'whatsapp'") == 0

    def test_it_still_detects_an_already_imported_file(
        self, session_factory: sessionmaker[Session], export_dir: Path
    ) -> None:
        path = write_export(export_dir, "chat.txt", [M1])
        ingest(session_factory, path)

        preview = ingest(session_factory, path, dry_run=True)
        assert preview.already_imported is True

    def test_it_leaves_the_file_in_place(
        self, session_factory: sessionmaker[Session], export_dir: Path
    ) -> None:
        path = write_export(export_dir, "chat.txt", [M1])
        ingest(session_factory, path, dry_run=True)
        assert path.exists()


class TestFailureRecovery:
    def test_a_failed_import_leaves_committed_batches_and_is_retryable(
        self, session_factory: sessionmaker[Session], export_dir: Path, db: Session
    ) -> None:
        """Batch 3 fails; batches 1 and 2 stay, and the retry completes."""
        lines = [f"13/08/2026, 09:{n:02d} - Alice: message {n}" for n in range(6)]
        path = write_export(export_dir, "chat.txt", lines)

        importer = make_importer(session_factory, batch_size=2)
        calls = {"n": 0}
        original = importer._write_batch  # noqa: SLF001

        def explode_on_third(*args: Any, **kwargs: Any) -> None:
            calls["n"] += 1
            if calls["n"] == 3:
                raise RuntimeError("simulated failure mid-import")
            original(*args, **kwargs)

        importer._write_batch = explode_on_third  # type: ignore[method-assign]  # noqa: SLF001

        with pytest.raises(RuntimeError, match="simulated failure"):
            importer.import_export(selector.describe(path))

        assert count(db, "whatsapp_message_occurrences") == 4
        assert imports(db)[0].status == "failed"

        recovered = ingest(session_factory, path)

        assert recovered.succeeded
        assert recovered.already_imported is False
        assert count(db, "whatsapp_messages") == 6
        assert count(db, "whatsapp_message_occurrences") == 6
        # The same import row was resumed, not duplicated.
        assert len(imports(db)) == 1
        assert imports(db)[0].status == "succeeded"

    def test_the_retry_replays_positions_without_duplicating_them(
        self, session_factory: sessionmaker[Session], export_dir: Path, db: Session
    ) -> None:
        lines = [f"13/08/2026, 09:{n:02d} - Alice: message {n}" for n in range(4)]
        path = write_export(export_dir, "chat.txt", lines)

        importer = make_importer(session_factory, batch_size=2)
        calls = {"n": 0}
        original = importer._write_batch  # noqa: SLF001

        def explode_on_second(*args: Any, **kwargs: Any) -> None:
            calls["n"] += 1
            if calls["n"] == 2:
                raise RuntimeError("boom")
            original(*args, **kwargs)

        importer._write_batch = explode_on_second  # type: ignore[method-assign]  # noqa: SLF001
        with pytest.raises(RuntimeError):
            importer.import_export(selector.describe(path))

        retry = ingest(session_factory, path)

        # The first two positions already existed; only the rest were new.
        assert retry.stats.occurrences_existing == 2
        assert retry.stats.occurrences_inserted == 2
        assert count(db, "whatsapp_message_occurrences") == 4

    def test_a_failed_exact_file_is_never_permanently_blocked(
        self, session_factory: sessionmaker[Session], export_dir: Path, db: Session
    ) -> None:
        path = write_export(export_dir, "chat.txt", [M1])
        with session_factory() as session:
            record = repository.start_import(
                session,
                selector.describe(path),
                parser_version=PARSER_VERSION,
                fingerprint_version=FINGERPRINT_VERSION,
                metadata={},
            )
            repository.finish_import(session, record, repository.STATUS_FAILED)
            session.commit()

        result = ingest(session_factory, path)

        assert result.already_imported is False
        assert result.succeeded
        assert count(db, "whatsapp_messages") == 1


class TestFileHandling:
    def test_an_undecodable_file_fails_without_a_success_marker(
        self, session_factory: sessionmaker[Session], export_dir: Path, db: Session
    ) -> None:
        path = export_dir / "broken.txt"
        # Latin-1 bytes that are not valid UTF-8.
        path.write_bytes(b"13/08/2026, 09:00 - Alice: caf\xe9 \xff\xfe broken\n")

        with pytest.raises(ExportDecodeError, match="not valid UTF-8"):
            ingest(session_factory, path)

        assert count(db, "whatsapp_messages") == 0
        assert count(db, "source_imports", "source_name = 'whatsapp' AND status = 'succeeded'") == 0

    def test_a_file_modified_during_ingestion_fails(
        self, session_factory: sessionmaker[Session], export_dir: Path, db: Session
    ) -> None:
        """A copy still in flight must not be stored as a whole conversation."""
        path = write_export(export_dir, "chat.txt", [M1, M2])
        export = selector.describe(path)

        # Simulate the file growing after it was hashed.
        path.write_text("\n".join([M1, M2, M3]) + "\n", encoding="utf-8")

        importer = make_importer(session_factory)
        with pytest.raises(ExportChangedError):
            importer.import_export(export)

        assert count(db, "source_imports", "source_name = 'whatsapp' AND status = 'succeeded'") == 0

    def test_the_source_file_is_never_deleted_or_moved(
        self, session_factory: sessionmaker[Session], export_dir: Path
    ) -> None:
        path = write_export(export_dir, "chat.txt", [M1])
        ingest(session_factory, path)
        assert path.exists()
        assert list(export_dir.iterdir()) == [path]


class TestSelection:
    def test_the_newest_eligible_export_is_chosen(self, export_dir: Path) -> None:
        import os

        older = write_export(export_dir, "older.txt", [M1])
        newer = write_export(export_dir, "newer.txt", [M2])
        os.utime(older, ns=(1_000_000_000_000_000_000, 1_000_000_000_000_000_000))
        os.utime(newer, ns=(2_000_000_000_000_000_000, 2_000_000_000_000_000_000))

        assert selector.select_newest(export_dir) == newer

    def test_a_filename_tie_is_broken_deterministically(self, export_dir: Path) -> None:
        import os

        first = write_export(export_dir, "aaa.txt", [M1])
        second = write_export(export_dir, "bbb.txt", [M2])
        stamp = 3_000_000_000_000_000_000
        os.utime(first, ns=(stamp, stamp))
        os.utime(second, ns=(stamp, stamp))

        # Same nanosecond: filename ascending decides, so two machines agree.
        assert selector.select_newest(export_dir) == first

    def test_temp_and_empty_files_are_ignored(self, export_dir: Path) -> None:
        (export_dir / "partial.txt.part").write_text("x", encoding="utf-8")
        (export_dir / "empty.txt").write_text("", encoding="utf-8")
        real = write_export(export_dir, "chat.txt", [M1])

        assert selector.select_newest(export_dir) == real

    def test_the_archive_subdirectory_is_not_scanned(self, export_dir: Path) -> None:
        archive = export_dir / "archive"
        archive.mkdir()
        write_export(archive, "old.txt", [M1])

        with pytest.raises(NoEligibleExportError):
            selector.select_newest(export_dir)

    def test_an_empty_directory_is_a_clear_error(self, export_dir: Path) -> None:
        with pytest.raises(NoEligibleExportError, match="No eligible WhatsApp export"):
            selector.select_newest(export_dir)

    def test_an_explicit_file_overrides_the_newest(self, export_dir: Path) -> None:
        import os

        older = write_export(export_dir, "older.txt", [M1])
        newer = write_export(export_dir, "newer.txt", [M2])
        os.utime(older, ns=(1_000_000_000_000_000_000, 1_000_000_000_000_000_000))
        os.utime(newer, ns=(2_000_000_000_000_000_000, 2_000_000_000_000_000_000))

        assert selector.resolve_explicit(older, export_dir) == older.resolve()

    def test_path_traversal_is_refused(self, export_dir: Path, tmp_path: Path) -> None:
        outside = tmp_path / "secret.txt"
        outside.write_text("not an export", encoding="utf-8")

        from app.services.whatsapp.exceptions import ExportPathError

        with pytest.raises(ExportPathError, match="resolves outside"):
            selector.resolve_explicit(export_dir / ".." / "secret.txt", export_dir)

    def test_an_archive_bundle_is_refused_with_the_supported_policy(self, export_dir: Path) -> None:
        bundle = export_dir / "chat.zip"
        bundle.write_bytes(b"PK\x03\x04not really a zip")

        with pytest.raises(UnsupportedExportError, match="without media"):
            selector.reject_unsupported(bundle)


class TestIsolation:
    def test_ingestion_makes_no_network_call(
        self,
        session_factory: sessionmaker[Session],
        export_dir: Path,
        monkeypatch: Any,
        db: Session,
    ) -> None:
        """The whole path must work with the network unavailable."""
        import socket

        def explode(*_args: Any, **_kwargs: Any) -> None:
            raise AssertionError("WhatsApp ingestion must not open a network socket")

        monkeypatch.setattr(socket.socket, "connect", explode)

        ingest(session_factory, write_export(export_dir, "chat.txt", [M1, M2, M3]))
        assert count(db, "whatsapp_messages") == 3

    def test_no_correlation_row_is_created(
        self, session_factory: sessionmaker[Session], export_dir: Path, db: Session
    ) -> None:
        """Phase 09's job, deliberately not started.

        The message mentions CHG0012345; ingestion stores the text and draws
        no conclusion from it.
        """
        ingest(session_factory, write_export(export_dir, "chat.txt", [M3]))

        assert count(db, "message_record_links") == 0
        assert "CHG0012345" in messages(db)[0].message_text

    def test_no_person_row_is_created_from_a_sender(
        self, session_factory: sessionmaker[Session], export_dir: Path, db: Session
    ) -> None:
        before = count(db, "people")
        ingest(session_factory, write_export(export_dir, "chat.txt", [M1, M2]))
        assert count(db, "people") == before

    def test_provenance_records_the_parser_and_fingerprint_versions(
        self, session_factory: sessionmaker[Session], export_dir: Path, db: Session
    ) -> None:
        ingest(session_factory, write_export(export_dir, "chat.txt", [M1]))

        metadata = imports(db)[0].metadata
        assert metadata["parser_version"] == PARSER_VERSION
        assert metadata["fingerprint_version"] == FINGERPRINT_VERSION
        assert metadata["date_order"] == "DMY"
        assert metadata["export_timezone"] == JERUSALEM
        assert metadata["logical_messages"] == 1

    def test_the_export_text_is_not_copied_into_provenance(
        self, session_factory: sessionmaker[Session], export_dir: Path, db: Session
    ) -> None:
        # Counters and versions only; the conversation lives in its own table.
        ingest(session_factory, write_export(export_dir, "chat.txt", [M1, M2]))
        metadata = imports(db)[0].metadata
        assert "starting the upgrade" not in str(metadata)


class TestBatching:
    def test_a_small_batch_size_still_imports_everything(
        self, session_factory: sessionmaker[Session], export_dir: Path, db: Session
    ) -> None:
        lines = [f"13/08/2026, 09:{n:02d} - Alice: message {n}" for n in range(25)]
        result = ingest(session_factory, write_export(export_dir, "chat.txt", lines), batch_size=3)

        assert result.succeeded
        assert count(db, "whatsapp_messages") == 25
        assert count(db, "whatsapp_message_occurrences") == 25
        assert result.stats.reconciles()

    def test_a_repeated_message_inside_one_batch_is_handled(
        self, session_factory: sessionmaker[Session], export_dir: Path, db: Session
    ) -> None:
        # Offering the same fingerprint twice in one INSERT would make
        # PostgreSQL raise rather than resolve the conflict.
        result = ingest(
            session_factory,
            write_export(export_dir, "chat.txt", [M1, M1, M1]),
            batch_size=10,
        )

        assert result.succeeded
        assert count(db, "whatsapp_messages") == 1
        assert count(db, "whatsapp_message_occurrences") == 3


class TestIngestionSemanticsContract:
    """Policy B: the import identity covers *both* semantic versions.

    `file_sha256` says which bytes. `parser_version` says what the messages
    are. `fingerprint_version` says what makes two of them the same. All
    three participate in `source_identifier`, because leaving either version
    out would make a bump of it impossible to apply to an already-imported
    file - the exact-file no-op would win forever.

    Mixing fingerprint schemes in one table is then gated explicitly, because
    two schemes mean the same message can exist twice and every count of
    operational events doubles.
    """

    def test_the_identifier_carries_both_semantic_versions(
        self, session_factory: sessionmaker[Session], export_dir: Path, db: Session
    ) -> None:
        result = ingest(session_factory, write_export(export_dir, "chat.txt", [M1]))

        row = imports(db)[0]
        assert row.source_identifier == (
            f"{PARSER_VERSION}+{FINGERPRINT_VERSION}+{NOISE_VERSION}:{result.export.sha256}"
        )
        # The raw digest stays unversioned, so file identity is still
        # answerable on its own.
        assert row.content_hash == result.export.sha256

    def test_each_version_combination_is_a_distinct_identity(self) -> None:
        sha = "a" * 64
        identities = {
            repository.build_source_identifier(sha, parser, fingerprint)
            for parser in ("parser-a", "parser-b")
            for fingerprint in ("fingerprint-a", "fingerprint-b")
        }
        assert len(identities) == 4

    # -- 1. same file, same semantics -------------------------------------

    def test_same_file_same_semantics_after_success_is_a_no_op(
        self, session_factory: sessionmaker[Session], export_dir: Path, db: Session
    ) -> None:
        path = write_export(export_dir, "chat.txt", [M1, M2, M3])
        ingest(session_factory, path)

        second = ingest(session_factory, path)

        assert second.already_imported is True
        assert count(db, "whatsapp_messages") == 3
        assert count(db, "whatsapp_message_occurrences") == 3
        assert len(imports(db)) == 1

    # -- 2. failed import stays retryable ---------------------------------

    def test_a_failed_import_under_the_same_semantics_is_retryable(
        self, session_factory: sessionmaker[Session], export_dir: Path, db: Session
    ) -> None:
        path = write_export(export_dir, "chat.txt", [M1, M2])
        with session_factory() as session:
            record = repository.start_import(
                session,
                selector.describe(path),
                parser_version=PARSER_VERSION,
                fingerprint_version=FINGERPRINT_VERSION,
                metadata={},
            )
            repository.finish_import(session, record, repository.STATUS_FAILED)
            session.commit()

        retried = ingest(session_factory, path)

        assert retried.already_imported is False
        assert retried.succeeded
        assert len(imports(db)) == 1
        assert count(db, "whatsapp_messages") == 2

    # -- 3. parser bump allows deliberate reprocessing ---------------------

    def test_a_parser_version_bump_allows_reprocessing(
        self, session_factory: sessionmaker[Session], export_dir: Path, db: Session
    ) -> None:
        path = write_export(export_dir, "chat.txt", [M1, M2])
        ingest(session_factory, path)

        reprocessed = ingest(session_factory, path, parser_version=NEXT_PARSER_VERSION)

        assert reprocessed.already_imported is False
        assert reprocessed.succeeded
        assert len(imports(db)) == 2
        # Same fingerprint scheme, so the messages are the same identities -
        # only provenance grows.
        assert count(db, "whatsapp_messages") == 2
        assert count(db, "whatsapp_message_occurrences") == 4

    # -- 4. fingerprint bump has a defined policy -------------------------

    def test_a_fingerprint_version_bump_is_not_silently_blocked_forever(
        self, session_factory: sessionmaker[Session], export_dir: Path
    ) -> None:
        """The gap this contract exists to close.

        With the identifier keyed on parser version alone, a fingerprint
        bump could never be applied to an already-imported file.
        """
        path = write_export(export_dir, "chat.txt", [M1])
        first = ingest(session_factory, path)

        with session_factory() as session:
            blocked = repository.find_import(
                session,
                first.export.sha256,
                parser_version=PARSER_VERSION,
                fingerprint_version=NEXT_FINGERPRINT_VERSION,
            )
        # No import exists under the new scheme, so it is eligible.
        assert blocked is None

    def test_a_fingerprint_bump_is_refused_until_reconciliation_is_acknowledged(
        self, session_factory: sessionmaker[Session], export_dir: Path, db: Session
    ) -> None:
        """Two schemes in one table double every message count.

        `fingerprint_version` makes them distinguishable afterwards, but
        nothing would have warned anybody at the time - so the import stops.
        """
        ingest(session_factory, write_export(export_dir, "a.txt", [M1, M2]))

        with pytest.raises(FingerprintVersionMismatchError, match="exist twice"):
            ingest(
                session_factory,
                write_export(export_dir, "b.txt", [M1, M2, M4]),
                fingerprint_version=NEXT_FINGERPRINT_VERSION,
            )

        # Nothing was added to the mixture.
        assert count(db, "whatsapp_messages") == 2
        assert {
            row[0]
            for row in db.execute(
                text("SELECT DISTINCT fingerprint_version FROM whatsapp_messages")
            )
        } == {FINGERPRINT_VERSION}

    def test_the_refusal_names_both_schemes_and_the_way_forward(
        self, session_factory: sessionmaker[Session], export_dir: Path
    ) -> None:
        ingest(session_factory, write_export(export_dir, "a.txt", [M1]))

        with pytest.raises(FingerprintVersionMismatchError) as caught:
            ingest(
                session_factory,
                write_export(export_dir, "b.txt", [M1, M4]),
                fingerprint_version=NEXT_FINGERPRINT_VERSION,
            )

        message = str(caught.value)
        assert FINGERPRINT_VERSION in message
        assert NEXT_FINGERPRINT_VERSION in message
        assert "--allow-fingerprint-migration" in message
        assert "Reconcile" in message

    def test_an_acknowledged_migration_proceeds(
        self, session_factory: sessionmaker[Session], export_dir: Path, db: Session
    ) -> None:
        """The deliberate path. The operator has accepted the mixture."""
        ingest(session_factory, write_export(export_dir, "a.txt", [M1]))

        migrated = ingest(
            session_factory,
            write_export(export_dir, "b.txt", [M1, M4]),
            fingerprint_version=NEXT_FINGERPRINT_VERSION,
            allow_fingerprint_migration=True,
        )

        assert migrated.succeeded
        stored = {
            row[0]
            for row in db.execute(
                text("SELECT DISTINCT fingerprint_version FROM whatsapp_messages")
            )
        }
        assert stored == {FINGERPRINT_VERSION, NEXT_FINGERPRINT_VERSION}

    def test_the_mixture_is_reportable_afterwards(
        self, session_factory: sessionmaker[Session], export_dir: Path
    ) -> None:
        # Reconciliation needs to be able to find what it must reconcile.
        ingest(session_factory, write_export(export_dir, "a.txt", [M1]))
        ingest(
            session_factory,
            write_export(export_dir, "b.txt", [M1, M4]),
            fingerprint_version=NEXT_FINGERPRINT_VERSION,
            allow_fingerprint_migration=True,
        )

        with session_factory() as session:
            assert repository.distinct_fingerprint_versions(session) == {
                FINGERPRINT_VERSION,
                NEXT_FINGERPRINT_VERSION,
            }

    def test_a_fresh_database_never_trips_the_gate(
        self, session_factory: sessionmaker[Session], export_dir: Path
    ) -> None:
        # Nothing stored means nothing to reconcile.
        result = ingest(
            session_factory,
            write_export(export_dir, "chat.txt", [M1]),
            fingerprint_version=NEXT_FINGERPRINT_VERSION,
        )
        assert result.succeeded

    def test_a_dry_run_does_not_trip_the_gate(
        self, session_factory: sessionmaker[Session], export_dir: Path, db: Session
    ) -> None:
        # It writes nothing, so it cannot create a mixture - and refusing it
        # would remove the diagnostic exactly when it is needed.
        ingest(session_factory, write_export(export_dir, "a.txt", [M1]))

        preview = ingest(
            session_factory,
            write_export(export_dir, "b.txt", [M1, M4]),
            fingerprint_version=NEXT_FINGERPRINT_VERSION,
            dry_run=True,
        )

        assert preview.stats.parser.logical_messages == 2
        assert count(db, "whatsapp_messages") == 1

    def test_the_recorded_provenance_names_the_semantics_used(
        self, session_factory: sessionmaker[Session], export_dir: Path, db: Session
    ) -> None:
        ingest(
            session_factory,
            write_export(export_dir, "chat.txt", [M1]),
            parser_version=NEXT_PARSER_VERSION,
            fingerprint_version=NEXT_FINGERPRINT_VERSION,
        )

        metadata = imports(db)[0].metadata
        assert metadata["parser_version"] == NEXT_PARSER_VERSION
        assert metadata["fingerprint_version"] == NEXT_FINGERPRINT_VERSION
        # And the rows carry the scheme that produced their identity.
        stored = db.execute(
            text("SELECT DISTINCT fingerprint_version FROM whatsapp_messages")
        ).scalar_one()
        assert stored == NEXT_FINGERPRINT_VERSION
