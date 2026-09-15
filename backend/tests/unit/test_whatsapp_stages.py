"""A stage is earned by a result, not by the absence of an exception.

The defect: `DocumentIndexer` catches per-document failures and returns

    RefreshOutcome(counters=IndexCounters(failed=1))

without raising. The monitor treated "did not raise" as success and recorded
`stage = indexed`, after which unchanged bytes meant "nothing owed" and the
failed publication was never retried again. A permanent hole in the index,
announced by a green log line.

These tests use the **real** `RefreshOutcome`, `IndexCounters` and
`ReconciliationCounters` rather than stand-ins, because the whole failure lived
in the shape of the real objects: a fake indexer that returns `None` or raises
exercises neither of the paths that were wrong.
"""

from __future__ import annotations

import pytest

from app.services.search.indexing import IndexCounters
from app.services.search.service import RefreshOutcome
from app.services.whatsapp.stages import (
    REASON_DRY_RUN,
    REASON_FAILED_DOCUMENTS,
    REASON_NO_RESULT,
    REASON_NO_REVERSE_PASS,
    STAGE_PROJECTION,
    STAGE_PUBLICATION,
    judge_projection,
    judge_publication,
)


def _reconciliation(retired: int = 0):
    """The real reverse-pass counters object the service returns."""
    from app.services.search.reconciliation import ReconciliationCounters

    return ReconciliationCounters(retired=retired)


def outcome(*, failed: int = 0, indexed: int = 1, reverse: bool = True) -> RefreshOutcome:
    return RefreshOutcome(
        generation_id=5,
        counters=IndexCounters(scanned=indexed + failed, indexed=indexed, failed=failed),
        reconciliation=_reconciliation() if reverse else None,
    )


class TestTheNonThrowingFailure:
    """The exact reported defect."""

    def test_a_failed_document_is_not_an_acknowledged_publication(self) -> None:
        verdict = judge_publication(outcome(failed=1))

        assert verdict.acknowledged is False
        assert verdict.reason == REASON_FAILED_DOCUMENTS

    def test_the_failure_count_survives_into_the_log_detail(self) -> None:
        verdict = judge_publication(outcome(failed=3, indexed=2))

        assert verdict.detail["failed"] == 3
        assert verdict.detail["indexed"] == 2

    def test_every_document_failing_is_still_only_a_failure(self) -> None:
        verdict = judge_publication(outcome(failed=7, indexed=0))
        assert verdict.acknowledged is False

    def test_a_clean_pass_is_acknowledged(self) -> None:
        verdict = judge_publication(outcome(failed=0, indexed=4))

        assert verdict.acknowledged is True
        assert verdict.stage == STAGE_PUBLICATION


class TestTheResultMustExistAndBeJudgeable:
    def test_none_is_not_success(self) -> None:
        """An indexer returning nothing proves nothing."""
        verdict = judge_publication(None)

        assert verdict.acknowledged is False
        assert verdict.reason == REASON_NO_RESULT

    def test_a_result_without_counters_cannot_be_judged(self) -> None:
        class Shapeless:
            reconciliation = None

        assert judge_publication(Shapeless()).acknowledged is False

    def test_a_dry_run_never_acknowledges(self) -> None:
        """It computed what *would* happen and wrote nothing."""
        result = outcome()
        result.dry_run = True

        verdict = judge_publication(result)

        assert verdict.acknowledged is False
        assert verdict.reason == REASON_DRY_RUN


class TestTheReversePassIsRequired:
    """Forward-only publication is how a superseded conversation stayed live."""

    def test_a_forward_only_pass_is_not_acknowledged(self) -> None:
        verdict = judge_publication(outcome(reverse=False))

        assert verdict.acknowledged is False
        assert verdict.reason == REASON_NO_REVERSE_PASS

    def test_a_forward_and_reverse_pass_is_acknowledged(self) -> None:
        assert judge_publication(outcome(reverse=True)).acknowledged is True

    def test_the_retired_count_is_reported(self) -> None:
        result = RefreshOutcome(
            generation_id=5,
            counters=IndexCounters(scanned=1, indexed=1),
            reconciliation=_reconciliation(retired=1),
        )

        assert judge_publication(result).detail["retired"] == 1


class TestProjectionJudgement:
    def test_a_missing_projection_result_is_not_success(self) -> None:
        verdict = judge_projection(None)

        assert verdict.acknowledged is False
        assert verdict.reason == REASON_NO_RESULT
        assert verdict.stage == STAGE_PROJECTION

    def test_a_real_correlation_outcome_is_acknowledged(self) -> None:
        from app.services.whatsapp_correlation.service import CorrelationOutcome

        result = CorrelationOutcome(
            source_import_id=5,
            source_identifier="whatsapp-parser-v2+whatsapp-message-v2:abc",
            grouping_version="whatsapp-conversation-v1",
            gap_seconds=1800,
            groups_created=1,
        )

        verdict = judge_projection(result)

        assert verdict.acknowledged is True
        assert verdict.detail["groups_created"] == 1

    def test_a_dry_run_projection_is_not_a_projection(self) -> None:
        from app.services.whatsapp_correlation.service import CorrelationOutcome

        result = CorrelationOutcome(
            source_import_id=5,
            source_identifier="x",
            grouping_version="whatsapp-conversation-v1",
            gap_seconds=1800,
            dry_run=True,
        )

        assert judge_projection(result).acknowledged is False

    @pytest.mark.parametrize("status", ["failed", "FAILED", "error"])
    def test_an_explicit_failure_status_is_honoured(self, status: str) -> None:
        class Reported:
            dry_run = False

            def __init__(self, value: str) -> None:
                self.status = value

        assert judge_projection(Reported(status)).acknowledged is False
