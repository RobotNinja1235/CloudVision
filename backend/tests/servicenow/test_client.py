"""HTTP behaviour: status mapping, retries, payload validation, pagination."""

from __future__ import annotations

from collections.abc import Callable

import httpx
import pytest

from app.services.servicenow import ServiceNowClient
from app.services.servicenow.exceptions import (
    ServiceNowAuthenticationError,
    ServiceNowAuthorizationError,
    ServiceNowConfigurationError,
    ServiceNowConnectionError,
    ServiceNowError,
    ServiceNowNotFoundError,
    ServiceNowRateLimitError,
    ServiceNowResponseError,
    ServiceNowTimeoutError,
    ServiceNowUnavailableError,
)

from .conftest import FAKE_PASSWORD, json_response, result_response

ClientFactory = Callable[..., ServiceNowClient]


class TestSuccessfulReads:
    def test_get_records_returns_the_result_list(self, make_client: ClientFactory) -> None:
        client = make_client(lambda _r: result_response([{"sys_id": "a"}, {"sys_id": "b"}]))

        records = client.get_records("incident")

        assert records == [{"sys_id": "a"}, {"sys_id": "b"}]

    def test_get_record_returns_the_result_object(self, make_client: ClientFactory) -> None:
        client = make_client(lambda _r: result_response({"sys_id": "a", "number": "INC1"}))

        assert client.get_record("incident", "a1b2c3")["number"] == "INC1"

    def test_get_table_sample_returns_none_for_an_empty_table(
        self, make_client: ClientFactory
    ) -> None:
        client = make_client(lambda _r: result_response([]))

        assert client.get_table_sample("incident") is None

    def test_table_exists_is_true_when_readable(self, make_client: ClientFactory) -> None:
        client = make_client(lambda _r: result_response([]))

        assert client.table_exists("incident") is True

    @pytest.mark.parametrize("status_code", [404, 403])
    def test_table_exists_is_false_when_missing_or_forbidden(
        self, status_client: ClientFactory, status_code: int
    ) -> None:
        client = status_client(status_code)

        assert client.table_exists("incident") is False


class TestQueryParameters:
    def test_only_known_table_api_parameters_are_sent(self, make_client: ClientFactory) -> None:
        client = make_client(lambda _r: result_response([]))

        client.get_records(
            "incident",
            query="active=true",
            fields=["sys_id", "number"],
            limit=25,
            offset=50,
        )

        params = client.transport.requests[0].url.params  # type: ignore[attr-defined]
        assert params["sysparm_query"] == "active=true"
        assert params["sysparm_fields"] == "sys_id,number"
        assert params["sysparm_limit"] == "25"
        assert params["sysparm_offset"] == "50"
        assert params["sysparm_display_value"] == "false"
        assert set(params.keys()) <= {
            "sysparm_query",
            "sysparm_fields",
            "sysparm_limit",
            "sysparm_offset",
            "sysparm_display_value",
        }

    def test_empty_values_are_omitted(self, make_client: ClientFactory) -> None:
        client = make_client(lambda _r: result_response([]))

        client.get_records("incident")

        params = client.transport.requests[0].url.params  # type: ignore[attr-defined]
        assert "sysparm_query" not in params
        assert "sysparm_fields" not in params
        assert "sysparm_offset" not in params

    def test_raw_values_are_the_default(self, make_client: ClientFactory) -> None:
        """CloudVision stores source values, so display labels are never the default."""
        client = make_client(lambda _r: result_response([]))

        client.get_records("incident")

        params = client.transport.requests[0].url.params  # type: ignore[attr-defined]
        assert params["sysparm_display_value"] == "false"

    def test_display_value_all_is_passed_through(self, make_client: ClientFactory) -> None:
        client = make_client(lambda _r: result_response([]))

        client.get_records("incident", display_value="all")

        params = client.transport.requests[0].url.params  # type: ignore[attr-defined]
        assert params["sysparm_display_value"] == "all"

    def test_a_two_sided_read_drops_the_links_of_its_references(
        self, make_client: ClientFactory
    ) -> None:
        client = make_client(lambda _r: result_response([]))

        client.get_records("incident", display_value="all")

        params = client.transport.requests[0].url.params  # type: ignore[attr-defined]
        assert params["sysparm_exclude_reference_link"] == "true"

    def test_a_one_sided_read_keeps_its_shape(self, make_client: ClientFactory) -> None:
        """Without the link a reference is a bare string: only the two-sided read is changed."""
        client = make_client(lambda _r: result_response([]))

        client.get_records("incident")
        client.get_records("incident", display_value=True)

        for request in client.transport.requests:  # type: ignore[attr-defined]
            assert "sysparm_exclude_reference_link" not in request.url.params

    def test_query_string_is_url_encoded(self, make_client: ClientFactory) -> None:
        client = make_client(lambda _r: result_response([]))

        client.get_records(
            "incident",
            query="sys_updated_on>2026-01-01 00:00:00^sys_updated_on<=2026-01-02 00:00:00^state=3",
        )

        raw_url = str(client.transport.requests[0].url)  # type: ignore[attr-defined]
        assert " " not in raw_url
        assert "%3E" in raw_url or "%3e" in raw_url


class TestTableNameValidation:
    @pytest.mark.parametrize(
        "table",
        ["../sys_user", "incident/../../admin", "incident?sysparm_query=x", "", "incident table"],
    )
    def test_suspicious_table_identifiers_are_rejected(
        self, make_client: ClientFactory, table: str
    ) -> None:
        client = make_client(lambda _r: result_response([]))

        with pytest.raises(ServiceNowConfigurationError):
            client.get_records(table)

        assert client.transport.call_count == 0  # type: ignore[attr-defined]

    def test_invalid_sys_id_is_rejected_before_the_request(
        self, make_client: ClientFactory
    ) -> None:
        client = make_client(lambda _r: result_response({}))

        with pytest.raises(ServiceNowResponseError):
            client.get_record("incident", "../../etc/passwd")

        assert client.transport.call_count == 0  # type: ignore[attr-defined]


class TestStatusMapping:
    @pytest.mark.parametrize(
        ("status_code", "expected"),
        [
            (401, ServiceNowAuthenticationError),
            (403, ServiceNowAuthorizationError),
            (404, ServiceNowNotFoundError),
            (400, ServiceNowResponseError),
        ],
    )
    def test_client_errors_map_to_typed_exceptions(
        self, status_client: ClientFactory, status_code: int, expected: type[Exception]
    ) -> None:
        client = status_client(status_code)

        with pytest.raises(expected):
            client.get_records("incident")

    @pytest.mark.parametrize("status_code", [401, 403, 404, 400])
    def test_client_errors_are_never_retried(
        self, status_client: ClientFactory, status_code: int
    ) -> None:
        """Retrying a 401 cannot help, and can lock the account."""
        client = status_client(status_code)

        with pytest.raises(ServiceNowError):
            client.get_records("incident")

        assert client.transport.call_count == 1  # type: ignore[attr-defined]


class TestRetryBehaviour:
    def test_transient_5xx_is_retried_then_raises(self, status_client: ClientFactory) -> None:
        client = status_client(503, max_retries=2)

        with pytest.raises(ServiceNowUnavailableError):
            client.get_records("incident")

        assert client.transport.call_count == 3  # type: ignore[attr-defined]

    def test_rate_limit_is_retried_then_raises(self, status_client: ClientFactory) -> None:
        client = status_client(429, max_retries=1)

        with pytest.raises(ServiceNowRateLimitError):
            client.get_records("incident")

        assert client.transport.call_count == 2  # type: ignore[attr-defined]

    def test_a_retry_can_succeed(self, make_client: ClientFactory) -> None:
        attempts = {"count": 0}

        def handler(_request: httpx.Request) -> httpx.Response:
            attempts["count"] += 1
            if attempts["count"] == 1:
                return json_response({"error": "busy"}, 503)
            return result_response([{"sys_id": "a"}])

        client = make_client(handler)

        assert client.get_records("incident") == [{"sys_id": "a"}]
        assert attempts["count"] == 2

    def test_retry_after_header_is_honoured(self, make_client: ClientFactory) -> None:
        delays: list[float] = []

        def handler(_request: httpx.Request) -> httpx.Response:
            return httpx.Response(429, json={"error": "slow down"}, headers={"Retry-After": "7"})

        client = make_client(handler, max_retries=1)
        client._sleep = delays.append

        with pytest.raises(ServiceNowRateLimitError):
            client.get_records("incident")

        assert delays == [7.0]

    def test_an_absurd_retry_after_is_capped(self, make_client: ClientFactory) -> None:
        delays: list[float] = []

        def handler(_request: httpx.Request) -> httpx.Response:
            return httpx.Response(503, json={}, headers={"Retry-After": "86400"})

        client = make_client(handler, max_retries=1)
        client._sleep = delays.append

        with pytest.raises(ServiceNowUnavailableError):
            client.get_records("incident")

        assert delays == [30.0]

    def test_backoff_grows_between_attempts(self, make_client: ClientFactory) -> None:
        delays: list[float] = []
        client = make_client(
            lambda _r: json_response({}, 503), max_retries=3, retry_backoff_seconds=0.5
        )
        client._sleep = delays.append

        with pytest.raises(ServiceNowUnavailableError):
            client.get_records("incident")

        assert delays == [0.5, 1.0, 2.0]


class TestNetworkFailures:
    def test_timeout_raises_a_typed_error_after_retries(self, make_client: ClientFactory) -> None:
        def handler(_request: httpx.Request) -> httpx.Response:
            raise httpx.ReadTimeout("timed out")

        client = make_client(handler, max_retries=1)

        with pytest.raises(ServiceNowTimeoutError):
            client.get_records("incident")

        assert client.transport.call_count == 2  # type: ignore[attr-defined]

    def test_connection_error_raises_a_typed_error(self, make_client: ClientFactory) -> None:
        def handler(_request: httpx.Request) -> httpx.Response:
            raise httpx.ConnectError("no route to host")

        client = make_client(handler, max_retries=0)

        with pytest.raises(ServiceNowConnectionError):
            client.get_records("incident")


class TestMalformedResponses:
    def test_non_json_body_raises_a_response_error(self, make_client: ClientFactory) -> None:
        client = make_client(lambda _r: httpx.Response(200, content=b"<html>login</html>"))

        with pytest.raises(ServiceNowResponseError):
            client.get_records("incident")

    def test_missing_result_key_raises_a_response_error(self, make_client: ClientFactory) -> None:
        client = make_client(lambda _r: json_response({"records": []}))

        with pytest.raises(ServiceNowResponseError):
            client.get_records("incident")

    def test_object_where_a_list_is_expected_raises(self, make_client: ClientFactory) -> None:
        client = make_client(lambda _r: result_response({"sys_id": "a"}))

        with pytest.raises(ServiceNowResponseError):
            client.get_records("incident")

    def test_list_where_an_object_is_expected_raises(self, make_client: ClientFactory) -> None:
        client = make_client(lambda _r: result_response([{"sys_id": "a"}]))

        with pytest.raises(ServiceNowResponseError):
            client.get_record("incident", "a1b2c3")


class TestSecrecy:
    def test_the_password_never_appears_in_an_error_message(
        self, status_client: ClientFactory
    ) -> None:
        client = status_client(401)

        with pytest.raises(ServiceNowAuthenticationError) as excinfo:
            client.get_records("incident")

        assert FAKE_PASSWORD not in str(excinfo.value)
        assert "Basic" not in str(excinfo.value)

    def test_error_messages_describe_the_request_safely(self, status_client: ClientFactory) -> None:
        client = status_client(401)

        with pytest.raises(ServiceNowAuthenticationError) as excinfo:
            client.get_records("problem")

        message = str(excinfo.value)
        assert "GET" in message and "/api/now/table/problem" in message and "401" in message

    def test_the_query_string_is_absent_from_error_messages(
        self, status_client: ClientFactory
    ) -> None:
        """sysparm_query can carry customer data; it must not reach diagnostics."""
        client = status_client(500)

        with pytest.raises(ServiceNowUnavailableError) as excinfo:
            client.get_records("incident", query="caller_id=SENSITIVE_CUSTOMER")

        assert "SENSITIVE_CUSTOMER" not in str(excinfo.value)

    def test_client_repr_exposes_only_the_host(self, make_client: ClientFactory) -> None:
        client = make_client(lambda _r: result_response([]))

        assert FAKE_PASSWORD not in repr(client)
        assert "cloudvision-demo.invalid" in repr(client)


class TestPagination:
    def test_iterates_across_pages_until_a_short_page(self, make_client: ClientFactory) -> None:
        pages = [
            [{"sys_id": "1"}, {"sys_id": "2"}],
            [{"sys_id": "3"}, {"sys_id": "4"}],
            [{"sys_id": "5"}],
        ]

        def handler(request: httpx.Request) -> httpx.Response:
            offset = int(request.url.params.get("sysparm_offset", 0))
            return result_response(pages[offset // 2])

        client = make_client(handler)

        assert [r["sys_id"] for r in client.iter_records("incident", page_size=2)] == [
            "1",
            "2",
            "3",
            "4",
            "5",
        ]

    def test_stops_on_an_empty_first_page(self, make_client: ClientFactory) -> None:
        client = make_client(lambda _r: result_response([]))

        assert list(client.iter_records("incident", page_size=2)) == []
        assert client.transport.call_count == 1  # type: ignore[attr-defined]

    def test_an_exactly_full_last_page_triggers_one_more_request(
        self, make_client: ClientFactory
    ) -> None:
        pages = {0: [{"sys_id": "1"}, {"sys_id": "2"}], 2: []}

        def handler(request: httpx.Request) -> httpx.Response:
            return result_response(pages[int(request.url.params.get("sysparm_offset", 0))])

        client = make_client(handler)

        assert len(list(client.iter_records("incident", page_size=2))) == 2
        assert client.transport.call_count == 2  # type: ignore[attr-defined]

    def test_max_records_stops_early(self, make_client: ClientFactory) -> None:
        client = make_client(lambda _r: result_response([{"sys_id": "1"}, {"sys_id": "2"}]))

        assert len(list(client.iter_records("incident", page_size=2, max_records=3))) == 3

    def test_offset_advances_by_page_size(self, make_client: ClientFactory) -> None:
        def handler(request: httpx.Request) -> httpx.Response:
            offset = int(request.url.params.get("sysparm_offset", 0))
            return result_response([{"sys_id": str(offset)}] if offset < 4 else [])

        client = make_client(handler)

        list(client.iter_records("incident", page_size=1))
        offsets = [
            r.url.params.get("sysparm_offset")
            for r in client.transport.requests  # type: ignore[attr-defined]
        ]
        assert offsets == [None, "1", "2", "3", "4"]

    def test_non_positive_page_size_is_rejected(self, make_client: ClientFactory) -> None:
        client = make_client(lambda _r: result_response([]))

        with pytest.raises(ValueError):
            list(client.iter_records("incident", page_size=0))
