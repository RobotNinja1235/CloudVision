"""The automatic path obeys the same containment rule as the manual one.

R07. `--file` was validated on its resolved path - traversal refused, symlink
judged by its target. The scheduler's watched file was not: it joined the
directory and the filename once at construction and trusted the result for the
life of the process.

That gap matters because of *when* the file changes. The owner replaces
`input-export/_chat.txt` between cycles, and what it is replaced with is exactly
what containment is for. A file swapped for a symlink or junction pointing
outside the export directory would have been read without complaint by the
monitor, while the manual command refused the identical target.

So the monitor now revalidates through the same selector on every cycle.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest
from sqlalchemy import text
from sqlalchemy.orm import Session

from app.services.whatsapp import monitor as monitor_rules
from app.services.whatsapp.monitor import MonitorConfig, WhatsAppExportMonitor

pytestmark = pytest.mark.integration

NOW = datetime(2026, 9, 14, 12, tzinfo=UTC)
EXPORT = "[08/09/2026, 10:58:29] Harel Mor: starting the activity\n"


class FailedImportResult:
    """An import that ran and did not succeed.

    Deliberately a *reported* failure rather than a raised one: what these tests
    need to distinguish is "validation refused the path, so nothing was read"
    from "validation passed and the importer was reached". Raising would make
    both look the same from outside.
    """

    source_import_id = None
    succeeded = False
    already_imported = False
    stats = None


class RecordingImporter:
    """Records that it was reached. Being reached means validation passed."""

    def __init__(self) -> None:
        self.calls: list[Any] = []

    def import_export(self, export: Any, *, dry_run: bool = False) -> Any:
        del dry_run
        self.calls.append(export)
        return FailedImportResult()


class RecordingPublisher:
    def __init__(self) -> None:
        self.calls: list[Any] = []

    def run(self, *, dry_run: bool = False, source_import_id: int | None = None) -> Any:
        del dry_run
        self.calls.append(source_import_id)
        return None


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


class _Wrapper:
    """Hands the monitor the test's own session, un-closed."""

    def __init__(self, session: Session) -> None:
        self._session = session

    def __enter__(self) -> Session:
        return self._session

    def __exit__(self, *exc: object) -> None:
        return None


def build(
    db: Session, directory: Path, *, name: str = "_chat.txt"
) -> tuple[WhatsAppExportMonitor, RecordingImporter]:
    def sessions() -> Any:
        return _Wrapper(db)

    importer = RecordingImporter()
    monitor = WhatsAppExportMonitor(
        sessions,  # type: ignore[arg-type]
        MonitorConfig(
            monitored_path=(directory / name),
            rehash_after=timedelta(hours=6),
            export_dir=directory,
        ),
        importer=importer,
        publisher=RecordingPublisher(),
        indexer=None,
        engine=None,
        clock=lambda: NOW,
    )
    return monitor, importer


def make_symlink(link: Path, target: Path) -> None:
    try:
        link.symlink_to(target)
    except (OSError, NotImplementedError):  # pragma: no cover - needs privilege
        pytest.skip("symlink creation is not permitted in this environment")


class TestAnAbsentFileIsStillNoInput:
    """Refusal and absence are different states and must stay different."""

    def test_a_missing_file_is_no_input_not_a_refusal(self, db: Session, tmp_path: Path) -> None:
        directory = tmp_path / "input-export"
        directory.mkdir()

        monitor, importer = build(db, directory)
        outcome = monitor.run_cycle()

        assert outcome.outcome == monitor_rules.OUTCOME_NO_INPUT
        assert importer.calls == []

    def test_a_present_valid_file_is_not_refused(self, db: Session, tmp_path: Path) -> None:
        """The control: containment must not refuse the ordinary case."""
        directory = tmp_path / "input-export"
        directory.mkdir()
        (directory / "_chat.txt").write_text(EXPORT, encoding="utf-8")

        monitor, importer = build(db, directory)
        outcome = monitor.run_cycle()

        # Reaching the importer is the proof that validation passed. What the
        # importer then does is this test's business, not containment's.
        assert len(importer.calls) == 1
        assert "refused" not in outcome.reason


class TestOutsideTargetsAreRefused:
    def test_a_symlink_pointing_outside_the_directory_is_refused(
        self, db: Session, tmp_path: Path
    ) -> None:
        directory = tmp_path / "input-export"
        directory.mkdir()
        outside = tmp_path / "elsewhere.txt"
        outside.write_text(EXPORT, encoding="utf-8")
        make_symlink(directory / "_chat.txt", outside)

        monitor, importer = build(db, directory)
        outcome = monitor.run_cycle()

        assert outcome.outcome == monitor_rules.OUTCOME_FAILED
        assert "refused" in outcome.reason
        assert importer.calls == [], "a refused path was read anyway"

    def test_the_refusal_records_nothing(self, db: Session, tmp_path: Path) -> None:
        """A refused path must not become the recorded state."""
        directory = tmp_path / "input-export"
        directory.mkdir()
        outside = tmp_path / "elsewhere.txt"
        outside.write_text(EXPORT, encoding="utf-8")
        make_symlink(directory / "_chat.txt", outside)

        monitor, _ = build(db, directory)
        monitor.run_cycle()

        rows = db.execute(text("SELECT count(*) FROM whatsapp_monitor_state")).scalar_one()
        assert rows == 0


class TestValidationHappensEveryCycle:
    def test_a_file_replaced_between_cycles_is_revalidated(
        self, db: Session, tmp_path: Path
    ) -> None:
        """Why construction-time validation is not enough.

        The first cycle sees an ordinary file. The file is then replaced by a
        link pointing outside - exactly the between-cycles replacement the owner
        workflow performs - and the second cycle must refuse it.
        """
        directory = tmp_path / "input-export"
        directory.mkdir()
        chat = directory / "_chat.txt"
        chat.write_text(EXPORT, encoding="utf-8")

        monitor, importer = build(db, directory)
        first = monitor.run_cycle()
        assert "refused" not in first.reason
        assert len(importer.calls) == 1

        outside = tmp_path / "elsewhere.txt"
        outside.write_text(EXPORT, encoding="utf-8")
        chat.unlink()
        make_symlink(chat, outside)

        second = monitor.run_cycle()

        assert second.outcome == monitor_rules.OUTCOME_FAILED
        assert "refused" in second.reason
        assert len(importer.calls) == 1, "the replaced path was read on the second cycle"


class TestTheLegacyConfigurationStillWorks:
    def test_without_an_export_dir_the_path_is_used_as_given(
        self, db: Session, tmp_path: Path
    ) -> None:
        """`export_dir=None` keeps the pre-existing behaviour for callers that
        construct a monitor over a directory of their own."""
        directory = tmp_path / "anywhere"
        directory.mkdir()

        monitor = WhatsAppExportMonitor(
            (lambda: _Wrapper(db)),  # type: ignore[arg-type]
            MonitorConfig(monitored_path=directory / "_chat.txt"),
            importer=RecordingImporter(),
            publisher=RecordingPublisher(),
            indexer=None,
            engine=None,
            clock=lambda: NOW,
        )

        outcome = monitor.run_cycle()

        assert outcome.outcome == monitor_rules.OUTCOME_NO_INPUT
