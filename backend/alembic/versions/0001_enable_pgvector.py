"""Enable the pgvector extension.

Foundational migration for Phase 01. It creates no business tables: the
ServiceNow mirror schema is only defined after the real internal table and
column names are discovered in Phase 02.

Downgrade deliberately does not drop the extension. `vector` is a
database-wide object that other schemas or applications may depend on, and
dropping it would cascade into their objects. Removing it is a manual,
explicit decision for a database CloudVision fully owns.

Revision ID: 0001_enable_pgvector
Revises:
Create Date: 2026-08-19

"""

from __future__ import annotations

from collections.abc import Sequence

from alembic import op

revision: str = "0001_enable_pgvector"
down_revision: str | None = None
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    # Idempotent, so a re-run against a partially migrated database is safe.
    op.execute("CREATE EXTENSION IF NOT EXISTS vector")


def downgrade() -> None:
    # Intentionally a no-op. See the module docstring.
    pass
