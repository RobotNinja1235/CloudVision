"""A model that lies about a computed fact must not be believed.

The handbook has always said ``STRUCTURED > CORRELATED > SEMANTIC > INFERENCE``
and the answer path did not enforce it. An independent review proved the gap in
one step: with ``Q1 = 65`` in the package, a model replying "יש 999 תקלות
פתוחות [Q1]" was accepted verbatim, because the citation was well formed and
nothing ever compared the sentence to the number it cited.

Every gateway here is adversarial on purpose. The property under test is not
"the model behaves" - it is that CloudVision stays correct **when it does
not**, which is the whole basis for replacing the model in a closed network.
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from datetime import UTC, datetime

import pytest

from app.services.assistant.authority import compose, validate_prose
from app.services.assistant.plans import (
    StructuredOperation,
    TimeAxis,
    TimeRange,
)
from app.services.assistant.structured_queries import StructuredFact


@dataclass
class _Completion:
    content: str
    model_id: str = "adversarial"
    latency_ms: float = 1.0


class LyingGateway:
    """Returns whatever it was told to, with a perfectly valid citation."""

    def __init__(self, answer: str) -> None:
        self.answer = answer

    def complete(self, prompt: str, **kwargs: object) -> _Completion:  # noqa: ARG002
        return _Completion(
            json.dumps(
                {
                    "answer": self.answer,
                    "cited_evidence_ids": ["Q1"],
                    "insufficient_evidence": False,
                },
                ensure_ascii=False,
            )
        )


def _count(value: int = 65, table: str = "incident") -> StructuredFact:
    return StructuredFact(
        evidence_id="Q1",
        operation=StructuredOperation.COUNT_RECORDS,
        table=table,
        value=value,
        unit="records",
        contributing_count=value,
    )


def _listing(numbers: list[str], total: int) -> StructuredFact:
    rows = [{"number": number, "short_description": "x", "state": 2} for number in numbers]
    return StructuredFact(
        evidence_id="Q1",
        operation=StructuredOperation.LIST_RECORDS,
        table="incident",
        value=rows,
        unit="records",
        contributing_count=total,
        representative=tuple(rows),
    )


def _service(name: str, number: str) -> StructuredFact:
    row = {
        "sys_id": "a" * 32,
        "name": name,
        "number": number,
        "short_description": None,
        "operational_status": 1,
        "assignment_group": "Data",
    }
    return StructuredFact(
        evidence_id="Q1",
        operation=StructuredOperation.SERVICE_LOOKUP,
        table="cmdb_ci_service",
        value=[row],
        unit="services",
        contributing_count=1,
        representative=(row,),
    )


class TestACountCannotBeOverridden:
    def test_the_real_number_survives_a_fabricated_one(self) -> None:
        composed = compose([_count(65)], "יש 999 תקלות פתוחות [Q1]")

        assert "65" in composed.answer
        assert "999" not in composed.answer
        assert not composed.kept_prose

    def test_the_rejection_says_what_was_wrong(self) -> None:
        composed = compose([_count(65)], "יש 999 תקלות פתוחות [Q1]")

        assert "999" in composed.rejected_reason

    def test_a_denial_cannot_erase_a_real_count(self) -> None:
        """ "There are none" is a claim about the number too."""
        composed = compose([_count(65)], "אין תקלות פתוחות כלל [Q1]")

        assert "65" in composed.answer

    def test_prose_that_agrees_is_kept(self) -> None:
        """The model is useful. Nothing here is an argument for silencing it."""
        composed = compose([_count(65)], "מדובר ב-65 תקלות, רובן מהשבוע שעבר.")

        assert composed.kept_prose
        assert "רובן" in composed.answer
        assert "65" in composed.answer


class TestALookupCannotBeOverridden:
    def test_a_fabricated_record_number_is_dropped(self) -> None:
        composed = compose([_listing(["INC0000001"], total=1)], "מדובר ב-INC0000002 [Q1]")

        assert "INC0000001" in composed.answer
        assert "INC0000002" not in composed.answer

    def test_a_fabricated_total_is_dropped(self) -> None:
        composed = compose([_listing(["INC0000001"], total=65)], "נמצאו 4 תקלות בלבד [Q1]")

        assert "65" in composed.answer
        assert "4 תקלות" not in composed.answer

    def test_the_service_identity_comes_from_the_catalogue(self) -> None:
        composed = compose([_service("MongoDB", "BSN0001058")], "מדובר בשירות Firewall [Q1]")

        assert "MongoDB" in composed.answer
        assert not composed.kept_prose, "a contradicting sentence was shown beside the record"


class TestWhatValidationAllows:
    def test_a_number_from_the_applied_window_is_not_an_invention(self) -> None:
        """The model is shown the window and may repeat it."""
        fact = _count(65)
        window = TimeRange(
            datetime(2026, 9, 1, tzinfo=UTC),
            datetime(2026, 9, 18, tzinfo=UTC),
            TimeAxis.CREATED,
            label="30 הימים האחרונים",
        )
        with_window = StructuredFact(
            evidence_id="Q1",
            operation=fact.operation,
            table=fact.table,
            value=fact.value,
            unit=fact.unit,
            time_range=window,
            contributing_count=fact.contributing_count,
        )
        reason = validate_prose(
            "ב-30 הימים האחרונים נפתחו 65 תקלות",
            [with_window],
            "כמות התקלות: 65",
        )

        assert reason == ""

    def test_a_row_the_listing_did_not_print_is_still_authoritative(self) -> None:
        """A listing shows ten of sixty-five; the rows it was given are real
        even when the rendering abbreviates them."""
        fact = _listing([f"INC000000{index}" for index in range(1, 4)], total=65)
        reason = validate_prose("הראשונה היא INC0000002", [fact], "תקלות שנמצאו: 65")

        assert reason == ""

    def test_prose_with_no_numbers_at_all_is_kept(self) -> None:
        composed = compose([_count(65)], "רוב התקלות נוגעות לשירותי האחסון.")

        assert composed.kept_prose

    def test_a_purely_semantic_turn_is_left_to_the_model(self) -> None:
        """Nothing to contradict, so nothing to compose. The evidence the
        answer stands on is the retrieved records the response already shows."""
        composed = compose([], "לפי השיחות, הצוות טיפל בתקלה במהלך הלילה.")

        assert composed.answer.startswith("לפי השיחות")
        assert composed.kept_prose


class TestTheGuardIsNotOptional:
    @pytest.mark.parametrize(
        "lie",
        [
            "יש 999 תקלות פתוחות [Q1]",
            "התשובה היא 0 [Q1]",
            "נמצאו 12 רשומות [Q1]",
        ],
    )
    def test_no_fabricated_figure_reaches_the_answer(self, lie: str) -> None:
        """Parametrised rather than argued: the guard is a rule, not a
        judgement about which lies are plausible."""
        composed = compose([_count(65)], lie)

        assert "65" in composed.answer
        for token in ("999", "12"):
            if token in lie:
                assert token not in composed.answer
