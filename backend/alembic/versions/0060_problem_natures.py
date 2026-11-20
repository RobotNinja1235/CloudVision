"""The nature of a problem is its cause: seven values replace the twelve areas.

The owner narrowed ``מהות התקלה`` (2026-11-20) from twelve areas (availability, network, storage,
database ...) to the main causes of a fault, each in at most two words: ``configuration``,
``software``, ``resources``, ``infrastructure``, ``security``, ``external`` and ``other``. The
vocabulary lives in code (:mod:`app.models.record_taxonomy`); this migration moves the one thing the
database holds of it, the CHECK constraint that refuses a label outside the list.

``record_classifications``
    The rows of the old vocabulary are deleted, not translated: an old area is not a new cause (a
    "network" problem may be a failed link or a wrong firewall rule), and a row that no longer fits
    its constraint cannot stay. A problem with no row is owed an answer, so the record-facts job
    asks the model again - with the new definitions - on its next pass.
``classification_decisions``
    The remembered decisions of the problem nature are deleted for the same reason (``other`` kept
    its key and not its meaning). The activity types' decisions are untouched.

The downgrade restores the old constraint and removes the rows of the new vocabulary. Nothing here
touches ServiceNow or any mirrored record.

Revision ID: 0060_problem_natures
Revises: 0059_sla_responses
Create Date: 2026-11-20

"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0060_problem_natures"
down_revision: str | None = "0059_sla_responses"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

CONSTRAINT = "ck_record_classifications_label_in_vocabulary"

OLD_KEYS = (
    "availability",
    "performance",
    "network",
    "storage",
    "database",
    "security",
    "identity",
    "configuration",
    "containers",
    "integration",
    "monitoring",
    "application",
    "other",
)
NEW_KEYS = (
    "configuration",
    "software",
    "resources",
    "infrastructure",
    "security",
    "external",
    "other",
)


def _check(keys: Sequence[str]) -> str:
    values = ", ".join(repr(key) for key in keys)
    return f"label IS NULL OR (task = 'problem_nature' AND label IN ({values}))"


def _swap(keys: Sequence[str]) -> None:
    op.execute(sa.text("DELETE FROM record_classifications WHERE task = 'problem_nature'"))
    op.execute(sa.text("DELETE FROM classification_decisions WHERE task = 'problem_nature'"))
    op.drop_constraint(op.f(CONSTRAINT), "record_classifications", type_="check")
    op.create_check_constraint(op.f(CONSTRAINT), "record_classifications", _check(keys))


def upgrade() -> None:
    _swap(NEW_KEYS)


def downgrade() -> None:
    _swap(OLD_KEYS)
