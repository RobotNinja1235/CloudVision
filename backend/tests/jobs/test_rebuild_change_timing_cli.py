"""The timing rebuild command's contract.

Nothing here touches a database or ServiceNow. What is under test is the
command surface an operator and a runbook depend on: which flags exist, what
is printed, and which exit code a script branches on.
"""

from __future__ import annotations

from typing import Any

from app.jobs import rebuild_change_timing_metrics as cli
from app.services.change_timing.service import ProjectionOutcome


def outcome(**values: Any) -> ProjectionOutcome:
    defaults: dict[str, Any] = {
        "scanned": 120,
        "changed": 7,
        "unchanged": 113,
        "non_computable": 0,
        "warnings": [],
    }
    defaults.update(values)
    return ProjectionOutcome(**defaults)


class TestConfirmation:
    def test_a_bare_invocation_writes_nothing_and_explains_itself(self, capsys: Any) -> None:
        assert cli.main([]) == cli.EXIT_NOT_CONFIRMED
        printed = capsys.readouterr().out
        assert "--confirm" in printed
        assert "ServiceNow is never contacted" in printed

    def test_dry_run_needs_no_confirmation(self) -> None:
        # It writes nothing, so requiring a second flag would only make the
        # safe option harder to reach than the destructive one.
        args = cli.build_parser().parse_args(["--dry-run"])
        assert args.dry_run is True
        assert args.confirm is False


class TestBatchSize:
    def test_zero_is_rejected_rather_than_treated_as_unset(self, capsys: Any) -> None:
        # `or` would silently substitute the default here.
        assert cli.main(["--confirm", "--batch-size", "0"]) == cli.EXIT_FAILED
        assert "at least 1" in capsys.readouterr().err

    def test_a_negative_batch_size_is_rejected(self, capsys: Any) -> None:
        assert cli.main(["--confirm", "--batch-size", "-10"]) == cli.EXIT_FAILED
        assert "at least 1" in capsys.readouterr().err

    def test_the_default_is_bounded(self) -> None:
        # The change table grows without limit; a rebuild that needs it all
        # in memory stops working exactly when it matters.
        assert cli.DEFAULT_BATCH_SIZE == 500
        assert cli.build_parser().parse_args([]).batch_size is None


class TestSummary:
    def test_the_counters_an_operator_needs_are_printed(self, capsys: Any) -> None:
        cli.print_summary(outcome(), dry_run=False)
        printed = capsys.readouterr().out
        assert "scanned:              120" in printed
        assert "changed:              7" in printed
        assert "unchanged:            113" in printed
        assert "non-computable:       0" in printed

    def test_a_dry_run_says_nothing_was_written(self, capsys: Any) -> None:
        cli.print_summary(outcome(), dry_run=True)
        assert "nothing was written" in capsys.readouterr().out

    def test_it_states_that_the_source_was_not_contacted(self, capsys: Any) -> None:
        # A rebuild is local-only; saying so removes the question.
        cli.print_summary(outcome(), dry_run=True)
        assert "ServiceNow requests: 0" in capsys.readouterr().out

    def test_warnings_print_identifiers_and_reason_codes_only(self, capsys: Any) -> None:
        """Never a description, an implementation plan or close notes."""
        cli.print_summary(
            outcome(
                non_computable=1,
                warnings=[("a" * 32, "actual_end_before_actual_start")],
            ),
            dry_run=True,
        )
        printed = capsys.readouterr().out
        assert "a" * 32 in printed
        assert "actual_end_before_actual_start" in printed

    def test_a_long_warning_list_is_truncated(self, capsys: Any) -> None:
        cli.print_summary(
            outcome(warnings=[(f"{i:032d}", "reason_code") for i in range(25)]),
            dry_run=True,
        )
        assert "and 5 more" in capsys.readouterr().out

    def test_idempotency_is_stated_after_a_real_run(self, capsys: Any) -> None:
        cli.print_summary(outcome(changed=3), dry_run=False)
        assert "changed: 0" in capsys.readouterr().out
