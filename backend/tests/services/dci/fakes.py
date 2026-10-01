"""An in-memory Grafana for the DCI tests: the two calls, and nothing else."""

from __future__ import annotations

import json
from collections.abc import Callable
from typing import Any

import httpx

from app.services.dci.grafana import GrafanaClient
from app.services.dci.source import SourceInventory, read_inventory
from tests.services.dci.builders import make_config

DASHBOARD_UID = "dci-dash"

ROWS = {
    "dc": ["a", "b"],
    "peer": ["b", "a"],
    "line": ["L1", "L1"],
    "type": ["data", "data"],
    "status": ["up", "up"],
}


def frame(columns: dict[str, list[Any]]) -> dict[str, Any]:
    return {
        "schema": {"fields": [{"name": name, "type": "string"} for name in columns]},
        "data": {"values": list(columns.values())},
    }


def dashboard(
    *,
    panels: list[dict[str, Any]] | None = None,
    templating: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    return {
        "dashboard": {
            "uid": DASHBOARD_UID,
            "version": 9,
            "panels": panels
            if panels is not None
            else [
                {
                    "id": 7,
                    "type": "table",
                    "datasource": {"type": "some-plugin", "uid": "ds-1"},
                    "targets": [{"refId": "A", "source": "inline"}],
                }
            ],
            "templating": {"list": templating or []},
        }
    }


def answering(*frames: Any, ref: str = "A") -> Callable[[dict[str, Any]], httpx.Response]:
    """A query handler that answers `ref` with exactly these frames."""
    return lambda body: httpx.Response(200, json={"results": {ref: {"frames": list(frames)}}})


class FakeGrafana:
    """Routes by method and path; records every request it saw."""

    def __init__(
        self,
        *,
        dashboard_body: dict[str, Any] | None = None,
        query: Callable[[dict[str, Any]], httpx.Response] | None = None,
        dashboard_status: int = 200,
    ) -> None:
        self.requests: list[httpx.Request] = []
        self._dashboard = dashboard_body or dashboard()
        self._dashboard_status = dashboard_status
        self._query = query or (
            lambda body: httpx.Response(
                200,
                json={"results": {q["refId"]: {"frames": [frame(ROWS)]} for q in body["queries"]}},
            )
        )

    def handler(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        if request.method == "GET" and request.url.path == f"/api/dashboards/uid/{DASHBOARD_UID}":
            return httpx.Response(self._dashboard_status, json=self._dashboard)
        if request.method == "POST" and request.url.path == "/api/ds/query":
            return self._query(json.loads(request.content))
        return httpx.Response(404, json={"message": "not found"})

    def client(self, **kwargs: Any) -> GrafanaClient:
        return GrafanaClient(
            make_config(**kwargs),
            transport=httpx.MockTransport(self.handler),
            sleep=lambda _: None,
        )


def read(fake: FakeGrafana, **config: Any) -> SourceInventory:
    """One real `read_inventory` against the fake."""
    with fake.client(**config) as client:
        return read_inventory(client, make_config(**config))
