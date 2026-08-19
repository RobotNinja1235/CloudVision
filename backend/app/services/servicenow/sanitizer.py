"""Redaction helpers for ServiceNow diagnostics.

Diagnostics must be useful without ever revealing how CloudVision
authenticates. The allowed shape is::

    GET /api/now/table/problem -> 401

and never a URL with embedded credentials or a Basic auth header.
"""

from __future__ import annotations

import re
from urllib.parse import urlsplit, urlunsplit

REDACTED = "[redacted]"

_SENSITIVE_HEADERS = frozenset(
    {"authorization", "proxy-authorization", "cookie", "set-cookie", "x-usertoken"}
)

# `scheme://user:password@host` - the credentials must never survive logging.
_USERINFO_RE = re.compile(r"//[^/@\s]*@")
_BASIC_RE = re.compile(r"(?i)\b(basic|bearer)\s+[A-Za-z0-9+/=._\-]+")


def instance_host(base_url: str | None) -> str:
    """Return the bare host of an instance URL, dropping any credentials."""
    if not base_url:
        return "unknown"
    parts = urlsplit(base_url if "//" in base_url else f"//{base_url}")
    return parts.hostname or "unknown"


def sanitize_url(url: str | None) -> str:
    """Strip credentials and the query string from a URL."""
    if not url:
        return ""
    parts = urlsplit(str(url))
    if parts.scheme or parts.netloc:
        host = parts.hostname or ""
        if parts.port:
            host = f"{host}:{parts.port}"
        # Query strings can carry customer data through sysparm_query.
        return urlunsplit((parts.scheme, host, parts.path, "", ""))
    return _USERINFO_RE.sub("//", str(url).split("?", 1)[0])


def sanitize_headers(headers: object) -> dict[str, str]:
    """Return headers with every credential-bearing value redacted."""
    try:
        items = headers.items()  # type: ignore[union-attr]
    except AttributeError:
        return {}
    return {
        str(key): (REDACTED if str(key).lower() in _SENSITIVE_HEADERS else str(value))
        for key, value in items
    }


def sanitize_message(message: object) -> str:
    """Redact credentials that may have been interpolated into a string."""
    text = str(message)
    text = _USERINFO_RE.sub("//", text)
    text = _BASIC_RE.sub(lambda m: f"{m.group(1)} {REDACTED}", text)
    return text


def describe_request(method: str, url: str, status_code: int | None = None) -> str:
    """Build a safe one-line description of a request outcome."""
    target = sanitize_url(url)
    if status_code is None:
        return f"{method} {target}"
    return f"{method} {target} -> {status_code}"


__all__ = [
    "REDACTED",
    "describe_request",
    "instance_host",
    "sanitize_headers",
    "sanitize_message",
    "sanitize_url",
]
