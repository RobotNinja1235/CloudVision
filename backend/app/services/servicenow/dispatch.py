"""The last check before a GET leaves: is the slot's budget for it still there?

A claim in ``servicenow_request_claims`` is a *reservation*: a service says, before it plans a
request, that it will use the table's one request in this slot. Nothing about a reservation stops
the code that holds it - or code that never took one - from sending a second request: a fill after
a detection, a page after a page, a retry, a manual command, a helper that "only looks". The budget
is only a budget if it is enforced where the request actually leaves, which is the transport. So the
transport asks a **gate** (:class:`DispatchGate`) for every GET, and the gate answers *admitted* or
raises :class:`~app.services.servicenow.exceptions.ServiceNowDispatchRefused`, before anything is
sent.

This module holds only the vocabulary - what a request is, what an admission is, what a gate must
do - and the classification of a path. The gate that talks to PostgreSQL lives with the slot budget
(:mod:`app.services.sync.dispatch_gate`), so the HTTP client has no database in it.

**Three kinds of request.** A *table* read (``/api/now/table/<table>``), counted against the
claim of that table in the slot; a *binary* (``/api/now/attachment/<id>/file``), one file's bytes,
which is not a table read and is bounded by its own settings (round size, bytes and attempts per
run, see :mod:`app.services.activity_children.content`) - the gate records every one and admits it
only for the purpose that downloads files; and *anything else*, which no CloudVision flow sends and
which the gate refuses.
"""

from __future__ import annotations

from dataclasses import dataclass

from app.services.servicenow.config import TABLE_API_PREFIX

KIND_TABLE = "table"
KIND_BINARY = "binary"
KIND_OTHER = "other"

#: Why a request was not admitted (``ServiceNowDispatchRefused.reason`` and the evidence row).
REFUSED_UNRESERVED = "unreserved"
REFUSED_ALREADY_DISPATCHED = "already_dispatched"
REFUSED_CLAIM_CLOSED = "claim_closed"
REFUSED_UNKNOWN_ENDPOINT = "unknown_endpoint"
REFUSED_STORE_UNAVAILABLE = "budget_store_unavailable"
#: The execution's run lock was taken over by another: it may send nothing more.
REFUSED_LEASE_LOST = "lease_lost"
#: The database belongs to another ServiceNow instance than the one this request is for.
REFUSED_INSTANCE_MISMATCH = "instance_mismatch"
#: The database requires a handoff and none is declared / its boundary has not passed.
REFUSED_HANDOFF_MISSING = "handoff_missing"
REFUSED_HANDOFF_PENDING = "handoff_pending"

ATTACHMENT_API_PREFIX = "/api/now/attachment"

#: The table a binary request is recorded under (the files' own table).
BINARY_TABLE = "sys_attachment"


@dataclass(frozen=True)
class DispatchRequest:
    """What is about to leave, and on whose behalf."""

    kind: str
    #: The physical instance the request is addressed to (its host, as the transport has it).
    instance: str
    #: The Table API table; for a binary, ``sys_attachment``; for anything else, the path.
    table: str
    #: A binary's attachment ``sys_id``.
    key: str | None
    context: str
    purpose: str | None
    run_id: int | None
    #: The address as the client sent it (see :mod:`app.services.servicenow.request_url`); the
    #: gate keeps it as the table's last request. None where the caller did not say.
    url: str | None = None


@dataclass(frozen=True)
class KeptAnswer:
    """What the instance answered, as much as is kept (:mod:`app.services.servicenow.answers`)."""

    #: The answer as JSON text: the body itself when it fits, else its first records as valid JSON.
    text: str
    #: Its size in bytes, as kept.
    size: int
    #: How many records of the answer are not in ``text``; 0 when it is whole.
    omitted: int


@dataclass(frozen=True)
class Admission:
    """A request that was allowed to leave; handed back to the gate when it ends."""

    event_id: int | None
    #: Against a claim of the slot (True) or recorded as an explicit unbudgeted action (False).
    budgeted: bool
    #: The gate keeps this request as its table's last one, so its answer is worth keeping too.
    kept: bool = False


class DispatchGate:
    """What the transport asks before a GET leaves. Implemented against PostgreSQL elsewhere."""

    def admit(self, request: DispatchRequest) -> Admission:  # pragma: no cover - interface
        """Allow the request or raise :class:`ServiceNowDispatchRefused`. Sends nothing."""
        raise NotImplementedError

    def finish(  # pragma: no cover - interface
        self, admission: Admission, *, status_code: int | None, error: str | None
    ) -> None:
        """Record how the admitted request ended. Never raises: the request is already over."""
        raise NotImplementedError

    def note_rows(
        self, admission: Admission, *, rows: int, answer: KeptAnswer | None = None
    ) -> None:
        """Record how many rows the answer held, and the answer. Optional: a gate may skip it."""
        return None


def classify(path: str) -> tuple[str, str, str | None]:
    """``(kind, table, key)`` of a request path.

    ``/api/now/table/<table>[/<sys_id>]`` is a table read of ``<table>``;
    ``/api/now/attachment/<id>/file`` is one file's bytes (``key`` is the id); anything else is
    ``other`` and its path (cut to a length the evidence can hold) stands for the table.
    """
    if path.startswith(TABLE_API_PREFIX + "/"):
        rest = path[len(TABLE_API_PREFIX) + 1 :]
        table = rest.split("/", 1)[0]
        if table:
            return KIND_TABLE, table, None
    if path.startswith(ATTACHMENT_API_PREFIX + "/"):
        pieces = path[len(ATTACHMENT_API_PREFIX) + 1 :].split("/")
        if len(pieces) == 2 and pieces[0] and pieces[1] == "file":
            return KIND_BINARY, BINARY_TABLE, pieces[0]
    return KIND_OTHER, path[:128], None


__all__ = [
    "ATTACHMENT_API_PREFIX",
    "BINARY_TABLE",
    "KIND_BINARY",
    "KIND_OTHER",
    "KIND_TABLE",
    "REFUSED_ALREADY_DISPATCHED",
    "REFUSED_CLAIM_CLOSED",
    "REFUSED_HANDOFF_MISSING",
    "REFUSED_HANDOFF_PENDING",
    "REFUSED_INSTANCE_MISMATCH",
    "REFUSED_LEASE_LOST",
    "REFUSED_STORE_UNAVAILABLE",
    "REFUSED_UNKNOWN_ENDPOINT",
    "REFUSED_UNRESERVED",
    "Admission",
    "DispatchGate",
    "DispatchRequest",
    "KeptAnswer",
    "classify",
]
