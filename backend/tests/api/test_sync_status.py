"""The synchronisation API surface.

These assert what the API *does not* offer as much as what it does. An
unauthenticated endpoint that starts a sync would let anyone who can reach
CloudVision drive request traffic at the ServiceNow instance, so its absence
is a property worth pinning down rather than a detail of the current build.

The invariant guarded here is deliberately scoped to the ServiceNow
integration, not to the API as a whole. CloudVision owns local data - teams,
organisation structure, the coordination calendar - that later phases will
legitimately expose write endpoints for. A blanket "no write routes anywhere"
assertion would fail on that entirely correct work, and the pressure would be
to delete the test rather than to fix a real problem.
"""

from __future__ import annotations

from fastapi import APIRouter, FastAPI

from app.api.routes import sync as sync_routes

SYNC_STATUS_PATH = "/api/sync/servicenow/status"

WRITE_METHODS = {"post", "put", "patch", "delete"}

#: Any path segment that implies the ServiceNow integration. A future
#: `/api/servicenow/refresh` or `/api/admin/sync/trigger` is caught by this
#: even though neither exists today.
SERVICENOW_MARKERS = ("sync", "servicenow")


def servicenow_paths(app: FastAPI) -> dict[str, dict]:
    return {
        path: operations
        for path, operations in app.openapi()["paths"].items()
        if any(marker in path.lower() for marker in SERVICENOW_MARKERS)
    }


class TestReadOnlySurface:
    def test_the_status_endpoint_is_registered(self, app: FastAPI) -> None:
        assert SYNC_STATUS_PATH in app.openapi()["paths"]

    def test_it_is_reachable_only_by_get(self, app: FastAPI) -> None:
        assert set(app.openapi()["paths"][SYNC_STATUS_PATH]) == {"get"}

    def test_no_endpoint_can_trigger_a_synchronisation(self, app: FastAPI) -> None:
        """Sync is started by the scheduler process or by hand, never over HTTP.

        Scoped by path marker rather than by the `/api/sync` prefix, so a
        future `/api/servicenow/refresh` cannot slip past by being mounted
        somewhere else.
        """
        offenders = {
            (path, method)
            for path, operations in servicenow_paths(app).items()
            for method in operations
            if method in WRITE_METHODS
        }
        assert offenders == set()

    def test_the_sync_router_itself_declares_no_write_route(self) -> None:
        # Checked on the router rather than the assembled app, so the
        # guarantee holds however the router is later mounted.
        declared = {
            method.lower()
            for route in sync_routes.router.routes
            for method in getattr(route, "methods", set())
        }
        assert declared & WRITE_METHODS == set()

    def test_a_write_to_the_status_path_is_rejected(self, healthy_client) -> None:
        assert healthy_client.post(SYNC_STATUS_PATH).status_code == 405

    def test_local_write_endpoints_elsewhere_do_not_violate_the_invariant(
        self, app: FastAPI
    ) -> None:
        """CloudVision-local writes are allowed; ServiceNow writes are not.

        Later phases add editable local data - teams, organisation structure,
        the calendar. This pins the boundary down by mounting exactly such a
        route and showing the ServiceNow invariant still holds, so nobody has
        to weaken the test to ship legitimate work.
        """
        local = APIRouter()

        @local.post("/teams")
        def create_team() -> dict[str, str]:  # pragma: no cover - never called
            return {}

        app.include_router(local, prefix="/api")
        app.openapi_schema = None  # force the document to be rebuilt

        document = app.openapi()
        assert "post" in document["paths"]["/api/teams"]

        offenders = {
            (path, method)
            for path, operations in servicenow_paths(app).items()
            for method in operations
            if method in WRITE_METHODS
        }
        assert offenders == set()


class TestResponseContract:
    def test_the_schema_exposes_no_deployment_internals(self, app: FastAPI) -> None:
        """No host, no credentials, no ServiceNow query strings.

        A query carries record identifiers, so echoing it back would leak
        customer data to anyone who can reach the endpoint.
        """
        schema = app.openapi()["components"]["schemas"]["ServiceNowSyncStatusResponse"]
        forbidden = {"host", "instance", "url", "username", "password", "token", "query"}
        assert not forbidden & set(schema["properties"])

    def test_per_table_state_is_reported(self, app: FastAPI) -> None:
        schema = app.openapi()["components"]["schemas"]["TableSyncStatusResponse"]
        assert {
            "dataset",
            "source_table",
            "last_successful_watermark",
            "lag_seconds",
            "freshness",
            "last_run",
        } <= set(schema["properties"])

    def test_freshness_is_a_closed_set(self, app: FastAPI) -> None:
        schema = app.openapi()["components"]["schemas"]["TableSyncStatusResponse"]
        assert set(schema["properties"]["freshness"]["enum"]) == {
            "fresh",
            "delayed",
            "stale",
            "never_synced",
        }
