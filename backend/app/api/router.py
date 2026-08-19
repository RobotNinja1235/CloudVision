"""Aggregate API router.

Later phases register their routers here, for example ``/sync``, ``/changes``,
``/incidents``, ``/requests``, ``/problems``, ``/dci``, ``/teams``,
``/big-project`` and ``/ai``. Only implemented routes are registered.
"""

from __future__ import annotations

from fastapi import APIRouter

from app.api.routes import health

api_router = APIRouter()
api_router.include_router(health.router, tags=["health"])

__all__ = ["api_router"]
