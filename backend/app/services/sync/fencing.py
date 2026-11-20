"""Fencing: a worker that lost its run lock may not dispatch or write a position.

The cycles are serialised by PostgreSQL advisory locks, each held on one dedicated connection and
released when that session ends. That is what makes them crash-safe, and it is also the gap: a
worker whose connection dropped (a database restart, a network blip, a backend killed by an
operator) goes on believing it holds a lock that another process now holds. The lock cannot tell it.

The remedy is a **fencing token**. ``servicenow_fences`` keeps a counter per lock; whoever takes
the lock increments it, in a committed transaction of its own, and carries the value through the
run (:class:`~app.services.servicenow.access.Fence` in the execution's context). Two places check
it, each in the transaction that does the work:

* the dispatch gate, as it spends the slot's budget for a request
  (:mod:`app.services.sync.dispatch_gate`) - a worker that lost the lock sends nothing more;
* ``watermark.set_cursor``, the one place a position is written down - the rows a stale worker read
  are rolled back with its position, so its results are never committed.

The check is ``SELECT ... FOR SHARE`` on the lock's row: a newer holder's increment needs the row's
exclusive lock, so it waits for the checking transaction instead of slipping between the check and
the commit. What the old worker did *before* it lost the lock stands; what it tries afterwards is
refused.

**The promise, stated exactly.** This is not exactly-once delivery - the server and the application
database are not one transaction. There is a window between the dispatch gate's check and the
request leaving: a lock lost in that window lets that one request leave. It is the request the
budget was spent on, so the new holder cannot send another for the same table and slot
(``already_dispatched``); the old worker's answer is discarded at its next position write, and the
window stays uncovered until the next slot, which starts from the old position. The target is *at
most one authorised dispatch per (instance, table, slot)* and local writes that are idempotent.

Outside a ServiceNow synchronisation context nothing is fenced: the other advisory locks (WhatsApp,
search) take no token and cost nothing here.
"""

from __future__ import annotations

import contextlib
import os
from collections.abc import Iterator

from sqlalchemy import Engine, select, text
from sqlalchemy.orm import Session

from app.core.logging import get_logger
from app.models.servicenow_plans import ServiceNowFence
from app.services.servicenow import access

logger = get_logger(__name__)


class LeaseLost(RuntimeError):
    """The lock this execution took has since been taken by another; it may do nothing more.

    Deliberately not a ``ServiceNowError``: no handler of "ServiceNow failed" may swallow it and
    go on - the execution is over, and what it was writing is rolled back with it.
    """


def advance(engine: Engine, name: str) -> int:
    """Take the next token of the lock ``name``. Call only while holding that lock."""
    with engine.begin() as connection:
        return int(
            connection.execute(
                text(
                    "INSERT INTO servicenow_fences (name, token, holder, acquired_at) "
                    "VALUES (:name, 1, :holder, now()) "
                    "ON CONFLICT (name) DO UPDATE SET token = servicenow_fences.token + 1, "
                    "holder = EXCLUDED.holder, acquired_at = now() RETURNING token"
                ),
                {"name": name, "holder": f"pid:{os.getpid()}"},
            ).scalar_one()
        )


@contextlib.contextmanager
def fenced(engine: Engine, key: int) -> Iterator[None]:
    """After the lock ``key`` was taken: take its token and carry it through the block.

    Nothing outside a ServiceNow synchronisation context is fenced.
    """
    if access.current() is None:
        yield
        return
    name = f"lock:{key}"
    token = advance(engine, name)
    with access.use_fence(access.Fence(name=name, token=token)):
        yield


def is_current(session: Session) -> bool:
    """Whether this execution still holds the newest token of its lock (True: no fence taken).

    ``FOR SHARE`` on the lock's row, in the caller's transaction: a newer holder's increment waits
    for this transaction to end.
    """
    fence = access.current_fence()
    if fence is None:
        return True
    stored = session.execute(
        select(ServiceNowFence.token)
        .where(ServiceNowFence.name == fence.name)
        .with_for_update(read=True)
    ).scalar_one_or_none()
    return stored == fence.token


def assert_current(session: Session) -> None:
    """Raise :class:`LeaseLost` unless this execution still holds the newest token of its lock."""
    if is_current(session):
        return
    fence = access.current_fence()
    logger.error(
        "servicenow_lease_lost",
        extra={"component": "servicenow_fencing", "lock": fence.name if fence else None},
    )
    raise LeaseLost(
        "the lock this execution took was taken by another; nothing more is sent or written"
    )


__all__ = ["LeaseLost", "advance", "assert_current", "fenced", "is_current"]
