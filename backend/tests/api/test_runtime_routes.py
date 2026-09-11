"""Every dashboard's routes, from a freshly constructed application.

This exists because of a real outage with no code defect in it. The Problem
dashboard returned 404 on every panel while its tests were green: the running
uvicorn process predated the routes and had them nowhere in memory. Source
inspection could not see that, and neither could a test that imported the
router module directly - both were reading files the server was not.

So these build the application the way the server builds it and ask the
finished OpenAPI document what it serves. That cannot prove a stale process was
restarted - only operational verification does - but it does catch the
regression class that looks identical from the browser: a router that was
written and never registered.

Deliberately cheap and deliberately not parametrised over a hand-written list
of every route in the product. It names the one endpoint per dashboard that the
page cannot load without, which is what makes a failure here legible.
"""

from __future__ import annotations

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.core.config import Settings
from app.main import create_app

#: One endpoint per dashboard: if this answers, the router behind it is
#: mounted. The Problem entry is the one that was missing in production.
LOAD_BEARING = (
    "/api/analytics/changes/summary",
    "/api/analytics/incidents/summary",
    "/api/analytics/requests/summary",
    "/api/analytics/problems/summary",
)

#: The whole Phase 16 surface, named rather than counted. A count would pass
#: while serving four of the wrong nine.
PROBLEM_ROUTES = (
    "/api/analytics/problems/summary",
    "/api/analytics/problems/trend",
    "/api/analytics/problems/by-state",
    "/api/analytics/problems/by-team",
    "/api/analytics/problems/by-service",
    "/api/analytics/problems/resolution/longest",
    "/api/analytics/problems/records",
    "/api/analytics/problems/open/longest",
    "/api/analytics/problems/{sys_id}",
)


@pytest.fixture
def constructed(settings: Settings) -> FastAPI:
    """A fresh application, built the way `app.main:app` is built.

    Not the session-wide `app` fixture: the point is that construction itself
    registers these, so this builds one of its own.
    """
    return create_app(settings)


class TestTheApplicationServesEveryDashboard:
    @pytest.mark.parametrize("path", LOAD_BEARING)
    def test_each_dashboard_has_its_entry_endpoint(self, constructed: FastAPI, path: str) -> None:
        assert path in constructed.openapi()["paths"]

    @pytest.mark.parametrize("path", PROBLEM_ROUTES)
    def test_the_whole_problem_surface_is_registered(self, constructed: FastAPI, path: str) -> None:
        assert path in constructed.openapi()["paths"]

    def test_the_problem_router_is_reachable_over_http(self, constructed: FastAPI) -> None:
        """Not merely present in the schema - routed.

        A path can appear in OpenAPI and still 404 if it was mounted under a
        different prefix than the one documented. Asking the application
        directly removes that gap. Any answer other than 404 proves the route
        exists; this client has no database, so the handler itself is expected
        to fail past routing.
        """
        with TestClient(constructed, raise_server_exceptions=False) as client:
            response = client.get(
                "/api/analytics/problems/summary",
                params={
                    "from": "2026-08-01T00:00:00+03:00",
                    "to": "2026-09-01T00:00:00+03:00",
                    "timezone": "Asia/Jerusalem",
                },
            )
        assert response.status_code != 404, "the Problem summary route is not mounted"
