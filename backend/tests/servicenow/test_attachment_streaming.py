"""A file's size limit is enforced on the bytes that actually arrive.

The metadata's ``size_bytes`` and the response's ``Content-Length`` are claims; the
limit is on what is received. These tests serve a body in chunks through a transport
that counts how many were pulled, so "abandoned the moment it crossed the limit" is
observed - an oversized file is never read to its end - and not assumed.
"""

from __future__ import annotations

from collections.abc import Iterator

import httpx
import pytest

from app.services.servicenow.client import ServiceNowClient
from app.services.servicenow.config import ServiceNowConfig
from app.services.servicenow.exceptions import (
    ServiceNowNotFoundError,
    ServiceNowResponseTooLargeError,
)

ATTACHMENT = "a" * 32
CHUNK = 1024


class Served:
    def __init__(self, total: int, *, declared: int | None = None, status: int = 200) -> None:
        self.total = total
        self.declared = declared
        self.status = status
        self.pulled = 0
        self.requests: list[httpx.Request] = []

    def _body(self) -> Iterator[bytes]:
        sent = 0
        while sent < self.total:
            size = min(CHUNK, self.total - sent)
            sent += size
            self.pulled += size
            yield b"x" * size

    def handle(self, request: httpx.Request) -> httpx.Response:
        assert request.method == "GET"
        self.requests.append(request)
        if self.status != 200:
            return httpx.Response(self.status, json={"error": {"message": "no"}})
        headers = {"Content-Type": "application/pdf"}
        if self.declared is not None:
            headers["Content-Length"] = str(self.declared)
        return httpx.Response(200, headers=headers, content=self._body())

    def client(self) -> ServiceNowClient:
        config = ServiceNowConfig(
            base_url="https://fake.service-now.test",
            username="reader",
            password="secret",
            max_retries=0,
        )
        return ServiceNowClient(config, transport=httpx.MockTransport(self.handle))


def test_a_file_within_the_limit_comes_back_whole() -> None:
    served = Served(5 * CHUNK)

    with served.client() as client:
        body, content_type = client.get_attachment_file(ATTACHMENT, max_bytes=10 * CHUNK)

    assert len(body) == 5 * CHUNK and content_type == "application/pdf"


def test_a_file_of_exactly_the_limit_is_allowed() -> None:
    served = Served(4 * CHUNK)

    with served.client() as client:
        body, _ = client.get_attachment_file(ATTACHMENT, max_bytes=4 * CHUNK)

    assert len(body) == 4 * CHUNK


def test_a_body_larger_than_the_metadata_said_is_abandoned_when_it_crosses_the_limit() -> None:
    # The record claimed 1 KB; the body is a gigabyte-ish stream. The limit is 4 KB.
    served = Served(10_000 * CHUNK)

    with served.client() as client, pytest.raises(ServiceNowResponseTooLargeError):
        client.get_attachment_file(ATTACHMENT, max_bytes=4 * CHUNK)

    # Abandoned within a few chunks of the limit - not read to the end.
    assert served.pulled <= 6 * CHUNK
    assert served.pulled < 10_000 * CHUNK


def test_a_declared_length_over_the_limit_is_refused_before_any_byte_is_read() -> None:
    served = Served(10 * CHUNK, declared=10 * CHUNK)

    with served.client() as client, pytest.raises(ServiceNowResponseTooLargeError):
        client.get_attachment_file(ATTACHMENT, max_bytes=4 * CHUNK)

    assert served.pulled == 0


def test_a_header_that_understates_the_length_does_not_get_a_big_file_through() -> None:
    served = Served(100 * CHUNK, declared=CHUNK)  # claims 1 KB, sends 100 KB

    with served.client() as client:
        try:
            client.get_attachment_file(ATTACHMENT, max_bytes=4 * CHUNK)
        except ServiceNowResponseTooLargeError:
            pass
        except httpx.HTTPError:  # a real transport also refuses a body longer than declared
            pass
        else:  # pragma: no cover
            pytest.fail("the oversized body was returned")

    assert served.pulled < 100 * CHUNK


def test_the_instances_refusals_keep_their_names_when_streaming() -> None:
    served = Served(0, status=404)

    with served.client() as client, pytest.raises(ServiceNowNotFoundError):
        client.get_attachment_file(ATTACHMENT, max_bytes=4 * CHUNK)


def test_without_a_limit_nothing_changes() -> None:
    served = Served(3 * CHUNK)

    with served.client() as client:
        body, _ = client.get_attachment_file(ATTACHMENT)

    assert len(body) == 3 * CHUNK
