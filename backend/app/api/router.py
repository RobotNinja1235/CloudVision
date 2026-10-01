"""Aggregate API router.

Later phases register their routers here, for example ``/sync``, ``/changes``,
``/incidents``, ``/requests``, ``/problems``, ``/dci``, ``/teams``,
``/big-project`` and ``/ai``. Only implemented routes are registered.
"""

from __future__ import annotations

from fastapi import APIRouter

from app.api.routes import (
    activity_coordination,
    analytics,
    assistant,
    big_project,
    company_knowledge,
    dci,
    health,
    incident_analytics,
    knowledge_sources,
    problem_analytics,
    request_analytics,
    sync,
    ui_config,
)

api_router = APIRouter()
api_router.include_router(health.router, tags=["health"])
api_router.include_router(ui_config.router, tags=["ui"])
api_router.include_router(sync.router, tags=["sync"])
api_router.include_router(analytics.router, tags=["analytics"])
api_router.include_router(incident_analytics.router, tags=["analytics"])
api_router.include_router(request_analytics.router, tags=["analytics"])
api_router.include_router(problem_analytics.router, tags=["analytics"])
api_router.include_router(big_project.router, tags=["big-project"])
api_router.include_router(activity_coordination.router, tags=["activity-coordination"])
api_router.include_router(dci.router, tags=["dci"])
api_router.include_router(assistant.router, tags=["ai"])
api_router.include_router(knowledge_sources.router, tags=["sources"])
api_router.include_router(company_knowledge.router, tags=["knowledge"])

__all__ = ["api_router"]
