"""Builders for DCI tests.

Site and line names are deliberately *not* the demo's. Nothing in production
code may know a site name, so the tests use names the source could plausibly
send and the code has never seen - including Hebrew, spaces and punctuation.
"""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any

from app.services.dci.config import DciSourceConfig
from app.services.dci.source import SourceInventory

#: Not shaped like a real Grafana token, so no secret scanner mistakes it for one.
TOKEN = "cv-test-grafana-token-must-never-appear"

NORTH = "north hub"
SOUTH = "דרום-1"
EAST = "EAST.DC"
WEST = "west/2"
SITES = (NORTH, SOUTH, EAST, WEST)

FIELDS = {"site": "dc", "peer": "peer", "line": "line", "type": "type", "status": "status"}

T0 = datetime(2026, 9, 29, 9, 0, tzinfo=UTC)


def make_config(**overrides: Any) -> DciSourceConfig:
    values: dict[str, Any] = {
        "base_url": "https://grafana.example.test",
        "token": TOKEN,
        "dashboard_uid": "dci-dash",
        "panel_ids": (7,),
        "fields": dict(FIELDS),
        "family_values": {"data": "DATA", "oob": "OOB"},
        "status_values": {"up": "UP", "down": "DOWN"},
        "site_variable": None,
        "expected_site_count": 4,
        "freshness_seconds": 900,
        "absence_grace_runs": 3,
        "timeout_seconds": 5.0,
    }
    values.update(overrides)
    return DciSourceConfig(**values)


def row(
    site: str, peer: str, line: str, family: str = "data", status: str = "up", **extra: Any
) -> dict[str, Any]:
    return {"dc": site, "peer": peer, "line": line, "type": family, "status": status, **extra}


def both_ways(
    site: str, peer: str, line: str, family: str = "data", status: str = "up"
) -> list[dict[str, Any]]:
    """The way the demo reports a circuit: once from each end."""
    return [row(site, peer, line, family, status), row(peer, site, line, family, status)]


def inventory(
    rows: list[dict[str, Any]],
    *,
    site_values: tuple[str, ...] = (),
    queried_at: datetime = T0,
    field_names: set[str] | None = None,
) -> SourceInventory:
    names = field_names if field_names is not None else set(FIELDS.values())
    if field_names is None:
        for item in rows:
            names.update(item)
    return SourceInventory(
        rows=tuple(rows),
        site_values=site_values,
        field_names=frozenset(names),
        queried_at=queried_at,
        panel_ids=(7,),
        dashboard_version=3,
    )


def sparse_rows(*, down: set[str] | None = None) -> list[dict[str, Any]]:
    """Four sites, three connected pairs - three of the six possible are absent.

    north<->south  two DATA + one OOB
    north<->east   one DATA only
    south<->west   one OOB only
    """
    down = down or set()

    def status(line: str) -> str:
        return "down" if line in down else "up"

    rows: list[dict[str, Any]] = []
    rows += both_ways(NORTH, SOUTH, "D-1", "data", status("D-1"))
    rows += both_ways(NORTH, SOUTH, "D-2", "data", status("D-2"))
    rows += both_ways(NORTH, SOUTH, "O-1", "OOB", status("O-1"))
    rows += both_ways(NORTH, EAST, "D-3", "data", status("D-3"))
    rows += both_ways(SOUTH, WEST, "O-2", "OOB", status("O-2"))
    return rows
