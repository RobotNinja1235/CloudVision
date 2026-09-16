"""F06: a changed interpretation is refused by the importer, not by one door.

The review's reproduction is a stored Asia/Jerusalem import followed by a UTC
successor. What must happen is nothing: the import is refused, the row count is
unchanged, the stored interpretation is unchanged and the watermark is unchanged.

Protection used to live in the upload route only, which left the CLI, the
monitor's recovery and the bootstrap able to walk straight past it into the same
rows. It lives in :class:`WhatsAppExportImporter` now - the choke point every
path shares - so there is one rule and it cannot be gone round.
"""

from __future__ import annotations

from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
from sqlalchemy import Engine, text
from sqlalchemy.orm import Session, sessionmaker

from app.services.whatsapp import selector, sync_state
from app.services.whatsapp.exceptions import SemanticsDriftError, WhatsAppIngestionError
from app.services.whatsapp.importer import WhatsAppExportImporter

pytestmark = pytest.mark.integration

JERUSALEM = "Asia/Jerusalem"
UTC_ZONE = "UTC"
GAP_MINUTES = 30

DAY_ONE = [
    "13/08/2026, 09:00 - Alice: starting the upgrade",
    "13/08/2026, 09:05 - Bob: acknowledged",
]
DAY_TWO = DAY_ONE + [
    "13/08/2026, 10:00 - Alice: upgrade finished",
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
            connection.execute(text("DELETE FROM whatsapp_monitor_state"))
            connection.execute(text("DELETE FROM whatsapp_ingest_batches"))
            connection.execute(text("DELETE FROM source_imports WHERE source_name = 'whatsapp'"))

    wipe()
    yield
    wipe()


def write_export(directory: Path, name: str, lines: list[str]) -> Path:
    path = directory / name
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return path


def importer(session_factory: sessionmaker[Session], *, timezone: str) -> WhatsAppExportImporter:
    return WhatsAppExportImporter(
        session_factory,
        date_order="DMY",
        timezone=timezone,
        conversation_gap_minutes=GAP_MINUTES,
    )


def state(session_factory: sessionmaker[Session]) -> Any:
    with session_factory() as session:
        return sync_state.current(session)


def message_count(session_factory: sessionmaker[Session]) -> int:
    with session_factory() as session:
        return int(session.execute(text("SELECT count(*) FROM whatsapp_messages")).scalar_one())


class TestTheImporterItselfRefusesADrift:
    """The review's exact case, through the common importer."""

    def test_a_utc_successor_after_a_jerusalem_import_is_refused(
        self, session_factory: sessionmaker[Session], export_dir: Path
    ) -> None:
        importer(session_factory, timezone=JERUSALEM).import_export(
            selector.describe(write_export(export_dir, "one.txt", DAY_ONE))
        )
        before = state(session_factory)
        rows_before = message_count(session_factory)
        assert rows_before == 2

        with pytest.raises(SemanticsDriftError):
            importer(session_factory, timezone=UTC_ZONE).import_export(
                selector.describe(write_export(export_dir, "two.txt", DAY_TWO))
            )

        after = state(session_factory)
        assert message_count(session_factory) == rows_before, "no row may be written"
        assert after.semantics == before.semantics, "the recorded interpretation must not move"
        assert after.last_source_key == before.last_source_key, "the watermark must not move"
        assert after.published_source_key == before.published_source_key

    def test_the_refusal_names_the_field_that_changed(
        self, session_factory: sessionmaker[Session], export_dir: Path
    ) -> None:
        importer(session_factory, timezone=JERUSALEM).import_export(
            selector.describe(write_export(export_dir, "one.txt", DAY_ONE))
        )

        with pytest.raises(SemanticsDriftError) as caught:
            importer(session_factory, timezone=UTC_ZONE).import_export(
                selector.describe(write_export(export_dir, "two.txt", DAY_TWO))
            )

        assert "timezone" in caught.value.differences
        assert caught.value.differences["timezone"] == (JERUSALEM, UTC_ZONE)
        assert "--reinterpret" in str(caught.value)

    def test_no_import_row_is_started(
        self, session_factory: sessionmaker[Session], export_dir: Path
    ) -> None:
        """Refused *before* anything is recorded, not rolled back afterwards."""
        importer(session_factory, timezone=JERUSALEM).import_export(
            selector.describe(write_export(export_dir, "one.txt", DAY_ONE))
        )
        with session_factory() as session:
            before = int(
                session.execute(
                    text("SELECT count(*) FROM source_imports WHERE source_name = 'whatsapp'")
                ).scalar_one()
            )

        with pytest.raises(SemanticsDriftError):
            importer(session_factory, timezone=UTC_ZONE).import_export(
                selector.describe(write_export(export_dir, "two.txt", DAY_TWO))
            )

        with session_factory() as session:
            after = int(
                session.execute(
                    text("SELECT count(*) FROM source_imports WHERE source_name = 'whatsapp'")
                ).scalar_one()
            )
        assert after == before

    def test_a_date_order_change_is_also_refused(
        self, session_factory: sessionmaker[Session], export_dir: Path
    ) -> None:
        importer(session_factory, timezone=JERUSALEM).import_export(
            selector.describe(write_export(export_dir, "one.txt", DAY_ONE))
        )

        other = WhatsAppExportImporter(
            session_factory,
            date_order="MDY",
            timezone=JERUSALEM,
            conversation_gap_minutes=GAP_MINUTES,
        )
        with pytest.raises(SemanticsDriftError):
            other.import_export(selector.describe(write_export(export_dir, "two.txt", DAY_TWO)))

    def test_the_same_interpretation_is_not_a_drift(
        self, session_factory: sessionmaker[Session], export_dir: Path
    ) -> None:
        """The ordinary successor still imports."""
        importer(session_factory, timezone=JERUSALEM).import_export(
            selector.describe(write_export(export_dir, "one.txt", DAY_ONE))
        )

        result = importer(session_factory, timezone=JERUSALEM).import_export(
            selector.describe(write_export(export_dir, "two.txt", DAY_TWO))
        )

        assert result.succeeded
        assert message_count(session_factory) == 3

    def test_a_first_import_has_nothing_to_drift_from(
        self, session_factory: sessionmaker[Session], export_dir: Path
    ) -> None:
        """An empty stream records no interpretation, so any is acceptable."""
        result = importer(session_factory, timezone=UTC_ZONE).import_export(
            selector.describe(write_export(export_dir, "one.txt", DAY_ONE))
        )

        assert result.succeeded

    def test_a_dry_run_reports_rather_than_raising(
        self, session_factory: sessionmaker[Session], export_dir: Path
    ) -> None:
        """A dry run writes nothing, so it does not need the guard to protect it.

        It is still useful for an operator diagnosing a drift: it says what the
        file holds without touching anything.
        """
        importer(session_factory, timezone=JERUSALEM).import_export(
            selector.describe(write_export(export_dir, "one.txt", DAY_ONE))
        )

        result = importer(session_factory, timezone=UTC_ZONE).import_export(
            selector.describe(write_export(export_dir, "two.txt", DAY_TWO)), dry_run=True
        )

        assert result.dry_run
        assert message_count(session_factory) == 2


class TestTheDocumentedRecoveryActuallyRecovers:
    """`--reinterpret` has to resolve the drift it is offered for.

    Its first version cleared the recorded identity and nothing else, then let
    the import run from the beginning. That is not a reinterpretation: every
    message takes a different `source_key` under the new rules, so the rows
    written under the old reading stayed exactly where they were and the table
    ended up holding both - the corpus silently doubled. Worse, the reprocess
    was a no-op anyway, because an import is identified by
    `parser+fingerprint:sha256` and a timezone change touches none of those, so
    the old import row said "already imported" and nothing was written at all.
    """

    def test_it_leaves_exactly_one_reading(
        self, session_factory: sessionmaker[Session], export_dir: Path, monkeypatch: Any
    ) -> None:
        export = write_export(export_dir, "_chat.txt", DAY_ONE)
        importer(session_factory, timezone=JERUSALEM).import_export(selector.describe(export))
        assert message_count(session_factory) == 2

        _reinterpret(session_factory, monkeypatch)

        # Nothing of the old reading survives the clear.
        assert message_count(session_factory) == 0
        assert state(session_factory).semantics is None
        assert state(session_factory).last_source_key == 0

        result = importer(session_factory, timezone=UTC_ZONE).import_export(
            selector.describe(export)
        )

        assert result.succeeded
        assert message_count(session_factory) == 2, "one reading, not two"
        assert "timezone=UTC" in (state(session_factory).semantics or "")

    def test_it_clears_the_import_rows_that_would_dedupe_the_reprocess(
        self, session_factory: sessionmaker[Session], export_dir: Path, monkeypatch: Any
    ) -> None:
        """The bug that made the whole command a no-op."""
        export = write_export(export_dir, "_chat.txt", DAY_ONE)
        importer(session_factory, timezone=JERUSALEM).import_export(selector.describe(export))

        _reinterpret(session_factory, monkeypatch)

        with session_factory() as session:
            remaining = int(
                session.execute(
                    text("SELECT count(*) FROM source_imports WHERE source_name = 'whatsapp'")
                ).scalar_one()
            )
        assert remaining == 0

        result = importer(session_factory, timezone=UTC_ZONE).import_export(
            selector.describe(export)
        )
        assert result.already_imported is False
        assert result.stats.canonical_inserted == 2

    def test_the_warning_says_it_deletes(self) -> None:
        """An operator must not discover the destruction afterwards."""
        from app.jobs.ingest_whatsapp_export import REINTERPRET_WARNING

        assert "DELETES" in REINTERPRET_WARNING
        assert "backup" in REINTERPRET_WARNING
        assert "--confirm --reinterpret" in REINTERPRET_WARNING

    def test_a_dry_run_reinterpret_changes_nothing(
        self, session_factory: sessionmaker[Session], export_dir: Path, monkeypatch: Any
    ) -> None:
        from app.jobs import ingest_whatsapp_export as cli

        export = write_export(export_dir, "_chat.txt", DAY_ONE)
        importer(session_factory, timezone=JERUSALEM).import_export(selector.describe(export))
        before = message_count(session_factory)

        monkeypatch.setattr(cli, "get_session_factory", lambda: session_factory)
        cli.reinterpret(_settings(), dry_run=True)

        assert message_count(session_factory) == before


class TestTheDestructiveTransitionIsSerialisedAndRecoverable:
    """`--reinterpret` has to be as safe as its own warning says it is.

    An independent review found three gaps between the two. The command took the
    writer lock, deleted the corpus, **committed**, released the lock, and let
    the ordinary import path take it again - so there was a window in which an
    upload could import into a half-cleared database. It left no durable
    statement that a transition was in flight, so a crash in that window
    produced an empty corpus indistinguishable from a fresh deployment. And the
    warning promised a republished projection that the command never performed.

    What follows drives the real command against a real database.
    """

    def _args(self, **overrides: Any) -> Any:
        from app.jobs.ingest_whatsapp_export import build_parser

        argv = ["--confirm", "--reinterpret"]
        for key, value in overrides.items():
            if value is True:
                argv.append(f"--{key.replace('_', '-')}")
            elif value is not None:
                argv.extend([f"--{key.replace('_', '-')}", str(value)])
        return build_parser().parse_args(argv)

    def _run(
        self,
        session_factory: sessionmaker[Session],
        monkeypatch: Any,
        export_dir: Path,
        *,
        timezone: str = UTC_ZONE,
    ) -> int:
        from app.jobs import ingest_whatsapp_export as cli

        monkeypatch.setattr(cli, "get_session_factory", lambda: session_factory)
        settings = _settings(export_dir=export_dir, timezone=timezone)
        return cli.run_reinterpretation(settings, self._args(), batch_size=500)

    def test_no_export_means_nothing_is_deleted(
        self, session_factory: sessionmaker[Session], export_dir: Path, monkeypatch: Any
    ) -> None:
        """Resolved first, because a deletion with no way back is not a recovery.

        The previous version cleared the corpus and only then asked which file
        to rebuild from, so an operator who ran it against an empty directory
        lost everything and was told "no eligible export".
        """
        from app.jobs import ingest_whatsapp_export as cli

        importer(session_factory, timezone=JERUSALEM).import_export(
            selector.describe(write_export(export_dir, "_chat.txt", DAY_ONE))
        )
        assert message_count(session_factory) == 2

        empty = export_dir.parent / "no-exports"
        empty.mkdir()
        assert self._run(session_factory, monkeypatch, empty) == cli.EXIT_NO_INPUT

        assert message_count(session_factory) == 2, "the corpus must be untouched"
        assert not _reinterpretation_owed(session_factory)

    def test_an_interrupted_transition_leaves_a_durable_marker(
        self, session_factory: sessionmaker[Session], export_dir: Path, monkeypatch: Any
    ) -> None:
        """The crash case: deleted, not yet rebuilt, and the row says so."""
        from app.jobs import ingest_whatsapp_export as cli

        export = write_export(export_dir, "_chat.txt", DAY_ONE)
        importer(session_factory, timezone=JERUSALEM).import_export(selector.describe(export))

        def explode(self: Any, *args: Any, **kwargs: Any) -> Any:
            raise WhatsAppIngestionError("the disk went away mid-import")

        monkeypatch.setattr(WhatsAppExportImporter, "import_export", explode)
        assert self._run(session_factory, monkeypatch, export_dir) == cli.EXIT_FAILED

        # The corpus really is gone - this is the dangerous state, and the point
        # is that it is *recorded* rather than silent.
        assert message_count(session_factory) == 0
        assert _reinterpretation_owed(session_factory)
        assert _monitor_content_hash(session_factory) is None, (
            "an absent content hash is what makes an ordinary cycle read the export again"
        )

    def test_the_operator_is_told_the_corpus_is_mid_transition(self) -> None:
        from app.jobs.ingest_whatsapp_export import REINTERPRET_INCOMPLETE

        assert "DID NOT FINISH" in REINTERPRET_INCOMPLETE
        assert "--confirm --reinterpret" in REINTERPRET_INCOMPLETE
        assert "idempotent" in REINTERPRET_INCOMPLETE

    def test_re_running_after_an_interruption_recovers(
        self, session_factory: sessionmaker[Session], export_dir: Path, monkeypatch: Any
    ) -> None:
        """Every step is idempotent, so the recovery is to run it again."""
        from app.jobs import ingest_whatsapp_export as cli

        export = write_export(export_dir, "_chat.txt", DAY_ONE)
        importer(session_factory, timezone=JERUSALEM).import_export(selector.describe(export))

        original = WhatsAppExportImporter.import_export

        def explode(self: Any, *args: Any, **kwargs: Any) -> Any:
            raise WhatsAppIngestionError("interrupted")

        monkeypatch.setattr(WhatsAppExportImporter, "import_export", explode)
        assert self._run(session_factory, monkeypatch, export_dir) == cli.EXIT_FAILED
        assert _reinterpretation_owed(session_factory)

        monkeypatch.setattr(WhatsAppExportImporter, "import_export", original)
        assert self._run(session_factory, monkeypatch, export_dir) == cli.EXIT_OK

        assert message_count(session_factory) == 2, "one reading, not two"
        assert "timezone=UTC" in (state(session_factory).semantics or "")
        assert not _reinterpretation_owed(session_factory)

    def test_the_republication_happens_inside_the_writer_lock(
        self, session_factory: sessionmaker[Session], export_dir: Path, monkeypatch: Any
    ) -> None:
        """The gap the review named, closed.

        The clear, the reimport and the republication are one transition. The
        previous version released the lock after the clear, so the import that
        rebuilt the corpus ran outside it and an upload could interleave.
        """
        from app.jobs import ingest_whatsapp_export as cli
        from app.services.sync import locking

        export = write_export(export_dir, "_chat.txt", DAY_ONE)
        importer(session_factory, timezone=JERUSALEM).import_export(selector.describe(export))

        held: list[bool] = []
        original = cli.republish_projection

        def observing(factory: Any, settings: Any) -> bool:
            held.append(locking.writer_lock_is_held())
            return original(factory, settings)

        monkeypatch.setattr(cli, "republish_projection", observing)
        assert self._run(session_factory, monkeypatch, export_dir) == cli.EXIT_OK

        assert held == [True], "the projection must be rebuilt under the same lock"

    def test_the_command_itself_republishes_the_projection(
        self, session_factory: sessionmaker[Session], export_dir: Path, monkeypatch: Any
    ) -> None:
        """Step 5 of the warning, performed rather than promised.

        Without it the command returns with messages stored and no published
        projection, so every page that resolves the published boundary shows
        nothing until the scheduler's next cycle.
        """
        from app.jobs import ingest_whatsapp_export as cli

        export = write_export(export_dir, "_chat.txt", DAY_ONE)
        importer(session_factory, timezone=JERUSALEM).import_export(selector.describe(export))

        assert self._run(session_factory, monkeypatch, export_dir) == cli.EXIT_OK

        watermark = state(session_factory)
        assert watermark.published_source_key == watermark.last_source_key
        assert watermark.published_source_key > 0
        with session_factory() as session:
            groups = int(
                session.execute(
                    text("SELECT count(*) FROM conversation_groups WHERE group_type = :t"),
                    {"t": "whatsapp_conversation"},
                ).scalar_one()
            )
        assert groups >= 1

    def test_the_search_index_is_left_owed_rather_than_claimed(
        self, session_factory: sessionmaker[Session], export_dir: Path, monkeypatch: Any
    ) -> None:
        """Indexing needs the embedding service, so the command does not claim it."""
        from app.jobs import ingest_whatsapp_export as cli

        export = write_export(export_dir, "_chat.txt", DAY_ONE)
        importer(session_factory, timezone=JERUSALEM).import_export(selector.describe(export))

        assert self._run(session_factory, monkeypatch, export_dir) == cli.EXIT_OK

        assert state(session_factory).search_owes_work

    def test_the_monitor_row_records_the_new_interpretation(
        self, session_factory: sessionmaker[Session], export_dir: Path, monkeypatch: Any
    ) -> None:
        """Recording the *new* reading is what the command was for.

        Left absent, the next cycle would bootstrap it from settings - which
        produces the same string today and would be a coincidence rather than a
        record of what actually ran.
        """
        from app.jobs import ingest_whatsapp_export as cli

        export = write_export(export_dir, "_chat.txt", DAY_ONE)
        importer(session_factory, timezone=JERUSALEM).import_export(selector.describe(export))

        assert self._run(session_factory, monkeypatch, export_dir) == cli.EXIT_OK

        with session_factory() as session:
            row = session.execute(
                text(
                    "SELECT semantics, content_hash, stage, last_outcome "
                    "  FROM whatsapp_monitor_state"
                )
            ).one()

        assert f"timezone={UTC_ZONE}" in row.semantics, "the interpretation it ran under"
        assert row.content_hash is not None, "the bytes it ran against"
        assert row.stage == "projected"
        assert row.last_outcome != "reinterpreting"


def _reinterpretation_owed(session_factory: sessionmaker[Session]) -> bool:
    from app.jobs.ingest_whatsapp_export import reinterpretation_is_owed

    return reinterpretation_is_owed(session_factory)


def _monitor_content_hash(session_factory: sessionmaker[Session]) -> str | None:
    with session_factory() as session:
        return session.execute(
            text("SELECT content_hash FROM whatsapp_monitor_state LIMIT 1")
        ).scalar_one_or_none()


def _settings(*, export_dir: Path | None = None, timezone: str = UTC_ZONE) -> Any:
    from app.core.config import Settings

    extra: dict[str, Any] = {}
    if export_dir is not None:
        extra["whatsapp_export_dir"] = str(export_dir)
    return Settings(  # type: ignore[call-arg]
        database_url="postgresql+psycopg://u:p@127.0.0.1:5432/db",
        frontend_origin="http://localhost:5173",
        whatsapp_export_date_order="DMY",
        whatsapp_export_timezone=timezone,
        **extra,
    )


def _reinterpret(session_factory: sessionmaker[Session], monkeypatch: Any) -> None:
    """Run the real command against the test session factory."""
    from app.jobs import ingest_whatsapp_export as cli

    monkeypatch.setattr(cli, "get_session_factory", lambda: session_factory)
    assert cli.reinterpret(_settings(), dry_run=False) == cli.EXIT_OK
