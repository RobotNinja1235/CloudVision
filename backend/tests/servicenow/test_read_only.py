"""The read-only guarantee.

These are the most important tests in the phase: CloudVision must be unable to
create, update or delete a ServiceNow record, and a write attempt must fail
before any byte reaches the network.
"""

from __future__ import annotations

import inspect
from collections.abc import Callable

import httpx
import pytest

from app.services.servicenow import ServiceNowClient
from app.services.servicenow.client import ReadOnlyTransport, build_http_client
from app.services.servicenow.exceptions import ServiceNowReadOnlyViolation

from .conftest import RecordingTransport, make_config, result_response

WRITE_METHODS = ["POST", "PUT", "PATCH", "DELETE", "OPTIONS", "HEAD"]

FORBIDDEN_NAME_FRAGMENTS = (
    "create",
    "update",
    "delete",
    "insert",
    "post",
    "put",
    "patch",
    "write",
    "save",
    "modify",
    "remove",
)


def public_methods(cls: type) -> list[str]:
    return [name for name, _ in inspect.getmembers(cls, callable) if not name.startswith("_")]


class TestPublicSurface:
    def test_client_exposes_no_write_style_method(self) -> None:
        offending = [
            name
            for name in public_methods(ServiceNowClient)
            if any(fragment in name.lower() for fragment in FORBIDDEN_NAME_FRAGMENTS)
        ]

        assert offending == [], f"ServiceNowClient must expose no write methods, found {offending}"

    def test_client_has_no_generic_request_method(self) -> None:
        """A `request(method, ...)` helper would make writes one argument away."""
        for name in ("request", "_request", "send", "call"):
            assert not hasattr(ServiceNowClient, name), (
                f"ServiceNowClient.{name} would allow an arbitrary HTTP method"
            )

    def test_expected_read_operations_exist(self) -> None:
        for name in (
            "get_records",
            "get_record",
            "table_exists",
            "get_table_sample",
            "get_dictionary_entries",
            "iter_records",
        ):
            assert callable(getattr(ServiceNowClient, name))

    def test_package_exports_no_write_helper(self) -> None:
        import app.services.servicenow as package

        offending = [
            name
            for name in package.__all__
            if any(fragment in name.lower() for fragment in FORBIDDEN_NAME_FRAGMENTS)
        ]

        assert offending == []


class TestTransportEnforcement:
    @pytest.mark.parametrize("method", WRITE_METHODS)
    def test_non_get_is_refused_before_any_network_io(self, method: str) -> None:
        inner = RecordingTransport(lambda _request: result_response([]))
        http = build_http_client(make_config(), transport=inner)

        with pytest.raises(ServiceNowReadOnlyViolation):
            http.request(method, "/api/now/table/incident")

        assert inner.call_count == 0, "a write must never reach the underlying transport"

    @pytest.mark.parametrize("method", ["post", "put", "patch", "delete"])
    def test_httpx_write_shortcuts_are_also_blocked(self, method: str) -> None:
        """Even reaching past the adapter to the raw client cannot write."""
        inner = RecordingTransport(lambda _request: result_response([]))
        http = build_http_client(make_config(), transport=inner)

        with pytest.raises(ServiceNowReadOnlyViolation):
            getattr(http, method)("/api/now/table/incident")

        assert inner.call_count == 0

    def test_get_passes_through(self) -> None:
        inner = RecordingTransport(lambda _request: result_response([{"sys_id": "abc"}]))
        http = build_http_client(make_config(), transport=inner)

        response = http.get("/api/now/table/incident")

        assert response.status_code == 200
        assert inner.methods == ["GET"]

    def test_violation_message_names_the_method_without_leaking_the_url(self) -> None:
        inner = RecordingTransport(lambda _request: result_response([]))
        http = build_http_client(make_config(), transport=inner)

        with pytest.raises(ServiceNowReadOnlyViolation) as excinfo:
            http.post("/api/now/table/incident")

        message = str(excinfo.value)
        assert "POST" in message
        assert "not-a-real-servicenow-password" not in message


class TestClientOnlyIssuesGetRequests:
    def test_every_read_operation_uses_get(
        self, make_client: Callable[..., ServiceNowClient]
    ) -> None:
        def handler(request: httpx.Request) -> httpx.Response:
            if "/sys_dictionary" in str(request.url) or "/sys_choice" in str(request.url):
                return result_response([])
            if request.url.path.count("/") > 4:
                return result_response({"sys_id": "abc"})
            return result_response([{"sys_id": "abc", "number": "X1"}])

        client = make_client(handler)

        client.get_records("incident")
        client.get_record("incident", "abc123")
        client.table_exists("incident")
        client.get_table_sample("incident")
        client.get_dictionary_entries("incident")
        client.get_choice_entries("incident", "state")
        list(client.iter_records("incident", page_size=2, max_records=1))

        methods = set(client.transport.methods)  # type: ignore[attr-defined]
        assert methods == {"GET"}

    def test_transport_is_always_wrapped(self) -> None:
        http = build_http_client(make_config())
        try:
            assert isinstance(http._transport, ReadOnlyTransport)
        finally:
            http.close()
