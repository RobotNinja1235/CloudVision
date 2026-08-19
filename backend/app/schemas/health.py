"""Response schema for the health endpoint."""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, Field

HealthStatus = Literal["ok", "unhealthy"]
DatabaseStatus = Literal["ok", "unavailable"]


class HealthResponse(BaseModel):
    """Machine-readable service health.

    Deliberately narrow: no host names, versions of third-party components,
    connection strings or other deployment internals are exposed.
    """

    status: HealthStatus = Field(description="Overall service health")
    service: str = Field(description="Logical service name")
    database: DatabaseStatus = Field(description="PostgreSQL reachability")
    environment: str = Field(description="Configured application environment")
    version: str = Field(description="CloudVision application version")


__all__ = ["DatabaseStatus", "HealthResponse", "HealthStatus"]
