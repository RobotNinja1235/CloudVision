"""What the registry's read plans keep: the request variables, and the hourly request claims.

``request_variables``
    What each request's catalogue form said, **one row per variable ownership**
    (``sc_item_option_mtom``): the request it belongs to, the question and its technical name, the
    answer, and the two source clocks it comes from. It is the only local home of those answers -
    there is no local copy of ``sc_item_option_mtom`` and none of ``sc_item_option`` - and it is
    written by one read of the ownership table that asks for the answer through dot-walking.

    The *clocks* are kept apart: ``ownership_updated_on`` is when the ownership row moved and
    ``option_updated_on`` when the answer it points at did. Either can be the newer one (a box is
    ticked on the answer; a form is re-linked on the ownership), so neither, and not their minimum,
    is a cursor. ``source_oldest_updated_on`` is the older of the two **when both are known**: a
    figure for people to read ("how stale is the oldest thing this row rests on"), never a
    position to resume from. It is a stored generated column, so it cannot disagree with them.

    A row whose answer was cleared is kept (``is_empty``) so that the dialog stops showing the old
    value; one that arrives empty and was never stored is not stored at all. ``0`` and ``false`` are
    answers.

``servicenow_request_claims``
    The durable budget of the hourly rounds: one row per (instance, table, hourly slot) says that a
    request for that table in that slot was claimed - *before* it was sent. A second worker, a
    start-up after a restart or a manual run in the same slot finds the row and does not ask again;
    a crash after the claim leaves ``attempting`` behind, and in strict mode that table is not asked
    again until the next slot (the next round takes the whole gap). A fresh random run id does not
    make a new slot, and neither does another consumer: the budget is the *instance's table*.

    A claim has two phases. The service **claims** (the reservation); the transport **dispatches**
    (``dispatch_count`` 0 -> 1, atomically, as the request is about to leave). Only a claim that
    is still ``attempting`` and has not been dispatched admits a send, so a second GET to the table
    - a page, a retry, a fill, a manual command - is refused before it leaves.

``servicenow_dispatches``
    The append-only record of what the transport saw: one row per physical GET that was admitted (or
    refused before it left), against a claim (``budgeted``) or as an explicit unbudgeted operator
    action. Traffic reports count these rows; a claim is what was reserved, not what was sent.

``servicenow_last_requests``
    The last request of the regular pull that left for each table of an instance: its **exact
    address**, when it left, how it ended and how many rows the answer held. One row per table,
    replaced by the next request - so it never grows - and written in the transaction that admits
    the request, from the one place every request passes. It is what the "ServiceNow queries"
    window of the knowledge sources popup shows, for anyone who wants to run the same query by
    hand and see whether the instance answers ``{"result": []}``. It keeps the answer too - the
    body itself when it fits ``SERVICENOW_LAST_ANSWER_BYTES``, else its first records - so the
    window can show the output without asking the instance again.
"""

from __future__ import annotations

from datetime import datetime

from sqlalchemy import (
    BigInteger,
    Boolean,
    CheckConstraint,
    Computed,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
    text,
)
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base
from app.db.source_types import SYS_ID_LENGTH
from app.models.common import TimestampTZ, utc_now_column

#: How an answer is held, for the dialog's formatter.
VARIABLE_VALUE_KINDS: tuple[str, ...] = ("text", "boolean", "number", "reference", "masked")

CLAIM_ATTEMPTING = "attempting"
CLAIM_COMPLETED = "completed"
CLAIM_FAILED = "failed"
CLAIM_STATES: tuple[str, ...] = (CLAIM_ATTEMPTING, CLAIM_COMPLETED, CLAIM_FAILED)


class RequestVariable(Base):
    """One variable of one request: the question, the answer, and the clocks they come from."""

    __tablename__ = "request_variables"
    __table_args__ = (
        Index("ix_request_variables_request", "request_sys_id"),
        Index(
            "ix_request_variables_option",
            "option_sys_id",
            postgresql_where=text("option_sys_id IS NOT NULL"),
        ),
        Index("ix_request_variables_name", "variable_name"),
    )

    #: The ownership row's ``sys_id`` - the identity. A variable's *name* is not: two questions can
    #: share one, and a variable set repeats it.
    ownership_sys_id: Mapped[str] = mapped_column(String(SYS_ID_LENGTH), primary_key=True)
    #: The request item. No foreign key: the answer can arrive before the request does, and it is
    #: kept (the join happens when the request is there) rather than refused.
    request_sys_id: Mapped[str] = mapped_column(String(SYS_ID_LENGTH), nullable=False)
    option_sys_id: Mapped[str | None] = mapped_column(String(SYS_ID_LENGTH), nullable=True)
    definition_sys_id: Mapped[str | None] = mapped_column(String(SYS_ID_LENGTH), nullable=True)
    #: The question's technical name (``item_option_new.name``), as the instance spells it.
    variable_name: Mapped[str] = mapped_column(Text, nullable=False)
    #: The question as a person reads it (the definition's display text), when the response had it.
    variable_label: Mapped[str | None] = mapped_column(Text, nullable=True)
    #: The definition's type code and order, when the instance sent them. Raw: a code is no label.
    variable_type: Mapped[str | None] = mapped_column(String(32), nullable=True)
    variable_order: Mapped[int | None] = mapped_column(Integer, nullable=True)
    value_kind: Mapped[str] = mapped_column(String(16), nullable=False, default="text")
    value_text: Mapped[str | None] = mapped_column(Text, nullable=True)
    #: No content for display (NULL, or only whitespace or markup). ``0``, ``false`` and ``"0"``
    #: are answers, not empty.
    is_empty: Mapped[bool] = mapped_column(Boolean, nullable=False)
    #: The name says it is a secret; the answer was not kept.
    masked: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    ownership_created_on: Mapped[datetime | None] = mapped_column(TimestampTZ, nullable=True)
    ownership_updated_on: Mapped[datetime] = mapped_column(TimestampTZ, nullable=False)
    option_created_on: Mapped[datetime | None] = mapped_column(TimestampTZ, nullable=True)
    option_updated_on: Mapped[datetime | None] = mapped_column(TimestampTZ, nullable=True)
    #: The older of the two source clocks, only when both are known. Display, never a cursor.
    source_oldest_updated_on: Mapped[datetime | None] = mapped_column(
        TimestampTZ,
        Computed(
            "CASE WHEN ownership_updated_on IS NOT NULL AND option_updated_on IS NOT NULL "
            "THEN LEAST(ownership_updated_on, option_updated_on) END",
            persisted=True,
        ),
        nullable=True,
    )
    run_id: Mapped[int | None] = mapped_column(
        BigInteger, ForeignKey("sync_runs.id", ondelete="SET NULL"), nullable=True
    )
    fetched_at: Mapped[datetime] = utc_now_column()


class ServiceNowRequestClaim(Base):
    """A table's request in one hourly slot was claimed - before it was sent."""

    __tablename__ = "servicenow_request_claims"

    #: The physical instance (its host). ``''`` is a claim written before the instance was part of
    #: the key; the claim code reads it as a claim of whichever instance asks.
    source_instance: Mapped[str] = mapped_column(String(255), primary_key=True, server_default="")
    source_table: Mapped[str] = mapped_column(String(128), primary_key=True)
    #: The slot's start (UTC), on the anchor's grid: anchor + k * interval.
    slot_start: Mapped[datetime] = mapped_column(TimestampTZ, primary_key=True)
    #: Who claimed it - attribution, not part of the budget.
    source_name: Mapped[str] = mapped_column(String(64), nullable=False)
    claimed_at: Mapped[datetime] = utc_now_column()
    run_id: Mapped[int | None] = mapped_column(
        BigInteger, ForeignKey("sync_runs.id", ondelete="SET NULL"), nullable=True
    )
    state: Mapped[str] = mapped_column(String(16), nullable=False)
    finished_at: Mapped[datetime | None] = mapped_column(TimestampTZ, nullable=True)
    note: Mapped[str | None] = mapped_column(String(200), nullable=True)
    #: Set to 1 by the transport as the request leaves; a second send finds it and is refused.
    dispatch_count: Mapped[int] = mapped_column(Integer, nullable=False, server_default="0")
    dispatched_at: Mapped[datetime | None] = mapped_column(TimestampTZ, nullable=True)


class ServiceNowDispatch(Base):
    """One physical GET the transport admitted - or refused before it left."""

    __tablename__ = "servicenow_dispatches"
    __table_args__ = (
        CheckConstraint("resource IN ('table', 'binary')", name="resource"),
        Index("ix_servicenow_dispatches_key", "source_instance", "source_table", "slot_start"),
        Index("ix_servicenow_dispatches_dispatched_at", "dispatched_at"),
    )

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    source_instance: Mapped[str] = mapped_column(String(255), nullable=False)
    #: ``table`` - a Table API list or record; ``binary`` - one attachment's bytes.
    resource: Mapped[str] = mapped_column(String(16), nullable=False)
    #: The table asked; for a binary, ``sys_attachment``.
    source_table: Mapped[str] = mapped_column(String(128), nullable=False)
    #: A binary's attachment ``sys_id``.
    resource_key: Mapped[str | None] = mapped_column(String(64), nullable=True)
    #: The slot the request was **dispatched** in (not the one it finished in).
    slot_start: Mapped[datetime | None] = mapped_column(TimestampTZ, nullable=True)
    dispatched_at: Mapped[datetime] = utc_now_column()
    #: The authorized context (``startup`` / ``scheduled`` / ``nightly`` / ``manual``).
    context: Mapped[str] = mapped_column(String(16), nullable=False)
    purpose: Mapped[str | None] = mapped_column(String(48), nullable=True)
    run_id: Mapped[int | None] = mapped_column(
        BigInteger, ForeignKey("sync_runs.id", ondelete="SET NULL"), nullable=True
    )
    #: Admitted against a claim of the slot. False: an explicit unbudgeted action, recorded as such.
    budgeted: Mapped[bool] = mapped_column(Boolean, nullable=False)
    #: False: refused before it left (nothing was sent); ``refusal`` says why.
    admitted: Mapped[bool] = mapped_column(Boolean, nullable=False)
    refusal: Mapped[str | None] = mapped_column(String(32), nullable=True)
    status_code: Mapped[int | None] = mapped_column(Integer, nullable=True)
    finished_at: Mapped[datetime | None] = mapped_column(TimestampTZ, nullable=True)
    #: The class of the error that ended it, never its text.
    error: Mapped[str | None] = mapped_column(String(64), nullable=True)
    pid: Mapped[int | None] = mapped_column(Integer, nullable=True)


#: The two kinds of pull a table's last request is kept for: the hourly sync's rounds, and the
#: general sync (the one pass over the last twelve months the system starts with, 2026-11-10).
PHASE_HOURLY = "hourly"
PHASE_GENERAL = "general"


class ServiceNowLastRequest(Base):
    """The last request of the regular pull that left for one table of one instance.

    One row per (instance, table, phase): the hourly sync's last request and the general sync's last
    request of the same table are two rows, so neither takes the other's place.
    """

    __tablename__ = "servicenow_last_requests"
    __table_args__ = (Index("ix_servicenow_last_requests_dispatch", "dispatch_id"),)

    source_instance: Mapped[str] = mapped_column(String(255), primary_key=True)
    source_table: Mapped[str] = mapped_column(String(128), primary_key=True)
    #: ``hourly`` or ``general`` (see :data:`PHASE_HOURLY`).
    phase: Mapped[str] = mapped_column(
        String(16), primary_key=True, default=PHASE_HOURLY, server_default=PHASE_HOURLY
    )
    #: The address as the client sent it: encoded, with no credential in it. A query string can
    #: run to several thousand characters (the field list alone is a few hundred names).
    request_url: Mapped[str] = mapped_column(Text, nullable=False)
    #: When the request was admitted to leave.
    requested_at: Mapped[datetime] = mapped_column(TimestampTZ, nullable=False)
    #: The authorized execution (``startup`` / ``scheduled`` / ``manual``) and the reason.
    context: Mapped[str] = mapped_column(String(16), nullable=False)
    purpose: Mapped[str | None] = mapped_column(String(48), nullable=True)
    run_id: Mapped[int | None] = mapped_column(
        BigInteger, ForeignKey("sync_runs.id", ondelete="SET NULL"), nullable=True
    )
    #: The ``servicenow_dispatches`` row this describes; how the request's end finds its way here.
    dispatch_id: Mapped[int | None] = mapped_column(
        BigInteger, ForeignKey("servicenow_dispatches.id", ondelete="SET NULL"), nullable=True
    )
    #: NULL until the request ends. Then the HTTP status, or - when it ended without one - the
    #: class of the error (never its text).
    status_code: Mapped[int | None] = mapped_column(Integer, nullable=True)
    finished_at: Mapped[datetime | None] = mapped_column(TimestampTZ, nullable=True)
    error: Mapped[str | None] = mapped_column(String(64), nullable=True)
    #: How many rows the answer held; 0 is ``{"result": []}``. NULL: no answer was read.
    result_rows: Mapped[int | None] = mapped_column(Integer, nullable=True)
    #: What the instance answered, as JSON text: the body itself when it fits
    #: ``SERVICENOW_LAST_ANSWER_BYTES``, else its first records as valid JSON. NULL: not kept (the
    #: setting is 0, or the request ended without an answer). Deferred: the window's list never
    #: loads it; the output view asks for it by name.
    output_json: Mapped[str | None] = mapped_column(Text, nullable=True, deferred=True)
    #: The size of ``output_json`` in bytes (NULL with it), so the list can say there is something
    #: to show without reading it.
    output_bytes: Mapped[int | None] = mapped_column(Integer, nullable=True)
    #: How many records of the answer are not in ``output_json``; 0 when it is whole.
    output_omitted: Mapped[int | None] = mapped_column(Integer, nullable=True)
    #: The ``servicenow_dispatches`` row the answer is the answer *of*. The answer is shown only
    #: while this is ``dispatch_id``: a writer that replaces the row and does not know about answers
    #: (the scheduler of the version before this column, during a rolling restart) moves
    #: ``dispatch_id`` and leaves the old answer behind, and an answer beside the address of another
    #: request is worse than none.
    output_dispatch_id: Mapped[int | None] = mapped_column(BigInteger, nullable=True)


class ServiceNowFence(Base):
    """The fencing counter of one run lock: whoever takes the lock increments it.

    A worker carries the value it took through its run; a dispatch and every position written down
    check that it is still the current one, so a worker that lost the lock cannot go on.
    """

    __tablename__ = "servicenow_fences"

    name: Mapped[str] = mapped_column(String(80), primary_key=True)
    token: Mapped[int] = mapped_column(BigInteger, nullable=False, server_default="0")
    holder: Mapped[str | None] = mapped_column(String(64), nullable=True)
    acquired_at: Mapped[datetime] = utc_now_column()


USER_RESOLVED = "resolved"
USER_NOT_FOUND = "not_found"
PHONE_KNOWN = "known"
PHONE_EMPTY = "empty"
PHONE_UNKNOWN = "unknown"


class ServiceNowUser(Base):
    """A person a record points at: a name and a phone, with the user's own clock.

    Read by the narrow ``sys_user`` plan (``sys_id,name,mobile_phone,sys_updated_on``) for the users
    the local records reference - never the whole table. ``checked_through`` is the moment the row
    was last confirmed against the source; ``source_updated_at`` is the user's own
    ``sys_updated_on``. A user the instance did not return is kept as ``not_found`` so the same
    identity is not asked for every hour. ``phone_state`` tells a phone the source returned empty
    (``empty``: cleared - nothing older stands in its place) from one it did not return at all
    (``unknown``: access rules may have omitted it).
    """

    __tablename__ = "servicenow_users"
    __table_args__ = (
        CheckConstraint("resolution IN ('resolved', 'not_found')", name="resolution"),
        CheckConstraint("phone_state IN ('known', 'empty', 'unknown')", name="phone_state"),
        Index("ix_servicenow_users_checked_through", "checked_through"),
    )

    sys_id: Mapped[str] = mapped_column(String(SYS_ID_LENGTH), primary_key=True)
    name: Mapped[str | None] = mapped_column(Text, nullable=True)
    mobile_phone: Mapped[str | None] = mapped_column(Text, nullable=True)
    resolution: Mapped[str] = mapped_column(
        String(16), nullable=False, server_default=USER_RESOLVED
    )
    phone_state: Mapped[str] = mapped_column(
        String(16), nullable=False, server_default=PHONE_UNKNOWN
    )
    source_updated_at: Mapped[datetime | None] = mapped_column(TimestampTZ, nullable=True)
    checked_through: Mapped[datetime] = mapped_column(TimestampTZ, nullable=False)
    fetched_at: Mapped[datetime] = utc_now_column()
    run_id: Mapped[int | None] = mapped_column(BigInteger, nullable=True)


__all__ = [
    "PHONE_EMPTY",
    "PHONE_KNOWN",
    "PHONE_UNKNOWN",
    "USER_NOT_FOUND",
    "USER_RESOLVED",
    "ServiceNowUser",
    "CLAIM_ATTEMPTING",
    "CLAIM_COMPLETED",
    "CLAIM_FAILED",
    "CLAIM_STATES",
    "VARIABLE_VALUE_KINDS",
    "RequestVariable",
    "ServiceNowDispatch",
    "ServiceNowFence",
    "ServiceNowLastRequest",
    "ServiceNowRequestClaim",
]
