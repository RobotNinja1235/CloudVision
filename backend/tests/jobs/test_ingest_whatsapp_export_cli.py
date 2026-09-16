"""The ingestion command's contract.

No database and no real export. What is under test is the surface an operator
and a runbook depend on: which flags exist, what is printed, and which exit
code a script branches on.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

from app.jobs import ingest_whatsapp_export as cli
from app.services.whatsapp.types import (
    ExportFile,
    ImportStats,
    ParseDiagnostic,
    ParseStats,
)


def export_file(name: str = "chat.txt") -> ExportFile:
    return ExportFile(
        path=f"input-export/{name}",
        name=name,
        size=2048,
        mtime_ns=1_700_000_000_000_000_000,
        sha256="ab" * 32,
    )


def result(**overrides: Any):
    parser = ParseStats(
        physical_lines=12,
        logical_messages=5,
        authored_messages=4,
        system_events=1,
        orphan_lines=1,
        malformed_headers=0,
    )
    stats = ImportStats(
        parser=parser,
        canonical_inserted=3,
        canonical_reused=2,
        occurrences_inserted=5,
        occurrences_existing=0,
    )
    values: dict[str, Any] = {
        "export": export_file(),
        "stats": stats,
        "source_import_id": 7,
        "dry_run": False,
    }
    values.update(overrides)
    return cli.ImportResult(**values)


class TestConfirmation:
    def test_a_bare_invocation_writes_nothing_and_explains_itself(self, capsys: Any) -> None:
        assert cli.main([]) == cli.EXIT_NOT_CONFIRMED
        printed = capsys.readouterr().out
        assert "--confirm" in printed
        assert "no network" in printed
        assert "is ever deleted" in printed

    def test_dry_run_needs_no_confirmation(self) -> None:
        args = cli.build_parser().parse_args(["--dry-run"])
        assert args.dry_run is True
        assert args.confirm is False

    def test_an_explicit_file_can_be_supplied(self) -> None:
        args = cli.build_parser().parse_args(["--confirm", "--file", "input-export/x.txt"])
        assert args.file == "input-export/x.txt"


class TestBatchSize:
    def test_zero_is_rejected_rather_than_treated_as_unset(self, capsys: Any) -> None:
        # `or` would silently substitute the default here.
        assert cli.main(["--confirm", "--batch-size", "0"]) == cli.EXIT_FAILED
        assert "at least 1" in capsys.readouterr().err

    def test_the_default_is_bounded(self) -> None:
        assert cli.DEFAULT_BATCH_SIZE == 500


class TestNoInput:
    def test_an_empty_directory_exits_distinctly(self, tmp_path: Path, capsys: Any) -> None:
        """A separate code lets a runbook tell "nothing to import" from "failed"."""
        from app.core.config import get_settings

        settings = get_settings()
        original = settings.whatsapp_export_dir
        object.__setattr__(settings, "whatsapp_export_dir", str(tmp_path))
        try:
            assert cli.main(["--dry-run"]) == cli.EXIT_NO_INPUT
        finally:
            object.__setattr__(settings, "whatsapp_export_dir", original)
        assert "No eligible WhatsApp export" in capsys.readouterr().err


class TestSummary:
    def test_parser_counters_are_printed(self, capsys: Any) -> None:
        cli.print_summary(result())
        printed = capsys.readouterr().out
        assert "logical_messages:    5" in printed
        assert "authored_messages:   4" in printed
        assert "system_events:       1" in printed
        assert "orphan_lines:        1" in printed

    def test_canonical_and_occurrence_counters_are_separate(self, capsys: Any) -> None:
        # Overlapping exports make canonical smaller than occurrences; the
        # two dimensions must not read as one.
        cli.print_summary(result())
        printed = capsys.readouterr().out
        assert "canonical_inserted:  3" in printed
        assert "canonical_reused:    2" in printed
        assert "occurrences_inserted:5" in printed

    def test_the_file_is_identified_by_digest_not_only_name(self, capsys: Any) -> None:
        cli.print_summary(result())
        printed = capsys.readouterr().out
        assert "chat.txt" in printed
        assert "abababababab" in printed

    def test_a_dry_run_says_nothing_was_written(self, capsys: Any) -> None:
        cli.print_summary(result(dry_run=True))
        assert "nothing was written" in capsys.readouterr().out

    def test_an_already_imported_file_explains_content_identity(self, capsys: Any) -> None:
        cli.print_summary(result(already_imported=True))
        printed = capsys.readouterr().out
        assert "already been imported" in printed
        assert "not its name" in printed

    def test_it_states_that_nothing_external_was_contacted(self, capsys: Any) -> None:
        cli.print_summary(result())
        printed = capsys.readouterr().out
        assert "ServiceNow / Grafana / AI / network requests: 0" in printed
        assert "No export file was moved or deleted." in printed

    def test_diagnostics_print_line_numbers_and_reason_codes_only(self, capsys: Any) -> None:
        """Never chat content: an export is customer conversation."""
        stats = ParseStats(physical_lines=3, logical_messages=1)
        stats.diagnostics.append(ParseDiagnostic(2, "orphan_line"))
        stats.diagnostics.append(ParseDiagnostic(3, "malformed_header", "invalid date/time"))
        cli.print_summary(result(stats=ImportStats(parser=stats)))

        printed = capsys.readouterr().out
        assert "line 2: orphan_line" in printed
        assert "line 3: malformed_header" in printed

    def test_the_summary_reports_how_much_was_skipped_as_history(self, capsys: Any) -> None:
        """The counter that makes "this run was incremental" checkable.

        This replaces `test_a_within_export_repeat_is_explained_not_alarming`,
        which asserted the note printed for `same_import_fingerprint_repeats` -
        two identical lines in one export sharing a fingerprint. Identity is
        positional now, so two identical lines are two messages and the counter
        could only ever be zero; what an operator needs to see instead is how
        much of the export was recognised as already-held history.
        """
        stats = ImportStats(parser=ParseStats(logical_messages=1000))
        stats.skipped_historical = 993
        cli.print_summary(result(stats=stats))

        printed = capsys.readouterr().out
        assert "skipped_historical:  993" in printed


class TestExitCodes:
    def test_the_codes_are_distinct(self) -> None:
        codes = {
            cli.EXIT_OK,
            cli.EXIT_FAILED,
            cli.EXIT_NOT_CONFIRMED,
            cli.EXIT_NO_INPUT,
        }
        assert len(codes) == 4
