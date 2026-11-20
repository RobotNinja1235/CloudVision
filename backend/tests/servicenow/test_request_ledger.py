"""One request per table in a run, counted at the transport and refused before it leaves.

The count is made where a request actually leaves (the transport), before it is sent, so a request
that failed or was retried counts exactly like one that was answered - a count of answers would hide
the rest. Inside ``single_request_per_table`` a second attempt at a table is refused and counted
instead of made, and a failed request is not retried.
"""

from __future__ import annotations

import httpx
import pytest

from app.services.servicenow import access
from app.services.servicenow.client import ServiceNowClient
from app.services.servicenow.config import ServiceNowConfig
from app.services.servicenow.exceptions import (
    ServiceNowDuplicateRequestPrevented,
    ServiceNowError,
    ServiceNowPolicyViolation,
    ServiceNowUnavailableError,
)


def client_for(handler: httpx.MockTransport, *, retries: int = 2) -> ServiceNowClient:
    config = ServiceNowConfig(
        base_url="https://cloudvision-demo.invalid",
        username="u",
        password="p",
        max_retries=retries,
        retry_backoff_seconds=0.0,
    )
    return ServiceNowClient(config, transport=handler, sleep=lambda _s: None)


def ok(request: httpx.Request) -> httpx.Response:
    return httpx.Response(200, json={"result": []})


class TestTheLedgerCountsEveryAttempt:
    def test_each_request_is_counted_against_its_table(self) -> None:
        client = client_for(httpx.MockTransport(ok))

        client.get_records("incident", limit=1)
        client.get_records("incident", limit=1)
        client.get_records("problem", limit=1)

        context = access.current()
        assert context is not None
        assert context.ledger.by_table() == {"incident": 2, "problem": 1}
        assert context.ledger.attempts() == 3

    def test_a_failed_attempt_and_its_retries_are_counted_too(self) -> None:
        """Three attempts at one request - the count says three, not one answered."""
        calls: list[int] = []

        def failing(request: httpx.Request) -> httpx.Response:
            calls.append(1)
            return httpx.Response(503)

        client = client_for(httpx.MockTransport(failing), retries=2)

        with pytest.raises(ServiceNowUnavailableError):
            client.get_records("incident", limit=1)

        context = access.current()
        assert context is not None
        assert len(calls) == 3
        assert context.ledger.attempts("incident") == 3

    def test_a_file_download_is_not_a_table_read(self) -> None:
        def serve(request: httpx.Request) -> httpx.Response:
            return httpx.Response(200, content=b"x", headers={"Content-Type": "text/plain"})

        client_for(httpx.MockTransport(serve)).get_attachment_file("a" * 32)

        context = access.current()
        assert context is not None
        assert context.ledger.attempts() == 0

    def test_the_ledger_follows_the_context_through_a_run_and_a_purpose(self) -> None:
        client = client_for(httpx.MockTransport(ok))

        with access.purpose(access.PURPOSE_DELTA_SCAN):
            client.get_records("incident", limit=1)
        with access.purpose(access.PURPOSE_FEEDS):
            client.get_records("incident", limit=1)

        context = access.current()
        assert context is not None
        assert context.ledger.attempts("incident") == 2

    def test_a_new_execution_has_a_new_ledger(self) -> None:
        client = client_for(httpx.MockTransport(ok))
        client.get_records("incident", limit=1)

        with access.synchronization(access.CONTEXT_SCHEDULED):
            context = access.current()
            assert context is not None
            assert context.ledger.attempts() == 0
            client.get_records("incident", limit=1)
            assert context.ledger.attempts("incident") == 1


class TestOneRequestPerTable:
    def test_a_second_request_to_the_same_table_never_leaves(self) -> None:
        sent: list[httpx.Request] = []

        def serve(request: httpx.Request) -> httpx.Response:
            sent.append(request)
            return ok(request)

        client = client_for(httpx.MockTransport(serve))

        with access.single_request_per_table():
            client.get_records("incident", limit=1)
            with pytest.raises(ServiceNowDuplicateRequestPrevented):
                client.get_records("incident", limit=1)

        context = access.current()
        assert context is not None
        assert len(sent) == 1
        assert context.ledger.duplicates_prevented == 1
        assert context.ledger.prevented_by_table() == {"incident": 1}

    def test_another_table_is_a_different_request(self) -> None:
        client = client_for(httpx.MockTransport(ok))

        with access.single_request_per_table():
            client.get_records("incident", limit=1)
            client.get_records("problem", limit=1)

        context = access.current()
        assert context is not None
        assert context.ledger.duplicates_prevented == 0

    def test_a_failed_request_is_not_retried_inside_the_block(self) -> None:
        calls: list[int] = []

        def failing(request: httpx.Request) -> httpx.Response:
            calls.append(1)
            return httpx.Response(503)

        client = client_for(httpx.MockTransport(failing), retries=2)

        with access.single_request_per_table(), pytest.raises(ServiceNowUnavailableError):
            client.get_records("incident", limit=1)

        assert len(calls) == 1

    def test_the_ledger_is_per_execution_so_an_earlier_ask_counts(self) -> None:
        """The ledger is per execution, not per block: an earlier ask counts."""
        client = client_for(httpx.MockTransport(ok))
        client.get_records("incident", limit=1)

        with access.single_request_per_table(), pytest.raises(ServiceNowDuplicateRequestPrevented):
            client.get_records("incident", limit=1)

    def test_disabled_it_changes_nothing(self) -> None:
        client = client_for(httpx.MockTransport(ok))

        with access.single_request_per_table(False):
            client.get_records("incident", limit=1)
            client.get_records("incident", limit=1)

        context = access.current()
        assert context is not None
        assert context.ledger.attempts("incident") == 2

    def test_the_refusal_is_a_policy_violation_never_a_servicenow_error(self) -> None:
        """A consumer that asks twice is a bug here; it must not read as "ServiceNow is down"."""
        assert issubclass(ServiceNowDuplicateRequestPrevented, ServiceNowPolicyViolation)
        assert not issubclass(ServiceNowDuplicateRequestPrevented, ServiceNowError)

    def test_outside_any_context_nothing_leaves_at_all(self) -> None:
        client = client_for(httpx.MockTransport(ok))
        tokens = access.enter_http_request()
        try:
            with pytest.raises(ServiceNowPolicyViolation):
                client.get_records("incident", limit=1)
        finally:
            access.leave(tokens)
