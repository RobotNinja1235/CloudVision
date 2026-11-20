"""Who may ask ServiceNow - and the one place that says no.

CloudVision reads ServiceNow from exactly three kinds of execution:

* the **scheduled synchronisation** - at start-up (``startup``) and on its interval
  (``scheduled``), through the single scheduler process;
* the **nightly comparison** - 03:00 Asia/Jerusalem (``nightly``), through the same process;
* an **explicit manual tool** (``manual``) - an operator's command line
  (``python -m app.jobs...``).

It is never read *because a person used the application*: loading the coordination page,
a filter, the browser's background load, opening a record, a section, previewing or
downloading a file, polling, a health check, a retry of a failed local request - none of
these may cause a request to ServiceNow, directly or through a fallback, a lazy lookup, an
error handler or a task the request started.

**The default is no.** A request leaves only from code that has *entered* one of those
contexts (:func:`synchronization`). The absence of a mark that says "this is an HTTP
request" grants nothing: a thread nobody gave a context to - a ``threading.Thread`` an
endpoint started, a stray script, a test - is refused like any other caller. The check runs
in the ServiceNow client before any I/O, and again in its transport, so code that reaches
past the client's methods meets it too. Its error is deliberately *not* a
:class:`ServiceNowError`, so no ``except ServiceNowError`` can turn the refusal into an
ordinary "ServiceNow is down" answer, and every refusal is logged
(``servicenow_policy_violation``) with what was attempted.

An HTTP request can never grant itself a context: the HTTP layer marks each request it
serves (:func:`enter_http_request`), which also clears whatever context the request task
inherited, and :func:`synchronization` refuses to be entered while that mark is set. The
context travels with the work it covers - into the pool threads of a synchronisation
(:func:`submit`) - and nowhere else; it is a context variable, so concurrent tasks do not
share it.

What a context may also carry is a **dispatch gate** (:mod:`app.services.servicenow.dispatch`):
the transport asks it, for every GET, whether the slot's budget for that request is still there, and
a request it does not admit never leaves. The scheduler's contexts get one that enforces the hourly
claims; a manual tool gets one that either shares that budget or records, as an explicit unbudgeted
action, everything it sends. A context with no gate (a test, a script of the code's own) is checked
only by the per-execution ledger.

What a context also carries is *attribution*: which execution (``startup`` / ``scheduled``
/ ``nightly`` / ``manual``), which run record, and which purpose (a delta scan, a parent
refresh, an attachment download, a version revalidation, a reconciliation inventory, the
files' list for the window, schema discovery) every request was made for. The client logs them
with each request, so a request in the source's own logs can be traced to the run that made it.
"""

from __future__ import annotations

import contextlib
import contextvars
import threading
from collections.abc import Callable, Iterator
from concurrent.futures import Executor, Future
from contextvars import ContextVar, Token
from dataclasses import dataclass, field, replace
from typing import Any

from app.core.logging import get_logger
from app.services.servicenow import dispatch
from app.services.servicenow.exceptions import (
    ServiceNowDuplicateRequestPrevented,
    ServiceNowPolicyViolation,
)

logger = get_logger(__name__)

#: The only contexts that may read ServiceNow.
CONTEXT_STARTUP = "startup"
CONTEXT_SCHEDULED = "scheduled"
CONTEXT_NIGHTLY = "nightly"
CONTEXT_MANUAL = "manual"
AUTHORIZED_CONTEXTS = frozenset(
    {CONTEXT_STARTUP, CONTEXT_SCHEDULED, CONTEXT_NIGHTLY, CONTEXT_MANUAL}
)

#: Why a request is made. Attribution only: it never grants anything.
PURPOSE_DELTA_SCAN = "delta_scan"
PURPOSE_PARENT_REFRESH = "parent_refresh"
PURPOSE_ATTACHMENT_DOWNLOAD = "attachment_download"
PURPOSE_VERSION_REVALIDATION = "version_revalidation"
PURPOSE_RECONCILIATION = "reconciliation_inventory"
PURPOSE_SCHEMA = "schema_discovery"
PURPOSE_COMPARE = "manual_comparison"
#: The one list of the files of the activities from last week to next month, read every cycle.
PURPOSE_FILES_WINDOW = "files_window_list"
#: The customer-visible journal of tickets that may have been answered, read to find the first
#: answer's moment (the Tickets dashboard's first-response time).
PURPOSE_FIRST_RESPONSE = "first_response"
#: The catalogue variables of request items whose form has not been read or has changed (the
#: Requests dashboard's urgent flag, project and resources).
PURPOSE_REQUEST_VARIABLES = "request_variables"
#: The SLAs attached to tickets (`task_sla`) and the names of the definitions (`contract_sla`),
#: read to tell which tickets carry the SLA the False Urgent card is about.
PURPOSE_SLA_MATCHES = "sla_matches"
#: The hourly feeds: each of the tables the record-facts steps need (journal, SLAs, request
#: answers, users and definitions), read once per round, by time, for every consumer.
PURPOSE_FEEDS = "feed_sync"
#: The general sync (the owner, 2026-11-10): the one pass over the last twelve months, in pages,
#: that
#: a database starts with before the hourly sync has a position to read from.
PURPOSE_GENERAL_SYNC = "general_sync"

#: The purposes of the regular pull - what the hourly rounds ask for - as against the tools an
#: operator runs now and then (schema discovery, a comparison, the nightly inventory). Only these
#: are kept as a table's "last request" (:mod:`app.services.sync.servicenow_queries`): a tool's
#: one-off read of ``incident`` must not take the place of the request the schedule sends.
REGULAR_PURPOSES = frozenset(
    {
        PURPOSE_DELTA_SCAN,
        PURPOSE_PARENT_REFRESH,
        PURPOSE_VERSION_REVALIDATION,
        PURPOSE_FILES_WINDOW,
        PURPOSE_FIRST_RESPONSE,
        PURPOSE_REQUEST_VARIABLES,
        PURPOSE_SLA_MATCHES,
        PURPOSE_FEEDS,
    }
)

#: The purposes of the general sync. Kept as a table's last request like the regular pull's, but as
#: a
#: row of its own (``phase = general``), so neither takes the other's place.
GENERAL_PURPOSES = frozenset({PURPOSE_GENERAL_SYNC})

#: Every purpose whose last request per table is kept.
KEPT_PURPOSES = REGULAR_PURPOSES | GENERAL_PURPOSES


class RequestLedger:
    """Every request attempt one execution made, counted per source table.

    One ledger belongs to one entry into a synchronisation context (one scheduled run, one
    start-up catch-up, one manual command), and every copy of that context made for a run record
    or a purpose shares it. The transport writes to it *before* a request leaves, so an attempt
    that failed, timed out or was retried is counted exactly like one that succeeded - a count
    of answers would hide the rest.

    Inside :func:`single_request_per_table` a second attempt at a table already asked is refused
    (and counted in :attr:`duplicates_prevented`) instead of being made.
    """

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._attempts: dict[str, int] = {}
        self._prevented: dict[str, int] = {}

    def begin(self, table: str, *, single: bool) -> int:
        """Count an attempt at ``table``; refuse it if the run allows one and one was made."""
        with self._lock:
            made = self._attempts.get(table, 0)
            if single and made:
                self._prevented[table] = self._prevented.get(table, 0) + 1
                raise ServiceNowDuplicateRequestPrevented(
                    f"a second request to {table!r} in one run was refused: this run is allowed "
                    "one request per source table"
                )
            self._attempts[table] = made + 1
            return made + 1

    def cancel(self, table: str) -> None:
        """Take back an attempt that was counted but never left (the gate refused it)."""
        with self._lock:
            made = self._attempts.get(table, 0)
            if made > 1:
                self._attempts[table] = made - 1
            else:
                self._attempts.pop(table, None)

    def attempts(self, table: str | None = None) -> int:
        with self._lock:
            return sum(self._attempts.values()) if table is None else self._attempts.get(table, 0)

    @property
    def duplicates_prevented(self) -> int:
        with self._lock:
            return sum(self._prevented.values())

    def by_table(self) -> dict[str, int]:
        with self._lock:
            return dict(self._attempts)

    def prevented_by_table(self) -> dict[str, int]:
        with self._lock:
            return dict(self._prevented)


@dataclass(frozen=True)
class Fence:
    """The fencing token this execution took with its run lock (see ``sync/fencing.py``)."""

    name: str
    token: int


@dataclass(frozen=True)
class SyncContext:
    """An authorized execution, and what it is currently doing."""

    name: str
    run_id: int | None = None
    purpose: str | None = None
    #: One request per source table in the block that set this (see `single_request_per_table`).
    single_request: bool = False
    #: Shared by every copy of this context; not part of its identity.
    ledger: RequestLedger = field(default_factory=RequestLedger, compare=False, repr=False)
    #: What decides, per request, whether the slot's budget admits it (None: no durable budget).
    gate: dispatch.DispatchGate | None = field(default=None, compare=False, repr=False)
    #: The run lock's fencing token while this execution holds the lock (None: no lock taken).
    fence: Fence | None = None


_context: ContextVar[SyncContext | None] = ContextVar(
    "cloudvision_servicenow_context", default=None
)
_serving: ContextVar[bool] = ContextVar("cloudvision_serving_http_request", default=False)
#: The admission of the request that just left, until its answer has been counted
#: (:func:`note_rows`). A context variable like the others: the answer is read in the same call
#: chain that sent the request, and a worker thread given a copy of the context cannot disturb it.
_last_admission: ContextVar[dispatch.Admission | None] = ContextVar(
    "cloudvision_servicenow_last_admission", default=None
)


# --- the HTTP side: a request can only ever be refused ------------------------------------


def enter_http_request() -> tuple[Token[bool], Token[SyncContext | None]]:
    """Mark the current context as serving an HTTP request, and drop any context it inherited."""
    return _serving.set(True), _context.set(None)


def leave(tokens: tuple[Token[bool], Token[SyncContext | None]]) -> None:
    serving, context = tokens
    _context.reset(context)
    _serving.reset(serving)


def serving_http_request() -> bool:
    return _serving.get()


# --- the synchronisation side: the only way in --------------------------------------------


@contextlib.contextmanager
def synchronization(
    name: str,
    *,
    run_id: int | None = None,
    gate: dispatch.DispatchGate | None = None,
) -> Iterator[SyncContext]:
    """Enter one of the three authorized contexts for the duration of the block.

    Refused - loudly - for an unknown name, and while an HTTP request is being served:
    a request cannot make itself a synchronisation. ``gate`` is the durable budget every GET of
    the block must pass (see :mod:`app.services.servicenow.dispatch`).
    """
    if name not in AUTHORIZED_CONTEXTS:
        _violation(f"unknown synchronisation context {name!r}")
        raise ServiceNowPolicyViolation(f"{name!r} is not an authorized synchronisation context")
    if _serving.get():
        _violation(f"an HTTP request tried to enter the {name!r} context")
        raise ServiceNowPolicyViolation(
            "an HTTP request cannot enter a synchronisation context; ServiceNow is read only "
            "by the scheduled synchronisation, the nightly comparison and manual tools"
        )
    entered = SyncContext(name=name, run_id=run_id, gate=gate)
    token = _context.set(entered)
    try:
        yield entered
    finally:
        _context.reset(token)


def current() -> SyncContext | None:
    return _context.get()


@contextlib.contextmanager
def single_request_per_table(enabled: bool = True) -> Iterator[None]:
    """Inside the block, a table is asked for at most once in this execution.

    A second attempt - another consumer, another page, a retry the client would have made - is
    refused before it leaves (:class:`ServiceNowDuplicateRequestPrevented`) and counted. A no-op
    outside a context, or with ``enabled`` false (the one-off catch-up of a long gap).
    """
    context = _context.get()
    if context is None or not enabled:
        yield
        return
    token = _context.set(replace(context, single_request=True))
    try:
        yield
    finally:
        _context.reset(token)


def count_attempt(table: str) -> int:
    """Called by the transport for every request attempt, before it leaves."""
    context = _context.get()
    if context is None:
        return 0
    try:
        return context.ledger.begin(table, single=context.single_request)
    except ServiceNowDuplicateRequestPrevented:
        logger.warning(
            "servicenow_duplicate_request_prevented",
            extra={
                "component": "servicenow_access",
                "sn_table": table,
                "sn_context": context.name,
                "sn_run_id": context.run_id,
                "sn_purpose": context.purpose,
                "duplicate_request_prevented": context.ledger.duplicates_prevented,
            },
        )
        raise


def current_fence() -> Fence | None:
    """The fencing token of the lock this execution holds, if it holds one."""
    context = _context.get()
    return context.fence if context is not None else None


@contextlib.contextmanager
def use_fence(fence: Fence) -> Iterator[None]:
    """Carry a fencing token through the block. A no-op outside a context."""
    context = _context.get()
    if context is None:
        yield
        return
    token = _context.set(replace(context, fence=fence))
    try:
        yield
    finally:
        _context.reset(token)


def cancel_attempt(table: str) -> None:
    """Take back the ledger's count of an attempt the gate then refused."""
    context = _context.get()
    if context is not None:
        context.ledger.cancel(table)


@contextlib.contextmanager
def use_gate(gate: dispatch.DispatchGate | None) -> Iterator[None]:
    """Give the requests of the block a gate (or none). A no-op outside a context.

    For an entry point that learns what it is - budgeted like the schedule, or an explicit
    unbudgeted action of the operator - only after it has entered its context.
    """
    context = _context.get()
    if context is None:
        yield
        return
    token = _context.set(replace(context, gate=gate))
    try:
        yield
    finally:
        _context.reset(token)


def admit_dispatch(path: str, instance: str, url: str | None = None) -> dispatch.Admission | None:
    """Ask the context's gate whether a GET to ``path`` on ``instance`` may leave.

    ``url`` is the address as the client sends it; the gate keeps it as the table's last request.

    None when there is no gate.

    Raises :class:`~app.services.servicenow.exceptions.ServiceNowDispatchRefused`, before anything
    is sent, when the slot's budget does not admit it.
    """
    # Cleared first: a request that is refused, or that has no gate, must not leave the previous
    # request's admission behind for its own answer to be counted against.
    _last_admission.set(None)
    context = _context.get()
    if context is None or context.gate is None:
        return None
    kind, table, key = dispatch.classify(path)
    admission = context.gate.admit(
        dispatch.DispatchRequest(
            kind=kind,
            instance=instance,
            table=table,
            key=key,
            context=context.name,
            purpose=context.purpose,
            run_id=context.run_id,
            url=url,
        )
    )
    _last_admission.set(admission)
    return admission


def note_rows(rows: int, answer: Callable[[], dispatch.KeptAnswer | None] | None = None) -> None:
    """Say how many rows the answer to the request that just left held, and what it said.

    Never raises.

    Called by the client once it has read a list answer; counted once, against the admission of
    the request that asked. A request with no gate counts nothing. ``answer`` builds what is kept of
    the answer - and is called only for a request the gate keeps as its table's last (a tool's read,
    or a request nobody will look at, never pays for it).
    """
    admission = _last_admission.get()
    context = _context.get()
    if admission is None or context is None or context.gate is None:
        return
    _last_admission.set(None)
    try:
        kept = answer() if answer is not None and admission.kept else None
        context.gate.note_rows(admission, rows=rows, answer=kept)
    except Exception:  # noqa: BLE001 - a note about an answer must not undo the answer
        logger.exception(
            "servicenow_dispatch_rows_unwritten", extra={"component": "servicenow_access"}
        )


def finish_dispatch(
    admission: dispatch.Admission | None,
    *,
    status_code: int | None = None,
    error: str | None = None,
) -> None:
    """Record how an admitted request ended. Never raises: the request is already over."""
    if admission is None:
        return
    context = _context.get()
    if context is None or context.gate is None:
        return
    try:
        context.gate.finish(admission, status_code=status_code, error=error)
    except Exception:  # noqa: BLE001 - evidence about a finished request must not undo its result
        logger.exception(
            "servicenow_dispatch_finish_failed", extra={"component": "servicenow_access"}
        )


def retries_allowed() -> bool:
    """False inside :func:`single_request_per_table`: a failed request is not repeated."""
    context = _context.get()
    return not (context is not None and context.single_request)


def bind_run(run_id: int) -> Token[SyncContext | None] | None:
    """Say which run record the requests that follow belong to. Reset with :func:`unbind_run`."""
    context = _context.get()
    if context is None:
        return None
    return _context.set(replace(context, run_id=run_id))


def unbind_run(token: Token[SyncContext | None] | None) -> None:
    if token is not None:
        _context.reset(token)


@contextlib.contextmanager
def purpose(label: str) -> Iterator[None]:
    """Say why the requests in the block are made. A no-op outside a context."""
    context = _context.get()
    if context is None:
        yield
        return
    token = _context.set(replace(context, purpose=label))
    try:
        yield
    finally:
        _context.reset(token)


def _violation(what: str) -> None:
    context = _context.get()
    logger.error(
        "servicenow_policy_violation",
        extra={
            "component": "servicenow_access",
            "attempted": what,
            "serving_http_request": _serving.get(),
            "sn_context": context.name if context else None,
        },
    )


def require_authorization(what: str) -> SyncContext:
    """Raise unless this context is an authorized synchronisation. Called before any I/O."""
    context = _context.get()
    serving = _serving.get()
    if serving or context is None:
        _violation(what)
        raise ServiceNowPolicyViolation(
            "ServiceNow may only be contacted from the scheduled synchronisation, the nightly "
            f"comparison or an explicit manual tool ({what}); this code is not running in one"
            + (" - it is serving an HTTP request" if serving else "")
        )
    return context


USER_AGENT_PRODUCT = "CloudVision-sync/1"


def user_agent(context: SyncContext) -> str:
    """The ``User-Agent`` a request carries: who, and why, in the *source's own* log.

    ServiceNow records the client's user agent with every transaction, so a request that
    carries its execution context, run record and purpose can be told apart there - from a
    person's browser, from another integration sharing the account, and from one execution
    of CloudVision to another - without anything being written to the instance. Nothing in
    it is a secret: a context name, a run number and a purpose label.
    """
    parts = [f"context={context.name}"]
    if context.run_id is not None:
        parts.append(f"run={context.run_id}")
    if context.purpose:
        parts.append(f"purpose={context.purpose}")
    return f"{USER_AGENT_PRODUCT} ({'; '.join(parts)})"


def refuse_foreign_host(what: str) -> None:
    """Raise: a request was about to leave for a host that is not the configured instance."""
    _violation(f"{what} to a host that is not the configured instance")
    raise ServiceNowPolicyViolation(
        f"ServiceNow requests go to the configured instance only ({what})"
    )


def submit[T](pool: Executor, function: Callable[..., T], *args: Any, **kwargs: Any) -> Future[T]:
    """``pool.submit`` that carries the caller's context into the worker thread.

    A thread pool does not copy context variables, so work submitted the plain way would run
    *without* the context - and, now that the default is no, be refused. Every ServiceNow
    read a synchronisation fans out goes through this instead.
    """
    return pool.submit(contextvars.copy_context().run, lambda: function(*args, **kwargs))


__all__ = [
    "AUTHORIZED_CONTEXTS",
    "CONTEXT_MANUAL",
    "CONTEXT_NIGHTLY",
    "CONTEXT_SCHEDULED",
    "CONTEXT_STARTUP",
    "RequestLedger",
    "PURPOSE_ATTACHMENT_DOWNLOAD",
    "PURPOSE_COMPARE",
    "PURPOSE_DELTA_SCAN",
    "PURPOSE_FILES_WINDOW",
    "PURPOSE_FEEDS",
    "PURPOSE_FIRST_RESPONSE",
    "PURPOSE_GENERAL_SYNC",
    "PURPOSE_PARENT_REFRESH",
    "PURPOSE_RECONCILIATION",
    "PURPOSE_REQUEST_VARIABLES",
    "PURPOSE_SLA_MATCHES",
    "PURPOSE_SCHEMA",
    "PURPOSE_VERSION_REVALIDATION",
    "GENERAL_PURPOSES",
    "KEPT_PURPOSES",
    "REGULAR_PURPOSES",
    "ServiceNowPolicyViolation",
    "USER_AGENT_PRODUCT",
    "Fence",
    "SyncContext",
    "admit_dispatch",
    "bind_run",
    "cancel_attempt",
    "count_attempt",
    "current",
    "current_fence",
    "enter_http_request",
    "finish_dispatch",
    "leave",
    "note_rows",
    "purpose",
    "refuse_foreign_host",
    "require_authorization",
    "retries_allowed",
    "single_request_per_table",
    "serving_http_request",
    "submit",
    "synchronization",
    "unbind_run",
    "use_gate",
    "user_agent",
]
