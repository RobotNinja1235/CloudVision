"""Link child sync runs to their parent run

A multi-table import records one parent run plus one child run per source
table. Without the link, a partial failure collapses into a single opaque
status and an operator cannot see which table failed.

Added in Phase 04 because that is the first phase to run a multi-table job.

Revision ID: 0005_sync_run_parent_link
Revises: 0004_whatsapp_org_dci
Create Date: 2026-08-19

"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0005_sync_run_parent_link"
down_revision: str | None = "0004_whatsapp_org_dci"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column('sync_runs', sa.Column('parent_run_id', sa.BigInteger(), nullable=True))
    op.create_index('ix_sync_runs_parent_run_id', 'sync_runs', ['parent_run_id'], unique=False)
    op.create_foreign_key(op.f('fk_sync_runs_parent_run_id_sync_runs'), 'sync_runs', 'sync_runs', ['parent_run_id'], ['id'], ondelete='CASCADE')


def downgrade() -> None:
    op.drop_constraint(op.f('fk_sync_runs_parent_run_id_sync_runs'), 'sync_runs', type_='foreignkey')
    op.drop_index('ix_sync_runs_parent_run_id', table_name='sync_runs')
    op.drop_column('sync_runs', 'parent_run_id')
