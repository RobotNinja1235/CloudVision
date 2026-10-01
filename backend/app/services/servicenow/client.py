"""Strictly read-only ServiceNow Table API client.

CloudVision must never create, update or delete a ServiceNow record. Two
independent layers enforce that:

1. **Surface** - the client exposes only read operations. There is no
   ``request(method, ...)`` helper, and no ``create``/``update``/``delete``
   method exists to be called by accident.
2. **Transport** - :class:`ReadOnlyTransport` wraps the real HTTPX transport
   and raises :class:`ServiceNowReadOnlyViolation` for any method other than
   GET, *before* a single byte reaches the network. Even code that reaches
   past the public surface and uses the underlying ``httpx.Client`` directly
   cannot write.
"""

from __future__ import annotations

import time
from collections.abc import Callable, Iterator, Sequence
from typing import Any

import httpx

from app.core.logging import get_logger
from app.services.servicenow.config import (
    TABLE_API_PREFIX,
    ServiceNowConfig,
    validate_table_name,
)
from app.services.servicenow.exceptions import (
    ServiceNowAuthenticationError,
    ServiceNowAuthorizationError,
    ServiceNowConnectionError,
    ServiceNowError,
    ServiceNowNotFoundError,
    ServiceNowRateLimitError,
    ServiceNowReadOnlyViolation,
    ServiceNowResponseError,
    ServiceNowTimeoutError,
    ServiceNowUnavailableError,
)
from app.services.servicenow.sanitizer import describe_request, sanitize_message

logger = get_logger(__name__)

ALLOWED_METHOD = "GET"

#: Transient conditions worth one bounded retry. 4xx client errors are never
#: retried: a 401 will not become a 200, and retrying it can lock an account.
RETRYABLE_STATUS_CODES = frozenset({429, 502, 503, 504})

MAX_RETRY_AFTER_SECONDS = 30.0


class ReadOnlyTransport(httpx.BaseTransport):
    """Transport wrapper that permits GET and nothing else."""

    def __init__(self, inner: httpx.BaseTransport) -> None:
        self._inner = inner

    def handle_request(self, request: httpx.Request) -> httpx.Response:
        if request.method.upper() != ALLOWED_METHOD:
            # Raised before delegating, so the write never reaches the socket.
            raise ServiceNowReadOnlyViolation(
                "CloudVision is read-only toward ServiceNow; refused "
                f"{request.method.upper()} {request.url.path}"
            )
        return self._inner.handle_request(request)

    def close(self) -> None:
        self._inner.close()


def build_http_client(
    config: ServiceNowConfig,
    transport: httpx.BaseTransport | None = None,
) -> httpx.Client:
    """Create the HTTPX client, always behind :class:`ReadOnlyTransport`."""
    inner = transport if transport is not None else httpx.HTTPTransport(verify=config.verify_tls)
    return httpx.Client(
        base_url=config.base_url,
        transport=ReadOnlyTransport(inner),
        # Credentials are attached by HTTPX per request; they are never part
        # of the URL and never appear in the repr of the client.
        auth=httpx.BasicAuth(config.username, config.password),
        timeout=httpx.Timeout(
            connect=config.connect_timeout_seconds,
            read=config.read_timeout_seconds,
            write=config.connect_timeout_seconds,
            pool=config.connect_timeout_seconds,
        ),
        headers={"Accept": "application/json"},
        follow_redirects=False,
    )


class ServiceNowClient:
    """Read-only access to the ServiceNow Table API."""

    def __init__(
        self,
        config: ServiceNowConfig,
        *,
        transport: httpx.BaseTransport | None = None,
        sleep: Callable[[float], None] = time.sleep,
    ) -> None:
        self._config = config
        self._http = build_http_client(config, transport=transport)
        self._sleep = sleep

    # -- lifecycle ---------------------------------------------------------

    def close(self) -> None:
        self._http.close()

    def __enter__(self) -> ServiceNowClient:
        return self

    def __exit__(self, *exc_info: object) -> None:
        self.close()

    def __repr__(self) -> str:  # pragma: no cover - trivial
        return f"ServiceNowClient(host={self._config.host!r})"

    @property
    def host(self) -> str:
        return self._config.host

    # -- transport ---------------------------------------------------------

    def _get(
        self,
        path: str,
        params: dict[str, Any] | None = None,
        headers: dict[str, str] | None = None,
    ) -> httpx.Response:
        """Perform one GET with bounded retries.

        This is the only method in the package that performs network I/O, and
        it hard-codes the HTTP verb. `headers` are added to the client's own for
        this request only (the attachment endpoint serves files, not JSON).
        """
        attempts = self._config.max_retries + 1
        last_error: Exception | None = None

        for attempt in range(1, attempts + 1):
            started = time.perf_counter()
            try:
                response = self._http.get(path, params=params, headers=headers)
            except httpx.TimeoutException as exc:
                last_error = ServiceNowTimeoutError(
                    f"ServiceNow request timed out: {describe_request(ALLOWED_METHOD, path)}"
                )
                self._log_failure(path, attempt, "timeout", exc)
            except httpx.HTTPError as exc:
                last_error = ServiceNowConnectionError(
                    f"ServiceNow request failed: {describe_request(ALLOWED_METHOD, path)} "
                    f"({sanitize_message(type(exc).__name__)})"
                )
                self._log_failure(path, attempt, "connection_error", exc)
            else:
                elapsed_ms = round((time.perf_counter() - started) * 1000, 2)
                logger.info(
                    "servicenow_request",
                    extra={
                        "component": "servicenow",
                        "operation": "get",
                        "sn_path": path,
                        "status_code": response.status_code,
                        "elapsed_ms": elapsed_ms,
                        "attempt": attempt,
                    },
                )
                if response.status_code not in RETRYABLE_STATUS_CODES:
                    self._raise_for_status(response, path)
                    return response

                last_error = self._error_for_status(response, path)
                if attempt < attempts:
                    self._sleep(self._retry_delay(attempt, response))
                    continue
                raise last_error

            if attempt < attempts:
                self._sleep(self._retry_delay(attempt, None))
                continue
            raise last_error

        raise last_error or ServiceNowConnectionError("ServiceNow request failed")

    def _retry_delay(self, attempt: int, response: httpx.Response | None) -> float:
        """Honour ``Retry-After`` when present, else bounded exponential backoff."""
        if response is not None:
            raw = response.headers.get("Retry-After")
            if raw:
                try:
                    return min(float(raw), MAX_RETRY_AFTER_SECONDS)
                except ValueError:
                    pass
        return self._config.retry_backoff_seconds * (2 ** (attempt - 1))

    def _log_failure(self, path: str, attempt: int, reason: str, exc: Exception) -> None:
        logger.warning(
            "servicenow_request_failed",
            extra={
                "component": "servicenow",
                "operation": "get",
                "sn_path": path,
                "reason": reason,
                "attempt": attempt,
                "error_type": type(exc).__name__,
            },
        )

    @staticmethod
    def _error_for_status(response: httpx.Response, path: str) -> Exception:
        detail = describe_request(ALLOWED_METHOD, path, response.status_code)
        status = response.status_code
        if status == 401:
            return ServiceNowAuthenticationError(f"ServiceNow authentication failed: {detail}")
        if status == 403:
            return ServiceNowAuthorizationError(f"ServiceNow access denied: {detail}")
        if status == 404:
            return ServiceNowNotFoundError(f"ServiceNow resource not found: {detail}")
        if status == 429:
            return ServiceNowRateLimitError(f"ServiceNow rate limit reached: {detail}")
        if status >= 500:
            return ServiceNowUnavailableError(f"ServiceNow is unavailable: {detail}")
        return ServiceNowResponseError(f"Unexpected ServiceNow response: {detail}")

    def _raise_for_status(self, response: httpx.Response, path: str) -> None:
        if response.status_code >= 400:
            raise self._error_for_status(response, path)

    # -- payload parsing ---------------------------------------------------

    @staticmethod
    def _parse_result(response: httpx.Response, path: str, *, expect_list: bool) -> Any:
        try:
            payload = response.json()
        except ValueError as exc:
            raise ServiceNowResponseError(
                "ServiceNow returned a non-JSON body: "
                f"{describe_request(ALLOWED_METHOD, path, response.status_code)}"
            ) from exc

        if not isinstance(payload, dict) or "result" not in payload:
            raise ServiceNowResponseError(
                "ServiceNow response is missing the result key: "
                f"{describe_request(ALLOWED_METHOD, path, response.status_code)}"
            )

        result = payload["result"]
        if expect_list and not isinstance(result, list):
            raise ServiceNowResponseError(
                f"Expected a list result from {describe_request(ALLOWED_METHOD, path)}, "
                f"got {type(result).__name__}"
            )
        if not expect_list and not isinstance(result, dict):
            raise ServiceNowResponseError(
                f"Expected an object result from {describe_request(ALLOWED_METHOD, path)}, "
                f"got {type(result).__name__}"
            )
        return result

    @staticmethod
    def _build_params(
        *,
        query: str | None,
        fields: Sequence[str] | None,
        limit: int | None,
        offset: int | None,
        display_value: bool | str,
    ) -> dict[str, Any]:
        """Assemble only known Table API parameters; omit empty values.

        Raw values are the default: CloudVision stores source values
        deterministically and must not build its schema around display labels.
        """
        params: dict[str, Any] = {}
        if query:
            params["sysparm_query"] = query
        if fields:
            params["sysparm_fields"] = ",".join(fields)
        if limit is not None:
            params["sysparm_limit"] = limit
        if offset:
            params["sysparm_offset"] = offset
        if isinstance(display_value, str):
            params["sysparm_display_value"] = display_value
        else:
            params["sysparm_display_value"] = "true" if display_value else "false"
        return params

    # -- read operations ---------------------------------------------------

    def get_records(
        self,
        table: str,
        *,
        query: str | None = None,
        fields: Sequence[str] | None = None,
        limit: int = 100,
        offset: int = 0,
        display_value: bool | str = False,
    ) -> list[dict[str, Any]]:
        """Read a page of records from a table."""
        path = f"{TABLE_API_PREFIX}/{validate_table_name(table)}"
        response = self._get(
            path,
            self._build_params(
                query=query,
                fields=fields,
                limit=limit,
                offset=offset,
                display_value=display_value,
            ),
        )
        return self._parse_result(response, path, expect_list=True)

    def get_records_page(
        self,
        table: str,
        *,
        query: str | None = None,
        fields: Sequence[str] | None = None,
        limit: int = 100,
        offset: int = 0,
        display_value: bool | str = False,
    ) -> tuple[list[dict[str, Any]], int | None]:
        """Read a page of records together with the source's total for the query.

        The total comes from the Table API's ``X-Total-Count`` header, which
        counts every row matching the query rather than the page. ``None`` when
        the instance did not send one: a page's length is not a total, and
        reporting it as one would make "the first hundred" look like "all".
        """
        path = f"{TABLE_API_PREFIX}/{validate_table_name(table)}"
        response = self._get(
            path,
            self._build_params(
                query=query,
                fields=fields,
                limit=limit,
                offset=offset,
                display_value=display_value,
            ),
        )
        records = self._parse_result(response, path, expect_list=True)
        raw_total = response.headers.get("X-Total-Count")
        try:
            total = int(raw_total) if raw_total is not None else None
        except ValueError:
            total = None
        return records, total

    def get_record(
        self,
        table: str,
        sys_id: str,
        *,
        fields: Sequence[str] | None = None,
        display_value: bool | str = False,
    ) -> dict[str, Any]:
        """Read one record by its stable ServiceNow identity."""
        validated_table = validate_table_name(table)
        if not sys_id or not sys_id.isalnum():
            raise ServiceNowResponseError(f"Invalid sys_id: {sys_id!r}")
        path = f"{TABLE_API_PREFIX}/{validated_table}/{sys_id}"
        response = self._get(
            path,
            self._build_params(
                query=None,
                fields=fields,
                limit=None,
                offset=None,
                display_value=display_value,
            ),
        )
        return self._parse_result(response, path, expect_list=False)

    def get_attachment_file(self, attachment_id: str) -> tuple[bytes, str | None]:
        """Read one attachment's bytes by its stable identity, and its content type.

        The same GET, retries and error mapping as every other read, through the
        same transport that refuses every other verb. The identity is checked as
        alphanumeric before it is placed in a path; nothing else about the request
        comes from a caller.
        """
        if not attachment_id or not attachment_id.isalnum():
            raise ServiceNowResponseError(f"Invalid attachment id: {attachment_id!r}")
        path = f"/api/now/attachment/{attachment_id}/file"
        response = self._get(path, headers={"Accept": "*/*"})
        return response.content, response.headers.get("Content-Type")

    def table_exists(self, table: str) -> bool:
        """Whether the Table API exposes this table to the configured account.

        A 403 counts as not usable: the table may exist, but CloudVision
        cannot read it, which is what matters for discovery.
        """
        try:
            self.get_records(table, fields=["sys_id"], limit=1)
        except (ServiceNowNotFoundError, ServiceNowAuthorizationError):
            return False
        return True

    def get_table_sample(
        self,
        table: str,
        *,
        fields: Sequence[str] | None = None,
        display_value: bool | str = False,
    ) -> dict[str, Any] | None:
        """Read a single record to inspect its structure, or None if empty."""
        records = self.get_records(
            table,
            fields=fields,
            limit=self._config.discovery_limit,
            display_value=display_value,
        )
        return records[0] if records else None

    def get_table_hierarchy(self, table: str, *, max_depth: int = 10) -> list[str]:
        """Return the table plus its ancestors, nearest first.

        ServiceNow records a column in ``sys_dictionary`` against the table
        that *declares* it. Most operational tables extend ``task``, so a
        query for ``change_request`` alone returns only change-specific
        columns and misses ``state``, ``number``, ``sys_updated_on`` and the
        rest. Walking ``sys_db_object.super_class`` is what makes inherited
        columns discoverable.

        Falls back to the table alone when the schema tables are unreadable.
        """
        names = [validate_table_name(table)]
        current = names[0]
        for _ in range(max_depth):
            try:
                rows = self.get_records(
                    "sys_db_object",
                    query=f"name={current}",
                    fields=["name", "super_class"],
                    limit=1,
                )
            except ServiceNowError:
                break
            if not rows:
                break

            parent_id = rows[0].get("super_class")
            if isinstance(parent_id, dict):
                parent_id = parent_id.get("value")
            if not parent_id:
                break

            try:
                parents = self.get_records(
                    "sys_db_object",
                    query=f"sys_id={parent_id}",
                    fields=["name"],
                    limit=1,
                )
            except ServiceNowError:
                break
            if not parents:
                break

            parent_name = parents[0].get("name")
            if isinstance(parent_name, dict):
                parent_name = parent_name.get("value")
            parent_name = str(parent_name or "")
            # Guard against a cyclic or self-referencing hierarchy.
            if not parent_name or parent_name in names:
                break

            names.append(parent_name)
            current = parent_name

        return names

    def get_dictionary_entries(
        self, table: str, *, include_inherited: bool = True
    ) -> list[dict[str, Any]]:
        """Read ``sys_dictionary`` metadata describing the columns of a table.

        Inherited columns are included by default; see
        :meth:`get_table_hierarchy` for why that matters.
        """
        tables = (
            self.get_table_hierarchy(table) if include_inherited else [validate_table_name(table)]
        )
        return self.get_records(
            "sys_dictionary",
            query=f"nameIN{','.join(tables)}^ORDERBYelement",
            fields=[
                "name",
                "element",
                "column_label",
                "internal_type",
                "reference",
                "max_length",
                "active",
            ],
            limit=2000,
            display_value="all",
        )

    def get_choice_entries(self, table: str, element: str) -> list[dict[str, Any]]:
        """Read ``sys_choice`` values for one field, narrowly filtered."""
        return self.get_records(
            "sys_choice",
            query=(
                f"name={validate_table_name(table)}"
                f"^element={validate_table_name(element)}^ORDERBYvalue"
            ),
            fields=["name", "element", "value", "label", "inactive", "language"],
            limit=200,
        )

    def iter_records(
        self,
        table: str,
        *,
        query: str | None = None,
        fields: Sequence[str] | None = None,
        page_size: int | None = None,
        max_records: int | None = None,
    ) -> Iterator[dict[str, Any]]:
        """Yield records page by page.

        Foundation for the later historical import and incremental sync.
        Phase 02 never uses it to pull a full dataset.
        """
        # `or` would treat an explicit 0 as "unset" and silently paginate by
        # the configured default, so the fallback is keyed on None.
        size = self._config.page_size if page_size is None else page_size
        if size <= 0:
            raise ValueError("page_size must be positive")

        offset = 0
        yielded = 0
        while True:
            page = self.get_records(table, query=query, fields=fields, limit=size, offset=offset)
            if not page:
                return
            for record in page:
                yield record
                yielded += 1
                if max_records is not None and yielded >= max_records:
                    return
            # A short page means the server has nothing left to give.
            if len(page) < size:
                return
            offset += size


__all__ = [
    "ALLOWED_METHOD",
    "RETRYABLE_STATUS_CODES",
    "ReadOnlyTransport",
    "ServiceNowClient",
    "build_http_client",
]
