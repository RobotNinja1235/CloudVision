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
from typing import Any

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
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base
from app.db.source_types import SYS_ID_LENGTH

#: Discovered internal table names. Imported by later phases so that no other
#: module has to hard-code a ServiceNow table name.
CHANGE_TABLE = "change_request"
INCIDENT_TABLE = "incident"
PROBLEM_TABLE = "problem"
REQUEST_ITEM_TABLE = "sc_req_item"
#: The physical ServiceNow name is kept, as it is for every other mirror.
SERVICE_TABLE = "cmdb_ci_service"
#: Likewise. The assignment groups the operational mirrors reference.
USER_GROUP_TABLE = "sys_user_group"

#: Every table CloudVision mirrors from ServiceNow.
SERVICENOW_MIRROR_TABLES = (
    PROBLEM_TABLE,
    CHANGE_TABLE,
    INCIDENT_TABLE,
    REQUEST_ITEM_TABLE,
    SERVICE_TABLE,
    USER_GROUP_TABLE,
)

#: The mirrors the search index covers and the assistant may plan over.
#:
#: Not the same set as the one above, and the difference is deliberate.
#: ``cmdb_ci_service`` is mirrored - it is the authoritative service catalogue,
#: kept current by the same sync - but it is not indexed. Adding a table to the
#: index changes the source boundary and the compatibility key, which makes
#: every existing generation incompatible and forces a rebuild. That is a
#: decision a phase has to take on purpose, with the retrieval semantics
#: thought through, rather than something a table acquires by being mirrored.
#:
#: ``sys_user_group`` is absent for the same reason and one more of its own: a
#: group name is a *label* for records that are already indexed, not a document
#: anybody would retrieve. Indexing it would add 56 near-contentless documents
#: and invalidate every existing generation to do it.
#:
#: Until then the catalogue is queryable as data and absent from retrieval, and
#: the two tuples are what say so.
SERVICENOW_INDEXED_TABLES = (
    PROBLEM_TABLE,
    CHANGE_TABLE,
    INCIDENT_TABLE,
    REQUEST_ITEM_TABLE,
)

#: Raw ``u_state`` values, as defined on the instance's custom Change field.
#:
#: These are the company's Change lifecycle, not ServiceNow's out-of-the-box
#: one. The built-in ``state`` column still exists on ``change_request`` and is
#: **not** an authority: it carries ServiceNow's own -5/-4/-3/-2/-1/0/3/4
#: ladder, which looks similar enough to be mistaken for this one and means
#: something different. CloudVision reads ``u_state`` and nothing else.
#:
#: **Integers, not strings.** ``change_request.u_state`` is an ``Integer``
#: column, so a string constant compared against it never matches - not a type
#: error, silently always false. The Hebrew text below is a label for display,
#: never a comparison value.
CHANGE_U_STATE_NEW = -5
CHANGE_U_STATE_AWAITING_APPROVAL = -2
CHANGE_U_STATE_AWAITING_EXECUTION = -3
CHANGE_U_STATE_IMPLEMENT = -1
CHANGE_U_STATE_CLOSED = 3
CHANGE_U_STATE_CANCELED = 4

#: The complete accepted enumeration. Six values, and nothing else.
#:
#: ServiceNow's built-in ladder has an Assess (-4) and a Review (0) that the
#: company's does not. Those two are the ones worth naming: they are what an
#: instance would send if a Change were somehow reading the built-in field, and
#: an integer column accepts them silently. A Change stored at ``u_state = 0``
#: would sit in a lifecycle position CloudVision has no meaning for, excluded
#: from nothing and counted as nothing.
CHANGE_U_STATE_VALUES: frozenset[int] = frozenset(
    {
        CHANGE_U_STATE_NEW,
        CHANGE_U_STATE_AWAITING_APPROVAL,
        CHANGE_U_STATE_AWAITING_EXECUTION,
        CHANGE_U_STATE_IMPLEMENT,
        CHANGE_U_STATE_CLOSED,
        CHANGE_U_STATE_CANCELED,
    }
)

#: Display labels for ``u_state``. Presentation metadata: the number is the
#: authority everywhere else.
CHANGE_U_STATE_LABELS: dict[int, str] = {
    CHANGE_U_STATE_NEW: "נפתח",
    CHANGE_U_STATE_AWAITING_APPROVAL: "ממתין לאישור",
    CHANGE_U_STATE_AWAITING_EXECUTION: "ממתין לביצוע",
    CHANGE_U_STATE_IMPLEMENT: "בביצוע",
    CHANGE_U_STATE_CLOSED: "הסתיים",
    CHANGE_U_STATE_CANCELED: "בוטל",
}

#: Raw ``u_type`` values - the instance's operational activity type.
#:
#: Not to be confused with ``db_change_type``, which is CloudVision's derived
#: AI classification over a seven-value Hebrew taxonomy. These are three source
#: facts read from ServiceNow; that one is an inference CloudVision makes. They
#: are different dimensions and both are legitimately groupable.
CHANGE_U_TYPE_UNIT_COORDINATION = 0
CHANGE_U_TYPE_EMERGENT = 1
CHANGE_U_TYPE_INCIDENT_PROCEDURE = 2

#: The complete accepted ``u_type`` enumeration.
CHANGE_U_TYPE_VALUES: frozenset[int] = frozenset(
    {
        CHANGE_U_TYPE_UNIT_COORDINATION,
        CHANGE_U_TYPE_EMERGENT,
        CHANGE_U_TYPE_INCIDENT_PROCEDURE,
    }
)

CHANGE_U_TYPE_LABELS: dict[int, str] = {
    CHANGE_U_TYPE_UNIT_COORDINATION: "תיאום פעילות יחידתי",
    CHANGE_U_TYPE_EMERGENT: "פעילות מתפרצת",
    CHANGE_U_TYPE_INCIDENT_PROCEDURE: "נוהל תקלה",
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
    4: "Awaiting Caller",
    6: "Resolved",
    7: "Closed",
    8: "Canceled",
}

#: Problem state display values, from the instance's own choice metadata as
#: captured by Phase 02 discovery.
#:
#: A different enumeration from Incident's above, and not a variation on it:
#: `problem.state` runs 101-107 where `incident.state` runs 1-8. The two tables
#: answer different questions with the same column name, which is exactly why
#: neither map may be reached through a shared base.
#:
#: Read the same way as Incident's: a display lookup, not a statement of what
#: may exist. A choice the instance adds later is absent here and is shown as
#: its raw number rather than dropped, because a chart that silently omits
#: records under-reports with no visible symptom.
PROBLEM_STATE_LABELS: dict[int, str] = {
    101: "New",
    102: "Assess",
    103: "Root Cause Analysis",
    104: "Fix in Progress",
    106: "Resolved",
    107: "Closed",
}

#: The states whose meaning is "the work on this problem is finished".
#:
#: Presentation and data-quality only. Open/closed grouping is decided by
#: `active`, which the source contract documents as "whether the record is
#: open" and which cannot drift when the instance adds a state. This set exists
#: so a row whose `state` and `active` tell different stories can be *counted*
#: rather than quietly resolved in favour of one of them.
PROBLEM_RESOLVED_STATES: frozenset[int] = frozenset({106, 107})

#: The Hebrew each state is shown and asked for in.
#:
#: The instance labels these two tables in English; the product speaks Hebrew,
#: and so do the people asking it questions. Both dashboards already rendered
#: these words - each from its own inline copy - and the assistant needs the
#: same words to recognise "כמה תקלות בהמתנה". Three copies of one mapping is
#: two too many, so they live here beside the enumerations they translate.
#:
#: Every key is a key of the English map above. A state the instance adds later
#: appears in neither, and is shown as its raw number rather than dropped.
INCIDENT_STATE_HEBREW: dict[int, str] = {
    1: "חדש",
    2: "בטיפול",
    3: "בהמתנה",
    4: "ממתין לפונה",
    6: "נפתר",
    7: "סגור",
    8: "בוטל",
}

PROBLEM_STATE_HEBREW: dict[int, str] = {
    101: "חדש",
    102: "בהערכה",
    103: "ניתוח שורש",
    104: "בתיקון",
    106: "נפתר",
    107: "סגור",
}

#: The Hebrew status of a record, by table: the words the dashboards show.
#:
#: **Requests are absent on purpose.** ``sc_req_item`` has no verified state names, and the
#: requests dashboard shows the original ServiceNow number for that reason. A table with no
#: ladder here is shown the same way everywhere: as its number.
STATE_LABELS_BY_TABLE: dict[str, dict[int, str]] = {
    CHANGE_TABLE: CHANGE_U_STATE_LABELS,
    INCIDENT_TABLE: INCIDENT_STATE_HEBREW,
    PROBLEM_TABLE: PROBLEM_STATE_HEBREW,
}


def _sys_id() -> Mapped[str]:
    return mapped_column(String(SYS_ID_LENGTH), primary_key=True)


def _reference() -> Mapped[str | None]:
    """A ServiceNow reference column: holds the referenced sys_id."""
    return mapped_column(String(SYS_ID_LENGTH), nullable=True)


def _display_name() -> Mapped[str | None]:
    """A ServiceNow reference stored as its human-readable display value.

    Unbounded text, like the other business strings on the mirror. A reference
    *identity* has a known width; a reference *label* does not, and a column
    sized for the identity turns a longer team name into a synchronisation
    failure rather than a longer team name.
    """
    return mapped_column(Text, nullable=True)


class ServiceNowMirrorCore:
    """Columns every mirrored ServiceNow table shares.

    All are source facts. ``sys_updated_on`` is indexed because incremental
    synchronisation queries on it every 20 minutes.

    ``assignment_group`` is deliberately *not* here either. All four mirrors
    have one, but they no longer hold the same **kind** of value: Change stores
    the reference's display name and the other three store its ``sys_id``. One
    inherited column would have to pick a width, and picking the identity width
    is what made a legitimate team name fail to synchronise. See
    :class:`ServiceNowReferenceIdentityMixin`.

    ``state`` is deliberately *not* here. It was, until the Change source
    realignment: the instance's Change lifecycle is carried by the custom
    ``u_state`` field, and the built-in ``state`` is not an authority for
    Change at all. Removing it from this core rather than from four tables is
    the same reasoning that split ``active``/``assigned_to`` out below - see
    :class:`ServiceNowBuiltInStateMixin`.
    """

    sys_id: Mapped[str] = _sys_id()
    sys_created_on: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    sys_updated_on: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, index=True
    )
    number: Mapped[str | None] = mapped_column(String(64), nullable=True, index=True)
    short_description: Mapped[str | None] = mapped_column(Text, nullable=True)
    description: Mapped[str | None] = mapped_column(Text, nullable=True)


class ServiceNowReferenceIdentityMixin:
    """``assignment_group`` as the referenced ``sys_id``.

    For the three mirrors whose accepted contract stores reference identities.
    Change stores the display name instead, in a text column of its own, so the
    two cannot share a definition: ``VARCHAR(32)`` is exactly right for a
    ``sys_id`` and exactly wrong for "Database San Diego".

    Splitting rather than widening is deliberate. Making the shared column wide
    enough for Change would silently relax a constraint that is doing real work
    for the other three - a 40-character value in one of *their*
    ``assignment_group`` columns is a bug, and the width is what says so.
    """

    assignment_group: Mapped[str | None] = _reference()


class ServiceNowBuiltInStateMixin:
    """ServiceNow's own ``state`` - for the three mirrors that use it.

    Incident, Problem and Request Item read their lifecycle from the built-in
    ``state`` column and continue to do so; nothing about the Change
    realignment touches their contract. Change carries ``u_state`` instead,
    which is a different physical field with different values, so the two must
    not be reachable through one inherited attribute: a query written against
    the shared base would otherwise compile for Change and silently mean the
    wrong column.

    A schema test asserts that ``change_request`` has no ``state`` and that the
    other three do, because "we changed the authority for one table" is exactly
    the kind of change that quietly becomes "we changed it for four".
    """

    state: Mapped[int | None] = mapped_column(Integer, nullable=True, index=True)


class ServiceNowAttributesMixin:
    """The registry's open-ended fields: one JSONB ``attributes`` column, for the three mirrors
    whose dialogs show fields that are not typed columns.

    ``config/servicenow_schema.toml`` declares them (``store = "attributes"``). A field added there
    is asked for in the read the table already gets and kept here, with no migration; it is merged
    key by key (see :func:`app.db.upsert.upsert_rows`), so a field a response did not carry leaves
    the stored value alone and one it carried empty clears it. Nothing that is filtered, grouped or
    searched on lives here: those are typed columns. Never read for a record's *identity*.
    """

    attributes: Mapped[dict[str, Any]] = mapped_column(
        JSONB, nullable=False, server_default="{}", default=dict
    )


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


class ChangeRequest(ServiceNowMirrorCore, ServiceNowAttributesMixin, Base):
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

    **The source contract is exhaustive.** Thirteen ServiceNow facts are
    mirrored here as typed columns and nothing else. ``work_start`` and ``work_end`` were
    mirrored before the amendment and are not on that list, so they are gone
    too - they were ServiceNow's own actual timestamps, never CloudVision's
    actual-timing authority, and keeping them would have left ingestion asking
    for a broader contract than the one that was adopted.

    The one addition is not a column: ``attributes`` (the registry's open-ended JSONB, as on the
    other three operational mirrors) holds the activity record's added form fields -
    ``u_operational_impact_selectbox``, ``u_affected_sites`` and ``u_merhav``, declared in
    ``config/servicenow_schema.toml`` (the owner, 2026-11-04). They ride the one read the table
    already gets and are shown only; nothing is filtered, grouped or derived from them.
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
    #: The Change lifecycle authority. A custom field on the instance, holding
    #: the company's own six-value ladder; the built-in ``state`` is not read.
    u_state: Mapped[int | None] = mapped_column(Integer, nullable=True, index=True)
    start_date: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    end_date: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    #: The verified planned-duration source field: a custom ``glide_duration``
    #: on ``change_request``, resolved by Phase 02 discovery as
    #: ``planned_duration -> u_duration``. The wire form is an offset from
    #: 1970-01-01, decoded by the shared conversion layer and stored as a real
    #: INTERVAL so it aggregates correctly. Mirrored as a source fact;
    #: ``db_duration`` is what CloudVision reasons with.
    u_duration: Mapped[timedelta | None] = mapped_column(Interval, nullable=True)
    #: Stored as the reference's **display value**, not its sys_id: this is a
    #: dashboard axis and an assistant filter, and an identity is unreadable in
    #: both. See ``flatten_display_all`` in the conversion layer.
    #:
    #: ``Text``, not ``VARCHAR(32)``. The width that fits a ``sys_id`` exactly
    #: is an arbitrary cap on a business name, and "Outlook Web Access (OWA)"
    #: is already 25 characters - the next one is not a schema decision anybody
    #: should be making. A guessed 64 or 128 would only move the failure.
    business_service: Mapped[str | None] = _display_name()
    #: The team, as a name. Same reasoning, and the dimension every Change
    #: dashboard groups on.
    assignment_group: Mapped[str | None] = _display_name()
    #: The instance's operational activity type - a custom field, integer
    #: valued. Distinct from ``db_change_type``, which is CloudVision's derived
    #: classification; neither is ever computed from the other.
    u_type: Mapped[int | None] = mapped_column(Integer, nullable=True, index=True)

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


class Incident(
    ServiceNowMirrorCore,
    ServiceNowReferenceIdentityMixin,
    ServiceNowBuiltInStateMixin,
    ServiceNowOperationalAssignmentMixin,
    ServiceNowAttributesMixin,
    Base,
):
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
    #: When the incident was closed. A different instant from ``resolved_at`` - an incident is
    #: resolved first and closed after - and the one the Tickets dashboard's handling time ends
    #: at: the instance's closed tickets carry this and no resolution time.
    closed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    caller_id: Mapped[str | None] = _reference()
    company: Mapped[str | None] = _reference()
    business_service: Mapped[str | None] = _reference()
    #: The project the ticket belongs to, a reference: the identity, and (below) its display text,
    #: both from the one response the synchronisation already makes. Grouping and filtering use
    #: the identity; two projects with one name are two projects.
    u_project: Mapped[str | None] = _reference()
    u_project_name: Mapped[str | None] = mapped_column(Text, nullable=True)
    #: When the ticket was first answered, as the instance records it. The one source of the
    #: Tickets dashboard's first-response time: nothing is inferred from a journal.
    u_first_response_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    #: The category, as the instance stores it: ``customer issue``, ``usage/configuration issue``,
    #: ``question`` - spaces and slashes are part of the value. Never snake-cased, never relabelled.
    category: Mapped[str | None] = mapped_column(String(64), nullable=True)
    #: The environment choice, raw (``1`` non production, ``4`` pre production, ``2`` production,
    #: ``3`` unknown / not relevant). Text, because it is a code and not a quantity. A company
    #: field: absent from the development instance, where it simply stays NULL.
    u_environment: Mapped[str | None] = mapped_column(String(32), nullable=True)
    #: Latest journal entry only. See the class docstring.
    comments: Mapped[str | None] = mapped_column(Text, nullable=True)
    work_notes: Mapped[str | None] = mapped_column(Text, nullable=True)


class Problem(
    ServiceNowMirrorCore,
    ServiceNowReferenceIdentityMixin,
    ServiceNowBuiltInStateMixin,
    ServiceNowOperationalAssignmentMixin,
    ServiceNowAttributesMixin,
    Base,
):
    """Mirror of ``problem`` - reported operational problems and outages.

    In the company the text of a problem is ``u_internal_info`` ("Internal info"), not the standard
    ``description``: the registry's ``problem_description`` binding says which column every
    consumer reads, so neither is read by name outside it.
    """

    __tablename__ = PROBLEM_TABLE
    __table_args__ = (
        Index("ix_problem_opened_at", "opened_at"),
        Index("ix_problem_assignment_group", "assignment_group"),
    )

    opened_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    resolved_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    #: When the problem was closed, when it was. Many resolved problems have none, and none is
    #: made up for them - ``sys_updated_on`` is not a closing time.
    closed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    cause_notes: Mapped[str | None] = mapped_column(Text, nullable=True)
    business_service: Mapped[str | None] = _reference()
    #: The company's text of a problem ("Internal info"). NULL in a profile that has none.
    u_internal_info: Mapped[str | None] = mapped_column(Text, nullable=True)
    #: When the problem actually began and ended: the axis of "when did it happen". Nullable: an
    #: open problem has no end, and none is made up.
    work_start: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    work_end: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    #: The reason choice (``u_reason_incident``), raw. Distinct from ``u_reason_incidents`` (the
    #: details text, an attribute).
    u_reason_incident: Mapped[str | None] = mapped_column(String(32), nullable=True)


class CmdbCiService(Base):
    """Mirror of ``cmdb_ci_service`` - the company's cloud service catalogue.

    **Read once a week since 2026-11-07** (the registry's ``refresh_every_hours = 168``): the
    catalogue changes rarely and nothing hangs on its freshness within the hour, so the scheduled
    round leaves it out until a week has passed since its last read, then reads the same delta from
    the stored position. A full cycle by hand, or ``--table cmdb_ci_service``, reads it at once.

    The authoritative list of what the cloud offers: PostgreSQL, OpenShift,
    SSO, Kafka, object storage. CloudVision reads it and never writes it, and
    since Phase 15.3's remediation every piece of local knowledge - which
    customer systems consume a service, which services require which, what the
    company has written about running one - hangs off ``sys_id`` here rather
    than off a locally authored catalogue of its own.

    **It does not inherit :class:`ServiceNowMirrorCore`.** That mixin is for the
    four *event* tables and carries ``description``, which this table does not
    have - it holds ``short_description`` alone. Inheriting it would have
    mirrored a column the source cannot fill, which is the same reason
    ChangeForge split ``active`` and ``assigned_to`` out rather than letting one
    table request fields another does not mirror.

    **``assignment_group`` is the ownership fact, and it is stored as the
    group's display name.** Discovery found ``support_group``,
    ``managed_by_group``, ``owned_by``, ``managed_by`` and ``change_control`` all
    present and empty on every row, and ``assignment_group`` populated on
    twenty-five of twenty-six with eight distinct cloud teams. It is a reference
    to ``sys_user_group``; the display name is stored because ``teams`` holds no
    group mapping to resolve an identity against, and a ``sys_id`` would render
    the owning team as thirty-two hex characters on every surface. Change stores
    its own the same way, for the same reason.

    ``operational_status`` is this table's lifecycle field. The inherited
    ``state`` column exists and means something else; it is not mirrored.
    """

    __tablename__ = SERVICE_TABLE
    __table_args__ = (
        Index("ix_cmdb_ci_service_name", "name"),
        Index("ix_cmdb_ci_service_assignment_group", "assignment_group"),
    )

    sys_id: Mapped[str] = _sys_id()
    sys_created_on: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    sys_updated_on: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, index=True
    )
    #: The service's name - "PostgreSQL", "OpenShift". Populated on every row.
    name: Mapped[str | None] = mapped_column(Text, nullable=True)
    #: The catalogue's own record number, e.g. ``BSN0001051``.
    number: Mapped[str | None] = mapped_column(String(64), nullable=True, index=True)
    #: What the service is. The instance holds these in Hebrew.
    short_description: Mapped[str | None] = mapped_column(Text, nullable=True)
    #: ServiceNow's configuration-item lifecycle. Raw integer, like every other
    #: state code CloudVision mirrors - labels change, codes do not.
    operational_status: Mapped[int | None] = mapped_column(Integer, nullable=True)
    #: The owning cloud team, as the group's display name. See the class note.
    assignment_group: Mapped[str | None] = _display_name()


class SysUserGroup(Base):
    """The assignment groups records point at - a name dictionary.

    **Since 2026-11-07 it is not read from ServiceNow.** The owner cancelled that request: every
    record already names its group with the identity and the display name in one answer
    (``attributes['assignment_group_ref']``; a request also walks ``assignment_group.parent``,
    kept as ``attributes['group_parent']``), and the record-facts step ``team_names``
    (:mod:`app.services.record_facts.team_names`) fills this table from them with no request. The
    rows keep the shape below, so every reader of the table is unchanged; ``sys_updated_on`` is the
    newest record's that names the group, and a group no record names is not here (the rows the old
    mirror left stay). Everything below describes what the table was made for, which still holds.

    It was a mirror made for exactly one fact: the group's **name**. Incident, Problem and
    Request Item all store ``assignment_group`` as the referenced ``sys_id``,
    and until this table existed there was nothing on the instance side to
    resolve those identities against - ``teams`` is CloudVision's own mapping
    and is empty, so every owning group on three of the four statistics pages
    rendered as "צוות לא ממופה". The names are ServiceNow's; CloudVision reads
    them and authors none.

    **This is display identity, not organisation management.** Phase 21 owns
    people, org units, memberships and roles. Nothing here touches them: the
    table has no member list, no manager, no hierarchy, and mirroring it grants
    no permission to create any of those. ``sys_user_group`` exposes
    ``manager``, ``roles``, ``cost_center``, ``default_assignee``,
    ``email``, ``type`` and more - all verified present by discovery, all
    deliberately unmirrored, because no CloudVision consumer reads them and a
    field nothing reads has no business being fetched. (``parent`` is the one
    exception: the Requests dashboard separates customers from supporters by it.) That is the
    same rule ChangeForge applied when it stopped requesting ``active`` and
    ``assigned_to`` for Change.

    **It does not inherit :class:`ServiceNowMirrorCore`.** That mixin is for the
    four *event* tables: it carries ``number``, ``short_description`` and
    ``description``, and ``sys_user_group`` has none of the three. Inheriting it
    would mirror three columns the source cannot fill, which is the same reason
    ``cmdb_ci_service`` declares its own columns.

    ``name`` is ``String(80)`` rather than unbounded ``Text``: discovery read
    the width off the instance's own dictionary entry, so unlike a reference
    *label* copied into another table's column, this one has a real declared
    maximum and the constraint is a source fact rather than a guess.
    """

    __tablename__ = USER_GROUP_TABLE
    __table_args__ = (Index("ix_sys_user_group_name", "name"),)

    sys_id: Mapped[str] = _sys_id()
    sys_updated_on: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, index=True
    )
    #: The authoritative group name - "Network", "Software", "Observability".
    #: The fact this mirror was made for.
    name: Mapped[str | None] = mapped_column(String(80), nullable=True)
    #: The group this one sits under, as ServiceNow's ``parent`` reference (a sys_id, NULL for a
    #: top-level group). The second fact the mirror carries, added for the Requests dashboard's
    #: customers-and-supporters filter: a request is a supporter's when its team's parent is the
    #: configured support group, and a customer's when it is not. Still no hierarchy walk and no
    #: membership - one level, read as ServiceNow stores it.
    parent: Mapped[str | None] = _reference()


class RequestItem(
    ServiceNowMirrorCore,
    ServiceNowReferenceIdentityMixin,
    ServiceNowBuiltInStateMixin,
    ServiceNowOperationalAssignmentMixin,
    ServiceNowAttributesMixin,
    Base,
):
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
        Index("ix_sc_req_item_cluster", "cluster"),
    )

    priority: Mapped[int | None] = mapped_column(Integer, nullable=True)
    urgency: Mapped[int | None] = mapped_column(Integer, nullable=True)
    opened_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    #: When the request was closed (the task's own ``closed_at``): the end of its timeline.
    closed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    #: The service the request is for, a reference to ``cmdb_ci_service``: its identity, named the
    #: way a ticket's is.
    business_service: Mapped[str | None] = _reference()
    requested_for: Mapped[str | None] = _reference()
    opened_by: Mapped[str | None] = _reference()
    company: Mapped[str | None] = _reference()
    cat_item: Mapped[str | None] = _reference()
    #: Parent sc_request. Not mirrored in Phase 03; stored as raw identity.
    request: Mapped[str | None] = _reference()
    #: The project, as on an incident: identity and display text from the same response.
    u_project: Mapped[str | None] = _reference()
    u_project_name: Mapped[str | None] = mapped_column(Text, nullable=True)
    #: The four resources, each its own column and each independent: a request may ask for
    #: several, one, or none. NULL is "not asked for" and zero is zero. Units are the existing
    #: contract's - TB for storage, GB for memory and for CPU.
    u_cpu: Mapped[Decimal | None] = mapped_column(Numeric(18, 3), nullable=True)
    u_memory: Mapped[Decimal | None] = mapped_column(Numeric(18, 3), nullable=True)
    u_object: Mapped[Decimal | None] = mapped_column(Numeric(18, 3), nullable=True)
    u_block: Mapped[Decimal | None] = mapped_column(Numeric(18, 3), nullable=True)
    #: The raw text of the request's ``is_an_urgent_production_issue`` variable as the request
    #: read returned it - ``true``, ``false``, empty or something else - so a stored ``false`` is
    #: told from an answer that never arrived. Normalised at read time, never here.
    urgent_production_issue_raw: Mapped[str | None] = mapped_column(Text, nullable=True)
    #: The cluster the request is for: the request's catalogue variable ``cluster``
    #: (``variables.cluster``), kept by its display text. Not a column of ``sc_req_item``; the one
    #: read of the table asks for it by that dotted name (2026-11-03).
    cluster: Mapped[str | None] = mapped_column(Text, nullable=True)


__all__ = [
    "CHANGE_U_STATE_AWAITING_APPROVAL",
    "CHANGE_U_STATE_AWAITING_EXECUTION",
    "CHANGE_U_STATE_CANCELED",
    "CHANGE_U_STATE_CLOSED",
    "CHANGE_U_STATE_IMPLEMENT",
    "CHANGE_U_STATE_LABELS",
    "CHANGE_U_STATE_NEW",
    "CHANGE_U_STATE_VALUES",
    "CHANGE_U_TYPE_EMERGENT",
    "CHANGE_U_TYPE_INCIDENT_PROCEDURE",
    "CHANGE_U_TYPE_LABELS",
    "CHANGE_U_TYPE_UNIT_COORDINATION",
    "CHANGE_U_TYPE_VALUES",
    "INCIDENT_STATE_HEBREW",
    "INCIDENT_STATE_LABELS",
    "PROBLEM_RESOLVED_STATES",
    "PROBLEM_STATE_HEBREW",
    "PROBLEM_STATE_LABELS",
    "CHANGE_TABLE",
    "INCIDENT_TABLE",
    "PROBLEM_TABLE",
    "REQUEST_ITEM_TABLE",
    "SERVICENOW_MIRROR_TABLES",
    "SERVICENOW_INDEXED_TABLES",
    "SERVICE_TABLE",
    "STATE_LABELS_BY_TABLE",
    "USER_GROUP_TABLE",
    "CmdbCiService",
    "ChangeRequest",
    "Incident",
    "Problem",
    "RequestItem",
    "SysUserGroup",
    "ServiceNowMirror",
    "ServiceNowAttributesMixin",
    "ServiceNowBuiltInStateMixin",
    "ServiceNowMirrorCore",
    "ServiceNowReferenceIdentityMixin",
    "ServiceNowOperationalAssignmentMixin",
]
