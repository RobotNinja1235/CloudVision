"""Provenance columns the AI classifier needs on change_classifications

Phase 03 created the table with the shape a classification *result* needs:
which change, which label, what confidence, which model. Phase 07 adds what a
classification *attempt* needs, which is a different question.

``input_fingerprint``
    SHA-256 of the exact normalised text the model was shown. Without it the
    only way to know whether anything classification-relevant changed is to
    ask the model again - so every record touched by every 30-minute sync
    would trigger local inference, whether or not a single word had changed.

``prompt_version``
    Kept apart from ``classifier_version`` so a reworded prompt can invalidate
    stored results without claiming the whole pipeline changed.

``status`` / ``failure_reason``
    The table previously had no way to record an attempt that did not
    succeed. A model outage, a malformed response and a low-confidence answer
    would all have been simply absent, which makes "nothing has been
    classified yet" indistinguishable from "the model has been down for a
    week".

``status`` is NOT NULL with a server default of ``accepted``: every row that
could already exist was, by construction, an accepted classification.

No existing column changes and no data is rewritten.

Revision ID: 0008_classification_provenance
Revises: 0007_widen_percent_columns
Create Date: 2026-08-20

"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0008_classification_provenance"
down_revision: str | None = "0007_widen_percent_columns"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

TABLE = "change_classifications"

STATUSES = (
    "accepted",
    "low_confidence",
    "invalid_json",
    "invalid_label",
    "invalid_confidence",
    "empty_input",
    "model_unavailable",
    "timeout",
    "internal_validation_error",
)


def upgrade() -> None:
    op.add_column(TABLE, sa.Column("prompt_version", sa.String(64), nullable=True))
    op.add_column(TABLE, sa.Column("input_fingerprint", sa.String(64), nullable=True))
    op.add_column(
        TABLE,
        sa.Column("status", sa.String(32), nullable=False, server_default="accepted"),
    )
    op.add_column(TABLE, sa.Column("failure_reason", sa.String(64), nullable=True))
    op.create_check_constraint(
        "status_allowed",
        TABLE,
        "status IN ('" + "', '".join(STATUSES) + "')",
    )


def downgrade() -> None:
    # Short name: the metadata naming convention adds the `ck_<table>_`
    # prefix, and passing the full identifier doubles it.
    op.drop_constraint("status_allowed", TABLE, type_="check")
    for column in ("failure_reason", "status", "input_fingerprint", "prompt_version"):
        op.drop_column(TABLE, column)
