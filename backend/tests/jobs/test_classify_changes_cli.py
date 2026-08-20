"""The classification command's contract.

No database, no model. What is under test is the surface an operator and a
runbook depend on: which flags exist, what is printed, and which exit code a
script branches on.
"""

from __future__ import annotations

from typing import Any

from app.jobs import classify_changes as cli
from app.services.change_classification.types import ClassificationOutcome


def outcome(**values: Any) -> ClassificationOutcome:
    defaults: dict[str, Any] = {
        "scanned": 40,
        "eligible": 12,
        "skipped_current": 28,
        "skipped_locked": 0,
        "empty_input": 1,
        "model_called": 11,
        "accepted": 8,
        "low_confidence": 1,
        "invalid_response": 1,
        "failed_transport": 0,
        "unchanged_label": 3,
        "changed_label": 5,
        "rejections": [],
    }
    defaults.update(values)
    return ClassificationOutcome(**defaults)


class TestConfirmation:
    def test_a_bare_invocation_writes_nothing_and_explains_itself(self, capsys: Any) -> None:
        assert cli.main([]) == cli.EXIT_NOT_CONFIRMED
        printed = capsys.readouterr().out
        assert "--confirm" in printed
        assert "ServiceNow is never" in printed

    def test_dry_run_needs_no_confirmation(self) -> None:
        args = cli.build_parser().parse_args(["--dry-run"])
        assert args.dry_run is True
        assert args.confirm is False

    def test_force_is_opt_in(self) -> None:
        # Reclassifying everything is an operator decision, not a default.
        assert cli.build_parser().parse_args([]).force is False


class TestLocalAiNotConfigured:
    def test_it_exits_distinctly_when_local_ai_is_off(self, capsys: Any) -> None:
        """Off is the default, so this is the common path.

        A separate exit code lets a runbook tell "not configured" apart from
        "ran and failed".
        """
        assert cli.main(["--dry-run"]) == cli.EXIT_NOT_CONFIGURED
        message = capsys.readouterr().err
        assert "LOCAL_AI_ENABLED" in message
        assert "is rejected" in message
        assert "closed network" in message

    def test_the_message_names_every_required_setting(self, capsys: Any) -> None:
        cli.main(["--dry-run"])
        message = capsys.readouterr().err
        for setting in ("LOCAL_AI_ENABLED", "LOCAL_AI_BASE_URL", "LOCAL_AI_MODEL"):
            assert setting in message


class TestBatchSize:
    def test_zero_is_rejected_rather_than_treated_as_unset(self, capsys: Any) -> None:
        # `or` would silently substitute the default here.
        assert cli.main(["--confirm", "--batch-size", "0"]) == cli.EXIT_FAILED
        assert "at least 1" in capsys.readouterr().err

    def test_a_negative_batch_size_is_rejected(self, capsys: Any) -> None:
        assert cli.main(["--confirm", "--batch-size", "-5"]) == cli.EXIT_FAILED
        assert "at least 1" in capsys.readouterr().err

    def test_the_default_is_bounded(self) -> None:
        assert cli.DEFAULT_BATCH_SIZE == 100


class TestSummary:
    def test_selection_and_result_are_reported_separately(self, capsys: Any) -> None:
        cli.print_summary(outcome(), dry_run=False, model_id="fake-local")
        printed = capsys.readouterr().out

        assert "Selection:" in printed
        assert "eligible:             12" in printed
        assert "skipped_current:      28" in printed
        assert "model_called:         11" in printed

        assert "Result:" in printed
        assert "accepted:             8" in printed
        assert "low_confidence:       1" in printed
        assert "invalid_response:     1" in printed

    def test_the_label_counters_are_shown_as_a_subset_of_accepted(self, capsys: Any) -> None:
        # An accepted result that confirms the existing label is still a real
        # classification, so it must not look like a separate outcome.
        cli.print_summary(outcome(), dry_run=False, model_id="fake-local")
        printed = capsys.readouterr().out
        assert "of which unchanged: 3" in printed
        assert "of which changed:   5" in printed

    def test_the_model_identifier_is_reported(self, capsys: Any) -> None:
        cli.print_summary(outcome(), dry_run=True, model_id="qwen2.5-7b-local")
        assert "model: qwen2.5-7b-local" in capsys.readouterr().out

    def test_a_dry_run_says_nothing_was_written(self, capsys: Any) -> None:
        cli.print_summary(outcome(), dry_run=True, model_id="fake-local")
        assert "nothing was written" in capsys.readouterr().out

    def test_it_states_that_the_source_was_not_contacted(self, capsys: Any) -> None:
        cli.print_summary(outcome(), dry_run=True, model_id="fake-local")
        assert "ServiceNow requests: 0" in capsys.readouterr().out

    def test_rejections_print_identifiers_and_status_codes_only(self, capsys: Any) -> None:
        """Never a description, an implementation plan or close notes."""
        cli.print_summary(
            outcome(rejections=[("a" * 32, "low_confidence")]),
            dry_run=True,
            model_id="fake-local",
        )
        printed = capsys.readouterr().out
        assert "a" * 32 in printed
        assert "low_confidence" in printed

    def test_a_long_rejection_list_is_truncated(self, capsys: Any) -> None:
        cli.print_summary(
            outcome(rejections=[(f"{i:032d}", "timeout") for i in range(25)]),
            dry_run=True,
            model_id="fake-local",
        )
        assert "and 5 more" in capsys.readouterr().out

    def test_transport_failures_are_called_out_as_retryable(self, capsys: Any) -> None:
        cli.print_summary(outcome(failed_transport=3), dry_run=False, model_id="fake-local")
        printed = capsys.readouterr().out
        assert "previous label untouched" in printed
        assert "retryable" in printed

    def test_no_retry_note_when_nothing_failed(self, capsys: Any) -> None:
        cli.print_summary(outcome(failed_transport=0), dry_run=False, model_id="fake-local")
        assert "retryable" not in capsys.readouterr().out


class TestLocking:
    def test_the_classification_lock_is_distinct_from_the_sync_lock(self) -> None:
        """A backfill must not block a synchronisation cycle."""
        from app.services.sync.locking import SERVICENOW_SYNC_LOCK_KEY

        assert cli.CLASSIFICATION_LOCK_KEY != SERVICENOW_SYNC_LOCK_KEY

    def test_the_lock_key_fits_a_signed_bigint(self) -> None:
        assert -(2**63) <= cli.CLASSIFICATION_LOCK_KEY < 2**63
