"""Access logging: correlation, and the absence of bodies and headers."""

from __future__ import annotations

import logging
from typing import Any

from fastapi.testclient import TestClient

from app.core.middleware import REQUEST_ID_HEADER


def test_completion_log_carries_the_request_id(healthy_client: TestClient, caplog: Any) -> None:
    with caplog.at_level(logging.INFO, logger="app.core.middleware"):
        healthy_client.get("/api/health", headers={REQUEST_ID_HEADER: "trace-log-1"})

    completed = [r for r in caplog.records if r.getMessage() == "request_completed"]
    assert completed, "the middleware must log request completion"
    record = completed[-1]
    assert record.request_id == "trace-log-1"  # type: ignore[attr-defined]
    assert record.http_status == 200  # type: ignore[attr-defined]
    assert record.http_path == "/api/health"  # type: ignore[attr-defined]


def test_request_headers_and_bodies_are_not_logged(healthy_client: TestClient, caplog: Any) -> None:
    with caplog.at_level(logging.INFO):
        healthy_client.get(
            "/api/health",
            headers={
                "Authorization": "Bearer not-a-real-bearer-token",
                "Cookie": "session=not-a-real-session-id",
            },
        )

    text = caplog.text
    assert "not-a-real-bearer-token" not in text
    assert "not-a-real-session-id" not in text
