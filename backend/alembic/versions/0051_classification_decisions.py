"""The decisions a classification has already made, kept apart from the model that made them.

``classification_decisions`` holds one row per (task, content): the label chosen for a given text
(a change's title and description; a problem's title, description and context), who chose it
(``model``, ``imported`` from another database, or ``human``) and how sure it said it was. It is
what makes a classification **stable**: the same content gets the same label whichever model runs,
and a model that is replaced, retrained or sampled differently cannot flip a label that was already
decided. A row is only ever *used* when its label is still in the closed vocabulary.

Additive; nothing is written until a classification is made or a reference is imported. The
downgrade drops the table.

Revision ID: 0051_classification_decisions
Revises: 0050_servicenow_handoff
Create Date: 2026-10-19

"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0051_classification_decisions"
down_revision: str | None = "0050_servicenow_handoff"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "classification_decisions",
        sa.Column("task", sa.String(length=32), nullable=False),
        sa.Column("content_key", sa.String(length=64), nullable=False),
        sa.Column("label", sa.String(length=64), nullable=False),
        sa.Column("confidence", sa.Numeric(precision=4, scale=3), nullable=True),
        sa.Column("reason", sa.Text(), nullable=True),
        sa.Column("origin", sa.String(length=16), nullable=False),
        sa.Column("model_name", sa.Text(), nullable=True),
        sa.Column("classifier_version", sa.String(length=64), nullable=True),
        sa.Column("source_note", sa.Text(), nullable=True),
        sa.Column("title", sa.Text(), nullable=True),
        sa.Column(
            "recorded_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
        sa.PrimaryKeyConstraint("task", "content_key", name=op.f("pk_classification_decisions")),
        sa.CheckConstraint(
            "origin IN ('model', 'imported', 'human')",
            name=op.f("ck_classification_decisions_origin_allowed"),
        ),
    )


def downgrade() -> None:
    op.drop_table("classification_decisions")
