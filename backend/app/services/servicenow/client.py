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

import hashlib
import io
import os
import re
import time
from collections.abc import Callable, Iterator, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from email.utils import parsedate_to_datetime
from typing import Any, BinaryIO

import httpx

from app.core.logging import get_logger
from app.services.servicenow import (
    access,
    answers,
    request_rules,
    request_url,
    timebase,
    zone_guard,
)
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
    ServiceNowResponseTooLargeError,
    ServiceNowTimeoutError,
    ServiceNowTruncatedResponseError,
    ServiceNowUnavailableError,
)
from app.services.servicenow.sanitizer import describe_request, sanitize_message

logger = get_logger(__name__)

ALLOWED_METHOD = "GET"


def _table_of(path: str) -> str | None:
    """The table a Table API list path reads, or None for any other endpoint."""
    prefix = TABLE_API_PREFIX + "/"
    if not path.startswith(prefix):
        return None
    rest = path[len(prefix) :]
    return rest.split("/", 1)[0] or None


_TIMESTAMP = re.compile(
    r"javascript:gs\.dateGenerate\('\d{4}-\d\d-\d\d','\d\d:\d\d:\d\d'\)"
    r"|\d{4}-\d\d-\d\d[ +]\d\d:\d\d:\d\d"
)
_IDENTITY = re.compile(r"[0-9a-f]{32}")


def query_shape(query: object) -> str | None:
    """A query with its timestamps and identities replaced - what it asks, not whom or when.

    ``sys_updated_on>=<T>^sys_updated_on<=<T>^ORDERBY...`` says "everything after a position"
    without saying which, so two requests of one table can be told apart in the log (the same
    path is not the same request) and nothing about the data leaks into it.
    """
    if not isinstance(query, str) or not query:
        return None
    return _IDENTITY.sub("<id>", _TIMESTAMP.sub("<T>", query))[:400]


def _attribution(params: dict[str, Any] | None) -> dict[str, Any]:
    """Who and why, for the log line of a request - never what was asked.

    The execution (``startup`` / ``scheduled`` / ``nightly`` / ``manual``), the run record, the
    purpose, the process, and the *shape* of the query: its form with every timestamp and
    identity masked (:func:`query_shape`), its page size and offset. The values of the query,
    the field list and the answer are not logged.
    """
    context = access.current()
    shape = params or {}
    return {
        "sn_context": context.name if context else None,
        "sn_run_id": context.run_id if context else None,
        "sn_purpose": context.purpose if context else None,
        "sn_has_query": bool(shape.get("sysparm_query")),
        "sn_query_shape": query_shape(shape.get("sysparm_query")),
        "sn_time_trace": timebase.trace_of(shape.get("sysparm_query")),
        "sn_limit": shape.get("sysparm_limit"),
        "sn_offset": shape.get("sysparm_offset", 0),
        "pid": os.getpid(),
    }


#: Transient conditions worth one bounded retry. 4xx client errors are never
#: retried: a 401 will not become a 200, and retrying it can lock an account.
RETRYABLE_STATUS_CODES = frozenset({429, 502, 503, 504})

MAX_RETRY_AFTER_SECONDS = 30.0


def server_date(response: httpx.Response) -> datetime | None:
    """The instance's own clock, from the ``Date`` header of an answer (UTC, whole seconds).

    The header is always in GMT (RFC 9110), whatever zone the instance or the account shows people.
    It is read, never trusted for a decision: nothing is stored or compared on it. It is there so
    that the clock of the two systems can be put side by side from the answers that were received
    anyway (the request log and :mod:`app.jobs.servicenow_time_canary`).
    """
    raw = response.headers.get("Date")
    if not raw:
        return None
    try:
        parsed = parsedate_to_datetime(raw)
    except (TypeError, ValueError):
        return None
    return parsed.astimezone(UTC) if parsed.tzinfo else parsed.replace(tzinfo=UTC)


class ReadOnlyTransport(httpx.BaseTransport):
    """Transport wrapper that permits a GET to the configured instance, from an authorized context.

    This is the last point before the network. It repeats the checks the client's own entry
    points make (:mod:`app.services.servicenow.access`), so whatever reaches the underlying
    HTTP client - a retry, a method added later, a caller that skips the client's methods -
    meets them too: nothing leaves unless the caller is inside the scheduled synchronisation,
    the nightly comparison or a manual tool; nothing but a GET leaves; and nothing leaves for
    any host but the one the client was configured for.
    """

    def __init__(self, inner: httpx.BaseTransport, *, host: str | None = None) -> None:
        self._inner = inner
        self._host = host.lower() if host else None

    def handle_request(self, request: httpx.Request) -> httpx.Response:
        if request.method.upper() != ALLOWED_METHOD:
            # Raised before delegating, so the write never reaches the socket.
            raise ServiceNowReadOnlyViolation(
                "CloudVision is read-only toward ServiceNow; refused "
                f"{request.method.upper()} {request.url.path}"
            )
        what = describe_request(request.method.upper(), request.url.path)
        context = access.require_authorization(what)
        # A request for another host consumes nothing: it is refused before it is counted.
        host = (request.url.host or "").lower()
        if self._host is not None and host != self._host:
            access.refuse_foreign_host(what)
        # A request whose parameters, fields or query are malformed is the same kind of thing as a
        # request for the wrong host: it never leaves and spends nothing. Checked on the final URL,
        # not on what the caller meant to build (see :mod:`request_rules`).
        request_rules.require_valid(str(request.url))
        # Count the attempt before it leaves - a failed or repeated one is counted like any other
        # - and, where the run allows one request per table, refuse the second.
        table = _table_of(request.url.path)
        if table is not None:
            access.count_attempt(table)
        # The durable budget: nothing leaves unless the slot admits it (a request the gate refuses
        # never left, so it is not an attempt either).
        try:
            admission = access.admit_dispatch(
                request.url.path, self._host or host, url=request_url.exact_url(request.url)
            )
        except BaseException:
            if table is not None:
                access.cancel_attempt(table)
            raise
        # Say who is asking in the source's own transaction log (its user-agent column).
        request.headers["User-Agent"] = access.user_agent(context)
        try:
            response = self._inner.handle_request(request)
        except BaseException as error:
            access.finish_dispatch(admission, error=type(error).__name__)
            raise
        access.finish_dispatch(admission, status_code=response.status_code)
        return response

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
        transport=ReadOnlyTransport(inner, host=config.host),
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


#: ``RecordsPage.total_state``: the instance sent a usable ``X-Total-Count``.
TOTAL_PRESENT = "present"
#: ... sent none (the header is absent).
TOTAL_ABSENT = "absent"
#: ... sent one that is not a non-negative integer.
TOTAL_MALFORMED = "malformed"


@dataclass(frozen=True)
class RecordsPage:
    """One list answer, with everything it said about itself.

    The rows are only part of an answer. ``X-Total-Count`` says how many rows match the query, and
    a ``Link`` header with ``rel="next"`` says there are more. A reader that keeps the rows and
    drops the rest cannot tell a window that fitted from one that was cut off, so both travel with
    the rows (see :mod:`app.services.servicenow.completeness`, which judges them).
    """

    rows: list[dict[str, Any]]
    #: The instance's count of matching rows; None when it sent none or sent one that is not a
    #: non-negative integer (``total_state`` says which).
    total: int | None
    total_state: str = TOTAL_PRESENT
    #: The answer carried a ``Link`` header naming a next page.
    has_next: bool = False


@dataclass(frozen=True)
class AttachmentDownload:
    """What :meth:`ServiceNowClient.download_attachment` received."""

    #: Bytes written to the sink - after transport decompression: the file's own length.
    byte_count: int
    #: SHA-256 of those bytes, lower-case hex.
    sha256: str
    content_type: str | None
    #: The ``Content-Length`` the response declared, if any (the *encoded* length when the
    #: body was content-encoded).
    declared_length: int | None
    content_encoded: bool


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
        #: The instance's clock as of the last answer it sent (None before one, or with no header).
        self.server_date: datetime | None = None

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

        It is also where a request is refused while a user's HTTP request is being
        served (:mod:`app.services.servicenow.access`): before any I/O, and with an error
        that is not a :class:`ServiceNowError`.
        """
        access.require_authorization(describe_request(ALLOWED_METHOD, path))
        # Where the run allows one request per table, a failed request is not repeated: the
        # table is tried again by the next round, from the position it still holds.
        attempts = self._config.max_retries + 1 if access.retries_allowed() else 1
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
                instance_clock = server_date(response)
                if instance_clock is not None:
                    self.server_date = instance_clock
                logger.info(
                    "servicenow_request",
                    extra={
                        "component": "servicenow",
                        "operation": "get",
                        "sn_path": path,
                        "status_code": response.status_code,
                        "elapsed_ms": elapsed_ms,
                        "attempt": attempt,
                        "sn_server_date": instance_clock.isoformat() if instance_clock else None,
                        **_attribution(params),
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
    def _parse_result(
        response: httpx.Response, path: str, *, expect_list: bool, keep_bytes: int = 0
    ) -> Any:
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
        if expect_list:
            # How many rows came back is the first thing to look at when a window looks quiet:
            # ``{"result": []}`` is an answer, and the table's last request keeps that it was one.
            access.note_rows(
                len(result), lambda: answers.keep_answer(response.text, result, keep_bytes)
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
        if display_value == "all":
            # Every reference of a two-sided answer carries the address of the record it points at
            # (``link``): a URL nobody reads - the identity is ``value``, the name is
            # ``display_value`` - and about a third of the bytes of an answer (measured on the
            # demonstration instance: 20 715 bytes become 14 397 for twenty incidents). The shape is
            # otherwise the same, so it is dropped from every such read. A one-sided read
            # (``false``) is left alone: without the link a reference arrives as a bare string, a
            # shape that not all of its readers take.
            params["sysparm_exclude_reference_link"] = "true"
        return params

    # -- read operations ---------------------------------------------------

    def get_records(
        self,
        table: str,
        *,
        query: str | None = None,
        fields: Sequence[str] | None = None,
        limit: int | None = 100,
        offset: int = 0,
        display_value: bool | str = False,
    ) -> list[dict[str, Any]]:
        """Read a page of records from a table.

        ``limit=None`` sends no ``sysparm_limit`` at all: the instance answers with its own default
        page (10,000 rows), and the hourly pull is judged against that
        (:data:`app.services.servicenow.completeness.SERVER_DEFAULT_LIMIT`).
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
        rows = self._parse_result(
            response, path, expect_list=True, keep_bytes=self._config.last_answer_bytes
        )
        zone_guard.check(query, display_value, rows)
        return rows

    def get_records_envelope(
        self,
        table: str,
        *,
        query: str | None = None,
        fields: Sequence[str] | None = None,
        limit: int | None = 100,
        offset: int = 0,
        display_value: bool | str = False,
    ) -> RecordsPage:
        """Read a page of records together with everything the answer said about itself.

        The total comes from the Table API's ``X-Total-Count`` header, which counts every row
        matching the query rather than the page. It is ``None`` when the instance did not send one
        or sent one that is not a non-negative integer, and ``total_state`` says which: a page's
        length is not a total, and reporting it as one would make "the first hundred" look like
        "all". A ``Link`` header naming a next page is kept as ``has_next`` - the reader decides
        what to do with it; this method never follows it.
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
        records = self._parse_result(
            response, path, expect_list=True, keep_bytes=self._config.last_answer_bytes
        )
        zone_guard.check(query, display_value, records)
        raw_total = response.headers.get("X-Total-Count")
        total: int | None = None
        state = TOTAL_ABSENT
        if raw_total is not None:
            state = TOTAL_MALFORMED
            try:
                parsed = int(raw_total)
            except ValueError:
                parsed = -1
            if parsed >= 0:
                total, state = parsed, TOTAL_PRESENT
        return RecordsPage(
            rows=records,
            total=total,
            total_state=state,
            has_next="next" in response.links,
        )

    def get_records_page(
        self,
        table: str,
        *,
        query: str | None = None,
        fields: Sequence[str] | None = None,
        limit: int | None = 100,
        offset: int = 0,
        display_value: bool | str = False,
    ) -> tuple[list[dict[str, Any]], int | None]:
        """Read a page of records together with the source's total for the query.

        Only the rows and the count: a caller that must know whether the answer is the whole
        window reads :meth:`get_records_envelope`, which also keeps a ``Link`` to a next page and
        says why a count is missing.
        """
        page = self.get_records_envelope(
            table,
            query=query,
            fields=fields,
            limit=limit,
            offset=offset,
            display_value=display_value,
        )
        return page.rows, page.total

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

    def get_attachment_file(
        self, attachment_id: str, *, max_bytes: int | None = None
    ) -> tuple[bytes, str | None]:
        """Read one attachment's bytes by its stable identity, and its content type.

        With ``max_bytes`` the body is **streamed** and counted as it arrives (see
        :meth:`download_attachment`); without it the whole body is read. Either way it
        is the same GET, retries and error mapping as every other read, through the
        same transport that refuses every other verb.
        """
        path = self._attachment_path(attachment_id)
        if max_bytes is None:
            response = self._get(path, headers={"Accept": "*/*"})
            return response.content, response.headers.get("Content-Type")
        sink = io.BytesIO()
        download = self.download_attachment(attachment_id, sink, max_bytes=max_bytes)
        return sink.getvalue(), download.content_type

    @staticmethod
    def _attachment_path(attachment_id: str) -> str:
        # The identity is checked as alphanumeric before it is placed in a path;
        # nothing else about the request comes from a caller.
        if not attachment_id or not attachment_id.isalnum():
            raise ServiceNowResponseError(f"Invalid attachment id: {attachment_id!r}")
        return f"/api/now/attachment/{attachment_id}/file"

    def download_attachment(
        self, attachment_id: str, sink: BinaryIO, *, max_bytes: int
    ) -> AttachmentDownload:
        """Stream one attachment's bytes into ``sink``, counting and hashing as they arrive.

        The limit is on the bytes **actually received** (after any transport
        decompression), never on what a header or a record claimed:

        * a declared length over the limit is refused before a byte is read - unless the
          body is content-encoded, when ``Content-Length`` is the *compressed* length and
          says nothing about the file;
        * a body that crosses the limit is abandoned at that moment and never read to the
          end, so an oversized file is not held, or even transferred, in full;
        * a body shorter than an identity-encoded ``Content-Length`` declared, or one the
          transport reports as cut off, is a :class:`ServiceNowTruncatedResponseError`.

        ``sink`` is reset at the start of every attempt, so a retry after a partial body
        never leaves the first attempt's bytes in front of the second's. Nothing is written
        to it after an error. Memory is bounded by a chunk: the caller chooses where the
        bytes go (a buffer, a temporary file).
        """
        path = self._attachment_path(attachment_id)
        access.require_authorization(describe_request(ALLOWED_METHOD, path))
        attempts = self._config.max_retries + 1
        last_error: Exception | None = None
        for attempt in range(1, attempts + 1):
            started = time.perf_counter()
            sink.seek(0)
            sink.truncate(0)
            digest = hashlib.sha256()
            received = 0
            try:
                with self._http.stream("GET", path, headers={"Accept": "*/*"}) as response:
                    logger.info(
                        "servicenow_request",
                        extra={
                            "component": "servicenow",
                            "operation": "get",
                            "sn_path": path,
                            "status_code": response.status_code,
                            "elapsed_ms": round((time.perf_counter() - started) * 1000, 2),
                            "attempt": attempt,
                            **_attribution(None),
                        },
                    )
                    if response.status_code in RETRYABLE_STATUS_CODES:
                        last_error = self._error_for_status(response, path)
                        if attempt < attempts:
                            self._sleep(self._retry_delay(attempt, response))
                            continue
                        raise last_error
                    self._raise_for_status(response, path)
                    encoding = response.headers.get("Content-Encoding", "identity").lower()
                    encoded = encoding not in ("", "identity")
                    declared_text = response.headers.get("Content-Length")
                    declared = (
                        int(declared_text)
                        if declared_text is not None and declared_text.isdigit()
                        else None
                    )
                    if declared is not None and not encoded and declared > max_bytes:
                        raise ServiceNowResponseTooLargeError(
                            f"the file declares {declared} bytes, over the {max_bytes} allowed"
                        )
                    for chunk in response.iter_bytes():
                        received += len(chunk)
                        if received > max_bytes:
                            raise ServiceNowResponseTooLargeError(
                                f"the file is larger than the {max_bytes} bytes allowed"
                            )
                        digest.update(chunk)
                        sink.write(chunk)
                    if declared is not None and not encoded and received != declared:
                        raise ServiceNowTruncatedResponseError(
                            f"the file ended after {received} of the {declared} bytes declared"
                        )
                    return AttachmentDownload(
                        byte_count=received,
                        sha256=digest.hexdigest(),
                        content_type=response.headers.get("Content-Type"),
                        declared_length=declared,
                        content_encoded=encoded,
                    )
            except httpx.TimeoutException as exc:
                last_error = ServiceNowTimeoutError(
                    f"ServiceNow request timed out: {describe_request(ALLOWED_METHOD, path)}"
                )
                self._log_failure(path, attempt, "timeout", exc)
            except httpx.RemoteProtocolError as exc:
                # The peer closed the connection before the body was complete.
                last_error = ServiceNowTruncatedResponseError(
                    f"ServiceNow ended a file early: {describe_request(ALLOWED_METHOD, path)}"
                )
                self._log_failure(path, attempt, "truncated", exc)
            except httpx.HTTPError as exc:
                last_error = ServiceNowConnectionError(
                    f"ServiceNow request failed: {describe_request(ALLOWED_METHOD, path)} "
                    f"({sanitize_message(type(exc).__name__)})"
                )
                self._log_failure(path, attempt, "connection_error", exc)
            if attempt < attempts:
                self._sleep(self._retry_delay(attempt, None))
                continue
            raise last_error
        raise last_error or ServiceNowConnectionError("ServiceNow request failed")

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
    "TOTAL_ABSENT",
    "TOTAL_MALFORMED",
    "TOTAL_PRESENT",
    "ReadOnlyTransport",
    "RecordsPage",
    "ServiceNowClient",
    "build_http_client",
]
