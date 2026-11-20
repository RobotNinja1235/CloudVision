"""The classification command's contract.

No database, no model. What is under test is the surface an operator and a
runbook depend on: which flags exist, what is printed, and which exit code a
script branches on.
"""

from __future__ import annotations

from contextlib import contextmanager
from typing import Any

import pytest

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


class TestGatewayNotConfigured:
    def test_it_exits_distinctly_when_no_gateway_is_configured(self, capsys: Any) -> None:
        """Off is the default, so this is the common path.

        A separate exit code lets a runbook tell "not configured" apart from
        "ran and failed".
        """
        assert cli.main(["--dry-run"]) == cli.EXIT_NOT_CONFIGURED
        message = capsys.readouterr().err
        assert "AI_LLM_BASE_URL" in message
        assert "is rejected" in message
        assert "closed network" in message

    def test_the_message_names_every_required_setting(self, capsys: Any) -> None:
        cli.main(["--dry-run"])
        message = capsys.readouterr().err
        for setting in ("AI_LLM_BASE_URL", "AI_CLASSIFIER_MODEL"):
            assert setting in message

    def test_every_setting_it_names_actually_exists(self, capsys: Any) -> None:
        """Operator instructions must name real configuration.

        Checked against the Settings model rather than a hand-written list,
        because a hand-written list rots in exactly the same way the message
        does. This message has twice told operators to set something that did
        not exist - first the retired LOCAL_AI_* family, then AI_LLM_MODEL,
        which was never a field at all - and both times the instructions simply
        could not work. An operator following them concludes CloudVision is
        broken rather than that the message is.
        """
        import re

        from app.core.config import Settings

        cli.main(["--dry-run"])
        message = capsys.readouterr().err
        named = set(re.findall(r"[A-Z][A-Z0-9]*(?:_[A-Z0-9]+)+", message))
        real = {field.upper() for field in Settings.model_fields}
        assert named, "the message names no settings at all"
        assert named <= real, f"names configuration that does not exist: {sorted(named - real)}"

    def test_the_message_does_not_name_retired_settings(self, capsys: Any) -> None:
        """An operator told to set LOCAL_AI_* has been sent somewhere real.

        Those settings were removed when classification moved to the shared
        LiteLLM gateway. A message still naming them does not merely read as
        dated - it is instructions that cannot work, and the operator who
        follows them concludes CloudVision is broken rather than that the
        message is.
        """
        cli.main(["--dry-run"])
        assert "LOCAL_AI" not in capsys.readouterr().err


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


class TestSuccessMeansTheWorkRan:
    """Exit zero is a claim about the requested operation, not the process.

    Phase 07 classification is per-record isolated and every successful record
    stays committed no matter what else happened. That is deliberate and does
    not change here. What changes is that the exit code stops describing a run
    which classified nothing, or which could not reach the gateway, as though
    it had done what it was asked.

    The line drawn is between a model that answered and a gateway that did
    not. A model replying "I am not confident" has done its job; the record is
    recorded as rejected and stays owed. A gateway that times out has not done
    its job at all.
    """

    @staticmethod
    def _run(monkeypatch: pytest.MonkeyPatch, *, acquired: bool = True, **counters: int):
        from app.services.change_classification.types import ClassificationOutcome

        class Service:
            model_id = "stub-model"

        monkeypatch.setattr(cli, "build_classification_service", lambda _s: Service())
        monkeypatch.setattr(cli, "get_engine", lambda: None)
        monkeypatch.setattr(cli, "get_session_factory", lambda: None)

        @contextmanager
        def lock(*_args: object, **_kwargs: object):  # type: ignore[no-untyped-def]
            yield acquired

        monkeypatch.setattr(cli, "servicenow_sync_lock", lock)
        monkeypatch.setattr(
            cli,
            "classify_all",
            lambda *_a, **_k: ClassificationOutcome(**counters),
        )

    def test_lock_contention_does_not_report_success(
        self, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
    ) -> None:
        """A run that classified nothing is not a run that succeeded.

        This is the case most likely to hide: two schedulers overlap, one does
        the work, the other exits zero having done none of it, and the logs
        show two successful backfills.
        """
        self._run(monkeypatch, acquired=False)
        code = cli.main(["--confirm"])
        assert code == cli.EXIT_LOCKED
        assert code != cli.EXIT_OK
        assert "already in progress" in capsys.readouterr().out

    def test_transport_failures_do_not_report_success(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        self._run(
            monkeypatch, scanned=5, eligible=5, model_called=5, accepted=3, failed_transport=2
        )
        assert cli.main(["--confirm"]) == cli.EXIT_PARTIAL

    def test_a_wholly_successful_batch_exits_zero(self, monkeypatch: pytest.MonkeyPatch) -> None:
        self._run(monkeypatch, scanned=4, eligible=4, model_called=4, accepted=4)
        assert cli.main(["--confirm"]) == cli.EXIT_OK

    def test_low_confidence_is_a_processed_outcome_not_a_failure(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """The documented Phase 07 contract, and it stays that way.

        The model answered and was not sure enough; the previous label is left
        alone and the record stays owed. Turning that into a failing exit code
        would make an honest model look like a broken deployment.
        """
        self._run(monkeypatch, scanned=4, eligible=4, model_called=4, accepted=1, low_confidence=3)
        assert cli.main(["--confirm"]) == cli.EXIT_OK

    def test_invalid_model_output_is_a_processed_outcome(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """Recorded as a rejection, retried by fingerprint, not an execution failure."""
        self._run(
            monkeypatch, scanned=2, eligible=2, model_called=2, accepted=1, invalid_response=1
        )
        assert cli.main(["--confirm"]) == cli.EXIT_OK

    def test_a_mixed_batch_is_nonzero_but_keeps_its_successes(
        self, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
    ) -> None:
        self._run(
            monkeypatch,
            scanned=6,
            eligible=6,
            model_called=6,
            accepted=4,
            low_confidence=1,
            failed_transport=1,
        )
        assert cli.main(["--confirm"]) == cli.EXIT_PARTIAL
        assert "accepted:             4" in capsys.readouterr().out

    def test_a_dry_run_that_could_not_reach_the_gateway_is_nonzero(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """A dry run calls the gateway too, so its answer is incomplete as well."""
        self._run(monkeypatch, scanned=3, eligible=3, model_called=3, failed_transport=3)
        assert cli.main(["--dry-run"]) == cli.EXIT_PARTIAL

    def test_the_exit_codes_are_documented(self) -> None:
        assert cli.EXIT_LOCKED != cli.EXIT_OK
        assert cli.EXIT_PARTIAL != cli.EXIT_OK
        assert cli.EXIT_PARTIAL != cli.EXIT_FAILED
        assert "4" in (cli.__doc__ or "")
        assert "5" in (cli.__doc__ or "")


class TestIncludeBaseline:
    """The retained baseline is classified only on the operator's explicit word."""

    def test_it_is_opt_in(self) -> None:
        assert cli.build_parser().parse_args([]).include_baseline is False

    def test_it_can_be_asked_for_with_either_mode(self) -> None:
        for flags in (["--confirm"], ["--dry-run"]):
            args = cli.build_parser().parse_args([*flags, "--include-baseline"])
            assert args.include_baseline is True

    def test_the_summary_says_how_many_were_made_eligible(self, capsys: Any) -> None:
        cli.print_summary(outcome(), dry_run=False, model_id="fake-local", baseline=7)

        assert "baseline changes made eligible: 7" in capsys.readouterr().out

    def test_a_dry_run_says_would(self, capsys: Any) -> None:
        cli.print_summary(outcome(), dry_run=True, model_id="fake-local", baseline=7)

        assert "baseline changes that would be made eligible: 7" in capsys.readouterr().out

    def test_the_summary_says_what_it_did_not_offer_and_how_to_change_that(
        self, capsys: Any
    ) -> None:
        cli.print_summary(outcome(skipped_ineligible=9), dry_run=False, model_id="fake-local")

        printed = capsys.readouterr().out
        assert "skipped_ineligible:   9" in printed
        assert "--include-baseline" in printed

    def test_once_the_baseline_was_asked_for_the_hint_is_not_repeated(self, capsys: Any) -> None:
        cli.print_summary(
            outcome(skipped_ineligible=9), dry_run=False, model_id="fake-local", baseline=0
        )

        assert "--include-baseline" not in capsys.readouterr().out

    def test_without_the_flag_the_summary_says_nothing_about_the_baseline(
        self, capsys: Any
    ) -> None:
        cli.print_summary(outcome(), dry_run=False, model_id="fake-local")

        assert "baseline" not in capsys.readouterr().out
