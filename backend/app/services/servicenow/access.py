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

What a context also carries is *attribution*: which execution (``startup`` / ``scheduled``
/ ``nightly`` / ``manual``), which run record, and which purpose (a delta scan, a parent
refresh, an attachment download, a version revalidation, a reconciliation inventory, the
files' list for the window, schema discovery) every request was made for. The client logs them
with each request, so a request in the source's own logs can be traced to the run that made it.
"""

from __future__ import annotations

import contextlib
import contextvars
from collections.abc import Callable, Iterator
from concurrent.futures import Executor, Future
from contextvars import ContextVar, Token
from dataclasses import dataclass, replace
from typing import Any

from app.core.logging import get_logger
from app.services.servicenow.exceptions import ServiceNowPolicyViolation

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


@dataclass(frozen=True)
class SyncContext:
    """An authorized execution, and what it is currently doing."""

    name: str
    run_id: int | None = None
    purpose: str | None = None


_context: ContextVar[SyncContext | None] = ContextVar(
    "cloudvision_servicenow_context", default=None
)
_serving: ContextVar[bool] = ContextVar("cloudvision_serving_http_request", default=False)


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
def synchronization(name: str, *, run_id: int | None = None) -> Iterator[SyncContext]:
    """Enter one of the three authorized contexts for the duration of the block.

    Refused - loudly - for an unknown name, and while an HTTP request is being served:
    a request cannot make itself a synchronisation.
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
    entered = SyncContext(name=name, run_id=run_id)
    token = _context.set(entered)
    try:
        yield entered
    finally:
        _context.reset(token)


def current() -> SyncContext | None:
    return _context.get()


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
    "PURPOSE_ATTACHMENT_DOWNLOAD",
    "PURPOSE_COMPARE",
    "PURPOSE_DELTA_SCAN",
    "PURPOSE_FILES_WINDOW",
    "PURPOSE_FIRST_RESPONSE",
    "PURPOSE_PARENT_REFRESH",
    "PURPOSE_RECONCILIATION",
    "PURPOSE_REQUEST_VARIABLES",
    "PURPOSE_SLA_MATCHES",
    "PURPOSE_SCHEMA",
    "PURPOSE_VERSION_REVALIDATION",
    "ServiceNowPolicyViolation",
    "USER_AGENT_PRODUCT",
    "SyncContext",
    "bind_run",
    "current",
    "enter_http_request",
    "leave",
    "purpose",
    "refuse_foreign_host",
    "require_authorization",
    "serving_http_request",
    "submit",
    "synchronization",
    "unbind_run",
    "user_agent",
]
