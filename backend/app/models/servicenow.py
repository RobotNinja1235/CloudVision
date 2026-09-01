"""ServiceNow mirror tables.

Every table name and every source column name here comes from the live
discovery in `docs/servicenow/discovery.json`, not from assumption. A test
re-reads that artifact and fails if these models drift from it.

Two rules govern this module:

* **Source columns keep their ServiceNow internal names.** No labels, no
  translations, no corrected spellings. The planning material's
  ``on_updated_sys`` does not exist here; the instance uses
  ``sys_updated_on``.
* **CloudVision-derived columns on ``change_request`` begin with ``db_``.**
  They live on the change mirror because the project requires them there, but
  the prefix makes it impossible to mistake one for a source fact. The
  ChangeForge amendment renamed them from the older ``*_db`` suffix form; the
  rename is derived columns only, and no ServiceNow source column was renamed.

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
#:
#: **Integers, not strings.** ``change_request.state`` is an ``Integer`` column,
#: so a string constant compared against it never matches - the comparison is
#: not a type error, it is silently always false. The ChangeForge amendment
#: made these integers for that reason, and there is deliberately no string
#: form left anywhere in active runtime for a comparison to pick up by mistake.
CHANGE_STATE_NEW = -5
CHANGE_STATE_ASSESS = -4
CHANGE_STATE_AUTHORIZE = -3
CHANGE_STATE_SCHEDULED = -2
CHANGE_STATE_IMPLEMENT = -1
CHANGE_STATE_REVIEW = 0
CHANGE_STATE_CLOSED = 3
CHANGE_STATE_CANCELED = 4

CHANGE_STATE_LABELS: dict[int, str] = {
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


class ServiceNowMirrorCore:
    """Columns every mirrored ServiceNow table shares.

    All are source facts. ``sys_updated_on`` is indexed because incremental
    synchronisation queries on it every 20 minutes.

    ``assignment_group`` is here rather than in the assignment mixin below:
    Change keeps it, and it is the team identity every dashboard groups on.
    """

    sys_id: Mapped[str] = _sys_id()
    sys_created_on: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    sys_updated_on: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, index=True
    )
    number: Mapped[str | None] = mapped_column(String(64), nullable=True, index=True)
    state: Mapped[int | None] = mapped_column(Integer, nullable=True, index=True)
    short_description: Mapped[str | None] = mapped_column(Text, nullable=True)
    description: Mapped[str | None] = mapped_column(Text, nullable=True)
    assignment_group: Mapped[str | None] = _reference()


class ServiceNowOperationalAssignmentMixin:
    """``active`` and ``assigned_to`` - for the three mirrors that keep them.

    These were on the shared base until the ChangeForge amendment removed both
    from ``change_request``. Removing them from the base would have silently
    stripped Incident, Problem and Request Item as well, so the base was split
    by composition instead: the core above is what all four share, and this
    mixin is what the other three add.

    The split is structural, not cosmetic. A schema test asserts that
    ``change_request`` has neither column and that the other three tables have
    both, because "we removed it from one table" is exactly the kind of change
    that quietly becomes "we removed it from four".
    """

    active: Mapped[bool | None] = mapped_column(Boolean, nullable=True)
    assigned_to: Mapped[str | None] = _reference()


#: Backwards-compatible alias. The old name meant "the shared mirror base",
#: which is now the core; nothing may add ``active``/``assigned_to`` through it.
ServiceNowMirror = ServiceNowMirrorCore


class ChangeRequest(ServiceNowMirrorCore, Base):
    """Mirror of ``change_request`` - the operational change activity table.

    This resolves the planning document's ``request_change`` /
    ``change_request`` inconsistency: the instance has ``change_request``.

    Under the ChangeForge amendment the duration semantics are::

        planned duration = db_duration        decoded from u_duration
        actual duration  = db_actual_end_date - db_actual_start_date

    ``db_duration`` is the planned-duration authority. It is **not**
    ``end_date - start_date``: that was the pre-amendment definition, and
    ``end_date`` now serves delay only. It is also not ``calendar_duration``,
    which is a different ServiceNow field entirely - inherited from ``task``,
    never the planned-duration authority, and no longer mirrored here.

    ``u_duration`` is the verified ServiceNow source fact: a custom
    ``glide_duration`` column defined directly on ``change_request``, decoded
    from its 1970-01-01 offset encoding by the shared conversion layer. It is
    mirrored, never written back, and never conflated with ``db_duration``,
    which is CloudVision-owned and carries the amendment's validity rules.

    This mirror deliberately does **not** inherit
    :class:`ServiceNowOperationalAssignmentMixin`: ChangeForge removed
    ``active`` and ``assigned_to`` from Change only.

    ``work_start`` / ``work_end`` are ServiceNow timestamp fields, mirrored as
    source facts. They are not CloudVision's actual-timing authority, so the
    two never get conflated. ChangeForge did not remove them: its removal list
    is exactly six columns, and dropping a seventh because it is unused would
    be the blind drop the amendment prohibits.
    """

    __tablename__ = CHANGE_TABLE
    __table_args__ = (
        CheckConstraint(
            "db_actual_unused_percents IS NULL OR db_actual_unused_percents >= 0",
            name="unused_percent_non_negative",
        ),
        # No upper bound: exceeding the plan by more than 100% is possible.
        CheckConstraint(
            "db_actual_percents_exceeded IS NULL OR db_actual_percents_exceeded >= 0",
            name="exceeded_percent_non_negative",
        ),
        CheckConstraint(
            "db_actual_duration IS NULL OR db_actual_duration >= INTERVAL '0'",
            name="duration_actual_non_negative",
        ),
        CheckConstraint(
            "db_delay_duration IS NULL OR db_delay_duration >= INTERVAL '0'",
            name="duration_delay_non_negative",
        ),
        # The planned-duration authority is a duration, so a negative one is
        # not a small error - it would invert every percentage derived from it.
        CheckConstraint(
            "db_duration IS NULL OR db_duration > INTERVAL '0'",
            name="db_duration_positive",
        ),
        Index("ix_change_request_planned_window", "start_date", "end_date"),
        Index("ix_change_request_assignment_group", "assignment_group"),
    )

    # --- ServiceNow source fields ----------------------------------------
    start_date: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    end_date: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    #: The verified planned-duration source field: a custom ``glide_duration``
    #: on ``change_request``, resolved by Phase 02 discovery as
    #: ``planned_duration -> u_duration``. The wire form is an offset from
    #: 1970-01-01, decoded by the shared conversion layer and stored as a real
    #: INTERVAL so it aggregates correctly. Mirrored as a source fact;
    #: ``db_duration`` is what CloudVision reasons with.
    u_duration: Mapped[timedelta | None] = mapped_column(Interval, nullable=True)
    #: ServiceNow actual times - source facts, not CloudVision-derived.
    work_start: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    work_end: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    business_service: Mapped[str | None] = _reference()
    #: ServiceNow's own change type. Distinct from CloudVision's db_change_type.
    type: Mapped[str | None] = mapped_column(Text, nullable=True)

    # --- CloudVision-derived fields (never written by an import) ----------
    #: Planned duration, decoded from ``u_duration`` and subject to
    #: ChangeForge validity: a non-positive source duration yields NULL rather
    #: than a divisor that would fabricate a percentage.
    db_duration: Mapped[timedelta | None] = mapped_column(Interval, nullable=True)
    db_actual_start_date: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    db_actual_end_date: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    db_actual_duration: Mapped[timedelta | None] = mapped_column(Interval, nullable=True)
    #: NUMERIC(12, 3), not (7, 3). The exceeded percentage is deliberately
    #: uncapped, and a 15-minute window that actually ran two days is
    #: 19 100 % - a real measurement that the narrower type rejected outright.
    #: See migration 0007. ChangeForge preserves this magnitude deliberately:
    #: two decimals is an output rule applied once at the serialization
    #: boundary, never a reason to narrow storage.
    db_actual_unused_percents: Mapped[Decimal | None] = mapped_column(Numeric(12, 3), nullable=True)
    db_actual_percents_exceeded: Mapped[Decimal | None] = mapped_column(
        Numeric(12, 3), nullable=True
    )
    db_delay_duration: Mapped[timedelta | None] = mapped_column(Interval, nullable=True)
    db_change_type: Mapped[str | None] = mapped_column(
        String(64),
        ForeignKey("change_type_values.key", ondelete="RESTRICT"),
        nullable=True,
        index=True,
    )


class Incident(ServiceNowMirrorCore, ServiceNowOperationalAssignmentMixin, Base):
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


class Problem(ServiceNowMirrorCore, ServiceNowOperationalAssignmentMixin, Base):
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


class RequestItem(ServiceNowMirrorCore, ServiceNowOperationalAssignmentMixin, Base):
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
    "ServiceNowMirrorCore",
    "ServiceNowOperationalAssignmentMixin",
]
