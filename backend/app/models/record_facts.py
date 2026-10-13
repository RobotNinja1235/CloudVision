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
``request_item_variables``
    What a request item's catalogue form said, read as variables: whether it is an urgent
    production issue, the project and the resources it asks for. Written only by the
    request-variables step.
"""

from __future__ import annotations

from datetime import date, datetime
from decimal import Decimal
from typing import Any

from sqlalchemy import Boolean, CheckConstraint, Date, ForeignKey, Index, Numeric, String, Text
from sqlalchemy.dialects.postgresql import JSONB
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
    cpu_vcpu: Mapped[Decimal | None] = mapped_column(Numeric(18, 3), nullable=True)
    resources_source: Mapped[str | None] = mapped_column(String(16), nullable=True)
    planned_date: Mapped[date | None] = mapped_column(Date, nullable=True)
    #: Every variable the form carried, by name, exactly as read. The evidence for the columns
    #: above, so a value nobody expects can be checked against the form it came from.
    variables: Mapped[dict[str, Any]] = mapped_column(
        JSONB, nullable=False, server_default="{}", default=dict
    )
    #: ``sys_updated_on`` of the request item as it was when the form was read.
    source_updated_at: Mapped[datetime] = mapped_column(TimestampTZ, nullable=False)
    checked_at: Mapped[datetime] = mapped_column(TimestampTZ, nullable=False)


__all__ = [
    "CLASSIFICATION_STATUSES",
    "REQUEST_FACT_SOURCES",
    "IncidentFirstResponse",
    "RecordClassification",
    "RequestItemVariables",
]
