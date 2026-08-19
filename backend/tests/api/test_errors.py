"""Unexpected failures must stay opaque to API clients."""

from __future__ import annotations

from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.api.deps import get_database_status
from app.core.errors import INTERNAL_ERROR_DETAIL
from app.core.middleware import REQUEST_ID_HEADER

LEAKY_MESSAGE = (
    "connection failed: postgresql+psycopg://cloudvision:super-secret-password"
    "@db.internal:5432/cloudvision"
)


def test_unhandled_error_returns_generic_payload_without_secrets(app: FastAPI) -> None:
    def boom() -> str:
        raise RuntimeError(LEAKY_MESSAGE)

    app.dependency_overrides[get_database_status] = boom
    try:
        with TestClient(app, raise_server_exceptions=False) as client:
            response = client.get("/api/health")
    finally:
        app.dependency_overrides.clear()

    assert response.status_code == 500
    body = response.json()
    assert body["detail"] == INTERNAL_ERROR_DETAIL
    assert body["request_id"]

    raw = response.text
    assert "super-secret-password" not in raw
    assert "postgresql+psycopg" not in raw
    assert "Traceback" not in raw
    assert "RuntimeError" not in raw


def test_error_response_still_carries_the_request_id_header(app: FastAPI) -> None:
    def boom() -> str:
        raise RuntimeError(LEAKY_MESSAGE)

    app.dependency_overrides[get_database_status] = boom
    try:
        with TestClient(app, raise_server_exceptions=False) as client:
            response = client.get("/api/health", headers={REQUEST_ID_HEADER: "trace-xyz"})
    finally:
        app.dependency_overrides.clear()

    assert response.headers[REQUEST_ID_HEADER] == "trace-xyz"
    assert response.json()["request_id"] == "trace-xyz"
