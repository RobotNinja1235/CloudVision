"""What Grafana answered, kept so that it can be read.

The company's Grafana answers differently from the one the DCI source contract was written against,
and the first step to a mapping is reading the answer (the owner, 2026-11-21). The client reports
every request it makes - the address, how it ended, what came back - as an :class:`Exchange`; this
module turns an exchange into the two things the window beside the sources draws:

* a **summary**, always kept and always small: a dashboard's panels and variables, a query's frames
  with their fields, their types and a few rows, the dashboards a search found. The window's list is
  drawn from it, and it is what survives when the answer itself is too large to keep;
* the **answer as text**, as far as ``GRAFANA_LAST_ANSWER_BYTES`` allows, so that it can be read and
  copied exactly as Grafana wrote it.

A request that failed is as useful as one that worked - more, when the answer is the 403 that says
which permission the token lacks - so a failure is kept the same way, with Grafana's own words.

**Nothing here is a credential.** The token travels in a header, which an exchange never holds, and
every text that is kept is scrubbed of the token (and of anything that looks like one) first.

Nothing in this module reaches Grafana: it is the part that reads what the client already got.
"""

from __future__ import annotations

import json
import re
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime
from typing import Any

from sqlalchemy import delete, select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session, sessionmaker

from app.core.logging import get_logger
from app.models.dci import GRAFANA_PHASES, GrafanaLastRequest

logger = get_logger(__name__)

COMPONENT = "grafana"

# What a request was for. The next request of the same purpose replaces the last one.
PURPOSE_HEALTH = "health"
PURPOSE_SEARCH = "search"
PURPOSE_DATASOURCES = "datasources"
PURPOSE_DASHBOARD = "dashboard"
PANEL_PREFIX = "panel:"

#: The class of a request that was never sent (a panel whose datasource is a variable, the time
#: budget of the reading used up): it has a row, so the window says why there is no answer.
ERROR_NOT_ASKED = "not_asked"

#: What is kept of a summary, whatever Grafana sends.
MAX_PANELS = 200
MAX_QUERIES_PER_PANEL = 10
MAX_VARIABLES = 100
MAX_DASHBOARDS = 200
MAX_DATASOURCES = 100
MAX_RESULTS = 40
MAX_FRAMES = 30
MAX_FIELDS = 200
SAMPLE_ROWS = 10
MAX_CELL = 160
MAX_TEXT = 300
MAX_MESSAGE = 400
MAX_REQUEST_JSON = 32_768

#: Answers that are never kept as text, only summarised: a datasource's address is the company's
#: internal address of another system, and nothing about reading Grafana needs it.
SUMMARY_ONLY = frozenset({PURPOSE_DATASOURCES})

_TOKEN_RE = re.compile(r"\bglsa_[A-Za-z0-9_]+")


def panel_purpose(panel_id: int) -> str:
    return f"{PANEL_PREFIX}{panel_id}"


@dataclass(frozen=True)
class Exchange:
    """One request to Grafana and what came back, as the client saw it."""

    purpose: str
    method: str
    #: The path and the query, as sent: ``/api/search?type=dash-db``. Never a host, never a header.
    path: str
    request_body: dict[str, Any] | None
    started_at: datetime
    elapsed_ms: int
    attempts: int
    #: None when the request ended without an answer (a timeout, a connection that failed).
    status_code: int | None
    #: One of the ``contract.ERROR_*`` classes, ``not_asked``, or None for a request that worked.
    error_kind: str | None
    error_message: str | None
    #: The answer as text, whatever its status; None when there was none.
    body_text: str | None
    response_bytes: int | None
    content_type: str | None


#: What the client calls with each exchange. It must never raise into the request.
Recorder = Callable[[Exchange], None]


def scrub(text: str, token: str | None = None) -> str:
    """The text without the token (and without anything shaped like a service-account token)."""
    if token:
        text = text.replace(token, "***")
    return _TOKEN_RE.sub("***", text)


def _cut(value: object, limit: int = MAX_TEXT) -> str | None:
    if value is None:
        return None
    text = value if isinstance(value, str) else json.dumps(value, ensure_ascii=False, default=str)
    return text if len(text) <= limit else text[: limit - 1] + "…"


def _int(value: object) -> int | None:
    return value if isinstance(value, int) and not isinstance(value, bool) else None


# --- the summaries ------------------------------------------------------------------------------


def _datasource_label(datasource: object) -> str | None:
    """A panel's or a query's datasource in a few words: its name or uid, and its type."""
    if isinstance(datasource, str):
        return _cut(datasource, 120)
    if isinstance(datasource, dict):
        ident = datasource.get("uid") or datasource.get("name")
        kind = datasource.get("type")
        if ident and kind:
            return _cut(f"{ident} ({kind})", 160)
        return _cut(ident or kind, 160)
    return None


#: Where a query keeps its text, by datasource type: the first of these that is there is shown.
_QUERY_TEXT_KEYS = (
    "rawSql",
    "expr",
    "query",
    "queryText",
    "rawQuery",
    "expression",
    "target",
    "url",
    "path",
    "alias",
)


def _query_text(target: dict[str, Any]) -> str | None:
    for key in _QUERY_TEXT_KEYS:
        value = target.get(key)
        if isinstance(value, str) and value.strip():
            return _cut(" ".join(value.split()), MAX_TEXT)
    return None


def _dashboard_summary(body: Any) -> dict[str, Any]:
    root = body if isinstance(body, dict) else {}
    dashboard = root.get("dashboard") if isinstance(root.get("dashboard"), dict) else root
    meta = root.get("meta") if isinstance(root.get("meta"), dict) else {}

    panels: list[dict[str, Any]] = []
    total = 0

    def walk(items: object, parent: int | None) -> None:
        nonlocal total
        if not isinstance(items, list):
            return
        for item in items:
            if not isinstance(item, dict):
                continue
            total += 1
            targets = [t for t in (item.get("targets") or []) if isinstance(t, dict)]
            nested = item.get("panels") if isinstance(item.get("panels"), list) else []
            if len(panels) < MAX_PANELS:
                panels.append(
                    {
                        "id": _int(item.get("id")),
                        "type": _cut(item.get("type"), 48),
                        "title": _cut(item.get("title"), 160),
                        "datasource": _datasource_label(item.get("datasource")),
                        "queries": len(targets),
                        "hidden_queries": sum(1 for target in targets if target.get("hide")),
                        "parent": parent,
                        "children": len(nested),
                        "query_details": [
                            {
                                "ref_id": _cut(target.get("refId"), 24),
                                "datasource": _datasource_label(
                                    target.get("datasource") or item.get("datasource")
                                ),
                                "text": _query_text(target),
                                "hidden": bool(target.get("hide")),
                            }
                            for target in targets[:MAX_QUERIES_PER_PANEL]
                        ],
                    }
                )
            walk(nested, _int(item.get("id")))

    walk(dashboard.get("panels"), None)

    templating = dashboard.get("templating")
    listed = templating.get("list") if isinstance(templating, dict) else None
    variables: list[dict[str, Any]] = []
    for item in (listed or [])[:MAX_VARIABLES]:
        if not isinstance(item, dict):
            continue
        options = item.get("options")
        current = item.get("current")
        variables.append(
            {
                "name": _cut(item.get("name"), 80),
                "type": _cut(item.get("type"), 32),
                "label": _cut(item.get("label"), 80),
                "query": _cut(item.get("query"), MAX_TEXT),
                "options": len(options) if isinstance(options, list) else 0,
                "current": _cut(current.get("text") if isinstance(current, dict) else current, 120),
            }
        )

    time_range = dashboard.get("time") if isinstance(dashboard.get("time"), dict) else {}
    return {
        "kind": "dashboard",
        "uid": _cut(dashboard.get("uid"), 80),
        "title": _cut(dashboard.get("title"), 200),
        "version": _int(dashboard.get("version")),
        "tags": [_cut(tag, 48) for tag in (dashboard.get("tags") or [])[:20]],
        "folder": _cut(meta.get("folderTitle"), 120),
        "url": _cut(meta.get("url"), 200),
        "updated": _cut(meta.get("updated"), 48),
        "refresh": _cut(dashboard.get("refresh"), 24),
        "time_from": _cut(time_range.get("from"), 40),
        "time_to": _cut(time_range.get("to"), 40),
        "panel_count": total,
        "panels": panels,
        "variables": variables,
    }


def _search_summary(body: Any) -> dict[str, Any]:
    items = body if isinstance(body, list) else []
    dashboards: list[dict[str, Any]] = []
    folders = 0
    seen = 0
    for item in items:
        if not isinstance(item, dict):
            continue
        if item.get("type") == "dash-folder":
            folders += 1
            continue
        seen += 1
        if len(dashboards) < MAX_DASHBOARDS:
            dashboards.append(
                {
                    "uid": _cut(item.get("uid"), 80),
                    "title": _cut(item.get("title"), 200),
                    "folder": _cut(item.get("folderTitle"), 120),
                    "tags": [_cut(tag, 48) for tag in (item.get("tags") or [])[:10]],
                    "url": _cut(item.get("url"), 200),
                }
            )
    return {
        "kind": "search",
        "dashboards_total": seen,
        "folders_total": folders,
        "dashboards": dashboards,
    }


def _datasources_summary(body: Any) -> dict[str, Any]:
    items = [item for item in (body if isinstance(body, list) else []) if isinstance(item, dict)]
    return {
        "kind": "datasources",
        "total": len(items),
        "items": [
            {
                "name": _cut(item.get("name"), 120),
                "type": _cut(item.get("type"), 64),
                "uid": _cut(item.get("uid"), 80),
                "default": bool(item.get("isDefault")),
            }
            for item in items[:MAX_DATASOURCES]
        ],
    }


def _health_summary(body: Any) -> dict[str, Any]:
    root = body if isinstance(body, dict) else {}
    return {
        "kind": "health",
        "version": _cut(root.get("version"), 48),
        "database": _cut(root.get("database"), 24),
        "commit": _cut(root.get("commit"), 48),
    }


def _cell(value: object) -> object:
    """A frame's cell, as the window shows it: a scalar as it is, anything else as short text."""
    if value is None or isinstance(value, bool | int | float):
        return value
    return _cut(value, MAX_CELL)


def _frame_summary(frame: Any) -> dict[str, Any]:
    schema = (
        frame.get("schema")
        if isinstance(frame, dict) and isinstance(frame.get("schema"), dict)
        else {}
    )
    data = (
        frame.get("data") if isinstance(frame, dict) and isinstance(frame.get("data"), dict) else {}
    )
    raw_fields = [f for f in (schema.get("fields") or []) if isinstance(f, dict)]
    values = data.get("values") if isinstance(data.get("values"), list) else []
    columns = [column if isinstance(column, list) else [] for column in values]
    rows = len(columns[0]) if columns else 0
    names = [
        str(field.get("name") or f"field {index + 1}") for index, field in enumerate(raw_fields)
    ]
    sample = [
        {
            name: _cell(
                columns[index][row] if index < len(columns) and row < len(columns[index]) else None
            )
            for index, name in enumerate(names[:MAX_FIELDS])
        }
        for row in range(min(rows, SAMPLE_ROWS))
    ]
    return {
        "name": _cut(schema.get("name"), 120),
        "ref_id": _cut(schema.get("refId"), 24),
        "fields": [
            {
                "name": _cut(name, 120),
                "type": _cut(field.get("type"), 24),
                "labels": sorted(str(key) for key in (field.get("labels") or {}))[:10]
                if isinstance(field.get("labels"), dict)
                else [],
            }
            for name, field in list(zip(names, raw_fields, strict=False))[:MAX_FIELDS]
        ],
        "rows": rows,
        "sample": sample,
    }


def _query_summary(body: Any, request_body: dict[str, Any] | None) -> dict[str, Any]:
    results = body.get("results") if isinstance(body, dict) else None
    asked = [
        _cut(query.get("refId"), 24)
        for query in ((request_body or {}).get("queries") or [])
        if isinstance(query, dict)
    ]
    out: list[dict[str, Any]] = []
    frames_total = 0
    rows_total = 0
    if isinstance(results, dict):
        for ref, result in list(results.items())[:MAX_RESULTS]:
            result = result if isinstance(result, dict) else {}
            frames = [frame for frame in (result.get("frames") or []) if isinstance(frame, dict)]
            summaries = [_frame_summary(frame) for frame in frames[:MAX_FRAMES]]
            frames_total += len(frames)
            rows_total += sum(summary["rows"] for summary in summaries)
            out.append(
                {
                    "ref_id": _cut(ref, 24),
                    "status": _int(result.get("status")),
                    "error": _cut(result.get("error"), MAX_MESSAGE),
                    "frames_total": len(frames),
                    "frames": summaries,
                    # An older answer shape: `series` and `tables` instead of data frames.
                    "legacy": bool(result.get("series") or result.get("tables")),
                }
            )
    return {
        "kind": "query",
        "asked": asked,
        "results": out,
        "frames_total": frames_total,
        "rows_total": rows_total,
    }


def _error_message_of(body: Any) -> str | None:
    if isinstance(body, dict):
        for key in ("message", "error", "detail"):
            if isinstance(body.get(key), str):
                return _cut(body[key], MAX_MESSAGE)
    return None


def _shape(body: Any) -> dict[str, Any]:
    if isinstance(body, dict):
        return {"kind": "other", "json_type": "object", "keys": sorted(map(str, body))[:40]}
    if isinstance(body, list):
        return {"kind": "other", "json_type": "list", "length": len(body)}
    return {"kind": "other", "json_type": type(body).__name__}


def summarize(exchange: Exchange, *, token: str | None = None) -> dict[str, Any]:
    """What the exchange's answer holds, small enough to keep and to send."""
    if exchange.error_kind == ERROR_NOT_ASKED:
        return {"kind": "not_asked"}
    parsed: Any = None
    parseable = False
    if exchange.body_text:
        try:
            parsed = json.loads(exchange.body_text)
            parseable = True
        except ValueError:
            parseable = False

    if exchange.status_code is None:
        return {"kind": "no_answer"}
    if exchange.status_code >= 400:
        summary: dict[str, Any] = {"kind": "error", "status": exchange.status_code}
        message = _error_message_of(parsed) if parseable else None
        if message is None and exchange.body_text and not parseable:
            message = _cut(" ".join(exchange.body_text.split()), MAX_MESSAGE)
        summary["message"] = scrub(message, token) if message else None
        summary["json"] = parseable
        return summary
    if not parseable:
        return {"kind": "not_json", "status": exchange.status_code}

    purpose = exchange.purpose
    if purpose == PURPOSE_HEALTH:
        return _health_summary(parsed)
    if purpose == PURPOSE_SEARCH:
        return _search_summary(parsed)
    if purpose == PURPOSE_DATASOURCES:
        return _datasources_summary(parsed)
    if purpose == PURPOSE_DASHBOARD:
        return _dashboard_summary(parsed)
    if purpose.startswith(PANEL_PREFIX):
        return _query_summary(parsed, exchange.request_body)
    return _shape(parsed)


# --- what is kept -------------------------------------------------------------------------------


def trim_output(text: str, limit: int) -> tuple[str, bool]:
    """The answer as kept: whole when it fits ``limit`` bytes, otherwise its first part.

    Cut on a character boundary, so what is kept is valid text even when it is not valid JSON.
    """
    encoded = text.encode("utf-8")
    if len(encoded) <= limit:
        return text, False
    return encoded[:limit].decode("utf-8", errors="ignore"), True


def row_values(
    exchange: Exchange, *, host: str, phase: str, token: str | None, keep_bytes: int
) -> dict[str, Any]:
    """The ``grafana_last_requests`` row for one exchange."""
    if phase not in GRAFANA_PHASES:
        raise ValueError(f"unknown phase {phase!r}")
    summary = summarize(exchange, token=token)
    output: str | None = None
    truncated = False
    kept_bytes: int | None = None
    if (
        exchange.body_text
        and keep_bytes > 0
        and exchange.purpose not in SUMMARY_ONLY
        and exchange.error_kind != ERROR_NOT_ASKED
    ):
        output, truncated = trim_output(scrub(exchange.body_text, token), keep_bytes)
        kept_bytes = len(output.encode("utf-8"))
    request_json: str | None = None
    if exchange.request_body is not None:
        text = scrub(
            json.dumps(exchange.request_body, ensure_ascii=False, separators=(",", ":")), token
        )
        request_json = text if len(text) <= MAX_REQUEST_JSON else text[:MAX_REQUEST_JSON]
    return {
        "source_host": host,
        "phase": phase,
        "purpose": exchange.purpose,
        "method": exchange.method,
        "request_path": scrub(exchange.path, token),
        "request_json": request_json,
        "requested_at": exchange.started_at,
        "elapsed_ms": int(exchange.elapsed_ms),
        "attempts": int(exchange.attempts),
        "status_code": exchange.status_code,
        "error_kind": exchange.error_kind,
        "error_message": scrub(exchange.error_message, token)[:MAX_MESSAGE]
        if exchange.error_message
        else None,
        "response_bytes": exchange.response_bytes,
        "content_type": (exchange.content_type or "")[:96] or None,
        "summary_json": json.dumps(summary, ensure_ascii=False, separators=(",", ":")),
        "output_text": output,
        "output_bytes": kept_bytes,
        "output_truncated": truncated,
    }


class GrafanaCaptureStore:
    """Writes each exchange of one reading to ``grafana_last_requests``.

    One per reading (the DCI sync's, or the whole-dashboard inspection's): it knows the host, the
    phase and what to scrub. Called by the client after each request, so it must not raise into it;
    a row that cannot be written is logged and the request goes on.
    """

    def __init__(
        self,
        sessions: sessionmaker[Session],
        *,
        host: str,
        phase: str,
        token: str | None,
        keep_bytes: int,
    ) -> None:
        if phase not in GRAFANA_PHASES:
            raise ValueError(f"unknown phase {phase!r}")
        self._sessions = sessions
        self._host = host
        self._phase = phase
        self._token = token
        self._keep = max(0, keep_bytes)

    def __call__(self, exchange: Exchange) -> None:
        try:
            values = row_values(
                exchange,
                host=self._host,
                phase=self._phase,
                token=self._token,
                keep_bytes=self._keep,
            )
            keys = ("source_host", "phase", "purpose")
            statement = insert(GrafanaLastRequest).values(**values)
            statement = statement.on_conflict_do_update(
                index_elements=list(keys),
                set_={name: statement.excluded[name] for name in values if name not in keys},
            )
            with self._sessions() as session:
                session.execute(statement)
                session.commit()
        except Exception:  # noqa: BLE001 - keeping a request must never end the request
            logger.warning(
                "grafana_capture_not_kept",
                extra={"component": COMPONENT, "purpose": exchange.purpose},
                exc_info=True,
            )

    def prune(self, *, older_than: datetime) -> int:
        """Forget this reading's rows that the reading just finished did not touch.

        A panel taken off the dashboard, a purpose that is no longer asked: their rows would show an
        answer of a request nobody sends any more. Other hosts' rows go too - the window describes
        the Grafana the deployment is configured for. Never raises.
        """
        try:
            with self._sessions() as session:
                result = session.execute(
                    delete(GrafanaLastRequest).where(
                        GrafanaLastRequest.phase == self._phase,
                        (GrafanaLastRequest.source_host != self._host)
                        | (GrafanaLastRequest.requested_at < older_than),
                    )
                )
                session.commit()
                return int(result.rowcount or 0)
        except Exception:  # noqa: BLE001
            logger.warning(
                "grafana_capture_not_pruned", extra={"component": COMPONENT}, exc_info=True
            )
            return 0


def latest_request_at(sessions: sessionmaker[Session], *, host: str, phase: str) -> datetime | None:
    """When the newest request of one reading was made, or None when it has made none."""
    with sessions() as session:
        return session.execute(
            select(GrafanaLastRequest.requested_at)
            .where(GrafanaLastRequest.source_host == host, GrafanaLastRequest.phase == phase)
            .order_by(GrafanaLastRequest.requested_at.desc())
            .limit(1)
        ).scalar_one_or_none()


__all__ = [
    "COMPONENT",
    "ERROR_NOT_ASKED",
    "PANEL_PREFIX",
    "PURPOSE_DASHBOARD",
    "PURPOSE_DATASOURCES",
    "PURPOSE_HEALTH",
    "PURPOSE_SEARCH",
    "SUMMARY_ONLY",
    "Exchange",
    "GrafanaCaptureStore",
    "Recorder",
    "latest_request_at",
    "panel_purpose",
    "row_values",
    "scrub",
    "summarize",
    "trim_output",
]
