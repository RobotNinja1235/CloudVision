"""The timing rebuild command's contract.

Nothing here touches a database or ServiceNow. What is under test is the
command surface an operator and a runbook depend on: which flags exist, what
is printed, and which exit code a script branches on.
"""

from __future__ import annotations

from collections import Counter
from typing import Any

from app.jobs import rebuild_change_timing_metrics as cli
from app.services.change_timing.service import ProjectionOutcome
from app.services.change_timing.types import REASON_NO_OBSERVED_HISTORY


def outcome(**values: Any) -> ProjectionOutcome:
    defaults: dict[str, Any] = {
        "scanned": 120,
        "changed": 7,
        "unchanged": 113,
        "computable": 40,
        "not_computable": 80,
        "invalid": 0,
        "reasons": Counter({REASON_NO_OBSERVED_HISTORY: 80}),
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
    def test_both_dimensions_are_printed_separately(self, capsys: Any) -> None:
        cli.print_summary(outcome(), dry_run=False)
        printed = capsys.readouterr().out

        assert "scanned: 120" in printed
        # Persistence: did the database move.
        assert "changed:              7" in printed
        assert "unchanged:            113" in printed
        # Projection status: could the timing be derived at all.
        assert "computable:           40" in printed
        assert "not_computable:       80" in printed
        assert "invalid:              0" in printed

    def test_the_two_dimensions_are_labelled_so_they_are_not_confused(self, capsys: Any) -> None:
        cli.print_summary(outcome(), dry_run=False)
        printed = capsys.readouterr().out
        assert "Persistence" in printed
        assert "Projection status" in printed

    def test_the_status_reason_breakdown_is_printed(self, capsys: Any) -> None:
        cli.print_summary(outcome(), dry_run=True)
        printed = capsys.readouterr().out
        assert "Status reasons:" in printed
        assert "no_observed_history" in printed

    def test_the_historical_limitation_is_spelled_out(self, capsys: Any) -> None:
        """`unchanged: 75` alone reads as "everything is fine"."""
        cli.print_summary(
            outcome(
                scanned=75,
                changed=0,
                unchanged=75,
                computable=0,
                not_computable=75,
                reasons=Counter({REASON_NO_OBSERVED_HISTORY: 75}),
            ),
            dry_run=True,
        )
        printed = capsys.readouterr().out
        assert "75 change(s) have no observed state transitions" in printed
        assert "NULL is the correct" in printed

    def test_the_explanation_is_absent_when_it_does_not_apply(self, capsys: Any) -> None:
        cli.print_summary(
            outcome(computable=120, not_computable=0, reasons=Counter()), dry_run=True
        )
        assert "no observed state transitions" not in capsys.readouterr().out

    def test_a_dry_run_says_nothing_was_written(self, capsys: Any) -> None:
        cli.print_summary(outcome(), dry_run=True)
        assert "nothing was written" in capsys.readouterr().out

    def test_it_states_that_the_source_was_not_contacted(self, capsys: Any) -> None:
        # A rebuild is local-only; saying so removes the question.
        cli.print_summary(outcome(), dry_run=True)
        assert "ServiceNow requests: 0" in capsys.readouterr().out

    def test_anomalies_print_identifiers_and_reason_codes_only(self, capsys: Any) -> None:
        """Never a description, an implementation plan or close notes."""
        cli.print_summary(
            outcome(
                invalid=1,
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
