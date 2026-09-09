"""An authoritative revision for every company-knowledge search document.

One additive table. No column is dropped, no constraint narrowed, and no
searchable content changes - which is why this needs no new index generation
and no compatibility bump.

**What it fixes.** A service-profile document is assembled from five tables, and
until now the version it carried was ``cmdb_ci_service.sys_updated_on``. That
timestamp does not move when somebody writes an internal knowledge profile,
renames a customer, links a system to the service or declares a dependency - so
two refresh workers holding different content compared *equal*, and the one that
finished last decided what the index said. Some of those changes are deletions,
where no surviving row has a timestamp that could have moved at all.

``company_search_revisions`` gives each document identity a counter that
advances inside the same transaction as the authoritative write. The publication
rule then has something to order two workers by, and reconciliation has
something to compare the indexed revision against after a process dies between a
commit and its index hook.

**The backfill, and why it makes work owed.** Every company-knowledge identity
already present in ``search_documents`` gets a row at revision 1. Those stored
documents carry no revision in their metadata, so they read as 0 - which means
the first reconciliation after this migration finds each of them owed by exactly
one revision and records it with a *touch*: no rebuild, no embedding call, no
new generation.

Seeding nothing would have been cheaper and wrong. It would have declared every
existing document fresh on the strength of a revision that had never been
recorded, which is precisely the "falsely permanently fresh" state the ordering
rule exists to make impossible. One owed touch per document is the honest
starting position, and it converges on the next pass.

Revision ID: 0021_company_revisions
Revises: 0020_offline_knowledge
Create Date: 2026-09-09

"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0021_company_revisions"
down_revision: str | None = "0020_offline_knowledge"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

#: The one source kind whose documents are assembled from CloudVision-owned
#: tables and therefore need a revision of their own.
COMPANY_KNOWLEDGE = "company_knowledge"


def upgrade() -> None:
    op.create_table(
        "company_search_revisions",
        sa.Column("source_table", sa.String(length=64), nullable=False),
        sa.Column("source_identity", sa.String(length=64), nullable=False),
        sa.Column("revision", sa.BigInteger(), nullable=False, server_default="1"),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("now()")
        ),
        sa.Column(
            "updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("now()")
        ),
        sa.CheckConstraint("revision >= 1", name="ck_company_search_revisions_positive"),
        sa.PrimaryKeyConstraint(
            "source_table", "source_identity", name="pk_company_search_revisions"
        ),
    )
    op.create_index(
        "ix_company_search_revisions_updated", "company_search_revisions", ["updated_at"]
    )

    # Backfill from what is already indexed. Deterministic, and derived from the
    # index rather than from the source tables on purpose: the question this
    # answers is "which company documents exist", and the generation's own row
    # set is the only place that is recorded for every generation at once.
    op.execute(
        sa.text(
            """
            INSERT INTO company_search_revisions (source_table, source_identity, revision)
            SELECT DISTINCT source_table, source_identity
                 , 1
              FROM search_documents
             WHERE source_kind = :kind
            ON CONFLICT (source_table, source_identity) DO NOTHING
            """
        ).bindparams(kind=COMPANY_KNOWLEDGE)
    )


def downgrade() -> None:
    """Drop the table.

    Safe in the direction that matters: the revision is an *ordering* guarantee
    layered over the hash comparison that already existed, so removing it
    returns the deployment to the Phase 15.5 behaviour rather than to a broken
    one. Stored documents keep the revision in their metadata, which nothing
    then reads.
    """
    op.drop_index("ix_company_search_revisions_updated", table_name="company_search_revisions")
    op.drop_table("company_search_revisions")
