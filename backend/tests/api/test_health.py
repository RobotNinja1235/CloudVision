"""Health endpoint contract, including the degraded-database path."""

from __future__ import annotations

from fastapi.testclient import TestClient

from app.core.middleware import REQUEST_ID_HEADER

HEALTH_URL = "/api/health"


def test_health_returns_ok_when_database_is_reachable(healthy_client: TestClient) -> None:
    response = healthy_client.get(HEALTH_URL)

    assert response.status_code == 200
    assert response.json() == {
        "status": "ok",
        "service": "cloudvision-api",
        "database": "ok",
        "environment": "test",
        "version": "0.2.1",
    }


def test_health_returns_503_when_database_is_unreachable(degraded_client: TestClient) -> None:
    response = degraded_client.get(HEALTH_URL)

    assert response.status_code == 503
    body = response.json()
    assert body["status"] == "unhealthy"
    assert body["database"] == "unavailable"
    assert body["service"] == "cloudvision-api"


def test_degraded_health_response_leaks_no_connection_details(
    degraded_client: TestClient,
) -> None:
    body = degraded_client.get(HEALTH_URL).text.lower()

    for leaked in ("postgresql", "psycopg", "password", "traceback", "5432", "fake-user"):
        assert leaked not in body


def test_health_response_carries_a_request_id(healthy_client: TestClient) -> None:
    response = healthy_client.get(HEALTH_URL)

    assert response.headers[REQUEST_ID_HEADER]


def test_supplied_request_id_is_reused(healthy_client: TestClient) -> None:
    response = healthy_client.get(HEALTH_URL, headers={REQUEST_ID_HEADER: "trace-abc-123"})

    assert response.headers[REQUEST_ID_HEADER] == "trace-abc-123"


def test_unknown_route_returns_json_404(healthy_client: TestClient) -> None:
    response = healthy_client.get("/api/does-not-exist")

    assert response.status_code == 404
    assert response.headers["content-type"].startswith("application/json")
