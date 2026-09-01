"""ChangeForge: the amended Change schema contract.

This is the DDL half of the ChangeForge amendment. It moves the schema; it
deliberately does **not** move data. The destructive parts of the cutover -
removing out-of-baseline Change rows, resetting derived values to NULL,
demoting legacy classifications - live in the cutover service instead, because
they need the global sync lock, a persisted maintenance state and restart-safe
stages, none of which a migration can offer.

What changes, and why each is here rather than somewhere else:

``the shared model split``
    ``active`` and ``assigned_to`` are dropped from ``change_request`` **only**.
    They were on the shared ORM base, so the base was split by composition
    first; this migration is what makes the other three tables' retention
    structural rather than a promise.

``seven renames``
    Derived columns only. No ServiceNow source column is renamed by this
    amendment, and ``calendar_duration`` is emphatically *not* renamed into
    ``u_duration`` - they are two different ServiceNow fields, verified
    separately by discovery. ``ALTER ... RENAME COLUMN`` is metadata-only, so
    no value moves and no percentage is re-rounded.

``two new columns``
    ``u_duration``, newly mirrored from its own verified source field, and
    ``db_duration``, the CloudVision-derived planned-duration authority.

``six drops``
    ``active``, ``close_notes``, ``assigned_to``, ``implementation_plan``,
    ``company``, ``calendar_duration`` - from ``change_request`` alone. The
    same-named columns on ``incident``, ``problem`` and ``sc_req_item`` are
    untouched, and a schema test asserts it.

``the Hebrew taxonomy``
    Seven rows keyed by the Hebrew value itself, because ``db_change_type``
    stores exactly those seven strings. The pre-amendment English-keyed rows
    are retired (``active = false``) rather than deleted: historical
    ``change_classifications`` still reference them, and deleting a lookup row
    to tidy up would break a foreign key that is doing its job. They are
    **not** translated forward - baseline ``db_change_type`` is deliberately
    NULL, and converting an old English classification into a Hebrew one would
    assert a ChangeForge classification that never happened.

``the cutover control row``
    One singleton table. ``bootstrap_completed_at`` alone cannot distinguish
    "stopped during population cleanup" from "stopped during re-embedding",
    and those need different resume behaviour.

The percentage columns keep ``NUMERIC(12, 3)``. Two decimals is an output rule
applied once at serialization; narrowing storage to obtain it would re-break
what migration 0007 fixed.

Revision ID: 0013_changeforge_change_contract
Revises: 0012_ai_conversations
Create Date: 2026-09-01

"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0013_changeforge_change_contract"
down_revision: str | None = "0012_ai_conversations"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

CHANGE = "change_request"

#: old -> new. Derived columns only.
RENAMES: tuple[tuple[str, str], ...] = (
    ("date_start_actual_db", "db_actual_start_date"),
    ("date_end_actual_db", "db_actual_end_date"),
    ("duration_actual_db", "db_actual_duration"),
    ("unused_percent_actual_db", "db_actual_unused_percents"),
    ("exceeded_percent_actual_db", "db_actual_percents_exceeded"),
    ("duration_delay_db", "db_delay_duration"),
    ("change_type_db", "db_change_type"),
)

#: Dropped from `change_request` only.
DROPPED: tuple[str, ...] = (
    "active",
    "close_notes",
    "assigned_to",
    "implementation_plan",
    "company",
    "calendar_duration",
)

#: (key, display_en, display_he, sort_order). The key is the Hebrew value.
HEBREW_TYPES: tuple[tuple[str, str, str, int], ...] = (
    ("תחזוקה", "Maintenance", "תחזוקה", 10),
    ("שדרוג", "Upgrade", "שדרוג", 20),
    ("גיבוי ושחזור", "Backup and Restore", "גיבוי ושחזור", 30),
    ("מיגרציה", "Migration", "מיגרציה", 40),
    ("גריטה", "Decommissioning", "גריטה", 50),
    ("חידוש תעודות", "Certificate Renewal", "חידוש תעודות", 60),
    ("טיפול בתקלה", "Incident Remediation", "טיפול בתקלה", 70),
)

#: The classification outcome vocabulary, including the ChangeForge
#: eligibility marker. Named here rather than imported so the migration keeps
#: describing the schema it actually created, even after the model moves on.
PENDING_DEFAULT = "pending_default"
CLASSIFICATION_STATUSES: tuple[str, ...] = (
    "accepted",
    PENDING_DEFAULT,
    "low_confidence",
    "invalid_json",
    "invalid_label",
    "invalid_confidence",
    "empty_input",
    "model_unavailable",
    "timeout",
    "internal_validation_error",
)

LEGACY_TYPE_KEYS: tuple[str, ...] = (
    "maintenance",
    "upgrade",
    "backup_restore",
    "migration",
    "decommissioning",
    "certificate_renewal",
    "incident_remediation",
)

#: The check constraints named after the old columns. Recreated against the
#: new names, because a constraint whose name describes a column that no
#: longer exists is a trap for the next person reading a failure message.
#: Names carry the repository's ``ck_<table>_<name>`` convention.
CHECK_NAMES: tuple[str, ...] = (
    "unused_percent_non_negative",
    "exceeded_percent_non_negative",
    "duration_actual_non_negative",
    "duration_delay_non_negative",
)


def _ck(name: str) -> str:
    """The full constraint name, under the repository's naming convention.

    Wrapped in ``op.f()`` at every call site. Without that marker Alembic
    applies the convention *again* to a name that already carries it, and the
    statement goes looking for
    ``ck_change_request_ck_change_request_unused_percent_non_negative``.
    """
    return f"ck_{CHANGE}_{name}"


def upgrade() -> None:
    # --- 1. derived-column renames -----------------------------------------
    for old, new in RENAMES:
        op.alter_column(CHANGE, old, new_column_name=new)

    # PostgreSQL keeps a check constraint working across a column rename, but
    # its recorded expression still reads the new name under the old label.
    # Drop and recreate so name and meaning agree.
    for name in CHECK_NAMES:
        op.drop_constraint(op.f(_ck(name)), CHANGE, type_="check")
    op.create_check_constraint(
        op.f(_ck("unused_percent_non_negative")),
        CHANGE,
        "db_actual_unused_percents IS NULL OR db_actual_unused_percents >= 0",
    )
    op.create_check_constraint(
        op.f(_ck("exceeded_percent_non_negative")),
        CHANGE,
        "db_actual_percents_exceeded IS NULL OR db_actual_percents_exceeded >= 0",
    )
    op.create_check_constraint(
        op.f(_ck("duration_actual_non_negative")),
        CHANGE,
        "db_actual_duration IS NULL OR db_actual_duration >= INTERVAL '0'",
    )
    op.create_check_constraint(
        op.f(_ck("duration_delay_non_negative")),
        CHANGE,
        "db_delay_duration IS NULL OR db_delay_duration >= INTERVAL '0'",
    )

    # The index and foreign key survived the rename carrying the old column
    # name in their own names. Harmless to PostgreSQL, misleading to anyone
    # reading a constraint-violation message - and enough to make an
    # autogenerate diff report drift that is not really there.
    op.execute(
        "ALTER INDEX ix_change_request_change_type_db "
        "RENAME TO ix_change_request_db_change_type"
    )
    op.execute(
        "ALTER TABLE change_request RENAME CONSTRAINT "
        "fk_change_request_change_type_db_change_type_values TO "
        "fk_change_request_db_change_type_change_type_values"
    )

    # --- 2. the two new columns --------------------------------------------
    op.add_column(CHANGE, sa.Column("u_duration", sa.Interval(), nullable=True))
    op.add_column(CHANGE, sa.Column("db_duration", sa.Interval(), nullable=True))
    op.create_check_constraint(
        op.f(_ck("db_duration_positive")),
        CHANGE,
        "db_duration IS NULL OR db_duration > INTERVAL '0'",
    )

    # --- 3. the Hebrew taxonomy, and retirement of the English keys ---------
    lookup = sa.table(
        "change_type_values",
        sa.column("key", sa.String),
        sa.column("display_name_en", sa.String),
        sa.column("display_name_he", sa.String),
        sa.column("active", sa.Boolean),
        sa.column("sort_order", sa.Integer),
    )
    op.bulk_insert(
        lookup,
        [
            {
                "key": key,
                "display_name_en": display_en,
                "display_name_he": display_he,
                "active": True,
                "sort_order": order,
            }
            for key, display_en, display_he, order in HEBREW_TYPES
        ],
    )
    op.execute(
        lookup.update()
        .where(lookup.c.key.in_(LEGACY_TYPE_KEYS))
        .values(active=False)
    )

    # The seven-value allowlist, enforced by the database rather than only by
    # the classifier. The foreign key already restricts db_change_type to the
    # lookup, but the lookup still holds the retired English rows for the sake
    # of historical classifications - so without this a legacy value would
    # remain structurally writable.
    op.create_check_constraint(
        op.f(_ck("db_change_type_allowed")),
        CHANGE,
        "db_change_type IS NULL OR db_change_type IN ("
        + ", ".join(f"'{key}'" for key, _en, _he, _order in HEBREW_TYPES)
        + ")",
    )

    # --- 3b. the eligibility status the amendment needs ---------------------
    #
    # `pending_default` is what makes the three eligibility states
    # distinguishable after a restart: a current row written the moment a
    # Change becomes eligible, before any model has been called and regardless
    # of whether inference later fails. Without it, "eligible but unclassified"
    # and "never activated" look identical, and a fingerprint sweep cannot tell
    # a live default row from a bootstrap-only one.
    op.drop_constraint(
        op.f("ck_change_classifications_status_allowed"),
        "change_classifications",
        type_="check",
    )
    op.create_check_constraint(
        op.f("ck_change_classifications_status_allowed"),
        "change_classifications",
        "status IN (" + ", ".join(f"'{name}'" for name in CLASSIFICATION_STATUSES) + ")",
    )

    # --- 4. drop the six Change-only columns --------------------------------
    for column in DROPPED:
        op.drop_column(CHANGE, column)

    # --- 5. the cutover control row -----------------------------------------
    op.create_table(
        "changeforge_cutover",
        sa.Column("id", sa.BigInteger(), autoincrement=False, nullable=False),
        sa.Column("state", sa.String(length=16), server_default="NOT_STARTED", nullable=False),
        sa.Column("cutover_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("baseline_cutoff_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("bootstrap_completed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("started_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("completed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column(
            "metadata",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default="{}",
            nullable=False,
        ),
        sa.CheckConstraint(
            "state IN ('NOT_STARTED', 'IN_PROGRESS', 'COMPLETED')",
            name=op.f("ck_changeforge_cutover_changeforge_cutover_state_allowed"),
        ),
        sa.CheckConstraint(
            "id = 1", name=op.f("ck_changeforge_cutover_changeforge_cutover_singleton")
        ),
        sa.CheckConstraint(
            "baseline_cutoff_at IS NULL OR cutover_at IS NULL "
            "OR baseline_cutoff_at < cutover_at",
            name=op.f("ck_changeforge_cutover_changeforge_cutover_window_ordered"),
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_changeforge_cutover")),
    )


def downgrade() -> None:
    """Reverse the schema move.

    Honest about what it cannot undo. Restoring the six dropped columns
    restores the *columns*, never their contents: this migration does not copy
    them anywhere, because ChangeForge's position is that CloudVision should
    stop mirroring them, and a hidden backup table would be a second, stale
    account of ServiceNow data. A downgrade therefore returns the shape of the
    old schema with those columns empty, and a re-import repopulates the five
    that ServiceNow still has.

    It will legitimately fail if a Hebrew ``db_change_type`` value is still
    stored, because the pre-amendment lookup has no row for it. That is
    intended: silently discarding a real classification to make a downgrade
    succeed is the failure mode this project exists to avoid.
    """
    op.drop_table("changeforge_cutover")

    for column, kind in (
        ("active", sa.Boolean()),
        ("close_notes", sa.Text()),
        ("assigned_to", sa.String(length=32)),
        ("implementation_plan", sa.Text()),
        ("company", sa.String(length=32)),
        ("calendar_duration", sa.Interval()),
    ):
        op.add_column(CHANGE, sa.Column(column, kind, nullable=True))

    op.drop_constraint(
        op.f("ck_change_classifications_status_allowed"),
        "change_classifications",
        type_="check",
    )
    op.create_check_constraint(
        op.f("ck_change_classifications_status_allowed"),
        "change_classifications",
        "status IN ("
        + ", ".join(f"'{name}'" for name in CLASSIFICATION_STATUSES if name != PENDING_DEFAULT)
        + ")",
    )

    op.drop_constraint(op.f(_ck("db_change_type_allowed")), CHANGE, type_="check")

    lookup = sa.table(
        "change_type_values",
        sa.column("key", sa.String),
        sa.column("active", sa.Boolean),
    )
    op.execute(
        lookup.update().where(lookup.c.key.in_(LEGACY_TYPE_KEYS)).values(active=True)
    )
    op.execute(
        lookup.delete().where(lookup.c.key.in_([key for key, _en, _he, _o in HEBREW_TYPES]))
    )

    op.drop_constraint(op.f(_ck("db_duration_positive")), CHANGE, type_="check")
    op.drop_column(CHANGE, "db_duration")
    op.drop_column(CHANGE, "u_duration")

    for name in CHECK_NAMES:
        op.drop_constraint(op.f(_ck(name)), CHANGE, type_="check")

    op.execute(
        "ALTER INDEX ix_change_request_db_change_type "
        "RENAME TO ix_change_request_change_type_db"
    )
    op.execute(
        "ALTER TABLE change_request RENAME CONSTRAINT "
        "fk_change_request_db_change_type_change_type_values TO "
        "fk_change_request_change_type_db_change_type_values"
    )

    for old, new in RENAMES:
        op.alter_column(CHANGE, new, new_column_name=old)

    op.create_check_constraint(
        op.f(_ck("unused_percent_non_negative")),
        CHANGE,
        "unused_percent_actual_db IS NULL OR unused_percent_actual_db >= 0",
    )
    op.create_check_constraint(
        op.f(_ck("exceeded_percent_non_negative")),
        CHANGE,
        "exceeded_percent_actual_db IS NULL OR exceeded_percent_actual_db >= 0",
    )
    op.create_check_constraint(
        op.f(_ck("duration_actual_non_negative")),
        CHANGE,
        "duration_actual_db IS NULL OR duration_actual_db >= INTERVAL '0'",
    )
    op.create_check_constraint(
        op.f(_ck("duration_delay_non_negative")),
        CHANGE,
        "duration_delay_db IS NULL OR duration_delay_db >= INTERVAL '0'",
    )
