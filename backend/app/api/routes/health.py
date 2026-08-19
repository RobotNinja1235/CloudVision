"""Service health endpoint.

Phase 01 checks the application itself and PostgreSQL only. ServiceNow,
Grafana, WhatsApp exports and the local LLM are not probed here.
"""

from __future__ import annotations

from fastapi import APIRouter, Response, status

from app.api.deps import DatabaseStatusDep, SettingsDep
from app.schemas.health import HealthResponse

router = APIRouter()


@router.get(
    "/health",
    response_model=HealthResponse,
    summary="Service and database health",
    responses={
        status.HTTP_200_OK: {"description": "Service and database are healthy"},
        status.HTTP_503_SERVICE_UNAVAILABLE: {
            "model": HealthResponse,
            "description": "The database is unreachable",
        },
    },
)
def read_health(
    database_status: DatabaseStatusDep,
    settings: SettingsDep,
    response: Response,
) -> HealthResponse:
    """Return service health, backed by a real ``SELECT 1`` against PostgreSQL."""
    healthy = database_status == "ok"
    if not healthy:
        response.status_code = status.HTTP_503_SERVICE_UNAVAILABLE

    return HealthResponse(
        status="ok" if healthy else "unhealthy",
        service=settings.service_name,
        database=database_status,
        environment=settings.app_env,
        version=settings.app_version,
    )


__all__ = ["router"]
