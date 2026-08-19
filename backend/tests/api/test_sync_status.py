"""The synchronisation API surface.

These assert what the API *does not* offer as much as what it does. An
unauthenticated endpoint that starts a sync would let anyone who can reach
CloudVision drive request traffic at the ServiceNow instance, so its absence
is a property worth pinning down rather than a detail of the current build.
"""

from __future__ import annotations

from fastapi import FastAPI

SYNC_STATUS_PATH = "/api/sync/servicenow/status"


class TestReadOnlySurface:
    def test_the_status_endpoint_is_registered(self, app: FastAPI) -> None:
        assert SYNC_STATUS_PATH in app.openapi()["paths"]

    def test_it_is_reachable_only_by_get(self, app: FastAPI) -> None:
        assert set(app.openapi()["paths"][SYNC_STATUS_PATH]) == {"get"}

    def test_no_endpoint_can_trigger_a_synchronisation(self, app: FastAPI) -> None:
        """Sync is started by the scheduler process or by hand, never over HTTP."""
        paths = app.openapi()["paths"]
        sync_methods = {
            (path, method)
            for path, operations in paths.items()
            if path.startswith("/api/sync")
            for method in operations
        }
        assert all(method == "get" for _path, method in sync_methods)

    def test_the_whole_api_is_still_read_only(self, app: FastAPI) -> None:
        methods = {
            method for operations in app.openapi()["paths"].values() for method in operations
        }
        assert methods == {"get"}

    def test_a_write_to_the_status_path_is_rejected(self, healthy_client) -> None:
        assert healthy_client.post(SYNC_STATUS_PATH).status_code == 405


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
