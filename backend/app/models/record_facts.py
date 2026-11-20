"""Facts CloudVision derives about ServiceNow records, kept out of the mirror tables.

The mirrors hold ServiceNow's own values and nothing else. What a model concluded about a
record, when a ticket first got an answer, and what a request's catalogue form said are not
ServiceNow's facts - they are read or inferred here - so each lives in a table of its own, keyed
by the record it is about, with the evidence that produced it. Deleting a derived row loses
nothing the source cannot give back.

``record_classifications``
    One current row per (source table, record, task): the vocabulary key a model chose, how sure
    it was, which model and classifier version said so, and which revision of the record it read.
    Written only by the classification step of the record-facts job.
``incident_first_responses``
    When the first answer to a ticket was recorded in its customer-visible journal, and by whom.
    Written only by the first-response step.
``incident_sla_responses``
    When the first answer to a ticket was given, as the end of its first SLA cycle says (the
    company's four ``Priority`` definitions). One row per ticket, three moments and nothing else.
    Written only by the first-response SLA read (:mod:`app.services.sync.sla_response`).
``request_item_variables``
    What a request item's catalogue form said, read as variables: whether it is an urgent
    production issue, the project and the resources it asks for. Written only by the
    request-variables step.
``sla_definitions``, ``incident_slas``, ``incident_sla_checks``
    Which SLA definitions exist (by name) and which of them each ticket carries, read from
    ``contract_sla`` and ``task_sla``. Written only by the SLA step. They are what the False Urgent
    card counts from; the check row says a ticket was looked at, so "carries none" and "not looked
    at yet" are different facts.
"""

from __future__ import annotations

from datetime import date, datetime, timedelta
from decimal import Decimal
from typing import Any

from sqlalchemy import Boolean, CheckConstraint, Date, ForeignKey, Index, Numeric, String, Text
from sqlalchemy.dialects.postgresql import ARRAY, JSONB
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base
from app.db.source_types import SYS_ID_LENGTH
from app.models.common import TimestampTZ
from app.models.record_taxonomy import TASK_PROBLEM_NATURE, keys_of
from app.models.servicenow import INCIDENT_TABLE, REQUEST_ITEM_TABLE

#: How an attempt ended. Only ``accepted`` carries a label; the rest are kept so "the model could
#: not be reached" is distinguishable from "the model said something unusable" and from "the text
#: was too thin to place".
CLASSIFICATION_STATUSES: tuple[str, ...] = (
    "accepted",
    "insufficient_evidence",
    "low_confidence",
    "invalid_response",
    "empty_input",
    "model_unavailable",
)

#: Where a request's resource quantities and project were read from.
REQUEST_FACT_SOURCES: tuple[str, ...] = ("variables", "description", "title")

#: How long after a ticket opened its first SLA cycle may begin and still be taken for the first one
#: (:class:`IncidentSlaResponse`). The SLA starts when the ticket opens; a stored cycle that began
#: later than this began after the real first one, which was never read.
SLA_FIRST_CYCLE_MAX_LAG = timedelta(days=1)


def _in(column: str, values: tuple[str, ...]) -> str:
    return f"{column} IN ({', '.join(repr(value) for value in values)})"


class RecordClassification(Base):
    """What a model decided about one record, for one task."""

    __tablename__ = "record_classifications"
    __table_args__ = (
        CheckConstraint(_in("status", CLASSIFICATION_STATUSES), name="status_known"),
        # A label is stored if and only if the attempt was accepted, and it is one of the
        # task's own values. The vocabulary is closed in the database as well as in code.
        CheckConstraint(
            "(status = 'accepted') = (label IS NOT NULL)",
            name="label_iff_accepted",
        ),
        CheckConstraint(
            f"label IS NULL OR (task = '{TASK_PROBLEM_NATURE}' "
            f"AND {_in('label', keys_of(TASK_PROBLEM_NATURE))})",
            name="label_in_vocabulary",
        ),
        Index("ix_record_classifications_task_label", "task", "label"),
    )

    source_table: Mapped[str] = mapped_column(String(32), primary_key=True)
    source_sys_id: Mapped[str] = mapped_column(String(SYS_ID_LENGTH), primary_key=True)
    task: Mapped[str] = mapped_column(String(32), primary_key=True)

    label: Mapped[str | None] = mapped_column(String(32), nullable=True)
    status: Mapped[str] = mapped_column(String(32), nullable=False)
    confidence: Mapped[Decimal | None] = mapped_column(Numeric(4, 3), nullable=True)
    #: The model's own one-line reason, clipped. For a person asking "why this one?".
    reason: Mapped[str | None] = mapped_column(Text, nullable=True)
    #: SHA-256 of the normalised text the model saw plus the classifier version. A changed record
    #: or a changed contract is re-asked; an unchanged one is not.
    input_fingerprint: Mapped[str] = mapped_column(String(64), nullable=False)
    #: The prompt and taxonomy contract that produced this row.
    classifier_version: Mapped[str] = mapped_column(String(32), nullable=False)
    model_name: Mapped[str | None] = mapped_column(Text, nullable=True)
    #: ``sys_updated_on`` of the record as it was when the model read it: which revision this
    #: answer is about.
    source_updated_at: Mapped[datetime] = mapped_column(TimestampTZ, nullable=False)
    classified_at: Mapped[datetime] = mapped_column(TimestampTZ, nullable=False)


class IncidentFirstResponse(Base):
    """When a ticket was first answered, as its customer-visible journal records it."""

    __tablename__ = "incident_first_responses"

    incident_sys_id: Mapped[str] = mapped_column(
        String(SYS_ID_LENGTH),
        ForeignKey(f"{INCIDENT_TABLE}.sys_id", ondelete="CASCADE"),
        primary_key=True,
    )
    #: NULL means "looked, and nobody has answered yet" - which is a fact, and different from
    #: having no row, which means "not looked at yet".
    first_response_at: Mapped[datetime | None] = mapped_column(TimestampTZ, nullable=True)
    #: The ServiceNow user name of whoever wrote it.
    responder: Mapped[str | None] = mapped_column(Text, nullable=True)
    checked_at: Mapped[datetime] = mapped_column(TimestampTZ, nullable=False)
    #: The journal entry the answer is (its ``sys_id``), so the moment can be traced to its source.
    source_journal_id: Mapped[str | None] = mapped_column(String(SYS_ID_LENGTH), nullable=True)
    #: What the answer rests on, and under which rule version:
    #: ``journal_comments_by_other_than_caller`` and ``first-response-urgent-v1`` are the
    #: Urgent-cohort journal rule. NULL on a row an older version of the job wrote.
    evidence_level: Mapped[str | None] = mapped_column(String(64), nullable=True)
    rule_version: Mapped[str | None] = mapped_column(String(32), nullable=True)
    #: ``covered`` - the read could speak for the ticket (the whole journal since it opened);
    #: ``partial`` - an entry exists but earlier ones may not have been seen. Never guessed.
    coverage: Mapped[str | None] = mapped_column(String(24), nullable=True)
    #: The population the row belongs to (``urgent_incidents``).
    cohort: Mapped[str | None] = mapped_column(String(32), nullable=True)


class IncidentSlaResponse(Base):
    """When a ticket was first answered, as the end of its first SLA cycle says.

    The SLA engine gives a ticket one row per cycle: it starts when the ticket opens (or when the
    customer answers) and stops when the support team moves it on. The first cycle's stop is the
    first answer. Nothing but that cycle is kept - the other rows of ``task_sla`` are read, judged
    in memory and forgotten (:func:`app.services.sync.sla_response.merge`).

    **No foreign key.** The row can arrive before the ticket it is about (the two reads are separate
    jobs); it waits, and the readers join it by ``incident_sys_id`` when the ticket is there.
    """

    __tablename__ = "incident_sla_responses"
    __table_args__ = (
        CheckConstraint("first_response_at >= cycle_started_at", name="cycle_ends_after_it_starts"),
    )

    incident_sys_id: Mapped[str] = mapped_column(String(SYS_ID_LENGTH), primary_key=True)
    #: When the first cycle began - the ticket's opening, or a moment after it. A reader uses the
    #: answer only if the cycle began soon after the ticket opened: a cycle that began long after
    #: is a later one, and the first was never seen.
    cycle_started_at: Mapped[datetime] = mapped_column(TimestampTZ, nullable=False)
    #: The first answer: the latest stop among the rows of the first cycle.
    first_response_at: Mapped[datetime] = mapped_column(TimestampTZ, nullable=False)
    #: The newest ``sys_updated_on`` of the SLA rows this answer is made of.
    sla_updated_on: Mapped[datetime] = mapped_column(TimestampTZ, nullable=False)


class RequestItemVariables(Base):
    """What a request item's catalogue form said."""

    __tablename__ = "request_item_variables"
    __table_args__ = (
        CheckConstraint(
            _in("resources_source", REQUEST_FACT_SOURCES), name="resources_source_known"
        ),
        CheckConstraint(_in("project_source", REQUEST_FACT_SOURCES), name="project_source_known"),
        Index("ix_request_item_variables_checked_at", "checked_at"),
    )

    request_item_sys_id: Mapped[str] = mapped_column(
        String(SYS_ID_LENGTH),
        ForeignKey(f"{REQUEST_ITEM_TABLE}.sys_id", ondelete="CASCADE"),
        primary_key=True,
    )
    #: ``is_an_urgent_production_issue``, normalised. NULL when the form has no such variable or
    #: its value is not a recognisable true or false - which is *unclassified*, never normal.
    urgent_production_issue: Mapped[bool | None] = mapped_column(Boolean, nullable=True)
    project: Mapped[str | None] = mapped_column(Text, nullable=True)
    project_source: Mapped[str | None] = mapped_column(String(16), nullable=True)
    #: Each resource in one canonical unit, in the column's name. NULL: not asked for.
    object_storage_tb: Mapped[Decimal | None] = mapped_column(Numeric(18, 3), nullable=True)
    block_storage_tb: Mapped[Decimal | None] = mapped_column(Numeric(18, 3), nullable=True)
    memory_gb: Mapped[Decimal | None] = mapped_column(Numeric(18, 3), nullable=True)
    #: The owner's CPU figure, in GB - the one unit every value of it is read in.
    cpu_gb: Mapped[Decimal | None] = mapped_column(Numeric(18, 3), nullable=True)
    resources_source: Mapped[str | None] = mapped_column(String(16), nullable=True)
    planned_date: Mapped[date | None] = mapped_column(Date, nullable=True)
    #: Every variable the form carried, by name, exactly as read. The evidence for the columns
    #: above, so a value nobody expects can be checked against the form it came from.
    variables: Mapped[dict[str, Any]] = mapped_column(
        JSONB, nullable=False, server_default="{}", default=dict
    )
    #: The variable names (lower-cased, trimmed) the last decision took from ``request_variables``.
    #: A name that was in it and is no longer in the projection - renamed on the instance, or its
    #: ownership re-linked to another request - is removed from ``variables`` at the next decision;
    #: a name that was never projection-owned (the title, the description, anything from before
    #: the plan's baseline) is kept. ``{}`` for a request decided before this was recorded.
    projection_names: Mapped[list[str]] = mapped_column(
        ARRAY(Text), nullable=False, server_default="{}", default=list
    )
    #: ``sys_updated_on`` of the request item as it was when the form was read.
    source_updated_at: Mapped[datetime] = mapped_column(TimestampTZ, nullable=False)
    checked_at: Mapped[datetime] = mapped_column(TimestampTZ, nullable=False)


class RecordFactStep(Base):
    """How the last run of each record-facts step ended: ``ok``, ``failed`` (and why) or
    ``disabled``. A card that cannot be computed reads it to say *why* - the instance could not be
    reached, the integration user may not read the table, or the step has simply not run - instead
    of guessing from an empty table."""

    __tablename__ = "record_fact_steps"

    step: Mapped[str] = mapped_column(String(32), primary_key=True)
    status: Mapped[str] = mapped_column(String(16), nullable=False)
    reason: Mapped[str | None] = mapped_column(String(64), nullable=True)
    finished_at: Mapped[datetime] = mapped_column(TimestampTZ, nullable=False)


class SlaDefinition(Base):
    """An SLA definition (``contract_sla``): its identity and name, nothing else."""

    __tablename__ = "sla_definitions"

    sys_id: Mapped[str] = mapped_column(String(SYS_ID_LENGTH), primary_key=True)
    name: Mapped[str | None] = mapped_column(Text, nullable=True)
    checked_at: Mapped[datetime] = mapped_column(TimestampTZ, nullable=False)


class IncidentSla(Base):
    """One SLA a ticket carries (a ``task_sla`` row): which definition it is an instance of."""

    __tablename__ = "incident_slas"
    __table_args__ = (Index("ix_incident_slas_sla_incident", "sla_sys_id", "incident_sys_id"),)

    task_sla_sys_id: Mapped[str] = mapped_column(String(SYS_ID_LENGTH), primary_key=True)
    incident_sys_id: Mapped[str] = mapped_column(
        String(SYS_ID_LENGTH),
        ForeignKey(f"{INCIDENT_TABLE}.sys_id", ondelete="CASCADE"),
        nullable=False,
    )
    #: The definition, as ``task_sla.sla`` references it. Deliberately not a foreign key to
    #: ``sla_definitions``: a ticket's SLA can be read before the definitions table is.
    sla_sys_id: Mapped[str] = mapped_column(String(SYS_ID_LENGTH), nullable=False)
    checked_at: Mapped[datetime] = mapped_column(TimestampTZ, nullable=False)


class IncidentSlaCheck(Base):
    """A ticket's SLAs were read at this moment, as the ticket was at ``source_updated_at``."""

    __tablename__ = "incident_sla_checks"

    incident_sys_id: Mapped[str] = mapped_column(
        String(SYS_ID_LENGTH),
        ForeignKey(f"{INCIDENT_TABLE}.sys_id", ondelete="CASCADE"),
        primary_key=True,
    )
    source_updated_at: Mapped[datetime] = mapped_column(TimestampTZ, nullable=False)
    checked_at: Mapped[datetime] = mapped_column(TimestampTZ, nullable=False)


__all__ = [
    "CLASSIFICATION_STATUSES",
    "REQUEST_FACT_SOURCES",
    "IncidentFirstResponse",
    "IncidentSla",
    "IncidentSlaCheck",
    "RecordClassification",
    "RecordFactStep",
    "RequestItemVariables",
    "SlaDefinition",
]
