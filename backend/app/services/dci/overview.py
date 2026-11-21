"""What the "Grafana" category of the sources window shows, read from the database.

One read, and it contacts nothing: what was asked of Grafana and what Grafana answered was kept as
it happened (:mod:`app.services.dci.captures`), so the window answers when Grafana does not - which
is the moment somebody opens it to ask what, exactly, Grafana said.

Four things are put together:

* what the deployment is told (the address, the dashboard, the panels, the field mapping) - names,
  never a credential;
* what the DCI sync last did, and what CloudVision kept of it (sites and lines);
* every request that left for Grafana, with a summary of its answer;
* what follows from the two: which of the fields the source needs were found in what Grafana
  returned, which configured panels are on the dashboard, and every field name Grafana returned -
  the list from which a mapping for a Grafana that answers differently is made.
"""

from __future__ import annotations

import json
from datetime import UTC, datetime, timedelta
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.core.config import Settings
from app.models.dci import (
    GRAFANA_PHASE_INSPECTION,
    GRAFANA_PHASE_SYNC,
    DciLink,
    DciObservation,
    DciSite,
    GrafanaLastRequest,
)
from app.models.sync import SyncRun
from app.services.dci import contract
from app.services.dci.captures import ERROR_NOT_ASKED, PANEL_PREFIX, PURPOSE_DASHBOARD
from app.services.dci.config import (
    REQUIRED_ROLES,
    DciConfigurationError,
    DciSourceConfig,
    GrafanaAccess,
    parse_pairs,
)
from app.services.dci.ingest import RUN_TYPE

#: A run's error text is already redacted; bounded here so one long message cannot fill the answer.
MAX_RUN_ERROR = 400

STATE_NOT_CONFIGURED = "not_configured"
STATE_INSPECT_ONLY = "inspect_only"
STATE_CONFIGURED = "configured"


def _loads(text: str | None) -> dict[str, Any]:
    try:
        found = json.loads(text) if text else {}
    except ValueError:
        return {}
    return found if isinstance(found, dict) else {}


def _panel_ids(raw: str) -> list[int]:
    return [int(part) for part in raw.split(",") if part.strip().isdigit()]


def _fields(settings: Settings) -> dict[str, str]:
    try:
        return parse_pairs(settings.grafana_dci_fields, setting="GRAFANA_DCI_FIELDS")
    except DciConfigurationError:
        return {}


def _config(settings: Settings) -> tuple[dict[str, Any], GrafanaAccess | None]:
    access: GrafanaAccess | None = None
    try:
        access = GrafanaAccess.from_settings(settings)
    except DciConfigurationError:
        access = None
    missing: list[str] = []
    invalid: str | None = None
    try:
        DciSourceConfig.from_settings(settings)
    except DciConfigurationError as exc:
        missing = list(exc.missing)
        # A setting written wrongly (not merely missing): the message names it, never its value.
        invalid = None if exc.missing else str(exc)
    if access is None:
        state = STATE_NOT_CONFIGURED
    elif missing or invalid:
        state = STATE_INSPECT_ONLY
    else:
        state = STATE_CONFIGURED
    return (
        {
            "state": state,
            "missing": missing,
            "invalid": invalid,
            "host": access.host if access is not None else None,
            "url": (settings.grafana_url or "").strip().rstrip("/") if access is not None else None,
            "dashboard_uid": (settings.grafana_dci_dashboard_uid or "").strip() or None,
            "dashboard_url": settings.grafana_dashboard_url if access is not None else None,
            "panel_ids": _panel_ids(settings.grafana_dci_panel_ids),
            "site_variable": (settings.grafana_dci_site_variable or "").strip() or None,
            "fields": _fields(settings),
            "sync_interval_minutes": settings.grafana_sync_interval_minutes,
            "inspection_interval_hours": settings.grafana_inspection_interval_hours,
            "keeps_answers": settings.grafana_last_answer_bytes > 0,
            "answer_bytes": settings.grafana_last_answer_bytes,
        },
        access,
    )


def _sync(session: Session) -> dict[str, Any]:
    run = session.execute(
        select(SyncRun)
        .where(SyncRun.source_name == contract.SOURCE_NAME, SyncRun.run_type == RUN_TYPE)
        .order_by(SyncRun.started_at.desc(), SyncRun.id.desc())
        .limit(1)
    ).scalar_one_or_none()
    last_success = session.execute(
        select(func.max(SyncRun.finished_at)).where(
            SyncRun.source_name == contract.SOURCE_NAME,
            SyncRun.run_type == RUN_TYPE,
            SyncRun.status == "succeeded",
            SyncRun.finished_at.is_not(None),
        )
    ).scalar_one_or_none()
    return {
        "last_run": None
        if run is None
        else {
            "status": run.status,
            "started_at": run.started_at,
            "finished_at": run.finished_at,
            "records_seen": run.records_seen,
            "error_kind": (run.extra or {}).get("error_kind"),
            "error": (run.error_summary or "")[:MAX_RUN_ERROR] or None,
            "trigger": (run.extra or {}).get("trigger"),
        },
        "last_success_at": last_success,
    }


def _inventory(session: Session) -> dict[str, Any]:
    return {
        "sites": int(
            session.execute(
                select(func.count()).select_from(DciSite).where(DciSite.active.is_(True))
            ).scalar_one()
        ),
        "links": int(
            session.execute(
                select(func.count()).select_from(DciLink).where(DciLink.active.is_(True))
            ).scalar_one()
        ),
        "last_observation_at": session.execute(
            select(func.max(DciObservation.observed_at))
        ).scalar_one_or_none(),
    }


def _capture(row: GrafanaLastRequest) -> dict[str, Any]:
    return {
        "phase": row.phase,
        "purpose": row.purpose,
        "method": row.method,
        "path": row.request_path,
        "requested_at": row.requested_at,
        "elapsed_ms": row.elapsed_ms,
        "attempts": row.attempts,
        "status_code": row.status_code,
        "error_kind": row.error_kind,
        "error_message": row.error_message,
        "response_bytes": row.response_bytes,
        "content_type": row.content_type,
        "request_json": row.request_json,
        "has_output": bool(row.output_bytes),
        "output_bytes": row.output_bytes,
        "output_truncated": bool(row.output_truncated),
        "summary": _loads(row.summary_json),
    }


#: Sync first (what the source reads), then the wider reading; within a phase the order of reading.
_ORDER = {"health": 0, "search": 1, "datasources": 2, "dashboard": 3}


def _sort_key(item: dict[str, Any]) -> tuple[int, int, int, str]:
    purpose = str(item["purpose"])
    if purpose in _ORDER:
        rank, number = _ORDER[purpose], 0
    elif purpose.startswith(PANEL_PREFIX) and purpose[len(PANEL_PREFIX) :].isdigit():
        rank, number = 4, int(purpose[len(PANEL_PREFIX) :])
    else:
        rank, number = 5, 0
    return (0 if item["phase"] == GRAFANA_PHASE_SYNC else 1, rank, number, purpose)


def _fields_seen(captures: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Every field name any query returned, with its type and where it was seen."""
    seen: dict[str, dict[str, Any]] = {}
    for item in captures:
        summary = item["summary"]
        if summary.get("kind") != "query":
            continue
        for result in summary.get("results") or []:
            for frame in result.get("frames") or []:
                for field in frame.get("fields") or []:
                    name = field.get("name")
                    if not isinstance(name, str):
                        continue
                    entry = seen.setdefault(
                        name, {"name": name, "type": field.get("type"), "seen_in": []}
                    )
                    place = f"{item['purpose']}/{result.get('ref_id') or '?'}"
                    if place not in entry["seen_in"]:
                        entry["seen_in"].append(place)
    return sorted(seen.values(), key=lambda entry: str(entry["name"]).lower())


def _contract(config: dict[str, Any], seen: list[dict[str, Any]]) -> list[dict[str, Any]]:
    found = {entry["name"]: entry["seen_in"] for entry in seen}
    rows: list[dict[str, Any]] = []
    for role, field in config["fields"].items():
        rows.append(
            {
                "role": role,
                "field": field,
                "required": role in REQUIRED_ROLES,
                "found": field in found,
                "seen_in": found.get(field, []),
            }
        )
    return rows


def _configured_panels(
    config: dict[str, Any], captures: list[dict[str, Any]]
) -> list[dict[str, Any]]:
    """Each configured panel, and whether the dashboard Grafana returned has it."""
    dashboards = [
        item["summary"]
        for item in captures
        if item["purpose"] == PURPOSE_DASHBOARD and item["summary"].get("kind") == "dashboard"
    ]
    on_dashboard: dict[int, str | None] = {}
    for summary in dashboards:
        for panel in summary.get("panels") or []:
            if isinstance(panel.get("id"), int):
                on_dashboard.setdefault(panel["id"], panel.get("title"))
    return [
        {
            "id": panel_id,
            "found": (panel_id in on_dashboard) if dashboards else None,
            "title": on_dashboard.get(panel_id),
        }
        for panel_id in config["panel_ids"]
    ]


def _inspection(
    captures: list[dict[str, Any]], config: dict[str, Any], *, now: datetime
) -> dict[str, Any]:
    wider = [item for item in captures if item["phase"] == GRAFANA_PHASE_INSPECTION]
    panels = [item for item in wider if str(item["purpose"]).startswith(PANEL_PREFIX)]
    last = max((item["requested_at"] for item in wider), default=None)
    interval = config["inspection_interval_hours"]
    return {
        "last_at": last,
        "next_at": (
            max(last + timedelta(hours=interval), now)
            if last is not None and interval > 0 and config["state"] == STATE_CONFIGURED
            else None
        ),
        "panels_asked": sum(1 for item in panels if item["error_kind"] != ERROR_NOT_ASKED),
        "panels_not_asked": sum(1 for item in panels if item["error_kind"] == ERROR_NOT_ASKED),
    }


def build(session: Session, settings: Settings, *, now: datetime | None = None) -> dict[str, Any]:
    """The whole answer of the window's Grafana category, as a dict the response model validates."""
    moment = now or datetime.now(UTC)
    config, access = _config(settings)
    captures: list[dict[str, Any]] = []
    if access is not None:
        rows = session.execute(
            select(GrafanaLastRequest).where(GrafanaLastRequest.source_host == access.host)
        ).scalars()
        captures = sorted((_capture(row) for row in rows), key=_sort_key)
    seen = _fields_seen(captures)
    return {
        "generated_at": moment,
        "config": config,
        "sync": _sync(session),
        "inventory": _inventory(session),
        "inspection": _inspection(captures, config, now=moment),
        "captures": captures,
        "configured_panels": _configured_panels(config, captures),
        "contract": _contract(config, seen),
        "fields_seen": seen,
    }


def read_output(
    session: Session, settings: Settings, *, phase: str, purpose: str
) -> dict[str, Any] | None:
    """The answer kept for one request, or None when there is no such request (or none is kept)."""
    try:
        access = GrafanaAccess.from_settings(settings)
    except DciConfigurationError:
        return None
    row = session.execute(
        select(GrafanaLastRequest).where(
            GrafanaLastRequest.source_host == access.host,
            GrafanaLastRequest.phase == phase,
            GrafanaLastRequest.purpose == purpose,
        )
    ).scalar_one_or_none()
    if row is None:
        return None
    return {
        "phase": row.phase,
        "purpose": row.purpose,
        "requested_at": row.requested_at,
        "output": row.output_text,
        "output_bytes": row.output_bytes,
        "response_bytes": row.response_bytes,
        "truncated": bool(row.output_truncated),
    }


__all__ = [
    "STATE_CONFIGURED",
    "STATE_INSPECT_ONLY",
    "STATE_NOT_CONFIGURED",
    "build",
    "read_output",
]
