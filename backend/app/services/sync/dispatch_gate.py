"""The gate at the transport: no GET leaves unless the slot's budget admits it.

``servicenow_request_claims`` holds the reservations - a service claims a table's one request in a
slot *before* it plans it. A reservation does not stop anything by itself: a second request to the
same table (a page, a retry, a fill, a manual command, a helper) can still be sent by code that
holds the claim or never took one. This gate is the second phase. The transport asks it for every
GET (:mod:`app.services.servicenow.dispatch`); in **enforce** mode it

* finds the claim for ``(instance, table, slot)`` where the request is *dispatched* - the slot is
  the one the request leaves in, not the one it was planned in, so a request planned at 10:59:58
  and sent at 11:00:02 needs a claim of the 11:00 slot and is refused without one;
* flips it from "claimed" to "dispatched" (``dispatch_count`` 0 -> 1) in one atomic ``UPDATE``, so
  of any number of callers - threads, workers, a restart, a manual command - exactly one is
  admitted, and a crash after the flip leaves the budget spent (whether the request had left cannot
  be known, and guessing "no" would be a second request);
* refuses everything else *before* it leaves, with the reason: no claim (``unreserved``), a claim
  already dispatched (``already_dispatched``), a claim that has ended (``claim_closed``), a request
  that is not a table read or a file (``unknown_endpoint``), or a budget that cannot be read
  (``budget_store_unavailable``: a request that cannot be shown to be within the budget does not
  leave).

An attachment's bytes are not a table read. They are admitted only for the purpose that downloads
files, and every one is recorded - their volume is bounded by their own settings (round size, bytes
and attempts per run), not by a claim, which is a declared allowance and not a loophole: it shows in
the evidence like everything else.

In **record** mode the gate admits everything and writes down what it admitted, marked unbudgeted.
That is what an explicit operator action looks like (a catch-up run, schema discovery, the nightly
comparison), and what a deployment that has switched the single-request mode off looks like: it is
not hidden behind a budget it does not have.

Every decision is a row in ``servicenow_dispatches``, written in the same transaction as the flip,
so the traffic report counts what the transport saw - requests that left, requests that were
refused, and how each ended - and not what was reserved.
"""

from __future__ import annotations

import os
from collections.abc import Callable
from dataclasses import replace
from datetime import UTC, datetime

from sqlalchemy import select, update
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session, sessionmaker

from app.core.config import Settings
from app.core.logging import get_logger
from app.models.servicenow_plans import (
    CLAIM_ATTEMPTING,
    PHASE_GENERAL,
    PHASE_HOURLY,
    ServiceNowDispatch,
    ServiceNowLastRequest,
    ServiceNowRequestClaim,
)
from app.services.servicenow import access, dispatch
from app.services.servicenow.config import configured_instance
from app.services.servicenow.dispatch import (
    Admission,
    DispatchGate,
    DispatchRequest,
    KeptAnswer,
)
from app.services.servicenow.exceptions import ServiceNowDispatchRefused
from app.services.sync import fencing, handoff, instance_identity
from app.services.sync.slots import Slot, SlotBudget

logger = get_logger(__name__)

MODE_ENFORCE = "enforce"
MODE_RECORD = "record"
MODE_OFF = "off"
MODES = (MODE_ENFORCE, MODE_RECORD, MODE_OFF)

RESOURCE_TABLE = "table"
RESOURCE_BINARY = "binary"


def _utc_now() -> datetime:
    return datetime.now(UTC)


class SlotDispatchGate(DispatchGate):
    """The durable budget, enforced where the request leaves."""

    def __init__(
        self,
        session_factory: sessionmaker[Session],
        budget: SlotBudget,
        *,
        mode: str = MODE_ENFORCE,
        clock: Callable[[], datetime] = _utc_now,
        guard_instance: bool = False,
        require_handoff: bool = False,
    ) -> None:
        if mode not in (MODE_ENFORCE, MODE_RECORD):
            raise ValueError(f"a gate enforces or records, not {mode!r}")
        self._session_factory = session_factory
        self._budget = budget
        self._mode = mode
        self._clock = clock
        #: Refuse a request to an instance the database does not belong to (see
        #: :mod:`app.services.sync.instance_identity`).
        self._guard = guard_instance
        self._verified: set[str] = set()
        #: Nothing leaves until a handoff is declared and its boundary has passed (see
        #: :mod:`app.services.sync.handoff`). Once open it stays open for this process.
        self._require_handoff = require_handoff
        self._handed_over: set[str] = set()

    @property
    def mode(self) -> str:
        return self._mode

    # -- admission ------------------------------------------------------------------------------

    def admit(self, request: DispatchRequest) -> Admission:
        admission = self._admit(request)
        # Said with the admission: whether the answer to this request is worth keeping.
        return replace(admission, kept=self._keeps(request))

    @staticmethod
    def _keeps(request: DispatchRequest) -> bool:
        """Whether this request becomes its table's last one: a table read of the regular pull
        or of the general sync (each is kept in a row of its own, see :func:`_phase_of`)."""
        return (
            request.kind == dispatch.KIND_TABLE
            and request.url is not None
            and request.purpose in access.KEPT_PURPOSES
        )

    @staticmethod
    def _phase_of(request: DispatchRequest) -> str:
        """Which row of the table's last requests this one replaces: the general sync's, or the
        hourly pull's."""
        return PHASE_GENERAL if request.purpose in access.GENERAL_PURPOSES else PHASE_HOURLY

    def _admit(self, request: DispatchRequest) -> Admission:
        now = self._clock()
        try:
            slot = self._budget.current_slot(now)
            if self._guard and request.instance not in self._verified:
                verdict = instance_identity.verify(self._session_factory, request.instance)
                if verdict.state == instance_identity.STATE_MISMATCH:
                    return self._refuse(
                        request,
                        slot,
                        now,
                        dispatch.REFUSED_INSTANCE_MISMATCH,
                        detail=(
                            f"this database belongs to {', '.join(verdict.stored)}, "
                            f"not to {request.instance}; "
                            "see python -m app.jobs.servicenow_instance --status"
                        ),
                    )
                self._verified.add(request.instance)
            if self._require_handoff and request.instance not in self._handed_over:
                state = handoff.verdict(self._session_factory, request.instance, now)
                if state.state == handoff.STATE_MISSING:
                    return self._refuse(
                        request,
                        slot,
                        now,
                        dispatch.REFUSED_HANDOFF_MISSING,
                        detail="declare it with python -m app.jobs.servicenow_handoff --declare",
                    )
                if state.state == handoff.STATE_PENDING:
                    return self._refuse(
                        request,
                        slot,
                        now,
                        dispatch.REFUSED_HANDOFF_PENDING,
                        detail=f"this database may read from {state.not_before}",
                    )
                self._handed_over.add(request.instance)
            if self._mode == MODE_RECORD:
                return self._record(request, slot, now)
            if request.kind == dispatch.KIND_BINARY:
                return self._admit_binary(request, slot, now)
            if request.kind == dispatch.KIND_TABLE:
                return self._admit_table(request, slot, now)
            return self._refuse(request, slot, now, dispatch.REFUSED_UNKNOWN_ENDPOINT)
        except ServiceNowDispatchRefused:
            raise
        except SQLAlchemyError as error:
            logger.exception(
                "servicenow_dispatch_store_unavailable",
                extra={"component": "servicenow_dispatch", "sn_table": request.table},
            )
            if self._mode == MODE_RECORD:
                # Recording is evidence, not permission: not being able to write it down does not
                # stop an operator's explicit action.
                return Admission(event_id=None, budgeted=False)
            raise ServiceNowDispatchRefused(
                f"{request.table}: the request budget could not be read, so the request did not "
                f"leave ({type(error).__name__})",
                reason=dispatch.REFUSED_STORE_UNAVAILABLE,
            ) from error

    def _record(self, request: DispatchRequest, slot: Slot, now: datetime) -> Admission:
        """Admit and write down: an explicit unbudgeted action, or no budget to enforce.

        A worker that lost its run lock is stopped here too: a catch-up that another process has
        taken over must not go on asking.
        """
        with self._session_factory() as session, session.begin():
            if not fencing.is_current(session):
                self._insert(
                    session,
                    request,
                    slot,
                    now,
                    budgeted=False,
                    admitted=False,
                    refusal=dispatch.REFUSED_LEASE_LOST,
                )
                lost = True
            else:
                lost = False
                event = self._insert(session, request, slot, now, budgeted=False, admitted=True)
        if lost:
            raise self._refused(request, slot, dispatch.REFUSED_LEASE_LOST)
        return Admission(event_id=event, budgeted=False)

    def _admit_binary(self, request: DispatchRequest, slot: Slot, now: datetime) -> Admission:
        if request.purpose != access.PURPOSE_ATTACHMENT_DOWNLOAD:
            return self._refuse(request, slot, now, dispatch.REFUSED_UNRESERVED)
        with self._session_factory() as session, session.begin():
            if not fencing.is_current(session):
                self._insert(
                    session,
                    request,
                    slot,
                    now,
                    budgeted=True,
                    admitted=False,
                    refusal=dispatch.REFUSED_LEASE_LOST,
                )
                lost = True
            else:
                lost = False
                event = self._insert(session, request, slot, now, budgeted=True, admitted=True)
        if lost:
            raise self._refused(request, slot, dispatch.REFUSED_LEASE_LOST)
        return Admission(event_id=event, budgeted=True)

    def _admit_table(self, request: DispatchRequest, slot: Slot, now: datetime) -> Admission:
        claim = ServiceNowRequestClaim
        refusal: str | None = None
        event: int | None = None
        with self._session_factory() as session, session.begin():
            # The token is checked in the very transaction that spends the budget (FOR SHARE: a
            # newer holder's increment waits for this transaction): a worker that lost its run lock
            # finds a newer token and spends nothing.
            if not fencing.is_current(session):
                refusal = dispatch.REFUSED_LEASE_LOST
            else:
                flipped = session.execute(
                    update(claim)
                    .where(
                        claim.source_instance == request.instance,
                        claim.source_table == request.table,
                        claim.slot_start == slot.start,
                        claim.state == CLAIM_ATTEMPTING,
                        claim.dispatch_count == 0,
                    )
                    .values(dispatch_count=1, dispatched_at=now)
                    .returning(claim.source_table)
                ).first()
                if flipped is None:
                    refusal = self._why(session, request, slot)
            if refusal is not None:
                self._insert(
                    session, request, slot, now, budgeted=True, admitted=False, refusal=refusal
                )
            else:
                event = self._insert(session, request, slot, now, budgeted=True, admitted=True)
        if refusal is not None:
            raise self._refused(request, slot, refusal)
        return Admission(event_id=event, budgeted=True)

    def _why(self, session: Session, request: DispatchRequest, slot: Slot) -> str:
        """Why no claim admitted this request: read after the flip found nothing to flip."""
        claim = ServiceNowRequestClaim
        row = session.execute(
            select(claim.state, claim.dispatch_count).where(
                claim.source_instance == request.instance,
                claim.source_table == request.table,
                claim.slot_start == slot.start,
            )
        ).first()
        if row is None:
            return dispatch.REFUSED_UNRESERVED
        state, dispatched = row
        if dispatched:
            return dispatch.REFUSED_ALREADY_DISPATCHED
        if state != CLAIM_ATTEMPTING:
            return dispatch.REFUSED_CLAIM_CLOSED
        return dispatch.REFUSED_UNRESERVED  # pragma: no cover - the flip would have succeeded

    def _refuse(
        self,
        request: DispatchRequest,
        slot: Slot,
        now: datetime,
        reason: str,
        *,
        detail: str | None = None,
    ) -> Admission:
        with self._session_factory() as session, session.begin():
            self._insert(session, request, slot, now, budgeted=True, admitted=False, refusal=reason)
        raise self._refused(request, slot, reason, detail=detail)

    def _refused(
        self, request: DispatchRequest, slot: Slot, reason: str, *, detail: str | None = None
    ) -> ServiceNowDispatchRefused:
        logger.error(
            "servicenow_dispatch_refused",
            extra={
                "component": "servicenow_dispatch",
                "sn_table": request.table,
                "sn_resource": request.kind,
                "sn_context": request.context,
                "sn_purpose": request.purpose,
                "sn_run_id": request.run_id,
                "slot_start": slot.start.isoformat(),
                "reason": reason,
            },
        )
        return ServiceNowDispatchRefused(
            f"{request.table}: the request did not leave - {reason.replace('_', ' ')} "
            f"in the slot starting {slot.start.isoformat()}" + (f" ({detail})" if detail else ""),
            reason=reason,
        )

    # -- evidence ---------------------------------------------------------------------------------

    def _insert(
        self,
        session: Session,
        request: DispatchRequest,
        slot: Slot,
        now: datetime,
        *,
        budgeted: bool,
        admitted: bool,
        refusal: str | None = None,
    ) -> int:
        row = ServiceNowDispatch(
            source_instance=request.instance,
            resource=RESOURCE_BINARY if request.kind == dispatch.KIND_BINARY else RESOURCE_TABLE,
            source_table=request.table,
            resource_key=request.key,
            slot_start=slot.start,
            dispatched_at=now,
            context=request.context,
            purpose=request.purpose,
            run_id=request.run_id,
            budgeted=budgeted,
            admitted=admitted,
            refusal=refusal,
            pid=os.getpid(),
        )
        session.add(row)
        session.flush()
        if admitted:
            self._remember(session, request, now, int(row.id))
        return int(row.id)

    def _remember(
        self, session: Session, request: DispatchRequest, now: datetime, event_id: int
    ) -> None:
        """Keep this request's address as the table's last one - in the transaction that admits it.

        One row per (instance, table), replaced by the next request, so it never grows. Only the
        regular pull is kept (a tool's one-off read must not take the schedule's place), and only a
        table read that came with its address. The statement runs in a savepoint: a table that is
        not there, or a value that does not fit, loses this record and nothing else - evidence about
        a request must never be the reason the request does not leave.
        """
        if not self._keeps(request):
            return
        statement = pg_insert(ServiceNowLastRequest).values(
            source_instance=request.instance,
            source_table=request.table,
            phase=self._phase_of(request),
            request_url=request.url,
            requested_at=now,
            context=request.context,
            purpose=request.purpose,
            run_id=request.run_id,
            dispatch_id=event_id,
            status_code=None,
            finished_at=None,
            error=None,
            result_rows=None,
            output_json=None,
            output_bytes=None,
            output_omitted=None,
            output_dispatch_id=None,
        )
        statement = statement.on_conflict_do_update(
            index_elements=["source_instance", "source_table", "phase"],
            set_={
                column: statement.excluded[column]
                for column in (
                    "request_url",
                    "requested_at",
                    "context",
                    "purpose",
                    "run_id",
                    "dispatch_id",
                    "status_code",
                    "finished_at",
                    "error",
                    "result_rows",
                    "output_json",
                    "output_bytes",
                    "output_omitted",
                    "output_dispatch_id",
                )
            },
        )
        try:
            with session.begin_nested():
                session.execute(statement)
        except SQLAlchemyError:
            logger.exception(
                "servicenow_last_request_unwritten",
                extra={"component": "servicenow_dispatch", "sn_table": request.table},
            )

    def finish(self, admission: Admission, *, status_code: int | None, error: str | None) -> None:
        if admission.event_id is None:
            return
        try:
            with self._session_factory() as session, session.begin():
                finished_at = self._clock()
                session.execute(
                    update(ServiceNowDispatch)
                    .where(ServiceNowDispatch.id == admission.event_id)
                    .values(status_code=status_code, finished_at=finished_at, error=error)
                )
                try:
                    with session.begin_nested():
                        session.execute(
                            update(ServiceNowLastRequest)
                            .where(ServiceNowLastRequest.dispatch_id == admission.event_id)
                            .values(status_code=status_code, finished_at=finished_at, error=error)
                        )
                except SQLAlchemyError:
                    logger.exception(
                        "servicenow_last_request_unwritten",
                        extra={"component": "servicenow_dispatch"},
                    )
        except SQLAlchemyError:
            logger.exception(
                "servicenow_dispatch_finish_unwritten", extra={"component": "servicenow_dispatch"}
            )

    def note_rows(
        self, admission: Admission, *, rows: int, answer: KeptAnswer | None = None
    ) -> None:
        """The rows of the answer and the answer - on the table's last request, if it still is."""
        if admission.event_id is None:
            return
        values: dict[str, object] = {"result_rows": rows}
        if answer is not None:
            values |= {
                "output_json": answer.text,
                "output_bytes": answer.size,
                "output_omitted": answer.omitted,
                "output_dispatch_id": admission.event_id,
            }
        try:
            with self._session_factory() as session, session.begin():
                session.execute(
                    update(ServiceNowLastRequest)
                    .where(ServiceNowLastRequest.dispatch_id == admission.event_id)
                    .values(**values)
                )
        except SQLAlchemyError:
            logger.exception(
                "servicenow_last_request_rows_unwritten",
                extra={"component": "servicenow_dispatch"},
            )


def mode_for(settings: Settings, context: str, *, unbudgeted: bool = False) -> str:
    """How a context is gated: enforced against the claims, recorded, or not at all.

    The schedule's execution (start-up and every interval) is enforced - when the deployment runs
    the single-request mode, which is what makes claims exist. An explicit unbudgeted action of the
    operator, the nightly comparison (an inventory read, many pages by nature) and a deployment that
    switched the single-request mode off are recorded.
    """
    configured = settings.servicenow_dispatch_gate
    if configured == MODE_OFF:
        return MODE_OFF
    if configured == MODE_RECORD or unbudgeted:
        return MODE_RECORD
    if not settings.servicenow_sync_strict_single_request:
        return MODE_RECORD
    if context == access.CONTEXT_NIGHTLY:
        return MODE_RECORD
    return MODE_ENFORCE


def gate_for(
    settings: Settings,
    session_factory: sessionmaker[Session],
    context: str,
    *,
    unbudgeted: bool = False,
    explores: bool = False,
    clock: Callable[[], datetime] = _utc_now,
) -> SlotDispatchGate | None:
    """The gate a context of this deployment runs under, or None when gating is off.

    ``explores`` is for a read-only tool that may look at an instance this database does not
    belong to (discovery, a source comparison): it is not held to the database's instance.
    """
    mode = mode_for(settings, context, unbudgeted=unbudgeted)
    if mode == MODE_OFF and settings.servicenow_handoff_required:
        # Switching the budget off is not switching the handoff off: it records, and admits only
        # once the handoff is open.
        mode = MODE_RECORD
    if mode == MODE_OFF:
        return None
    budget = SlotBudget(
        session_factory,
        interval_seconds=settings.servicenow_sync_interval_minutes * 60,
        source_instance=configured_instance(settings),
        clock=clock,
    )
    return SlotDispatchGate(
        session_factory,
        budget,
        mode=mode,
        clock=clock,
        guard_instance=settings.servicenow_instance_guard and not explores,
        require_handoff=settings.servicenow_handoff_required,
    )


__all__ = [
    "MODES",
    "MODE_ENFORCE",
    "MODE_OFF",
    "MODE_RECORD",
    "SlotDispatchGate",
    "gate_for",
    "mode_for",
]
