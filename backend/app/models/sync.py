"""Provenance and synchronisation metadata.

These tables answer "where did this row come from, and which run put it
there". They are CloudVision-owned; nothing here mirrors a source system.

``sync_state`` is the persisted watermark the incremental sync will read and
advance. It is deliberately left empty by the migration: seeding it with the
current time would silently skip every record older than deployment.
"""

from __future__ import annotations

from datetime import datetime
from typing import Any

from sqlalchemy import (
    BigInteger,
    CheckConstraint,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
    UniqueConstraint,
)
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base
from app.models.common import TimestampTZ, metadata_column, utc_now_column

#: How a run was triggered. Constrained in the database so an unknown value
#: cannot quietly enter the audit trail.
RUN_TYPES = (
    "initial_import",
    "incremental_sync",
    "manual_sync",
    "whatsapp_import",
    "grafana_sync",
    "activity_children_sync",
    "activity_children_reconcile",
    "feed_sync",
    "variables_sync",
    "first_response_sync",
    "user_contacts_sync",
    "general_sync",
)

RUN_STATUSES = ("running", "succeeded", "failed", "partial")

IMPORT_STATUSES = ("running", "succeeded", "failed")


class SyncRun(Base):
    """One execution of an import or synchronisation job."""

    __tablename__ = "sync_runs"
    __table_args__ = (
        CheckConstraint(
            "run_type IN ('" + "', '".join(RUN_TYPES) + "')",
            name="run_type_allowed",
        ),
        CheckConstraint(
            "status IN ('" + "', '".join(RUN_STATUSES) + "')",
            name="status_allowed",
        ),
        CheckConstraint("records_seen >= 0", name="records_seen_non_negative"),
        Index("ix_sync_runs_source_name_source_table", "source_name", "source_table"),
        Index("ix_sync_runs_started_at", "started_at"),
        Index("ix_sync_runs_status", "status"),
        Index("ix_sync_runs_parent_run_id", "parent_run_id"),
    )

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    source_name: Mapped[str] = mapped_column(String(64), nullable=False)
    #: Null for a run that spans every table of a source.
    source_table: Mapped[str | None] = mapped_column(String(128), nullable=True)
    run_type: Mapped[str] = mapped_column(String(32), nullable=False)
    status: Mapped[str] = mapped_column(String(16), nullable=False)
    #: A multi-table import records one parent run plus one child per table,
    #: so a partial failure shows exactly which table failed rather than
    #: collapsing into a single opaque status.
    parent_run_id: Mapped[int | None] = mapped_column(
        BigInteger, ForeignKey("sync_runs.id", ondelete="CASCADE"), nullable=True
    )

    started_at: Mapped[datetime] = utc_now_column()
    finished_at: Mapped[datetime | None] = mapped_column(TimestampTZ, nullable=True)

    #: The watermark window this run covered, recorded for auditability.
    watermark_from: Mapped[datetime | None] = mapped_column(TimestampTZ, nullable=True)
    watermark_to: Mapped[datetime | None] = mapped_column(TimestampTZ, nullable=True)

    records_seen: Mapped[int] = mapped_column(Integer, nullable=False, server_default="0")
    records_inserted: Mapped[int] = mapped_column(Integer, nullable=False, server_default="0")
    records_updated: Mapped[int] = mapped_column(Integer, nullable=False, server_default="0")
    records_unchanged: Mapped[int] = mapped_column(Integer, nullable=False, server_default="0")

    error_summary: Mapped[str | None] = mapped_column(Text, nullable=True)
    extra: Mapped[dict[str, Any]] = metadata_column()


class SyncState(Base):
    """Persisted per-source, per-table synchronisation watermark.

    One row per (source, table). The incremental sync advances
    ``last_successful_watermark`` only after a successful commit, so a failed
    run re-reads the same window instead of skipping records.
    """

    __tablename__ = "sync_state"
    __table_args__ = (UniqueConstraint("source_name", "source_table", name="uq_sync_state_source"),)

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    source_name: Mapped[str] = mapped_column(String(64), nullable=False)
    source_table: Mapped[str] = mapped_column(String(128), nullable=False)
    last_successful_watermark: Mapped[datetime | None] = mapped_column(TimestampTZ, nullable=True)
    #: The tie-breaker that turns the watermark from a second into a position.
    #:
    #: `sys_updated_on` has one-second resolution and is not unique, so the
    #: timestamp alone cannot say which rows of a shared second were processed.
    #: `NULL` means exactly that - the second is a boundary that has not been
    #: drained - and the next run re-reads it whole rather than guessing.
    watermark_sys_id: Mapped[str | None] = mapped_column(String(32), nullable=True)
    last_successful_run_id: Mapped[int | None] = mapped_column(
        BigInteger, ForeignKey("sync_runs.id", ondelete="SET NULL"), nullable=True
    )
    updated_at: Mapped[datetime] = utc_now_column(onupdate=None)


class SourceImport(Base):
    """One manually supplied import: a WhatsApp export, or the historical load.

    ``source_identifier`` is the stable name of what was imported (an export
    file name, or the historical-import key). ``content_hash`` lets a later
    phase notice that a differently named file carries identical content.
    """

    __tablename__ = "source_imports"
    __table_args__ = (
        CheckConstraint(
            "status IN ('" + "', '".join(IMPORT_STATUSES) + "')",
            name="status_allowed",
        ),
        UniqueConstraint("source_name", "source_identifier", name="uq_source_imports_identifier"),
        Index("ix_source_imports_source_name_content_hash", "source_name", "content_hash"),
    )

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    source_name: Mapped[str] = mapped_column(String(64), nullable=False)
    source_identifier: Mapped[str] = mapped_column(String(512), nullable=False)
    content_hash: Mapped[str | None] = mapped_column(String(64), nullable=True)
    status: Mapped[str] = mapped_column(String(16), nullable=False)

    started_at: Mapped[datetime] = utc_now_column()
    finished_at: Mapped[datetime | None] = mapped_column(TimestampTZ, nullable=True)

    file_name: Mapped[str | None] = mapped_column(String(512), nullable=True)
    file_size: Mapped[int | None] = mapped_column(BigInteger, nullable=True)

    sync_run_id: Mapped[int | None] = mapped_column(
        BigInteger, ForeignKey("sync_runs.id", ondelete="SET NULL"), nullable=True
    )
    extra: Mapped[dict[str, Any]] = metadata_column()


class SourceRecord(Base):
    """Cross-source identity index.

    Deliberately holds identity only, not content: the mirror tables own the
    facts. Its purpose is to give correlation a single stable thing to point
    at, whichever source table a record lives in.

    Identity is table-scoped. A ``sys_id`` is unique within a ServiceNow
    table, not across unrelated tables, and a record ``number`` is not
    globally unique either - hence no unique constraint on number alone.
    """

    __tablename__ = "source_records"
    __table_args__ = (
        UniqueConstraint(
            "source_name",
            "source_table",
            "source_record_id",
            name="uq_source_records_identity",
        ),
        Index(
            "ix_source_records_number",
            "source_name",
            "source_table",
            "source_record_number",
        ),
    )

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    source_name: Mapped[str] = mapped_column(String(64), nullable=False)
    source_table: Mapped[str] = mapped_column(String(128), nullable=False)
    #: For ServiceNow this is the sys_id.
    source_record_id: Mapped[str] = mapped_column(String(64), nullable=False)
    source_record_number: Mapped[str | None] = mapped_column(String(64), nullable=True)

    created_at: Mapped[datetime] = utc_now_column()
    updated_at: Mapped[datetime] = utc_now_column()


__all__ = [
    "IMPORT_STATUSES",
    "RUN_STATUSES",
    "RUN_TYPES",
    "SourceImport",
    "SourceRecord",
    "SyncRun",
    "SyncState",
]
