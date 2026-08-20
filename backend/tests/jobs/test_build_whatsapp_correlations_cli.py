"""The correlation command's contract.

No database and no fixtures. What is under test is the surface an operator
and a runbook depend on: which flags exist, what is printed, and which exit
code a script branches on.
"""

from __future__ import annotations

from typing import Any

import pytest

from app.core.config import get_settings
from app.jobs import build_whatsapp_correlations as cli
from app.services.whatsapp_correlation.exceptions import (
    ImportNotEligibleError,
    NoEligibleImportError,
    WhatsAppCorrelationError,
)
from app.services.whatsapp_correlation.service import CorrelationOutcome
from app.services.whatsapp_correlation.types import GROUPING_VERSION, CorrelationCounters


def outcome(**overrides: Any) -> CorrelationOutcome:
    counters = CorrelationCounters(
        occurrences_scanned=12,
        canonical_messages_seen=10,
        conversations=3,
        timestamp_regressions=1,
        number_candidates=5,
        sys_id_candidates=2,
        explicit_unique_links=4,
        unresolved_candidates=1,
        ambiguous_candidates=1,
        multi_record_conversations=1,
        context_unique_links=2,
        context_skipped_ambiguous=3,
        canonical_repeat_context_conflicts=1,
        links_inserted=6,
        links_updated=1,
        links_deleted=2,
        evidence_signals_added=8,
        evidence_signals_removed=3,
    )
    values: dict[str, Any] = {
        "source_import_id": 12,
        "source_identifier": "whatsapp-parser-v1+whatsapp-message-v1:abcd",
        "grouping_version": GROUPING_VERSION,
        "gap_seconds": 1800,
        "counters": counters,
        "groups_deleted": 3,
        "groups_created": 3,
        "dry_run": False,
    }
    values.update(overrides)
    return CorrelationOutcome(**values)


class FakeService:
    """Stands in for the real service so the CLI can be tested alone."""

    def __init__(self, result: Any = None, error: Exception | None = None) -> None:
        self.result = result if result is not None else outcome()
        self.error = error
        self.calls: list[dict[str, Any]] = []

    def run(self, *, dry_run: bool, source_import_id: int | None) -> CorrelationOutcome:
        self.calls.append({"dry_run": dry_run, "source_import_id": source_import_id})
        if self.error is not None:
            raise self.error
        return self.result


class TestConfirmation:
    def test_a_bare_invocation_writes_nothing_and_explains_itself(self, capsys: Any) -> None:
        assert cli.main([]) == cli.EXIT_NOT_CONFIRMED
        printed = capsys.readouterr().out
        assert "--confirm" in printed
        assert "no ServiceNow" in printed
        assert "is ever modified" in printed

    def test_dry_run_needs_no_confirmation(self) -> None:
        args = cli.build_parser().parse_args(["--dry-run"])
        assert (args.dry_run, args.confirm) == (True, False)

    def test_an_explicit_import_can_be_selected(self) -> None:
        args = cli.build_parser().parse_args(["--confirm", "--source-import-id", "12"])
        assert args.source_import_id == 12


class TestGap:
    def test_the_configured_gap_is_used_by_default(self) -> None:
        settings = get_settings()
        args = cli.build_parser().parse_args(["--dry-run"])

        assert cli.resolve_gap_minutes(args, settings) == 30
        assert settings.whatsapp_conversation_gap_minutes == 30

    def test_an_explicit_gap_overrides_the_configured_one(self) -> None:
        settings = get_settings()
        args = cli.build_parser().parse_args(["--dry-run", "--gap-minutes", "5"])

        assert cli.resolve_gap_minutes(args, settings) == 5

    def test_a_zero_gap_is_rejected_rather_than_treated_as_unset(self, capsys: Any) -> None:
        # Zero would put every message in its own conversation, which is not
        # a grouping at all. `or` would silently substitute the default here.
        assert cli.main(["--dry-run", "--gap-minutes", "0"]) == cli.EXIT_FAILED
        assert "at least 1" in capsys.readouterr().err

    def test_a_negative_configured_gap_is_rejected_at_startup(self) -> None:
        from pydantic import ValidationError

        from app.core.config import Settings

        with pytest.raises(ValidationError, match="at least 1 minute"):
            Settings(
                database_url="postgresql+psycopg://u:p@127.0.0.1:5432/x",
                whatsapp_conversation_gap_minutes=0,
            )


class TestBatchSize:
    def test_zero_is_rejected(self, capsys: Any) -> None:
        assert cli.main(["--dry-run", "--batch-size", "0"]) == cli.EXIT_FAILED
        assert "at least 1" in capsys.readouterr().err

    def test_the_default_is_bounded(self) -> None:
        assert cli.DEFAULT_BATCH_SIZE == 500


class TestExecution:
    def test_a_dry_run_asks_the_service_for_a_dry_run(self, capsys: Any) -> None:
        service = FakeService()

        assert cli._execute(service, dry_run=True, source_import_id=None) == cli.EXIT_OK
        assert service.calls == [{"dry_run": True, "source_import_id": None}]

    def test_no_eligible_import_exits_distinctly(self, capsys: Any) -> None:
        """A separate code lets a runbook tell "nothing to do" from "failed"."""
        service = FakeService(error=NoEligibleImportError("no successful import"))

        assert cli._execute(service, dry_run=False, source_import_id=None) == cli.EXIT_NO_INPUT
        assert "no successful import" in capsys.readouterr().err

    def test_an_ineligible_override_exits_the_same_way(self, capsys: Any) -> None:
        service = FakeService(error=ImportNotEligibleError("status 'failed'"))

        assert cli._execute(service, dry_run=False, source_import_id=9) == cli.EXIT_NO_INPUT

    def test_a_correlation_failure_exits_as_a_failure(self, capsys: Any) -> None:
        service = FakeService(error=WhatsAppCorrelationError("bad local data"))

        assert cli._execute(service, dry_run=False, source_import_id=None) == cli.EXIT_FAILED
        assert "Correlation failed" in capsys.readouterr().err


class TestSummary:
    def test_the_selected_snapshot_is_identified(self, capsys: Any) -> None:
        cli.print_summary(outcome())
        printed = capsys.readouterr().out

        assert "source import:   12" in printed
        assert "whatsapp-parser-v1+whatsapp-message-v1" in printed
        assert GROUPING_VERSION in printed
        assert "1800s" in printed

    def test_appearances_and_identities_are_reported_separately(self, capsys: Any) -> None:
        # Adding the two would be meaningless; an export that repeats a
        # message makes the second smaller.
        cli.print_summary(outcome())
        printed = capsys.readouterr().out

        assert "occurrences_scanned:      12" in printed
        assert "canonical_messages_seen:  10" in printed

    def test_link_counts_and_signal_counts_are_reported_separately(self, capsys: Any) -> None:
        cli.print_summary(outcome())
        printed = capsys.readouterr().out

        assert "links_inserted:           6" in printed
        assert "evidence_signals_added:   8" in printed

    def test_the_overlapping_candidate_dimensions_are_explained(self, capsys: Any) -> None:
        cli.print_summary(outcome())
        printed = capsys.readouterr().out

        assert "extraction and resolution are separate stages" in printed

    def test_every_required_counter_is_printed(self, capsys: Any) -> None:
        cli.print_summary(outcome())
        printed = capsys.readouterr().out

        for counter in (
            "occurrences_scanned",
            "canonical_messages_seen",
            "conversations",
            "timestamp_regressions",
            "number_candidates",
            "sys_id_candidates",
            "explicit_unique_links",
            "unresolved_candidates",
            "ambiguous_candidates",
            "multi_record_conversations",
            "context_unique_links",
            "context_skipped_ambiguous",
            "canonical_repeat_context_conflicts",
            "links_inserted",
            "links_updated",
            "links_deleted",
            "evidence_signals_added",
            "evidence_signals_removed",
        ):
            assert counter in printed

    def test_a_dry_run_says_nothing_was_written(self, capsys: Any) -> None:
        cli.print_summary(outcome(dry_run=True))

        assert "nothing was written" in capsys.readouterr().out

    def test_unresolved_candidates_are_explained_as_normal(self, capsys: Any) -> None:
        # An unsynchronised record is not a failure, and a runbook reader
        # should not treat it as one.
        cli.print_summary(outcome())
        printed = capsys.readouterr().out

        assert "not failures" in printed
        assert "later rerun" in printed

    def test_integrity_notes_print_identities_and_reason_codes_only(self, capsys: Any) -> None:
        """Never message text or a ServiceNow description."""
        result = outcome()
        result.counters.warn("change_request:0123", "source_record_missing")
        cli.print_summary(result)
        printed = capsys.readouterr().out

        assert "change_request:0123  source_record_missing" in printed

    def test_it_states_that_nothing_external_was_contacted(self, capsys: Any) -> None:
        cli.print_summary(outcome())
        printed = capsys.readouterr().out

        assert "ServiceNow / Grafana / AI / network requests: 0" in printed
        assert "No WhatsApp or ServiceNow source row was modified." in printed


class TestExitCodes:
    def test_the_codes_are_distinct(self) -> None:
        codes = {
            cli.EXIT_OK,
            cli.EXIT_FAILED,
            cli.EXIT_NOT_CONFIRMED,
            cli.EXIT_NO_INPUT,
            cli.EXIT_LOCKED,
        }
        assert len(codes) == 5

    def test_a_busy_lock_has_its_own_code_and_explanation(self) -> None:
        assert cli.EXIT_LOCKED not in (cli.EXIT_OK, cli.EXIT_FAILED)
        assert "already running" in cli.LOCKED_MESSAGE


class TestLock:
    def test_the_correlation_lock_is_distinct_from_every_other_job_lock(self) -> None:
        """Correlation must not block a sync or a classification backfill."""
        from app.jobs.classify_changes import CLASSIFICATION_LOCK_KEY
        from app.services.sync.locking import (
            SERVICENOW_SYNC_LOCK_KEY,
            WHATSAPP_CORRELATION_LOCK_KEY,
        )

        keys = {
            SERVICENOW_SYNC_LOCK_KEY,
            CLASSIFICATION_LOCK_KEY,
            WHATSAPP_CORRELATION_LOCK_KEY,
        }
        assert len(keys) == 3

    def test_the_lock_key_fits_a_signed_bigint(self) -> None:
        from app.services.sync.locking import WHATSAPP_CORRELATION_LOCK_KEY

        assert -(2**63) <= WHATSAPP_CORRELATION_LOCK_KEY < 2**63

    def test_the_key_is_stable_across_processes(self) -> None:
        # Never Python's `hash()`: PYTHONHASHSEED randomises it per process,
        # so two runs would compute different keys and both think they hold
        # the lock.
        from app.services.sync.locking import (
            WHATSAPP_CORRELATION_LOCK_KEY,
            WHATSAPP_CORRELATION_LOCK_NAME,
            advisory_lock_key,
        )

        assert advisory_lock_key(WHATSAPP_CORRELATION_LOCK_NAME) == WHATSAPP_CORRELATION_LOCK_KEY
