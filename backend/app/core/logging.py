"""Structured application logging.

Development emits human-readable lines, production emits one JSON object per
line. Both carry the same fields so that log processing stays consistent.

Secrets are never logged: request bodies and headers are not recorded, and any
extra field whose name looks sensitive is redacted before formatting.
"""

from __future__ import annotations

import json
import logging
import sys
from contextvars import ContextVar
from datetime import UTC, datetime
from typing import Any

from app.core.config import Settings

#: Correlation id for the request currently being handled, if any.
request_id_ctx: ContextVar[str | None] = ContextVar("cloudvision_request_id", default=None)

REDACTED = "[redacted]"

#: Lower-cased substrings that mark a structured log field as sensitive.
SENSITIVE_FIELD_HINTS: tuple[str, ...] = (
    "password",
    "secret",
    "token",
    "authorization",
    "cookie",
    "credential",
    "api_key",
    "apikey",
    "database_url",
    "dsn",
)

#: Attributes present on every ``LogRecord``; anything else is treated as an
#: explicitly supplied structured field.
_STANDARD_RECORD_ATTRS = frozenset(
    logging.LogRecord("", 0, "", 0, "", None, None).__dict__.keys()
) | {
    "asctime",
    "message",
    "taskName",
    # Uvicorn attaches an ANSI-coloured duplicate of its own message.
    "color_message",
}


def is_sensitive_field(name: str) -> bool:
    """Return ``True`` when a structured field name must not be logged."""
    lowered = name.lower()
    return any(hint in lowered for hint in SENSITIVE_FIELD_HINTS)


def _record_extras(record: logging.LogRecord) -> dict[str, Any]:
    extras: dict[str, Any] = {}
    for key, value in record.__dict__.items():
        if key in _STANDARD_RECORD_ATTRS or key.startswith("_"):
            continue
        extras[key] = REDACTED if is_sensitive_field(key) else value
    return extras


class ContextFilter(logging.Filter):
    """Attach environment and request correlation data to every record."""

    def __init__(self, environment: str, service: str) -> None:
        super().__init__()
        self.environment = environment
        self.service = service

    def filter(self, record: logging.LogRecord) -> bool:
        record.environment = self.environment
        record.service = self.service
        # An explicitly supplied request id always wins over the context value,
        # which may already have been reset by the time the record is emitted.
        if not getattr(record, "request_id", None):
            record.request_id = request_id_ctx.get()
        return True


class JsonFormatter(logging.Formatter):
    """One JSON object per log line."""

    def format(self, record: logging.LogRecord) -> str:
        payload: dict[str, Any] = {
            "timestamp": datetime.fromtimestamp(record.created, tz=UTC).isoformat(),
            "level": record.levelname,
            "logger": record.name,
            "message": record.getMessage(),
            "environment": getattr(record, "environment", None),
            "service": getattr(record, "service", None),
            "request_id": getattr(record, "request_id", None),
        }
        payload.update(_record_extras(record))
        if record.exc_info:
            payload["exception"] = self.formatException(record.exc_info)
        return json.dumps(payload, default=str, ensure_ascii=False)


#: Fields dropped from the human-readable line.
#:
#: Not from the JSON: a log processor wants them on every record. A person
#: reading a terminal does not - `environment` and `service` are the same on
#: every line of a process, and `request_id` is already in the prefix. Between
#: them they were roughly seventy characters of noise per line, in front of the
#: three or four fields that said what actually happened.
_HUMAN_SUPPRESSED_FIELDS = frozenset({"environment", "service", "request_id"})

#: The order operational fields read in, when present.
#:
#: Alphabetical ordering put `component` after `cycle_id` and `elapsed_ms`
#: after `datasets`, so the eye had to search every line for the same fact.
#: This is roughly the order a person asks the questions: who, doing what, to
#: which table, with what outcome, at what size, taking how long.
_HUMAN_FIELD_ORDER: tuple[str, ...] = (
    "component",
    "operation",
    "trigger",
    "run_id",
    "cycle_id",
    "generation_id",
    "sn_table",
    "table",
    "source_table",
    "http_method",
    "http_path",
    "http_status",
    "status",
    "mode",
    "reason",
    "records_seen",
    "records_fetched",
    "records_returned",
    "records_processed",
    "records_inserted",
    "records_updated",
    "records_unchanged",
    "records_changed",
    "records_stale",
    "records_seen_total",
    "tables_succeeded",
    "tables_failed",
    "transitions",
    "scanned",
    "indexed",
    "embedded",
    "chunks_written",
    "duration_ms",
    "elapsed_ms",
    "fetch_elapsed_ms",
    "processing_elapsed_ms",
    "total_elapsed_ms",
)

_HUMAN_FIELD_RANK = {name: index for index, name in enumerate(_HUMAN_FIELD_ORDER)}


def _human_field_order(name: str) -> tuple[int, str]:
    """Known operational fields first, in their documented order; rest sorted."""
    return (_HUMAN_FIELD_RANK.get(name, len(_HUMAN_FIELD_ORDER)), name)


class HumanFormatter(logging.Formatter):
    """Readable single-line format for local development.

    The same records as the JSON formatter, arranged for a person: a short
    correlation id, the component rather than the dotted module path, and the
    operational fields in a fixed order rather than alphabetically. Nothing is
    invented and nothing is summarised - only the constants are dropped, and
    they are still in the JSON.
    """

    def format(self, record: logging.LogRecord) -> str:
        timestamp = datetime.fromtimestamp(record.created, tz=UTC).isoformat(
            timespec="milliseconds"
        )
        extras = _record_extras(record)

        # The component says which part of CloudVision spoke. The logger name
        # is the module path, which is longer and less useful once a component
        # is present - and when it is absent the module path is exactly right.
        origin = extras.get("component") or record.name
        prefix = f"{timestamp} {record.levelname:<7} {origin}"

        request_id = getattr(record, "request_id", None)
        if request_id:
            # Enough to correlate a handful of concurrent requests by eye; the
            # full id is in the JSON and in the response header.
            prefix = f"{prefix} [{str(request_id)[:8]}]"

        visible = {
            key: value
            for key, value in extras.items()
            if key not in _HUMAN_SUPPRESSED_FIELDS and key != "component"
        }
        ordered = sorted(visible.items(), key=lambda item: _human_field_order(item[0]))
        suffix = " ".join(f"{key}={value}" for key, value in ordered)
        line = f"{prefix} - {record.getMessage()}"
        if suffix:
            line = f"{line} | {suffix}"
        if record.exc_info:
            line = f"{line}\n{self.formatException(record.exc_info)}"
        return line


def build_formatter(settings: Settings) -> logging.Formatter:
    """JSON in production, human-readable elsewhere."""
    return JsonFormatter() if settings.is_production else HumanFormatter()


def configure_logging(settings: Settings) -> None:
    """Install CloudVision's logging configuration on the root logger."""
    handler = logging.StreamHandler(stream=sys.stdout)
    handler.setFormatter(build_formatter(settings))
    handler.addFilter(ContextFilter(environment=settings.app_env, service=settings.service_name))

    level = getattr(logging, settings.app_log_level, logging.INFO)
    root = logging.getLogger()
    root.handlers.clear()
    root.addHandler(handler)
    root.setLevel(level)

    # Uvicorn ships its own handlers; route them through ours instead.
    for name in ("uvicorn", "uvicorn.error", "uvicorn.access"):
        uvicorn_logger = logging.getLogger(name)
        uvicorn_logger.handlers.clear()
        uvicorn_logger.propagate = True

    # RequestContextMiddleware already emits a structured access record that
    # carries the correlation id; uvicorn's own access line would duplicate it.
    logging.getLogger("uvicorn.access").setLevel(logging.WARNING)

    # SQLAlchemy echoes statements only when explicitly enabled.
    logging.getLogger("sqlalchemy.engine").setLevel(
        logging.INFO if settings.database_echo else logging.WARNING
    )

    # HTTPX logs every request URL at INFO, query string included. ServiceNow
    # `sysparm_query` values can carry customer identifiers, so this logger is
    # silenced; adapters emit their own record with a sanitised path instead.
    logging.getLogger("httpx").setLevel(logging.WARNING)
    logging.getLogger("httpcore").setLevel(logging.WARNING)


def get_logger(name: str) -> logging.Logger:
    """Return a module logger."""
    return logging.getLogger(name)


__all__ = [
    "REDACTED",
    "SENSITIVE_FIELD_HINTS",
    "ContextFilter",
    "HumanFormatter",
    "JsonFormatter",
    "build_formatter",
    "configure_logging",
    "get_logger",
    "is_sensitive_field",
    "request_id_ctx",
]
