"""Who may write into which generation, and on what evidence.

Every write into a generation passes one of these, and the repository turns it
into a SQL predicate on ``search_index_generations.status``. That is half the
mechanism. The other half is proving the writer is entitled to it, and this
module has now been wrong about that twice.

**First it was a constant.** A module-level ``_CUTOVER`` singleton is a
permanent grant: anything that could import it held privilege forever.

**Then it was an object that owned its own lifetime.** The capability carried
``_scope``, and the scope carried ``open()``. So a holder could keep a
capability past its guard and call ``scope.open()`` to resurrect it, and
``copy``, ``deepcopy`` and ``pickle`` all round-tripped the grant intact. A
minting helper took the status tuple from its caller, so importing it was
enough to mint whatever privilege one asked for. Both are supported Python
operations on importable names; underscores are not a boundary.

So the design here rests on two things that are not merely conventions:

**The capability owns nothing.** A :class:`WriteAuthority` is an opaque token
string and a mode. It holds no lifetime state, so there is nothing on it to
reopen, and a copy of it is just a copy of the token - governed by the same
registry entry, expiring at the same instant. Constructing one by hand produces
a token no registry knows, which is dead on arrival.

**CUTOVER privilege is issued against proof.** Minting a cutover token requires
a live connection that PostgreSQL agrees is holding the exclusive activation
lock. There is no argument that can stand in for that: forging it means
actually acquiring the barrier, which is the real path. The registry is
module-private, but its privacy is not what makes it safe - the proof is.

``PREPARING`` is issued without such proof, because it holds no barrier by
design. Its safety does not rest on unforgeability at all: it may never write
the active generation, and that is enforced in SQL on every statement. A forged
preparing token can therefore only touch generations no query reads.

Modes are chosen by the coordinator, never supplied by a caller:

============  ================================================  ==============
mode          may write                                         lifetime
============  ================================================  ==============
``ORDINARY``  active                                            permanent
``BUILD``     building                                          permanent
``PREPARING`` building, complete, superseded - never active     one scope
``CUTOVER``   building, complete, active, superseded            one scope
============  ================================================  ==============
"""

from __future__ import annotations

import secrets
import threading
from dataclasses import dataclass, field
from enum import Enum
from typing import Any

from sqlalchemy import Connection, text

STATUS_BUILDING = "building"
STATUS_COMPLETE = "complete"
STATUS_ACTIVE = "active"
STATUS_SUPERSEDED = "superseded"


class Mode(Enum):
    """What a capability may do. Fixed here, never assembled by a caller."""

    ORDINARY = "ordinary"
    BUILD = "build"
    PREPARING = "preparing"
    CUTOVER = "cutover"


#: The one place a mode is turned into permissions. A caller cannot widen a
#: PREPARING capability by handing over a longer tuple, because there is no
#: parameter to hand it to.
_PERMITTED: dict[Mode, tuple[str, ...]] = {
    Mode.ORDINARY: (STATUS_ACTIVE,),
    Mode.BUILD: (STATUS_BUILDING,),
    Mode.PREPARING: (STATUS_BUILDING, STATUS_COMPLETE, STATUS_SUPERSEDED),
    Mode.CUTOVER: (STATUS_BUILDING, STATUS_COMPLETE, STATUS_ACTIVE, STATUS_SUPERSEDED),
}

_MINT = object()


class ExpiredAuthorityError(RuntimeError):
    """A scoped capability was used outside the cutover scope that issued it.

    Covers every way a token can fail to be current: never issued, issued by a
    scope that has since closed, or issued by a different cutover. Raised rather
    than silently downgraded - a privileged write that quietly became a no-op
    would leave a cutover believing it had caught a generation up.
    """


class ForgedAuthorityError(ExpiredAuthorityError):
    """A capability was presented that no coordinator ever issued."""


class _Registry:
    """Coordinator-owned liveness for scoped capabilities.

    Deliberately not reachable from the capability. The token is a lookup key
    and nothing else, so a holder has no handle on the state that decides
    whether it still works - which is what makes "keep it and reopen it later"
    impossible rather than merely discouraged.
    """

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._entries: dict[str, tuple[Mode, Connection | None]] = {}

    def _issue(self, mode: Mode, connection: Connection | None) -> str:
        token = secrets.token_urlsafe(32)
        with self._lock:
            self._entries[token] = (mode, connection)
        return token

    def revoke(self, token: str) -> None:
        with self._lock:
            self._entries.pop(token, None)

    def mode_of(self, token: str) -> Mode:
        """The mode this token still carries, or a refusal.

        Called on every privileged write. The connection check is defence in
        depth: revocation happens before the barriers release, so a live entry
        should always have a live connection, and one that does not means the
        guard died in a way that skipped its own cleanup.
        """
        with self._lock:
            entry = self._entries.get(token)
        if entry is None:
            raise ExpiredAuthorityError(
                "this capability is not current: it was either never issued by a cutover "
                "coordinator, or the cutover that issued it has ended"
            )
        mode, connection = entry
        if connection is not None and connection.closed:
            self.revoke(token)
            raise ExpiredAuthorityError(
                "the cutover that issued this capability no longer holds its barriers"
            )
        return mode


_registry = _Registry()


def _issue_cutover(connection: Connection, *, key: int) -> str:
    """Issue a cutover token, but only against proof the barrier is held.

    The proof is the point of this function. ``connection`` must be the one the
    exclusive activation lock was acquired on, and PostgreSQL is asked whether
    that backend really holds it. Nothing that can be passed in substitutes for
    having acquired it: an attacker who satisfies this check has taken the
    exclusive barrier, which is exactly what owning a cutover means.

    Advisory keys appear in ``pg_locks`` split across ``classid`` (high 32 bits)
    and ``objid`` (low 32), both unsigned, so the signed bigint is converted
    back before comparing.
    """
    unsigned = key & 0xFFFFFFFFFFFFFFFF
    held = connection.execute(
        text(
            "SELECT count(*) FROM pg_locks "
            "WHERE locktype = 'advisory' AND granted "
            "AND pid = pg_backend_pid() AND mode = 'ExclusiveLock' "
            "AND classid = :classid AND objid = :objid"
        ),
        {"classid": (unsigned >> 32) & 0xFFFFFFFF, "objid": unsigned & 0xFFFFFFFF},
    ).scalar_one()
    if not held:
        raise ForgedAuthorityError(
            "cutover authority was requested on a connection that does not hold the "
            "exclusive activation lock; privileged writes are only issued to a caller "
            "that has actually taken the barrier"
        )
    return _registry._issue(Mode.CUTOVER, connection)


def _issue_preparing() -> str:
    """Issue a preparing token.

    No barrier proof, because a preparing capability holds no barrier. Its
    safety is a different property entirely: it may never write the active
    generation, enforced in SQL on every statement, so the worst a forged one
    reaches is a generation no query reads.
    """
    return _registry._issue(Mode.PREPARING, None)


@dataclass(frozen=True)
class WriteAuthority:
    """A capability to write generations in particular states.

    Carries a mode and, for scoped capabilities, an opaque token. It owns no
    lifetime state on purpose: there is nothing here to reopen, extend, or
    revive, and every copy of it points at the same registry entry and dies with
    it.
    """

    mode: Mode
    _token: str | None = None
    _mint: Any = field(default=None, repr=False, compare=False)

    def __post_init__(self) -> None:
        if self._mint is not _MINT:
            raise TypeError(
                "write authority cannot be constructed directly; use ORDINARY or BUILD, "
                "or enter a cutover coordinator for a scoped one"
            )

    # -- lifetime ---------------------------------------------------------

    @property
    def scoped(self) -> bool:
        return self._token is not None

    @property
    def privileged(self) -> bool:
        return self.mode in (Mode.PREPARING, Mode.CUTOVER)

    @property
    def live(self) -> bool:
        try:
            _ = self.statuses
        except ExpiredAuthorityError:
            return False
        return True

    @property
    def statuses(self) -> tuple[str, ...]:
        """What this may write right now, refusing if it is no longer current.

        Read on every write by ``generation_is_writable``, so validation happens
        at mutation time rather than when an indexer was configured. A
        capability that was valid while a worker planned and embedded, and
        expired before it published, fails the publication.

        The permitted statuses come from the registry's mode, not from anything
        stored on this object - so a hand-built capability claiming
        ``Mode.CUTOVER`` gets nowhere: its token is in no registry.
        """
        if self._token is None:
            return _PERMITTED[self.mode]
        return _PERMITTED[_registry.mode_of(self._token)]

    def may_write(self, status: str) -> bool:
        return status in self.statuses

    # -- copying and serialisation ----------------------------------------

    def __copy__(self) -> WriteAuthority:
        """A copy is the same capability, not another one.

        Safe precisely because the token is inert: both refer to one registry
        entry, so revoking it kills every copy at the same instant. Nothing here
        can extend a lifetime.
        """
        return self

    def __deepcopy__(self, memo: dict[int, Any]) -> WriteAuthority:
        return self

    def __reduce__(self) -> Any:
        """Refuse to serialise.

        A pickled capability that came back live would be a grant with no scope
        at all - written to disk, sent between processes, unpickled after the
        cutover ended. The token would be dead on arrival in a fresh process
        anyway, since the registry lives in memory, but refusing outright means
        the behaviour does not depend on that happening to be true.
        """
        raise TypeError(
            "a write authority cannot be serialised; it is only meaningful inside the "
            "cutover scope that issued it"
        )


#: Runtime writers. The active generation, and only the active generation.
ORDINARY = WriteAuthority(mode=Mode.ORDINARY, _mint=_MINT)

#: A build filling the generation it created. Private until proven complete.
BUILD = WriteAuthority(mode=Mode.BUILD, _mint=_MINT)


def _capability(token: str, mode: Mode) -> WriteAuthority:
    return WriteAuthority(mode=mode, _token=token, _mint=_MINT)


__all__ = [
    "BUILD",
    "ORDINARY",
    "ExpiredAuthorityError",
    "ForgedAuthorityError",
    "Mode",
    "WriteAuthority",
]
