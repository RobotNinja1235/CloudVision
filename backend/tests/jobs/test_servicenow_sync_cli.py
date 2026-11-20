"""The manual synchronisation command.

Nothing here contacts ServiceNow or a database: the service is substituted.
What is under test is the command's contract - which flags it accepts, what it
prints, and which exit code an operator's script will branch on.
"""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any

import pytest

from app.jobs import servicenow_sync as cli
from app.jobs.dataset_selection import resolve_datasets
from app.services.servicenow.models import LogicalDataset
from app.services.sync.results import (
    STATUS_FAILED,
    STATUS_PARTIAL,
    STATUS_SUCCEEDED,
    RecordCounts,
    SyncResult,
    TableSyncResult,
)
from app.services.sync.servicenow_sync import SYNC_ORDER

STARTED = datetime(2026, 8, 19, 12, 30, tzinfo=UTC)
SOURCE_TABLES = {
    LogicalDataset.PROBLEMS: "problem",
    LogicalDataset.CHANGES: "change_request",
    LogicalDataset.INCIDENTS: "incident",
    LogicalDataset.REQUEST_ITEMS: "sc_req_item",
}


def table_result(status: str = STATUS_SUCCEEDED, **overrides: Any) -> TableSyncResult:
    values: dict[str, Any] = {
        "dataset": LogicalDataset.CHANGES,
        "source_table": "change_request",
        "watermark_from": datetime(2026, 8, 19, 12, 0, tzinfo=UTC),
        "query_from": datetime(2026, 8, 19, 11, 55, tzinfo=UTC),
        "sync_to": STARTED,
        "query": "sys_updated_on>=2026-08-19 11:55:00^sys_updated_on<=2026-08-19 12:30:00",
        "status": status,
        "counts": RecordCounts(seen=3, inserted=1, updated=1, unchanged=1),
        "pages": 1,
        "transitions_recorded": 1,
        "run_id": 42,
    }
    values.update(overrides)
    return TableSyncResult(**values)


class TestArgumentParsing:
    def test_a_bare_invocation_runs_one_cycle_over_every_dataset(self) -> None:
        args = cli.build_parser().parse_args([])
        assert args.dry_run is False
        assert args.table is None
        assert resolve_datasets(args.table, SOURCE_TABLES, SYNC_ORDER) == SYNC_ORDER

    def test_table_accepts_a_logical_name(self) -> None:
        args = cli.build_parser().parse_args(["--table", "changes"])
        assert resolve_datasets(args.table, SOURCE_TABLES, SYNC_ORDER) == (LogicalDataset.CHANGES,)

    def test_table_also_accepts_the_internal_servicenow_name(self) -> None:
        # An operator reading a failure log can paste back what they saw.
        args = cli.build_parser().parse_args(["--table", "sc_req_item"])
        assert resolve_datasets(args.table, SOURCE_TABLES, SYNC_ORDER) == (
            LogicalDataset.REQUEST_ITEMS,
        )

    def test_the_processing_order_ignores_flag_order(self) -> None:
        args = cli.build_parser().parse_args(["--table", "incidents", "--table", "problems"])
        assert resolve_datasets(args.table, SOURCE_TABLES, SYNC_ORDER) == (
            LogicalDataset.PROBLEMS,
            LogicalDataset.INCIDENTS,
        )

    def test_an_unknown_table_lists_the_valid_choices(self) -> None:
        with pytest.raises(SystemExit, match="Unknown --table"):
            resolve_datasets(["not_a_table"], SOURCE_TABLES, SYNC_ORDER)

    def test_the_command_shares_the_hourly_budget_unless_it_is_released(self) -> None:
        parse = cli.build_parser().parse_args

        assert cli.is_unbudgeted(parse([])) is False
        assert cli.is_unbudgeted(parse(["--once"])) is False
        assert cli.is_unbudgeted(parse(["--unbudgeted"])) is True
        # A dry run asks for a first page the schedule may already have asked for.
        assert cli.is_unbudgeted(parse(["--dry-run"])) is True

    def test_no_confirmation_flag_is_required(self) -> None:
        """Unlike the historical import, syncing is the routine operation."""
        assert "--confirm" not in cli.build_parser().format_help()


class TestPageSize:
    def test_zero_is_rejected_rather_than_treated_as_unset(self, capsys: Any) -> None:
        """`or` would silently substitute the configured default here."""
        assert cli.main(["--page-size", "0"]) == cli.EXIT_PREFLIGHT_FAILED
        assert "at least 1" in capsys.readouterr().err

    def test_a_negative_page_size_is_rejected(self, capsys: Any) -> None:
        assert cli.main(["--page-size", "-5"]) == cli.EXIT_PREFLIGHT_FAILED
        assert "at least 1" in capsys.readouterr().err


class TestSummary:
    def test_the_window_it_actually_used_is_printed(self, capsys: Any) -> None:
        # The single most useful line when a sync looks like it missed data.
        cli.print_summary(
            SyncResult(started_at=STARTED, sync_to=STARTED, run_id=7, tables=[table_result()])
        )

        out = capsys.readouterr().out
        assert "watermark read:  2026-08-19T12:00:00+00:00" in out
        assert "query from:      2026-08-19T11:55:00+00:00" in out
        assert "(watermark - overlap)" in out

    def test_counts_and_transitions_are_reported(self, capsys: Any) -> None:
        cli.print_summary(SyncResult(started_at=STARTED, sync_to=STARTED, tables=[table_result()]))

        out = capsys.readouterr().out
        assert "inserted:        1" in out
        assert "stale (ignored): 0" in out
        assert "transitions:     1" in out

    def test_a_table_that_did_not_complete_says_its_watermark_is_unchanged(
        self, capsys: Any
    ) -> None:
        cli.print_summary(
            SyncResult(
                started_at=STARTED,
                sync_to=STARTED,
                status=STATUS_FAILED,
                tables=[
                    table_result(
                        STATUS_FAILED,
                        watermark_advanced_to=None,
                        error_summary="the instance returned 503",
                    )
                ],
            )
        )

        out = capsys.readouterr().out
        assert "watermark now:   unchanged (table did not complete)" in out
        assert "the instance returned 503" in out

    def test_a_lock_held_elsewhere_is_explained_rather_than_alarming(self, capsys: Any) -> None:
        cli.print_summary(SyncResult.already_running(STARTED))

        out = capsys.readouterr().out
        assert "already running" in out
        assert "no action needed" in out

    def test_a_dry_run_says_nothing_was_written(self, capsys: Any) -> None:
        cli.print_summary(
            SyncResult(started_at=STARTED, sync_to=STARTED, dry_run=True, tables=[table_result()])
        )

        assert "nothing was written" in capsys.readouterr().out


class TestExitCodes:
    def test_a_successful_cycle_exits_zero(self) -> None:
        assert SyncResult(started_at=STARTED, status=STATUS_SUCCEEDED).succeeded is True

    def test_a_cycle_that_could_not_take_the_lock_exits_zero(self) -> None:
        # Another run is covering the same window; a script must not treat
        # that as a failure and start alerting.
        assert SyncResult.already_running(STARTED).succeeded is True

    def test_a_partial_cycle_does_not_exit_zero(self) -> None:
        assert SyncResult(started_at=STARTED, status=STATUS_PARTIAL).succeeded is False

    def test_a_failed_cycle_does_not_exit_zero(self) -> None:
        assert SyncResult(started_at=STARTED, status=STATUS_FAILED).succeeded is False
