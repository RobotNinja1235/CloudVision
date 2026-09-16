"""Incremental ingestion and batch publication, against real PostgreSQL.

R01 and R04, exercised as behaviour rather than as structure. Two claims carry
the weight, and neither can be proved against a mock.

**A successor export is not reprocessed.** WhatsApp exports are cumulative: the
file taken today contains everything yesterday's did, plus what was said since.
The architecture this replaces read all of it every time and leaned on
`ON CONFLICT DO NOTHING` to absorb the repeats, which meant an upload of a
million messages did a million messages' worth of work to store seven hundred.
The watermark makes the skip happen *before* any of that work: no
normalisation, no identity comparison, no database contact. `skipped_historical`
is what makes that checkable, and the tests below assert on it rather than on
timing.

**The boundary and the rows it describes commit together.** A watermark that
became durable without its messages would declare them ingested when they are
not there, and every later upload would skip them for ever - silent, permanent
data loss with no symptom. A watermark that lagged its committed rows is merely
wasteful. So the advance is in the same transaction as the page it covers, and
`TestACrashMidExport` is the test that actually distinguishes those two designs:
it kills the run between pages and asserts the survivors and the boundary agree.

Real PostgreSQL throughout, because every one of these guarantees is a
transaction boundary or a conditional `UPDATE`, and an in-memory stand-in would
prove nothing about either.
"""

from __future__ import annotations

from collections.abc import Iterator
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest
from sqlalchemy import Engine, text
from sqlalchemy.orm import Session, sessionmaker

from app.models.whatsapp import (
    BATCH_STATUS_FAILED,
    BATCH_STATUS_PUBLISHED,
    BATCH_STATUS_RUNNING,
)
from app.services.whatsapp import selector, sync_state
from app.services.whatsapp.exceptions import SemanticsDriftError
from app.services.whatsapp.importer import WhatsAppExportImporter
from app.services.whatsapp.source_key import EMPTY_WATERMARK, occurred_at
from app.services.whatsapp.types import PARSER_VERSION
from app.services.whatsapp_correlation.service import WhatsAppCorrelationService
from app.services.whatsapp_correlation.types import GROUPING_VERSION, GroupingConfig

pytestmark = pytest.mark.integration

JERUSALEM = "Asia/Jerusalem"

#: A parser version this build does not use, for the deliberate-reprocessing
#: cases. Derived rather than written as the next literal, so it cannot quietly
#: become "the version already in use" when the parser is next bumped.
NEXT_PARSER_VERSION = f"{PARSER_VERSION}-next"

#: A group-membership notice: parsed as a system line and refused by the noise
#: policy, so adding it changes a file's digest without adding a message.
MEMBERSHIP_NOTICE = "13/08/2026, 10:30 - Alice added Carol"

#: A morning of conversation. Distinct minutes, so each message's key is
#: distinct by its timestamp alone and the ordering is obvious to a reader.
DAY_ONE = [
    "13/08/2026, 09:00 - Alice: starting the upgrade",
    "13/08/2026, 09:05 - Dana Levi: מתחילים בשדרוג",
    "13/08/2026, 09:10 - Bob: CHG0012345 is now in Implement",
]

#: What the next export adds. The successor repeats DAY_ONE first, exactly as a
#: real WhatsApp export does.
DAY_TWO_EXTRA = [
    "13/08/2026, 10:00 - Alice: upgrade finished",
    "13/08/2026, 10:05 - Bob: closing CHG0012345",
]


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
            connection.execute(text("DELETE FROM message_record_links"))
            connection.execute(text("DELETE FROM conversation_group_messages"))
            connection.execute(text("DELETE FROM conversation_groups"))
            connection.execute(text("DELETE FROM whatsapp_message_occurrences"))
            connection.execute(text("DELETE FROM whatsapp_messages"))
            connection.execute(text("DELETE FROM whatsapp_sync_state"))
            connection.execute(text("DELETE FROM whatsapp_ingest_batches"))
            connection.execute(text("DELETE FROM source_imports WHERE source_name = 'whatsapp'"))

    wipe()
    yield
    wipe()


def write_export(directory: Path, name: str, lines: list[str]) -> Path:
    path = directory / name
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return path


def ingest(
    session_factory: sessionmaker[Session],
    path: Path,
    *,
    batch_size: int = 500,
    watermark: int | None = None,
    dry_run: bool = False,
    parser_version: str = PARSER_VERSION,
) -> Any:
    """One import.

    `parser_version` is a parameter rather than a constant so a test can prove
    what a bump does - which, since the interpretation guard, is to be refused
    before anything is written. Nothing here bumps it to get work done: the
    exact-file no-op is keyed on the import identifier, and the honest way past
    it is a successor export with different bytes.
    """
    importer = WhatsAppExportImporter(
        session_factory,
        date_order="DMY",
        timezone=JERUSALEM,
        batch_size=batch_size,
        parser_version=parser_version,
    )
    return importer.import_export(selector.describe(path), dry_run=dry_run, watermark=watermark)


def count(db: Session, table: str) -> int:
    return db.execute(text(f"SELECT count(*) FROM {table}")).scalar_one()  # noqa: S608


def watermark_of(session_factory: sessionmaker[Session]) -> int:
    with session_factory() as session:
        return sync_state.current(session).last_source_key


def batches(db: Session) -> list[Any]:
    return db.execute(
        text(
            "SELECT id, status, watermark_before, watermark_after, messages_inserted, "
            "messages_skipped_historical, source_file_name, failure_reason "
            "FROM whatsapp_ingest_batches ORDER BY id"
        )
    ).all()


class TestTheFirstImport:
    def test_an_empty_watermark_processes_the_whole_export(
        self, session_factory: sessionmaker[Session], export_dir: Path, db: Session
    ) -> None:
        result = ingest(session_factory, write_export(export_dir, "a.txt", DAY_ONE))

        assert result.succeeded
        assert result.stats.skipped_historical == 0
        assert count(db, "whatsapp_messages") == 3

    def test_it_publishes_a_boundary(
        self, session_factory: sessionmaker[Session], export_dir: Path
    ) -> None:
        ingest(session_factory, write_export(export_dir, "a.txt", DAY_ONE))

        assert watermark_of(session_factory) > EMPTY_WATERMARK

    def test_the_boundary_is_the_last_message_in_the_export(
        self, session_factory: sessionmaker[Session], export_dir: Path, db: Session
    ) -> None:
        """Not "roughly the end": exactly the highest key that was stored."""
        ingest(session_factory, write_export(export_dir, "a.txt", DAY_ONE))

        highest = db.execute(text("SELECT max(source_key) FROM whatsapp_messages")).scalar_one()
        assert watermark_of(session_factory) == highest
        # And the boundary decodes to a real instant: the 09:10 Jerusalem
        # message, which is 06:10 UTC. `occurred_at` returns UTC, so the
        # comparison is made in UTC rather than in the export's local wall time.
        assert occurred_at(highest) == datetime(2026, 8, 13, 6, 10, tzinfo=UTC)


class TestASuccessorExport:
    """The case the whole design exists for."""

    def test_the_repeated_portion_is_skipped_not_reprocessed(
        self, session_factory: sessionmaker[Session], export_dir: Path
    ) -> None:
        ingest(session_factory, write_export(export_dir, "a.txt", DAY_ONE))

        second = ingest(session_factory, write_export(export_dir, "b.txt", DAY_ONE + DAY_TWO_EXTRA))

        # The three from yesterday, recognised as history before any work.
        assert second.stats.skipped_historical == len(DAY_ONE)
        assert second.stats.canonical_inserted == len(DAY_TWO_EXTRA)

    def test_nothing_is_double_counted(
        self, session_factory: sessionmaker[Session], export_dir: Path, db: Session
    ) -> None:
        ingest(session_factory, write_export(export_dir, "a.txt", DAY_ONE))
        ingest(session_factory, write_export(export_dir, "b.txt", DAY_ONE + DAY_TWO_EXTRA))

        assert count(db, "whatsapp_messages") == len(DAY_ONE) + len(DAY_TWO_EXTRA)

    def test_the_skipped_portion_leaves_no_occurrence_rows(
        self, session_factory: sessionmaker[Session], export_dir: Path, db: Session
    ) -> None:
        """The compaction R01 was asked for.

        The architecture this replaces wrote an occurrence row for every message
        in every export, so a successor carrying a million unchanged messages
        produced a million rows saying "this was in that file too". Skipped
        messages never reach the database, so the second import's provenance is
        two rows rather than five.
        """
        ingest(session_factory, write_export(export_dir, "a.txt", DAY_ONE))
        ingest(session_factory, write_export(export_dir, "b.txt", DAY_ONE + DAY_TWO_EXTRA))

        assert count(db, "whatsapp_message_occurrences") == len(DAY_ONE) + len(DAY_TWO_EXTRA)

    def test_the_boundary_moves_forward(
        self, session_factory: sessionmaker[Session], export_dir: Path
    ) -> None:
        ingest(session_factory, write_export(export_dir, "a.txt", DAY_ONE))
        after_first = watermark_of(session_factory)

        ingest(session_factory, write_export(export_dir, "b.txt", DAY_ONE + DAY_TWO_EXTRA))

        assert watermark_of(session_factory) > after_first

    def test_re_importing_the_same_successor_does_nothing(
        self, session_factory: sessionmaker[Session], export_dir: Path, db: Session
    ) -> None:
        """Every message is at or below the boundary, so the file is all skips.

        The third export has to be genuinely different content, or the
        exact-file no-op answers first and the watermark is never consulted -
        the import identifier is keyed on the content digest. A membership
        notice does it: new bytes, and the noise policy refuses to store it, so
        the conversation has gained nothing.
        """
        ingest(session_factory, write_export(export_dir, "a.txt", DAY_ONE))
        ingest(session_factory, write_export(export_dir, "b.txt", DAY_ONE + DAY_TWO_EXTRA))
        before = watermark_of(session_factory)

        third = ingest(
            session_factory,
            write_export(export_dir, "c.txt", DAY_ONE + DAY_TWO_EXTRA + [MEMBERSHIP_NOTICE]),
        )

        assert third.already_imported is False
        assert third.stats.skipped_historical == len(DAY_ONE) + len(DAY_TWO_EXTRA)
        assert third.stats.canonical_inserted == 0
        assert count(db, "whatsapp_messages") == len(DAY_ONE) + len(DAY_TWO_EXTRA)
        assert watermark_of(session_factory) == before


class TestReprocessingOnPurpose:
    """What `--from-start` is for, driven without changing the interpretation.

    These used to bump the parser version, purely to get past the exact-file
    no-op - that no-op is keyed on the import identifier, which carries the
    semantic versions as well as the digest, so byte-identical content under the
    same parser answers "already imported" before any of this is reached.

    That mechanism is no longer available and should not be: a bumped parser
    means the same lines mean something else, and importing under it beside the
    stored reading is exactly the drift the importer refuses. A *successor
    export* defeats the no-op honestly - different bytes, different identifier,
    same interpretation - and it is also the shape these properties actually
    matter in.
    """

    def test_an_explicit_empty_watermark_reads_the_whole_file_again(
        self, session_factory: sessionmaker[Session], export_dir: Path
    ) -> None:
        ingest(session_factory, write_export(export_dir, "a.txt", DAY_ONE))

        again = ingest(
            session_factory,
            write_export(export_dir, "b.txt", DAY_ONE + DAY_TWO_EXTRA),
            watermark=EMPTY_WATERMARK,
        )

        assert again.already_imported is False
        # Nothing skipped, which is the whole difference from an ordinary run:
        # the stored watermark would have skipped every line of DAY_ONE.
        assert again.stats.skipped_historical == 0
        assert again.stats.parser.logical_messages == len(DAY_ONE) + len(DAY_TWO_EXTRA)

    def test_reprocessing_reuses_rows_rather_than_duplicating_them(
        self, session_factory: sessionmaker[Session], export_dir: Path, db: Session
    ) -> None:
        """Because the key is derived from the export, not from a hash of it.

        Re-reading the repeated portion produces the same `source_key` values,
        so the upsert reuses those rows and only the genuinely new lines are
        inserted. A hash-derived identity could not promise this.
        """
        ingest(session_factory, write_export(export_dir, "a.txt", DAY_ONE))

        again = ingest(
            session_factory,
            write_export(export_dir, "b.txt", DAY_ONE + DAY_TWO_EXTRA),
            watermark=EMPTY_WATERMARK,
        )

        assert again.stats.canonical_reused == len(DAY_ONE)
        assert again.stats.canonical_inserted == len(DAY_TWO_EXTRA)
        assert count(db, "whatsapp_messages") == len(DAY_ONE) + len(DAY_TWO_EXTRA)

    def test_reprocessing_does_not_drag_the_boundary_backwards(
        self, session_factory: sessionmaker[Session], export_dir: Path
    ) -> None:
        """`advance` is conditional, so a rerun from zero cannot undo progress.

        The second export is a *shorter* one - the first day only - which is
        what an operator re-importing an older file by mistake supplies. Every
        message in it is already held, and the watermark must not follow it
        down.
        """
        ingest(session_factory, write_export(export_dir, "a.txt", DAY_ONE + DAY_TWO_EXTRA))
        highest = watermark_of(session_factory)

        ingest(
            session_factory,
            write_export(export_dir, "b.txt", DAY_ONE),
            watermark=EMPTY_WATERMARK,
        )

        assert watermark_of(session_factory) == highest

    def test_a_parser_bump_is_refused_rather_than_reprocessed(
        self, session_factory: sessionmaker[Session], export_dir: Path, db: Session
    ) -> None:
        """Why the tests above stopped using one to defeat the no-op.

        A bumped parser reads the same lines differently, so every message takes
        a different `source_key` and an import on top of the stored reading
        writes a second copy of the conversation. The identifier says the file
        is eligible; the interpretation guard says not while the old reading is
        still there, and names `--reinterpret`.
        """
        ingest(session_factory, write_export(export_dir, "a.txt", DAY_ONE))
        before = watermark_of(session_factory)

        with pytest.raises(SemanticsDriftError) as caught:
            ingest(
                session_factory,
                write_export(export_dir, "b.txt", DAY_ONE + DAY_TWO_EXTRA),
                watermark=EMPTY_WATERMARK,
                parser_version=NEXT_PARSER_VERSION,
            )

        assert caught.value.differences["parser"] == (PARSER_VERSION, NEXT_PARSER_VERSION)
        assert count(db, "whatsapp_messages") == len(DAY_ONE)
        assert watermark_of(session_factory) == before


class TestADryRun:
    def test_it_reports_the_skip_the_real_run_would_make(
        self, session_factory: sessionmaker[Session], export_dir: Path
    ) -> None:
        """Otherwise it answers a different question from the one asked."""
        ingest(session_factory, write_export(export_dir, "a.txt", DAY_ONE))

        preview = ingest(
            session_factory,
            write_export(export_dir, "b.txt", DAY_ONE + DAY_TWO_EXTRA),
            dry_run=True,
        )

        assert preview.stats.skipped_historical == len(DAY_ONE)

    def test_it_does_not_move_the_boundary(
        self, session_factory: sessionmaker[Session], export_dir: Path
    ) -> None:
        ingest(session_factory, write_export(export_dir, "a.txt", DAY_ONE))
        before = watermark_of(session_factory)

        ingest(
            session_factory,
            write_export(export_dir, "b.txt", DAY_ONE + DAY_TWO_EXTRA),
            dry_run=True,
        )

        assert watermark_of(session_factory) == before

    def test_it_opens_no_batch(
        self, session_factory: sessionmaker[Session], export_dir: Path, db: Session
    ) -> None:
        ingest(session_factory, write_export(export_dir, "a.txt", DAY_ONE), dry_run=True)

        assert batches(db) == []


class TestTheBatchRecord:
    def test_a_successful_run_publishes_one_batch(
        self, session_factory: sessionmaker[Session], export_dir: Path, db: Session
    ) -> None:
        ingest(session_factory, write_export(export_dir, "a.txt", DAY_ONE))

        rows = batches(db)
        assert len(rows) == 1
        assert rows[0].status == BATCH_STATUS_PUBLISHED

    def test_it_records_the_boundary_it_moved(
        self, session_factory: sessionmaker[Session], export_dir: Path, db: Session
    ) -> None:
        """So "what did this upload change" is answerable without the export."""
        ingest(session_factory, write_export(export_dir, "a.txt", DAY_ONE))
        first_after = batches(db)[0].watermark_after

        ingest(session_factory, write_export(export_dir, "b.txt", DAY_ONE + DAY_TWO_EXTRA))

        second = batches(db)[1]
        assert second.watermark_before == first_after
        assert second.watermark_after > second.watermark_before

    def test_it_counts_what_it_stored_and_what_it_skipped(
        self, session_factory: sessionmaker[Session], export_dir: Path, db: Session
    ) -> None:
        ingest(session_factory, write_export(export_dir, "a.txt", DAY_ONE))
        ingest(session_factory, write_export(export_dir, "b.txt", DAY_ONE + DAY_TWO_EXTRA))

        second = batches(db)[1]
        assert second.messages_inserted == len(DAY_TWO_EXTRA)
        assert second.messages_skipped_historical == len(DAY_ONE)

    def test_it_names_the_file_it_read(
        self, session_factory: sessionmaker[Session], export_dir: Path, db: Session
    ) -> None:
        ingest(session_factory, write_export(export_dir, "chat-export.txt", DAY_ONE))

        assert batches(db)[0].source_file_name == "chat-export.txt"

    def test_each_message_names_the_batch_that_introduced_it(
        self, session_factory: sessionmaker[Session], export_dir: Path, db: Session
    ) -> None:
        """Compact provenance: one batch row, not one occurrence row per file."""
        ingest(session_factory, write_export(export_dir, "a.txt", DAY_ONE))
        ingest(session_factory, write_export(export_dir, "b.txt", DAY_ONE + DAY_TWO_EXTRA))

        first, second = batches(db)[0].id, batches(db)[1].id
        per_batch = dict(
            db.execute(
                text(
                    "SELECT ingest_batch_id, count(*) FROM whatsapp_messages "
                    "GROUP BY ingest_batch_id"
                )
            ).all()
        )
        assert per_batch == {first: len(DAY_ONE), second: len(DAY_TWO_EXTRA)}


class TestTheProjectionKeepsItsHistory:
    """The regression incremental ingestion would otherwise have caused.

    An import records only the messages it introduced. Conversation grouping
    used to read *one import's* occurrences, which was the whole conversation
    back when every import carried the whole export - so after this phase it
    would have been the last upload's tail, and the Big Project page and the
    search index, which both read that projection, would have shown only the
    newest few messages. A year of history would have vanished on the second
    upload, silently, with every count looking plausible.

    Grouping reads the canonical stream instead (§25). These tests run the real
    importer and the real correlation service, because the failure was in how
    the two fit together rather than inside either.
    """

    @staticmethod
    def _correlate(session_factory: sessionmaker[Session]) -> Any:
        service = WhatsAppCorrelationService(
            session_factory,
            config=GroupingConfig(gap=timedelta(minutes=30), grouping_version=GROUPING_VERSION),
        )
        return service.run()

    def test_the_second_upload_does_not_shrink_the_conversation(
        self, session_factory: sessionmaker[Session], export_dir: Path, db: Session
    ) -> None:
        ingest(session_factory, write_export(export_dir, "a.txt", DAY_ONE))
        self._correlate(session_factory)

        ingest(session_factory, write_export(export_dir, "b.txt", DAY_ONE + DAY_TWO_EXTRA))
        self._correlate(session_factory)

        grouped = db.execute(
            text("SELECT count(DISTINCT whatsapp_message_id) FROM conversation_group_messages")
        ).scalar_one()
        assert grouped == len(DAY_ONE) + len(DAY_TWO_EXTRA), (
            "the projection must hold the whole conversation, not the last upload"
        )

    def test_the_earliest_message_is_still_projected(
        self, session_factory: sessionmaker[Session], export_dir: Path, db: Session
    ) -> None:
        """Named directly, because "5 rows" could be satisfied by the wrong 5."""
        ingest(session_factory, write_export(export_dir, "a.txt", DAY_ONE))
        self._correlate(session_factory)
        ingest(session_factory, write_export(export_dir, "b.txt", DAY_ONE + DAY_TWO_EXTRA))
        self._correlate(session_factory)

        earliest = db.execute(text("SELECT min(source_key) FROM whatsapp_messages")).scalar_one()
        projected = db.execute(
            text(
                "SELECT count(*) FROM conversation_group_messages m "
                "JOIN whatsapp_messages w ON w.id = m.whatsapp_message_id "
                "WHERE w.source_key = :key"
            ),
            {"key": earliest},
        ).scalar_one()
        assert projected == 1

    def test_a_rebuild_replaces_the_grouping_rather_than_accumulating(
        self, session_factory: sessionmaker[Session], export_dir: Path, db: Session
    ) -> None:
        """Each run groups the whole corpus, so the previous run's groups go.

        Scoping the delete to the current import - which is what it did while
        groups were per-import - would leave a complete copy of the corpus's
        groups behind on every upload, for ever.
        """
        ingest(session_factory, write_export(export_dir, "a.txt", DAY_ONE))
        self._correlate(session_factory)
        after_first = count(db, "conversation_groups")

        ingest(session_factory, write_export(export_dir, "b.txt", DAY_ONE + DAY_TWO_EXTRA))
        self._correlate(session_factory)

        # The corpus grew by one conversation (an hour of silence splits it),
        # not by a second copy of the first grouping.
        assert count(db, "conversation_groups") == after_first + 1


class TestACrashMidExport:
    """The test that distinguishes "commit together" from "commit eventually".

    A run is killed between two pages. What must hold afterwards is that the
    boundary names exactly the rows that survived: not further ahead, which
    would skip real messages for ever, and not further behind, which would
    reprocess them.
    """

    @staticmethod
    def _fail_after_first_page(
        session_factory: sessionmaker[Session], path: Path, monkeypatch: Any
    ) -> None:
        importer = WhatsAppExportImporter(
            session_factory,
            date_order="DMY",
            timezone=JERUSALEM,
            # One message per page, so the failure lands between two commits.
            batch_size=1,
        )
        original = importer._write_batch  # noqa: SLF001
        pages = {"count": 0}

        def explode(*args: Any, **kwargs: Any) -> None:
            pages["count"] += 1
            if pages["count"] > 1:
                raise RuntimeError("killed between pages")
            original(*args, **kwargs)

        monkeypatch.setattr(importer, "_write_batch", explode)
        with pytest.raises(RuntimeError, match="killed between pages"):
            importer.import_export(selector.describe(path))

    def test_the_first_page_survives(
        self,
        session_factory: sessionmaker[Session],
        export_dir: Path,
        db: Session,
        monkeypatch: Any,
    ) -> None:
        self._fail_after_first_page(
            session_factory, write_export(export_dir, "a.txt", DAY_ONE), monkeypatch
        )

        # Committed work is not rolled back. It is real, ingested data.
        assert count(db, "whatsapp_messages") == 1

    def test_the_boundary_names_exactly_what_survived(
        self,
        session_factory: sessionmaker[Session],
        export_dir: Path,
        db: Session,
        monkeypatch: Any,
    ) -> None:
        self._fail_after_first_page(
            session_factory, write_export(export_dir, "a.txt", DAY_ONE), monkeypatch
        )

        highest = db.execute(text("SELECT max(source_key) FROM whatsapp_messages")).scalar_one()
        assert watermark_of(session_factory) == highest

    def test_the_next_run_resumes_rather_than_restarting(
        self,
        session_factory: sessionmaker[Session],
        export_dir: Path,
        monkeypatch: Any,
    ) -> None:
        """The payoff. One message was stored, so two remain to be done."""
        self._fail_after_first_page(
            session_factory, write_export(export_dir, "a.txt", DAY_ONE), monkeypatch
        )

        retry = ingest(session_factory, write_export(export_dir, "b.txt", DAY_ONE))

        assert retry.stats.skipped_historical == 1
        assert retry.stats.canonical_inserted == len(DAY_ONE) - 1

    def test_the_failed_batch_says_so(
        self,
        session_factory: sessionmaker[Session],
        export_dir: Path,
        db: Session,
        monkeypatch: Any,
    ) -> None:
        self._fail_after_first_page(
            session_factory, write_export(export_dir, "a.txt", DAY_ONE), monkeypatch
        )

        row = batches(db)[0]
        assert row.status == BATCH_STATUS_FAILED
        assert row.failure_reason == "RuntimeError"
        # And it still reports the boundary it did reach, which is the useful
        # half of a failure: one page was published before it died.
        assert row.watermark_after > EMPTY_WATERMARK

    def test_no_batch_is_left_running(
        self,
        session_factory: sessionmaker[Session],
        export_dir: Path,
        db: Session,
        monkeypatch: Any,
    ) -> None:
        self._fail_after_first_page(
            session_factory, write_export(export_dir, "a.txt", DAY_ONE), monkeypatch
        )

        assert [row.status for row in batches(db)] != [BATCH_STATUS_RUNNING]
