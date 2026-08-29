"""ServiceNow mirror tables.

Every table name and every source column name here comes from the live
discovery in `docs/servicenow/discovery.json`, not from assumption. A test
re-reads that artifact and fails if these models drift from it.

Two rules govern this module:

* **Source columns keep their ServiceNow internal names.** No labels, no
  translations, no corrected spellings. The planning material's
  ``on_updated_sys`` does not exist here; the instance uses
  ``sys_updated_on``.
* **CloudVision-derived columns end in ``_db``.** They live on the change
  mirror because the project requires them there, but the suffix makes it
  impossible to mistake one for a source fact.

Reference columns hold the referenced ``sys_id``, never a display label.
No foreign keys are declared to referenced ServiceNow tables (``sys_user``,
``sys_user_group``, ``cmdb_ci_service`` …) because CloudVision does not
mirror them; a speculative FK would break ingestion the first time a record
points at an unmirrored row.
"""

from __future__ import annotations

from datetime import datetime, timedelta
from decimal import Decimal

from sqlalchemy import (
    Boolean,
    CheckConstraint,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    Interval,
    Numeric,
    String,
    Text,
)
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base
from app.db.source_types import SYS_ID_LENGTH

#: Discovered internal table names. Imported by later phases so that no other
#: module has to hard-code a ServiceNow table name.
CHANGE_TABLE = "change_request"
INCIDENT_TABLE = "incident"
PROBLEM_TABLE = "problem"
REQUEST_ITEM_TABLE = "sc_req_item"

SERVICENOW_MIRROR_TABLES = (
    PROBLEM_TABLE,
    CHANGE_TABLE,
    INCIDENT_TABLE,
    REQUEST_ITEM_TABLE,
)

#: Raw change-state values as enumerated from sys_choice on the instance.
#: These are source codes, not CloudVision concepts; later phases map meaning
#: onto them rather than guessing numbers.
CHANGE_STATE_NEW = "-5"
CHANGE_STATE_ASSESS = "-4"
CHANGE_STATE_AUTHORIZE = "-3"
CHANGE_STATE_SCHEDULED = "-2"
CHANGE_STATE_IMPLEMENT = "-1"
CHANGE_STATE_REVIEW = "0"
CHANGE_STATE_CLOSED = "3"
CHANGE_STATE_CANCELED = "4"

CHANGE_STATE_LABELS: dict[str, str] = {
    CHANGE_STATE_NEW: "New",
    CHANGE_STATE_ASSESS: "Assess",
    CHANGE_STATE_AUTHORIZE: "Authorize",
    CHANGE_STATE_SCHEDULED: "Scheduled",
    CHANGE_STATE_IMPLEMENT: "Implement",
    CHANGE_STATE_REVIEW: "Review",
    CHANGE_STATE_CLOSED: "Closed",
    CHANGE_STATE_CANCELED: "Canceled",
}

#: Incident state display values, as verified by Phase 02 discovery from the
#: instance's own choice metadata.
#:
#: Keyed by the raw **integer**, because `incident.state` is an integer column
#: and the integer is the grouping identity everywhere downstream. Change states
#: are strings above because that is what that table's choices are; the two
#: differ because the source differs, not by accident.
#:
#: This is a display lookup, not an enumeration of what may exist. A value the
#: instance adds later is not in this table, and the dashboard shows it as its
#: raw number rather than dropping the records - a silently under-reporting
#: chart has no visible symptom.
INCIDENT_STATE_LABELS: dict[int, str] = {
    1: "New",
    2: "In Progress",
    3: "On Hold",
    6: "Resolved",
    7: "Closed",
    8: "Canceled",
}


def _sys_id() -> Mapped[str]:
    return mapped_column(String(SYS_ID_LENGTH), primary_key=True)


def _reference() -> Mapped[str | None]:
    """A ServiceNow reference column: holds the referenced sys_id."""
    return mapped_column(String(SYS_ID_LENGTH), nullable=True)


class ServiceNowMirror:
    """Columns every mirrored ServiceNow table shares.

    All are source facts. ``sys_updated_on`` is indexed because incremental
    synchronisation queries on it every 30 minutes.
    """

    sys_id: Mapped[str] = _sys_id()
    sys_created_on: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    sys_updated_on: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, index=True
    )
    number: Mapped[str | None] = mapped_column(String(64), nullable=True, index=True)
    state: Mapped[int | None] = mapped_column(Integer, nullable=True, index=True)
    active: Mapped[bool | None] = mapped_column(Boolean, nullable=True)
    short_description: Mapped[str | None] = mapped_column(Text, nullable=True)
    description: Mapped[str | None] = mapped_column(Text, nullable=True)
    assignment_group: Mapped[str | None] = _reference()
    assigned_to: Mapped[str | None] = _reference()


class ChangeRequest(ServiceNowMirror, Base):
    """Mirror of ``change_request`` - the operational change activity table.

    This resolves the planning document's ``request_change`` /
    ``change_request`` inconsistency: the instance has ``change_request``.

    CloudVision duration semantics are fixed and do not depend on any source
    duration column::

        planned duration = end_date - start_date
        actual duration  = date_end_actual_db - date_start_actual_db

    where the actual timestamps are derived, in a later phase, from observed
    Implement/Closed state transitions.

    ``calendar_duration`` is mirrored as a raw source fact. Discovery verified
    only that it exists and is of type ``glide_duration``; its business
    semantics were not established and CloudVision does not rely on them.

    ``work_start`` / ``work_end`` are ServiceNow timestamp fields, likewise
    mirrored as source facts. They are not CloudVision's actual-timing
    authority, so the two never get conflated.
    """

    __tablename__ = CHANGE_TABLE
    __table_args__ = (
        CheckConstraint(
            "unused_percent_actual_db IS NULL OR unused_percent_actual_db >= 0",
            name="unused_percent_non_negative",
        ),
        # No upper bound: exceeding the plan by more than 100% is possible.
        CheckConstraint(
            "exceeded_percent_actual_db IS NULL OR exceeded_percent_actual_db >= 0",
            name="exceeded_percent_non_negative",
        ),
        CheckConstraint(
            "duration_actual_db IS NULL OR duration_actual_db >= INTERVAL '0'",
            name="duration_actual_non_negative",
        ),
        CheckConstraint(
            "duration_delay_db IS NULL OR duration_delay_db >= INTERVAL '0'",
            name="duration_delay_non_negative",
        ),
        Index("ix_change_request_planned_window", "start_date", "end_date"),
        Index("ix_change_request_assignment_group", "assignment_group"),
    )

    # --- ServiceNow source fields ----------------------------------------
    start_date: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    end_date: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    #: ServiceNow source duration field, mirrored as a source fact. The wire
    #: form is an offset from 1970-01-01, decoded on import and stored as a
    #: real INTERVAL so it aggregates correctly. CloudVision does not use it
    #: as its planned-duration or actual-duration authority.
    calendar_duration: Mapped[timedelta | None] = mapped_column(Interval, nullable=True)
    #: ServiceNow actual times - source facts, not CloudVision-derived.
    work_start: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    work_end: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    implementation_plan: Mapped[str | None] = mapped_column(Text, nullable=True)
    close_notes: Mapped[str | None] = mapped_column(Text, nullable=True)
    business_service: Mapped[str | None] = _reference()
    company: Mapped[str | None] = _reference()
    #: ServiceNow's own change type. Distinct from CloudVision's change_type_db.
    type: Mapped[str | None] = mapped_column(Text, nullable=True)

    # --- CloudVision-derived fields (never written by an import) ----------
    date_start_actual_db: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    date_end_actual_db: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    duration_actual_db: Mapped[timedelta | None] = mapped_column(Interval, nullable=True)
    #: NUMERIC(12, 3), not (7, 3). The exceeded percentage is deliberately
    #: uncapped, and a 15-minute window that actually ran two days is
    #: 19 100 % - a real measurement that the narrower type rejected outright.
    #: See migration 0007.
    unused_percent_actual_db: Mapped[Decimal | None] = mapped_column(Numeric(12, 3), nullable=True)
    exceeded_percent_actual_db: Mapped[Decimal | None] = mapped_column(
        Numeric(12, 3), nullable=True
    )
    duration_delay_db: Mapped[timedelta | None] = mapped_column(Interval, nullable=True)
    change_type_db: Mapped[str | None] = mapped_column(
        String(64),
        ForeignKey("change_type_values.key", ondelete="RESTRICT"),
        nullable=True,
        index=True,
    )


class Incident(ServiceNowMirror, Base):
    """Mirror of ``incident`` - customer tickets.

    ``comments`` and ``work_notes`` are ``journal_input`` columns. The Table
    API returns only the most recent journal entry through them; full
    conversation history lives in ``sys_journal_field`` and is deliberately
    out of scope here.
    """

    __tablename__ = INCIDENT_TABLE
    __table_args__ = (
        Index("ix_incident_opened_at", "opened_at"),
        Index("ix_incident_priority", "priority"),
        Index("ix_incident_assignment_group", "assignment_group"),
    )

    priority: Mapped[int | None] = mapped_column(Integer, nullable=True)
    urgency: Mapped[int | None] = mapped_column(Integer, nullable=True)
    impact: Mapped[int | None] = mapped_column(Integer, nullable=True)
    opened_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    resolved_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    caller_id: Mapped[str | None] = _reference()
    company: Mapped[str | None] = _reference()
    business_service: Mapped[str | None] = _reference()
    #: Latest journal entry only. See the class docstring.
    comments: Mapped[str | None] = mapped_column(Text, nullable=True)
    work_notes: Mapped[str | None] = mapped_column(Text, nullable=True)


class Problem(ServiceNowMirror, Base):
    """Mirror of ``problem`` - reported operational problems and outages."""

    __tablename__ = PROBLEM_TABLE
    __table_args__ = (
        Index("ix_problem_opened_at", "opened_at"),
        Index("ix_problem_assignment_group", "assignment_group"),
    )

    opened_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    resolved_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    cause_notes: Mapped[str | None] = mapped_column(Text, nullable=True)
    business_service: Mapped[str | None] = _reference()


class RequestItem(ServiceNowMirror, Base):
    """Mirror of ``sc_req_item`` - customer requested items.

    This resolves the planning document's ``item_req_sc``, which does not
    exist on the instance and appears to be a transposition of the standard
    name.

    ``request`` points at ``sc_request``, the parent request. That table is
    not mirrored in this phase, so the reference is stored as a raw sys_id
    with no foreign key; whether the parent is needed is a Phase 15 decision.
    """

    __tablename__ = REQUEST_ITEM_TABLE
    __table_args__ = (
        Index("ix_sc_req_item_opened_at", "opened_at"),
        Index("ix_sc_req_item_priority", "priority"),
    )

    priority: Mapped[int | None] = mapped_column(Integer, nullable=True)
    urgency: Mapped[int | None] = mapped_column(Integer, nullable=True)
    opened_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    requested_for: Mapped[str | None] = _reference()
    opened_by: Mapped[str | None] = _reference()
    company: Mapped[str | None] = _reference()
    cat_item: Mapped[str | None] = _reference()
    #: Parent sc_request. Not mirrored in Phase 03; stored as raw identity.
    request: Mapped[str | None] = _reference()


__all__ = [
    "CHANGE_STATE_ASSESS",
    "CHANGE_STATE_AUTHORIZE",
    "CHANGE_STATE_CANCELED",
    "CHANGE_STATE_CLOSED",
    "CHANGE_STATE_IMPLEMENT",
    "CHANGE_STATE_LABELS",
    "INCIDENT_STATE_LABELS",
    "CHANGE_STATE_NEW",
    "CHANGE_STATE_REVIEW",
    "CHANGE_STATE_SCHEDULED",
    "CHANGE_TABLE",
    "INCIDENT_TABLE",
    "PROBLEM_TABLE",
    "REQUEST_ITEM_TABLE",
    "SERVICENOW_MIRROR_TABLES",
    "ChangeRequest",
    "Incident",
    "Problem",
    "RequestItem",
    "ServiceNowMirror",
]
