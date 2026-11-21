"""Read-only Grafana HTTP adapter.

Two calls, and nothing else can leave this module:

``GET  /api/dashboards/uid/{uid}``
    The dashboard definition: which panel queries and which site variable make
    up the DCI source contract.
``POST /api/ds/query``
    Grafana's datasource query API. It *executes* a query server-side and
    returns data frames; it creates, updates and deletes nothing. POST is the
    method Grafana defines for it, not a write.

:class:`ReadOnlyGrafanaTransport` enforces that below the public surface: any
other verb, or a POST to any other path, is refused before a byte reaches the
network - the same two-layer shape as the ServiceNow client.

The adapter knows HTTP, status codes and Grafana's JSON envelopes. It does not
know what a DCI site or line is; that is `mapping`'s job.

**Every request is reported.** A client built with a ``recorder`` hands it one
:class:`~app.services.dci.captures.Exchange` per request - the address as sent, how it ended, what
Grafana answered, whether it worked or not - so that what Grafana returns can be read (the owner,
2026-11-21). Reporting never changes a request and never fails one: a recorder that raises is
logged and forgotten. For inspection there is one more way to read (``read_json``): any ``GET``,
which the transport already permits and which cannot change anything.
"""

from __future__ import annotations

import re
import ssl
import time
from collections.abc import Callable
from datetime import UTC, datetime
from typing import Any, Protocol
from urllib.parse import quote

import httpx

from app.core.logging import get_logger, register_secret
from app.services.dci import contract
from app.services.dci.captures import (
    PURPOSE_DASHBOARD,
    Exchange,
    Recorder,
)
from app.services.servicenow.sanitizer import REDACTED, sanitize_message

logger = get_logger(__name__)

COMPONENT = "grafana"
QUERY_PATH = "/api/ds/query"
RETRYABLE_STATUS_CODES = frozenset({429, 502, 503, 504})
MAX_RETRY_AFTER_SECONDS = 30.0

#: Grafana service-account tokens have a recognisable prefix; redact any that
#: reaches a message, whatever produced it.
_TOKEN_RE = re.compile(r"\bglsa_[A-Za-z0-9_]+")


class GrafanaEndpoint(Protocol):
    """What the client needs to reach Grafana: where, as whom, and how long to wait.

    The DCI source's configuration is one (it needs a dashboard and panels as well); the access that
    inspection runs on - an address and a token and nothing else - is another.
    """

    @property
    def base_url(self) -> str: ...

    @property
    def token(self) -> str: ...

    @property
    def timeout_seconds(self) -> float: ...

    @property
    def host(self) -> str: ...


class GrafanaWriteRefused(RuntimeError):
    """A request that could change Grafana was about to be sent."""


class GrafanaSourceError(Exception):
    """Reading the source failed. ``kind`` is one of the `contract.ERROR_*` codes."""

    def __init__(self, kind: str, message: str) -> None:
        super().__init__(message)
        self.kind = kind


def redact(message: object, secret: str | None = None) -> str:
    text = sanitize_message(message)
    text = _TOKEN_RE.sub(REDACTED, text)
    if secret:
        text = text.replace(secret, REDACTED)
    return text


class ReadOnlyGrafanaTransport(httpx.BaseTransport):
    """Permits GET, and POST to the datasource query API. Nothing else."""

    def __init__(self, inner: httpx.BaseTransport) -> None:
        self._inner = inner

    def handle_request(self, request: httpx.Request) -> httpx.Response:
        method = request.method.upper()
        allowed = method == "GET" or (method == "POST" and request.url.path.endswith(QUERY_PATH))
        if not allowed:
            raise GrafanaWriteRefused(
                f"CloudVision is read-only toward Grafana; refused {method} {request.url.path}"
            )
        return self._inner.handle_request(request)

    def close(self) -> None:
        self._inner.close()


class GrafanaClient:
    """The two reads the DCI pipeline needs, with bounded retries."""

    def __init__(
        self,
        config: GrafanaEndpoint,
        *,
        transport: httpx.BaseTransport | None = None,
        sleep: Callable[[float], None] = time.sleep,
        max_retries: int = 2,
        backoff_seconds: float = 1.0,
        recorder: Recorder | None = None,
    ) -> None:
        self._config = config
        self._recorder = recorder
        self._sleep = sleep
        self._max_retries = max_retries
        self._backoff_seconds = backoff_seconds
        # Whatever this client's errors end up quoting, the log formatters will
        # not print the token.
        register_secret(config.token)
        # TLS verification is always on. There is deliberately no setting to
        # turn it off.
        inner = transport if transport is not None else httpx.HTTPTransport(verify=True)
        self._http = httpx.Client(
            base_url=config.base_url,
            transport=ReadOnlyGrafanaTransport(inner),
            headers={
                "Authorization": f"Bearer {config.token}",
                "Accept": "application/json",
            },
            timeout=httpx.Timeout(config.timeout_seconds),
            follow_redirects=False,
        )

    def close(self) -> None:
        self._http.close()

    def __enter__(self) -> GrafanaClient:
        return self

    def __exit__(self, *exc_info: object) -> None:
        self.close()

    def __repr__(self) -> str:  # pragma: no cover - trivial
        return f"GrafanaClient(host={self._config.host!r})"

    # -- the two reads -------------------------------------------------------

    def get_dashboard(self, uid: str, *, purpose: str = PURPOSE_DASHBOARD) -> dict[str, Any]:
        path = f"/api/dashboards/uid/{quote(uid, safe='')}"
        response = self._send(
            "GET", path, not_found=contract.ERROR_DASHBOARD_NOT_FOUND, purpose=purpose
        )
        body = self._json(response, path)
        dashboard = body.get("dashboard") if isinstance(body, dict) else None
        if not isinstance(dashboard, dict):
            raise GrafanaSourceError(
                contract.ERROR_RESPONSE_MALFORMED, f"GET {path}: no dashboard object"
            )
        return dashboard

    def read_json(
        self,
        path: str,
        *,
        purpose: str,
        params: dict[str, str] | None = None,
        not_found: str = contract.ERROR_SOURCE_HTTP,
    ) -> Any:
        """Any ``GET`` of Grafana, as JSON: what an inspection reads beyond the source's two calls.

        The transport lets nothing but ``GET`` (and the query API's ``POST``) through, so this can
        read and cannot change. A failure is the same :class:`GrafanaSourceError` the two reads
        raise, after the request has been reported.
        """
        response = self._send("GET", path, params=params, not_found=not_found, purpose=purpose)
        return self._json(response, path)

    def query(
        self,
        queries: list[dict[str, Any]],
        *,
        time_from: str = "now-1h",
        time_to: str = "now",
        purpose: str = "query",
    ) -> dict[str, Any]:
        """Execute panel queries; returns Grafana's ``results`` by refId.

        A query that fails inside an otherwise successful response is a
        partial source failure, not an empty result: an inventory missing one
        query's rows is not the inventory.
        """
        body = {"queries": queries, "from": time_from, "to": time_to}
        response = self._send(
            "POST",
            QUERY_PATH,
            json=body,
            not_found=contract.ERROR_DATASOURCE_NOT_FOUND,
            purpose=purpose,
        )
        payload = self._json(response, QUERY_PATH)
        results = payload.get("results") if isinstance(payload, dict) else None
        if not isinstance(results, dict):
            raise GrafanaSourceError(
                contract.ERROR_RESPONSE_MALFORMED, f"POST {QUERY_PATH}: no results object"
            )
        failed = sorted(
            str(ref)
            for ref, result in results.items()
            if not isinstance(result, dict) or result.get("error") or _status_failed(result)
        )
        if failed:
            raise GrafanaSourceError(
                contract.ERROR_PARTIAL_SOURCE_FAILURE,
                f"POST {QUERY_PATH}: query failed for refId {', '.join(failed)}",
            )
        return results

    # -- transport -----------------------------------------------------------

    def _send(
        self,
        method: str,
        path: str,
        *,
        json: dict[str, Any] | None = None,
        params: dict[str, str] | None = None,
        not_found: str,
        purpose: str | None = None,
    ) -> httpx.Response:
        attempts = self._max_retries + 1
        last: GrafanaSourceError | None = None
        for attempt in range(1, attempts + 1):
            started = time.perf_counter()
            began = datetime.now(UTC)
            try:
                response = self._http.request(method, path, json=json, params=params)
            except httpx.TimeoutException:
                last = GrafanaSourceError(contract.ERROR_TIMEOUT, f"{method} {path} timed out")
                self._log(method, path, attempt, None, started, reason=contract.ERROR_TIMEOUT)
            except httpx.ConnectError as exc:
                kind = contract.ERROR_TLS if _is_tls(exc) else contract.ERROR_CONNECTION
                last = GrafanaSourceError(kind, f"{method} {path} could not connect ({kind})")
                self._log(method, path, attempt, None, started, reason=kind)
            except httpx.HTTPError as exc:
                last = GrafanaSourceError(
                    contract.ERROR_CONNECTION,
                    f"{method} {path} failed ({redact(type(exc).__name__)})",
                )
                self._log(method, path, attempt, None, started, reason=contract.ERROR_CONNECTION)
            else:
                self._log(method, path, attempt, response.status_code, started)
                if response.status_code < 400:
                    self._report(
                        purpose, method, path, params, json, began, started, attempt, response, None
                    )
                    return response
                error = self._error_for(response, method, path, not_found=not_found)
                if response.status_code not in RETRYABLE_STATUS_CODES:
                    self._report(
                        purpose,
                        method,
                        path,
                        params,
                        json,
                        began,
                        started,
                        attempt,
                        response,
                        error,
                    )
                    raise error
                last = error
                if attempt < attempts:
                    self._sleep(self._retry_delay(attempt, response))
                    continue
                self._report(
                    purpose, method, path, params, json, began, started, attempt, response, error
                )
                raise error
            if attempt < attempts:
                self._sleep(self._retry_delay(attempt, None))
            else:
                assert last is not None
                self._report(
                    purpose, method, path, params, json, began, started, attempt, None, last
                )
        assert last is not None
        raise last

    def _report(
        self,
        purpose: str | None,
        method: str,
        path: str,
        params: dict[str, str] | None,
        body: dict[str, Any] | None,
        began: datetime,
        started: float,
        attempt: int,
        response: httpx.Response | None,
        error: GrafanaSourceError | None,
    ) -> None:
        """Hand the finished request to the recorder; never raise, never change the request."""
        if self._recorder is None or purpose is None:
            return
        try:
            if response is not None:
                sent = response.request.url.raw_path.decode("ascii", "replace")
            else:
                sent = self._http.build_request(method, path, params=params).url.raw_path.decode(
                    "ascii", "replace"
                )
            self._recorder(
                Exchange(
                    purpose=purpose,
                    method=method,
                    path=sent,
                    request_body=body,
                    started_at=began,
                    elapsed_ms=int((time.perf_counter() - started) * 1000),
                    attempts=attempt,
                    status_code=response.status_code if response is not None else None,
                    error_kind=error.kind if error is not None else None,
                    error_message=redact(error, self._config.token) if error is not None else None,
                    body_text=response.text if response is not None else None,
                    response_bytes=len(response.content) if response is not None else None,
                    content_type=response.headers.get("content-type")
                    if response is not None
                    else None,
                )
            )
        except Exception:  # noqa: BLE001 - reporting a request must never fail it
            logger.warning(
                "grafana_exchange_not_reported",
                extra={"component": COMPONENT, "purpose": purpose},
                exc_info=True,
            )

    def _retry_delay(self, attempt: int, response: httpx.Response | None) -> float:
        if response is not None:
            raw = response.headers.get("Retry-After")
            if raw:
                try:
                    return min(float(raw), MAX_RETRY_AFTER_SECONDS)
                except ValueError:
                    pass
        return float(self._backoff_seconds * (2 ** (attempt - 1)))

    def _error_for(
        self, response: httpx.Response, method: str, path: str, *, not_found: str
    ) -> GrafanaSourceError:
        code = response.status_code
        if code == 401:
            kind = contract.ERROR_AUTHENTICATION
        elif code == 403:
            kind = contract.ERROR_AUTHORIZATION
        elif code == 404:
            kind = not_found
        elif code == 429:
            kind = contract.ERROR_RATE_LIMITED
        elif code == 400 and path == QUERY_PATH:
            kind = contract.ERROR_QUERY_INVALID
        else:
            kind = contract.ERROR_SOURCE_HTTP
        detail = _message_of(response)
        suffix = f": {redact(detail, self._config.token)}" if detail else ""
        return GrafanaSourceError(kind, f"{method} {path} -> {code}{suffix}")

    def _json(self, response: httpx.Response, path: str) -> Any:
        try:
            return response.json()
        except ValueError as exc:
            raise GrafanaSourceError(
                contract.ERROR_RESPONSE_MALFORMED, f"{path}: response is not JSON"
            ) from exc

    def _log(
        self,
        method: str,
        path: str,
        attempt: int,
        status_code: int | None,
        started: float,
        *,
        reason: str | None = None,
    ) -> None:
        # Method, path, status and timing. Never a header, never a body.
        fields: dict[str, Any] = {
            "component": COMPONENT,
            "method": method,
            "grafana_path": path,
            "attempt": attempt,
            "elapsed_ms": round((time.perf_counter() - started) * 1000, 2),
        }
        if status_code is not None:
            fields["status_code"] = status_code
        if reason is not None:
            fields["reason"] = reason
            logger.warning("grafana_request_failed", extra=fields)
        else:
            logger.info("grafana_request", extra=fields)


def _status_failed(result: dict[str, Any]) -> bool:
    status = result.get("status")
    return isinstance(status, int) and status >= 400


def _message_of(response: httpx.Response) -> str:
    """Grafana's own short error message, bounded. Never the request."""
    try:
        body = response.json()
    except ValueError:
        return ""
    if isinstance(body, dict):
        message = body.get("message") or body.get("error")
        if isinstance(message, str):
            return message[:200]
    return ""


def _is_tls(exc: BaseException) -> bool:
    seen: set[int] = set()
    current: BaseException | None = exc
    while current is not None and id(current) not in seen:
        seen.add(id(current))
        if isinstance(current, ssl.SSLError) or "CERTIFICATE_VERIFY_FAILED" in str(current):
            return True
        current = current.__cause__ or current.__context__
    return False


__all__ = [
    "QUERY_PATH",
    "GrafanaClient",
    "GrafanaEndpoint",
    "GrafanaSourceError",
    "GrafanaWriteRefused",
    "ReadOnlyGrafanaTransport",
    "redact",
]
