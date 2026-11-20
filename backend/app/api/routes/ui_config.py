"""Runtime configuration for the web UI.

One GET, one field, no database and no network. The frontend calls it once on
load to learn the application timezone, which is the value dashboard presets
are computed against.

It reads only from the already-validated `Settings` object and constructs the
response field by field. The full settings object is never serialised here -
see :mod:`app.schemas.ui_config` for why an allow-list rather than an exclusion
list is the only safe direction.
"""

from __future__ import annotations

from fastapi import APIRouter, status

from app.api.deps import SettingsDep
from app.schemas.ui_config import UiConfigResponse

router = APIRouter()


@router.get(
    "/ui-config",
    response_model=UiConfigResponse,
    status_code=status.HTTP_200_OK,
    summary="Non-secret configuration the web UI needs",
)
def read_ui_config(settings: SettingsDep) -> UiConfigResponse:
    """Return the allow-listed UI configuration.

    No database session is taken. This answers from configuration already in
    memory, so it stays available when PostgreSQL is not - the shell should
    still render its dates correctly while the health endpoint reports a
    degraded database.
    """
    return UiConfigResponse(
        timezone=settings.app_timezone,
        servicenow_base_url=settings.servicenow_public_base_url,
        grafana_dashboard_url=settings.grafana_dashboard_url,
        sights_url=settings.sights_link,
    )


__all__ = ["router"]
