"""Fixtures for ServiceNow adapter tests.

Every test runs against a mocked transport. The suite never requires a real
ServiceNow instance, and never needs credentials beyond obvious fakes.
"""

from __future__ import annotations

import json
from collections.abc import Callable, Iterator
from typing import Any

import httpx
import pytest

from app.services.servicenow.client import ServiceNowClient
from app.services.servicenow.config import ServiceNowConfig

FAKE_HOST = "cloudvision-demo.invalid"
FAKE_BASE_URL = f"https://{FAKE_HOST}"
FAKE_USERNAME = "not-a-real-servicenow-user"
FAKE_PASSWORD = "not-a-real-servicenow-password"


def make_config(**overrides: Any) -> ServiceNowConfig:
    values: dict[str, Any] = {
        "base_url": FAKE_BASE_URL,
        "username": FAKE_USERNAME,
        "password": FAKE_PASSWORD,
        "max_retries": 2,
        "retry_backoff_seconds": 0.0,
        "page_size": 2,
        "discovery_limit": 1,
    }
    values.update(overrides)
    return ServiceNowConfig(**values)


class RecordingTransport(httpx.MockTransport):
    """Mock transport that remembers every request it was asked to handle."""

    def __init__(self, handler: Callable[[httpx.Request], httpx.Response]) -> None:
        self.requests: list[httpx.Request] = []

        def recording_handler(request: httpx.Request) -> httpx.Response:
            self.requests.append(request)
            return handler(request)

        super().__init__(recording_handler)

    @property
    def methods(self) -> list[str]:
        return [request.method for request in self.requests]

    @property
    def call_count(self) -> int:
        return len(self.requests)


def json_response(payload: Any, status_code: int = 200) -> httpx.Response:
    return httpx.Response(
        status_code,
        content=json.dumps(payload).encode(),
        headers={"Content-Type": "application/json"},
    )


def result_response(result: Any, status_code: int = 200) -> httpx.Response:
    return json_response({"result": result}, status_code)


@pytest.fixture
def make_client() -> Iterator[Callable[..., ServiceNowClient]]:
    """Build a client wired to a caller-supplied response handler."""
    created: list[ServiceNowClient] = []

    def factory(
        handler: Callable[[httpx.Request], httpx.Response],
        **config_overrides: Any,
    ) -> ServiceNowClient:
        transport = RecordingTransport(handler)
        client = ServiceNowClient(
            make_config(**config_overrides),
            transport=transport,
            # Never actually sleep between retries in tests.
            sleep=lambda _seconds: None,
        )
        # Exposed so assertions can inspect what reached the transport.
        client.transport = transport  # type: ignore[attr-defined]
        created.append(client)
        return client

    yield factory

    for client in created:
        client.close()


@pytest.fixture
def status_client(make_client: Callable[..., ServiceNowClient]) -> Callable[..., ServiceNowClient]:
    """Client whose every response carries a fixed status code."""

    def factory(status_code: int, body: Any = None, **overrides: Any) -> ServiceNowClient:
        payload = body if body is not None else {"error": {"message": "denied"}}

        def handler(_request: httpx.Request) -> httpx.Response:
            return json_response(payload, status_code)

        return make_client(handler, **overrides)

    return factory
