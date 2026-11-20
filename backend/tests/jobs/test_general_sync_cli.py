"""The command line of the general sync: what it says, and that it asks before it contacts anyone.

Nothing here needs a database or an instance: the command is refused before either is touched, and
the report of a pass is text made from a result.
"""

from __future__ import annotations

import pytest

from app.jobs import servicenow_general_sync as job
from app.models.servicenow_general_sync import (
    RUN_PARTIAL,
    TABLE_HANDED_OVER,
    TABLE_PENDING,
    TABLE_SKIPPED,
)
from app.services.sync.general_sync.service import RunResult, TableOutcome


class TestAskingBeforeItActs:
    def test_without_confirm_nothing_is_done_and_the_operator_is_told_why(
        self, capsys: pytest.CaptureFixture[str]
    ) -> None:
        code = job.main([])

        assert code == job.EXIT_NOT_CONFIRMED
        assert "deliberate act" in capsys.readouterr().out

    def test_a_page_size_the_instance_would_refuse_is_refused_before_any_request(
        self, capsys: pytest.CaptureFixture[str]
    ) -> None:
        code = job.main(["--confirm", "--page-size", "10001"])

        assert code == job.EXIT_PREFLIGHT_FAILED
        assert "between 1 and 10000" in capsys.readouterr().err


class TestTheReportOfAPass:
    def result(self) -> RunResult:
        return RunResult(
            status=RUN_PARTIAL,
            tables=[
                TableOutcome(
                    "incident",
                    "mirror",
                    TABLE_HANDED_OVER,
                    requests=2,
                    rows_received=3,
                    rows_written=2,
                    rows_failed=1,
                    detail={"failures": ["a" * 32 + ": impact is not a number"]},
                ),
                TableOutcome(
                    "sys_journal_field",
                    "journal",
                    TABLE_PENDING,
                    detail={"reason": "waits for incident"},
                ),
                TableOutcome(
                    "contract_sla",
                    "feed",
                    TABLE_SKIPPED,
                    detail={"reason": "the definitions are given by their ids"},
                ),
            ],
        )

    def test_a_table_that_waits_and_one_that_was_skipped_are_not_said_alike(
        self, capsys: pytest.CaptureFixture[str]
    ) -> None:
        job.print_result(self.result())

        out = capsys.readouterr().out
        assert "waiting: waits for incident" in out
        assert "skipped: the definitions are given by their ids" in out

    def test_rows_that_could_not_be_converted_are_counted_and_the_reasons_listed(
        self, capsys: pytest.CaptureFixture[str]
    ) -> None:
        job.print_result(self.result())

        out = capsys.readouterr().out
        assert "1 rows could not be converted and were not loaded" in out
        assert "a" * 32 + ": impact is not a number" in out

    def test_a_pass_that_did_not_finish_says_how_to_go_on(
        self, capsys: pytest.CaptureFixture[str]
    ) -> None:
        job.print_result(self.result())

        assert "servicenow_general_sync --confirm" in capsys.readouterr().out
