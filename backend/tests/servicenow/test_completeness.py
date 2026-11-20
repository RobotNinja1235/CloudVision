"""Whether one answer is shown to be the whole window (spec 11.2).

A synchronisation that reads each table once cannot take a status 200 for proof. The rules are in
one place - :func:`app.services.servicenow.completeness.judge` - and the client keeps what the
answer said about itself (count, next page) instead of dropping it: these tests pin both, with the
counterexample that motivated them (a short answer, a ``Link`` to a next page, no count).
"""

from __future__ import annotations

from typing import Any

import httpx
import pytest

from app.services.servicenow import access, completeness
from app.services.servicenow.client import (
    TOTAL_ABSENT,
    TOTAL_MALFORMED,
    TOTAL_PRESENT,
    RecordsPage,
    ServiceNowClient,
)
from app.services.servicenow.config import ServiceNowConfig


def page(
    rows: int,
    total: int | None,
    *,
    state: str | None = None,
    has_next: bool = False,
) -> RecordsPage:
    if state is None:
        state = TOTAL_PRESENT if total is not None else TOTAL_ABSENT
    return RecordsPage(
        rows=[{"sys_id": str(index)} for index in range(rows)],
        total=total,
        total_state=state,
        has_next=has_next,
    )


class TestWhatProvesAnAnswerIsTheWholeWindow:
    def test_a_count_equal_to_the_rows_under_the_limit_is_complete(self) -> None:
        verdict = completeness.judge(page(3, 3), limit=10)

        assert verdict.complete and verdict.reason is None and verdict.caveat is None

    def test_an_empty_answer_is_complete_only_when_the_instance_counted_zero(self) -> None:
        assert completeness.judge(page(0, 0), limit=10).complete

        silent = completeness.judge(page(0, None), limit=10)
        assert not silent.complete
        assert silent.reason == completeness.REASON_COUNT_MISSING

    def test_a_short_answer_without_a_count_proves_nothing(self) -> None:
        verdict = completeness.judge(page(3, None), limit=10)

        assert not verdict.complete
        assert verdict.reason == completeness.REASON_COUNT_MISSING

    def test_a_count_that_is_not_a_number_proves_nothing(self) -> None:
        verdict = completeness.judge(page(3, None, state=TOTAL_MALFORMED), limit=10)

        assert not verdict.complete
        assert verdict.reason == completeness.REASON_COUNT_MALFORMED

    def test_a_count_larger_than_the_rows_says_rows_are_missing(self) -> None:
        verdict = completeness.judge(page(3, 8), limit=10)

        assert not verdict.complete
        assert verdict.reason == completeness.REASON_COUNT_EXCEEDS_ROWS

    def test_a_count_smaller_than_the_rows_is_a_contradiction(self) -> None:
        verdict = completeness.judge(page(5, 2), limit=10)

        assert not verdict.complete
        assert verdict.reason == completeness.REASON_COUNT_BELOW_ROWS

    def test_an_answer_that_fills_the_limit_may_have_stopped_there(self) -> None:
        verdict = completeness.judge(page(10, 10), limit=10)

        assert not verdict.complete
        assert verdict.reason == completeness.REASON_AT_LIMIT

    def test_a_named_next_page_wins_over_a_count_that_looks_right(self) -> None:
        verdict = completeness.judge(page(3, 3, has_next=True), limit=10)

        assert not verdict.complete
        assert verdict.reason == completeness.REASON_NEXT_LINK

    def test_a_deployment_that_cannot_send_counts_accepts_a_short_answer_and_says_so(self) -> None:
        verdict = completeness.judge(page(3, None), limit=10, require_total=False)

        assert verdict.complete
        assert verdict.caveat == completeness.CAVEAT_NO_COUNT

    def test_not_requiring_the_count_does_not_excuse_a_full_or_chained_answer(self) -> None:
        assert not completeness.judge(page(10, None), limit=10, require_total=False).complete
        assert not completeness.judge(
            page(3, None, has_next=True), limit=10, require_total=False
        ).complete

    def test_a_count_that_is_there_is_still_held_against_the_rows_when_not_required(self) -> None:
        assert not completeness.judge(page(3, 8), limit=10, require_total=False).complete


#: What an instance sends when there is more than the one answer holds.
NEXT_PAGE = '<https://cloudvision-demo.invalid/api/now/table/incident?sysparm_offset=2>; rel="next"'


def client_for(handler: Any) -> ServiceNowClient:
    config = ServiceNowConfig(
        base_url="https://cloudvision-demo.invalid",
        username="fake-user",
        password="not-a-real-servicenow-password",
        max_retries=0,
        retry_backoff_seconds=0.0,
    )
    return ServiceNowClient(config, transport=httpx.MockTransport(handler), sleep=lambda _s: None)


def answer(headers: dict[str, str] | None = None, rows: int = 2) -> httpx.Response:
    return httpx.Response(
        200,
        json={"result": [{"sys_id": str(index)} for index in range(rows)]},
        headers=headers or {},
    )


class TestTheClientKeepsWhatTheAnswerSaid:
    def test_a_present_count_and_no_link(self) -> None:
        client = client_for(lambda _r: answer({"X-Total-Count": "2"}))

        with access.synchronization(access.CONTEXT_MANUAL):
            envelope = client.get_records_envelope("incident")

        assert len(envelope.rows) == 2
        assert envelope.total == 2 and envelope.total_state == TOTAL_PRESENT
        assert envelope.has_next is False

    def test_no_count_is_said_to_be_absent_not_zero(self) -> None:
        client = client_for(lambda _r: answer())

        with access.synchronization(access.CONTEXT_MANUAL):
            envelope = client.get_records_envelope("incident")

        assert envelope.total is None and envelope.total_state == TOTAL_ABSENT

    @pytest.mark.parametrize("sent", ["many", "", "1.5", "-4"])
    def test_a_count_that_is_not_a_non_negative_integer_is_malformed(self, sent: str) -> None:
        client = client_for(lambda _r: answer({"X-Total-Count": sent}))

        with access.synchronization(access.CONTEXT_MANUAL):
            envelope = client.get_records_envelope("incident")

        assert envelope.total is None and envelope.total_state == TOTAL_MALFORMED

    def test_a_link_to_a_next_page_is_kept_and_never_followed(self) -> None:
        requests: list[httpx.Request] = []

        def handler(request: httpx.Request) -> httpx.Response:
            requests.append(request)
            return answer({"Link": NEXT_PAGE})

        client = client_for(handler)

        with access.synchronization(access.CONTEXT_MANUAL):
            envelope = client.get_records_envelope("incident")

        assert envelope.has_next is True
        assert len(requests) == 1

    def test_the_counterexample_an_empty_answer_with_a_next_link_and_no_count_is_refused(
        self,
    ) -> None:
        """The case the review reproduced: ``([], None)`` was accepted as 'nothing changed'."""
        client = client_for(lambda _r: answer({"Link": NEXT_PAGE}, rows=0))

        with access.synchronization(access.CONTEXT_MANUAL):
            envelope = client.get_records_envelope("incident")
            legacy_rows, legacy_total = client.get_records_page("incident")

        assert (legacy_rows, legacy_total) == ([], None)  # what the old reader kept
        verdict = completeness.judge(envelope, limit=10)
        assert not verdict.complete
        assert verdict.reason == completeness.REASON_NEXT_LINK

    def test_the_older_reader_still_gets_rows_and_count(self) -> None:
        client = client_for(lambda _r: answer({"X-Total-Count": "2"}))

        with access.synchronization(access.CONTEXT_MANUAL):
            rows, total = client.get_records_page("incident")

        assert len(rows) == 2 and total == 2
