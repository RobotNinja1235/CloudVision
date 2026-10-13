"""The activity record's related data, synchronised from ServiceNow.

The coordination record shows, beside the Change's own fields (which the Change
mirror already holds), the rows of six related tables and the metadata of the
Change's files. Reading them from ServiceNow every time somebody opens an
activity - or merely filters the board, because the page loads every record in the
background - is what these tables replace: the rows are collected once, on a
schedule, and every reader gets them from PostgreSQL.

Five tables, each with one job:

``activity_child_sources``
    What is synchronised and from where: per section, the table, the column that
    links a row to its Change, the columns shown and what they are called. It is
    the *verified mapping*. Discovery proposes it from the instance's metadata; the
    synchronisation only ever reads what is stored here, so a table whose parent
    column is ambiguous is never read on a guess.

``activity_child_rows``
    One row per related-table row, whatever the table: an envelope (source table,
    identity, the activity it belongs to, source timestamps) and the approved
    columns as the source returned them. JSONB because the six tables have
    different columns that the company owns and changes; the list of columns that
    is kept is the mapping's, not whatever the source happens to add later.

``activity_attachment_files``
    What the source says about a Change's files - the *observed* version - and the
    durable state of the download work for it.

``activity_attachment_content``
    The bytes of each file and the metadata of the version they belong to, replaced
    in place when a newer version has been fully received and validated. Opening or
    downloading a file reads this table and nothing else.

``activity_child_state``
    Per activity: whether its related data is complete and when it was published,
    whether it is waiting to be refreshed, and the file-column values that say
    which attachment belongs to which column.

Related rows are **never deleted by the synchronisation**: a row the source no
longer returns gets ``missing_at`` and the record leaves it out. That separates "stop
showing it" from a retention decision, and a read that was wrong cannot destroy data.
The one thing that *is* removed is a file's stored **bytes**, when the file's removal
has been confirmed: a deleted file is not kept as a hidden archive.

No foreign key to the Change mirror: the mirror is a copy that a re-import may
rebuild, and nothing here should block or be cascaded away by that.
"""

from __future__ import annotations

from datetime import datetime
from typing import Any

from sqlalchemy import (
    BigInteger,
    CheckConstraint,
    ForeignKeyConstraint,
    Index,
    Integer,
    LargeBinary,
    PrimaryKeyConstraint,
    String,
    Text,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base
from app.models.common import TimestampTZ, utc_now_column

#: A section's mapping is usable for synchronisation only in this state.
SOURCE_MAPPED = "mapped"
#: The instance has no such table.
SOURCE_UNAVAILABLE = "unavailable"
#: The table exists but no parent column could be established without guessing.
SOURCE_UNMAPPED = "unmapped"
#: The integration account may not read the table.
SOURCE_FORBIDDEN = "forbidden"
#: The instance's metadata disagrees with the stored mapping. Publication of the
#: section stops until an operator accepts the new mapping.
SOURCE_CHANGED = "changed"
SOURCE_ERROR = "error"
SOURCE_STATES: tuple[str, ...] = (
    SOURCE_MAPPED,
    SOURCE_UNAVAILABLE,
    SOURCE_UNMAPPED,
    SOURCE_FORBIDDEN,
    SOURCE_CHANGED,
    SOURCE_ERROR,
)

#: The mapping rows that are not related tables: the Change form's own field
#: labels, and the Change's file-attachment columns.
KEY_FORM = "form"
KEY_FILES = "files"


class ActivityChildSource(Base):
    """The verified mapping of one section (or of the form, or of the file columns)."""

    __tablename__ = "activity_child_sources"
    __table_args__ = (
        CheckConstraint(
            "state IN ('" + "', '".join(SOURCE_STATES) + "')",
            name="activity_child_source_state_allowed",
        ),
    )

    section_key: Mapped[str] = mapped_column(String(40), primary_key=True)
    table_name: Mapped[str] = mapped_column(String(128), nullable=False)
    state: Mapped[str] = mapped_column(String(16), nullable=False)
    reason: Mapped[str | None] = mapped_column(String(64), nullable=True)
    #: The column that links a row to its Change, and how that was established.
    parent_field: Mapped[str | None] = mapped_column(String(128), nullable=True)
    relationship_source: Mapped[str | None] = mapped_column(String(32), nullable=True)
    #: The step-order column, when the table has one.
    order_field: Mapped[str | None] = mapped_column(String(128), nullable=True)
    #: ``[{"name", "label", "internal_type", "reference"}]`` - the columns that are
    #: kept, in the order shown.
    columns: Mapped[list[dict[str, Any]]] = mapped_column(
        JSONB, nullable=False, server_default="[]", default=list
    )
    #: Bumped when the stored columns or parent change, so a row says which mapping
    #: it was collected under.
    mapping_version: Mapped[int] = mapped_column(Integer, nullable=False, server_default="1")
    instance_host: Mapped[str | None] = mapped_column(String(255), nullable=True)
    verified_at: Mapped[datetime] = utc_now_column()
    #: What the instance says now when it disagrees with the mapping (state
    #: ``changed``): kept for an operator to read, never applied.
    proposed: Mapped[dict[str, Any] | None] = mapped_column(JSONB, nullable=True)


class ActivityChildRow(Base):
    """One row of one related table, belonging to one activity."""

    __tablename__ = "activity_child_rows"
    __table_args__ = (
        PrimaryKeyConstraint("source_table", "sys_id", name="pk_activity_child_rows"),
        # What the record asks: an activity's rows of a section, still present.
        Index(
            "ix_activity_child_rows_activity_section",
            "activity_sys_id",
            "section_key",
            postgresql_where="missing_at IS NULL",
        ),
    )

    source_table: Mapped[str] = mapped_column(String(128), nullable=False)
    sys_id: Mapped[str] = mapped_column(String(32), nullable=False)
    section_key: Mapped[str] = mapped_column(String(40), nullable=False)
    activity_sys_id: Mapped[str] = mapped_column(String(32), nullable=False)
    #: ``{column: {"value": ..., "display_value": ...}}`` as the source returned
    #: them - the same shape the live record converts, so a value is shown the same
    #: way whichever source it came from.
    values: Mapped[dict[str, Any]] = mapped_column(
        JSONB, nullable=False, server_default="{}", default=dict
    )
    source_created_at: Mapped[datetime | None] = mapped_column(TimestampTZ, nullable=True)
    source_updated_at: Mapped[datetime | None] = mapped_column(TimestampTZ, nullable=True)
    collected_at: Mapped[datetime] = utc_now_column()
    mapping_version: Mapped[int] = mapped_column(Integer, nullable=False, server_default="1")
    #: Set when the source stopped returning the row. The row is kept.
    missing_at: Mapped[datetime | None] = mapped_column(TimestampTZ, nullable=True)


#: The state of a file's *content* in the local copy. ``pending`` - the content of the
#: current source version has not been stored yet; ``available`` - the stored bytes
#: are of the current source version; ``failed`` - the last attempt failed and the
#: next is scheduled (``content_retry_after``); ``oversize`` - the current version is
#: larger than the supported limit, a terminal state for *that version*.
CONTENT_PENDING = "pending"
CONTENT_AVAILABLE = "available"
CONTENT_FAILED = "failed"
CONTENT_OVERSIZE = "oversize"
CONTENT_STATUSES: tuple[str, ...] = (
    CONTENT_PENDING,
    CONTENT_AVAILABLE,
    CONTENT_FAILED,
    CONTENT_OVERSIZE,
)


class ActivityAttachmentFile(Base):
    """What the source says about one file of a Change: the *observed* version.

    The identity is ``(source_instance, sys_id)``: a file is the one the instance it
    came from calls that, never one that merely has the same name or the same
    ``sys_id`` on another instance (a clone shares identities). The bytes are not
    here; they are in :class:`ActivityAttachmentContent`, which holds the version that
    was actually stored. The two are kept apart on purpose: ``source_updated_at`` here
    is the newest version *observed*, and the content's is the version whose bytes
    are served - they differ while a replacement is pending or has failed.

    ``content_status`` and its companions are the durable record of the download work:
    they survive a crashed worker, a restart and a watermark that moved on, because the
    work is not "whatever the scan finds next" but "every observed version whose bytes
    are not stored".
    """

    __tablename__ = "activity_attachment_files"
    __table_args__ = (
        PrimaryKeyConstraint("source_instance", "sys_id", name="pk_activity_attachment_files"),
        CheckConstraint(
            "content_status IN ('" + "', '".join(CONTENT_STATUSES) + "')",
            name="content_status_allowed",
        ),
        Index(
            "ix_activity_attachment_files_activity",
            "activity_sys_id",
            postgresql_where="missing_at IS NULL",
        ),
        # The download work: files whose current version has no stored bytes yet.
        Index(
            "ix_activity_attachment_files_pending",
            "content_status",
            "content_retry_after",
            postgresql_where="missing_at IS NULL AND content_status <> 'available'",
        ),
    )

    #: The instance the identity belongs to (its bare host).
    source_instance: Mapped[str] = mapped_column(String(255), nullable=False, server_default="")
    sys_id: Mapped[str] = mapped_column(String(32), nullable=False)
    activity_sys_id: Mapped[str] = mapped_column(String(32), nullable=False)
    #: ``change_request`` for a file added with the paperclip, or the prefixed name
    #: ServiceNow files a file column's attachment under.
    table_name: Mapped[str] = mapped_column(String(128), nullable=False)
    file_name: Mapped[str | None] = mapped_column(Text, nullable=True)
    content_type: Mapped[str | None] = mapped_column(String(255), nullable=True)
    #: The size the source reports for this version.
    size_bytes: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    source_created_by: Mapped[str | None] = mapped_column(String(255), nullable=True)
    source_created_at: Mapped[datetime | None] = mapped_column(TimestampTZ, nullable=True)
    #: The version: ``sys_updated_on`` of the newest source state observed, parsed...
    source_updated_at: Mapped[datetime | None] = mapped_column(TimestampTZ, nullable=True)
    #: ...and as the source wrote it, for diagnostics and exact comparison.
    source_updated_raw: Mapped[str | None] = mapped_column(Text, nullable=True)
    collected_at: Mapped[datetime] = utc_now_column()
    missing_at: Mapped[datetime | None] = mapped_column(TimestampTZ, nullable=True)
    content_status: Mapped[str] = mapped_column(
        String(16), nullable=False, server_default=CONTENT_PENDING
    )
    #: A non-sensitive classification of the last failure (``timeout``, ``http_403``,
    #: ``truncated``, ``changed_during_download`` ...), never a message or a body.
    content_failure: Mapped[str | None] = mapped_column(String(64), nullable=True)
    content_attempted_at: Mapped[datetime | None] = mapped_column(TimestampTZ, nullable=True)
    content_failure_count: Mapped[int] = mapped_column(Integer, nullable=False, server_default="0")
    #: Not retried before this instant (back-off). NULL: eligible now.
    content_retry_after: Mapped[datetime | None] = mapped_column(TimestampTZ, nullable=True)


class ActivityAttachmentContent(Base):
    """The stored bytes of a file, and the metadata of the version they belong to.

    One row per file: the *current* stored version, replaced in place - there is no
    archive of earlier versions. A replacement is written only after the new bytes were
    fully received, counted, hashed and validated, and in one transaction with the
    version it belongs to; until then the previous row is what is served.

    The snapshot columns (``file_name``, ``content_type``, ``source_updated_at`` ...)
    describe *these bytes*, so what the API says about a served file is always the
    version it serves - even while the observed metadata has moved on. The database
    itself checks that the length and the SHA-256 match the bytes.

    Deleted with its file's metadata row (``ON DELETE CASCADE``) and by the
    synchronisation when a removal is confirmed: the bytes of a file that no longer
    exists are not kept as a hidden archive.
    """

    __tablename__ = "activity_attachment_content"
    __table_args__ = (
        PrimaryKeyConstraint("source_instance", "sys_id", name="pk_activity_attachment_content"),
        ForeignKeyConstraint(
            ["source_instance", "sys_id"],
            ["activity_attachment_files.source_instance", "activity_attachment_files.sys_id"],
            ondelete="CASCADE",
            name="fk_attachment_content_file",
        ),
        CheckConstraint("byte_count >= 0", name="byte_count_non_negative"),
        CheckConstraint("octet_length(content) = byte_count", name="content_length_ok"),
        CheckConstraint("encode(sha256(content), 'hex') = sha256", name="checksum_ok"),
    )

    source_instance: Mapped[str] = mapped_column(String(255), nullable=False)
    sys_id: Mapped[str] = mapped_column(String(32), nullable=False)
    content: Mapped[bytes] = mapped_column(LargeBinary, nullable=False, deferred=True)
    #: The bytes actually received, and their SHA-256 (lower-case hex).
    byte_count: Mapped[int] = mapped_column(BigInteger, nullable=False)
    sha256: Mapped[str] = mapped_column(String(64), nullable=False)
    #: The source version these bytes were validated against.
    source_updated_at: Mapped[datetime] = mapped_column(TimestampTZ, nullable=False)
    source_updated_raw: Mapped[str | None] = mapped_column(Text, nullable=True)
    file_name: Mapped[str | None] = mapped_column(Text, nullable=True)
    content_type: Mapped[str | None] = mapped_column(String(255), nullable=True)
    source_size_bytes: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    published_at: Mapped[datetime] = utc_now_column()


class ActivityChildState(Base):
    """Where one activity's related data stands."""

    __tablename__ = "activity_child_state"
    __table_args__ = (
        # What the synchronisation asks next: the activities that wait.
        Index(
            "ix_activity_child_state_dirty",
            "dirty_since",
            postgresql_where="dirty_since IS NOT NULL",
        ),
    )

    activity_sys_id: Mapped[str] = mapped_column(String(32), primary_key=True)
    #: When a read of *every* mapped stream for this activity completed and was
    #: published together. NULL until then: the record says "not synchronised yet"
    #: rather than showing whichever tables happened to arrive.
    synced_at: Mapped[datetime | None] = mapped_column(TimestampTZ, nullable=True)
    #: Set when the source reported a change that the stored data has not caught up
    #: with. Cleared by the refresh that does.
    dirty_since: Mapped[datetime | None] = mapped_column(TimestampTZ, nullable=True)
    #: The file columns' values: ``{column: attachment sys_id}``.
    file_columns: Mapped[dict[str, Any]] = mapped_column(
        JSONB, nullable=False, server_default="{}", default=dict
    )
    mapping_version: Mapped[int] = mapped_column(Integer, nullable=False, server_default="1")
    #: Removals the source reported that were *not* applied because they look like a
    #: read problem rather than a deletion: ``{section key or "files": first seen}``.
    #: A removal is applied only once a later complete read, at least the configured
    #: confirmation time after the first, still reports it. See :mod:`.refresh`.
    pending_removals: Mapped[dict[str, Any]] = mapped_column(
        JSONB, nullable=False, server_default="{}", default=dict
    )
    attempted_at: Mapped[datetime | None] = mapped_column(TimestampTZ, nullable=True)
    failure_count: Mapped[int] = mapped_column(Integer, nullable=False, server_default="0")
    last_error: Mapped[str | None] = mapped_column(Text, nullable=True)


__all__ = [
    "KEY_FILES",
    "KEY_FORM",
    "SOURCE_CHANGED",
    "SOURCE_ERROR",
    "SOURCE_FORBIDDEN",
    "SOURCE_MAPPED",
    "SOURCE_STATES",
    "SOURCE_UNAVAILABLE",
    "SOURCE_UNMAPPED",
    "CONTENT_AVAILABLE",
    "CONTENT_FAILED",
    "CONTENT_OVERSIZE",
    "CONTENT_PENDING",
    "CONTENT_STATUSES",
    "ActivityAttachmentContent",
    "ActivityAttachmentFile",
    "ActivityChildRow",
    "ActivityChildSource",
    "ActivityChildState",
]
