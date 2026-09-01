"""Change state history and classification metadata.

Both tables exist so that CloudVision-derived facts about a change stay
separable from the change row itself, and so that every derived value can be
traced to the observation or model that produced it.

Nothing here is computed in Phase 03; these are the structures later phases
populate.
"""

from __future__ import annotations

from datetime import datetime
from decimal import Decimal
from typing import Any

from sqlalchemy import (
    BigInteger,
    Boolean,
    CheckConstraint,
    ForeignKey,
    Index,
    Integer,
    Numeric,
    String,
    Text,
    UniqueConstraint,
    text,
)
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base
from app.models.common import TimestampTZ, metadata_column, utc_now_column
from app.models.servicenow import CHANGE_TABLE

#: The ChangeForge change types. The **key is the Hebrew value itself**,
#: because `change_request.db_change_type` stores one of exactly these seven
#: strings and nothing else. The lookup table still exists - the foreign key is
#: what stops an eighth category reaching the column - but it no longer
#: translates an English key into a Hebrew label, since there is no longer an
#: English key to translate.
#:
#: These are CloudVision concepts, not ServiceNow values; the mirror keeps
#: ServiceNow's own `type` column untouched alongside them.
CHANGE_TYPE_SEED: tuple[tuple[str, str, str, int], ...] = (
    ("תחזוקה", "Maintenance", "תחזוקה", 10),
    ("שדרוג", "Upgrade", "שדרוג", 20),
    ("גיבוי ושחזור", "Backup and Restore", "גיבוי ושחזור", 30),
    ("מיגרציה", "Migration", "מיגרציה", 40),
    ("גריטה", "Decommissioning", "גריטה", 50),
    ("חידוש תעודות", "Certificate Renewal", "חידוש תעודות", 60),
    ("טיפול בתקלה", "Incident Remediation", "טיפול בתקלה", 70),
)

#: The pre-ChangeForge lookup keys. They remain as retired (`active = false`)
#: rows so that historical `change_classifications` still satisfy their foreign
#: key, and they are listed here so a migration and a test can name them
#: without re-deriving the old taxonomy from memory.
#:
#: **They are never translated into the Hebrew values.** Baseline `db_*` state
#: is deliberately NULL after cutover; converting an old English classification
#: into a Hebrew one would assert a ChangeForge classification that never
#: happened.
LEGACY_CHANGE_TYPE_KEYS: tuple[str, ...] = (
    "maintenance",
    "upgrade",
    "backup_restore",
    "migration",
    "decommissioning",
    "certificate_renewal",
    "incident_remediation",
)

#: The default `db_change_type` for a new or newly activated live Change,
#: carried before and during inference and kept if inference fails.
DEFAULT_CHANGE_TYPE = "תחזוקה"

CLASSIFICATION_TYPE_CHANGE_TYPE = "change_type"

#: The one status that makes a classification the current answer. Every
#: other status is an attempt that was rejected, and is stored with
#: ``is_current`` false so it cannot become one.
CLASSIFICATION_STATUS_ACCEPTED = "accepted"

#: Outcome of one classification attempt. Only `accepted` may set
#: `change_request.db_change_type`; the rest exist so "the model said
#: something unusable" stays distinguishable from "the model was unreachable".
#: `pending_default` is the ChangeForge eligibility marker: a current row
#: written the moment a Change becomes eligible, before any model has been
#: called and regardless of whether inference later fails. It is what makes the
#: three eligibility states distinguishable after a restart - a bootstrap-only
#: Change has no current row at all, so it can never be swept into
#: reclassification, while a live default row can.
CLASSIFICATION_STATUS_PENDING_DEFAULT = "pending_default"

CLASSIFICATION_STATUSES: tuple[str, ...] = (
    "accepted",
    "pending_default",
    "low_confidence",
    "invalid_json",
    "invalid_label",
    "invalid_confidence",
    "empty_input",
    "model_unavailable",
    "timeout",
    "internal_validation_error",
)


class ChangeTypeValue(Base):
    """Lookup of allowed ``db_change_type`` values.

    A lookup table rather than a PostgreSQL ENUM: the category list is a
    project decision that may evolve, and altering an ENUM is far more
    disruptive than inserting a row.

    Under ChangeForge the key *is* the Hebrew value, so this table no longer
    translates - it constrains. `display_name_he` therefore equals `key`, and
    `display_name_en` is retained as documentation of what each category means
    to an English reader, not as anything the database or the UI resolves
    through. The pre-amendment English-keyed rows survive with `active = false`
    so historical classifications keep a valid foreign key.
    """

    __tablename__ = "change_type_values"

    key: Mapped[str] = mapped_column(String(64), primary_key=True)
    display_name_en: Mapped[str] = mapped_column(String(128), nullable=False)
    display_name_he: Mapped[str] = mapped_column(String(128), nullable=False)
    active: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default="true")
    sort_order: Mapped[int] = mapped_column(Integer, nullable=False, server_default="0")


class ChangeStateHistory(Base):
    """Observed state transitions for a change.

    A mirror holds only the latest ServiceNow row, which is not enough to
    reconstruct *when* a change entered Implement or Closed. This table is
    the local record of every transition the sync observed, and it is what
    makes the audit trail readable later. It is no longer the authority for
    ``db_actual_start_date``: ChangeForge derives that by comparing the
    persisted source row against the incoming one, which is the only way to
    honour a ``start_date`` edit that overrides an observed transition.

    The uniqueness constraint uses ``NULLS NOT DISTINCT`` (PostgreSQL 15+):
    the first observed transition has no previous state, and under default
    NULL semantics two such rows would both be accepted.
    """

    __tablename__ = "change_state_history"
    __table_args__ = (
        UniqueConstraint(
            "change_sys_id",
            "source_sys_updated_on",
            "previous_state",
            "new_state",
            name="uq_change_state_history_transition",
            postgresql_nulls_not_distinct=True,
        ),
        Index("ix_change_state_history_change_sys_id", "change_sys_id"),
        Index("ix_change_state_history_new_state", "new_state"),
        Index("ix_change_state_history_observed_at", "observed_at"),
    )

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    change_sys_id: Mapped[str] = mapped_column(
        String(32),
        ForeignKey(f"{CHANGE_TABLE}.sys_id", ondelete="CASCADE"),
        nullable=False,
    )
    #: Null when this is the first state CloudVision ever saw for the record.
    previous_state: Mapped[int | None] = mapped_column(Integer, nullable=True)
    new_state: Mapped[int] = mapped_column(Integer, nullable=False)
    #: The source timestamp the transition was observed at - not local time.
    source_sys_updated_on: Mapped[datetime] = mapped_column(TimestampTZ, nullable=False)
    observed_at: Mapped[datetime] = utc_now_column()
    sync_run_id: Mapped[int | None] = mapped_column(
        BigInteger, ForeignKey("sync_runs.id", ondelete="SET NULL"), nullable=True
    )
    extra: Mapped[dict[str, Any]] = metadata_column()


class ChangeClassification(Base):
    """One AI/rule classification of a change, with its evidence.

    Kept out of the mirror table so classifications can be re-run and
    compared across model versions without losing history. The mirror still
    carries ``db_change_type`` as the cheap current value to query; later
    phases keep it in step with the row flagged ``is_current``.
    """

    __tablename__ = "change_classifications"
    __table_args__ = (
        CheckConstraint(
            "confidence IS NULL OR (confidence >= 0 AND confidence <= 1)",
            name="confidence_between_zero_and_one",
        ),
        # At most one *current* classification per change and type. A partial
        # index, so superseded classifications can be kept for comparison.
        Index(
            "uq_change_classifications_current",
            "change_sys_id",
            "classification_type",
            unique=True,
            postgresql_where=text("is_current"),
        ),
        CheckConstraint(
            "status IN ('" + "', '".join(CLASSIFICATION_STATUSES) + "')",
            name="status_allowed",
        ),
        Index("ix_change_classifications_change_sys_id", "change_sys_id"),
    )

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    change_sys_id: Mapped[str] = mapped_column(
        String(32),
        ForeignKey(f"{CHANGE_TABLE}.sys_id", ondelete="CASCADE"),
        nullable=False,
    )
    classification_type: Mapped[str] = mapped_column(
        String(64), nullable=False, server_default=CLASSIFICATION_TYPE_CHANGE_TYPE
    )
    classification_value: Mapped[str | None] = mapped_column(
        String(64), ForeignKey("change_type_values.key", ondelete="RESTRICT"), nullable=True
    )
    confidence: Mapped[Decimal | None] = mapped_column(Numeric(5, 4), nullable=True)
    reason: Mapped[str | None] = mapped_column(Text, nullable=True)
    model_name: Mapped[str | None] = mapped_column(String(128), nullable=True)
    model_version: Mapped[str | None] = mapped_column(String(64), nullable=True)
    classifier_version: Mapped[str | None] = mapped_column(String(64), nullable=True)
    #: Version of the prompt's meaning. Separate from the classifier version so
    #: a reworded prompt can invalidate results without pretending the whole
    #: pipeline changed.
    prompt_version: Mapped[str | None] = mapped_column(String(64), nullable=True)
    #: SHA-256 of the exact normalised text the model was shown. This is what
    #: lets a 20-minute sync tell "nothing classification-relevant changed"
    #: from "the description was rewritten", instead of calling the model on
    #: every record whose `sys_updated_on` moved.
    input_fingerprint: Mapped[str | None] = mapped_column(String(64), nullable=True)
    #: Outcome of the attempt. See CLASSIFICATION_STATUSES.
    status: Mapped[str] = mapped_column(String(32), nullable=False, server_default="accepted")
    #: Stable reason code when the attempt was not accepted. Never free text
    #: from the change record.
    failure_reason: Mapped[str | None] = mapped_column(String(64), nullable=True)
    classified_at: Mapped[datetime] = utc_now_column()
    #: True only for the classification currently reflected in
    #: `change_request.db_change_type`. Under ChangeForge a `pending_default`
    #: row is also current: it is the persisted statement that this Change is
    #: eligible, which a NULL column cannot express. Rejected attempts are kept
    #: with False, so a model outage leaves an auditable trail rather than
    #: silence.
    is_current: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default="true")
    extra: Mapped[dict[str, Any]] = metadata_column()


__all__ = [
    "CHANGE_TYPE_SEED",
    "CLASSIFICATION_STATUSES",
    "CLASSIFICATION_STATUS_ACCEPTED",
    "CLASSIFICATION_STATUS_PENDING_DEFAULT",
    "DEFAULT_CHANGE_TYPE",
    "LEGACY_CHANGE_TYPE_KEYS",
    "CLASSIFICATION_TYPE_CHANGE_TYPE",
    "ChangeClassification",
    "ChangeStateHistory",
    "ChangeTypeValue",
]
