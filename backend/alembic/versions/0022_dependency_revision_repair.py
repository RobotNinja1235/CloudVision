"""Advance the revision of every dependency-connected service profile, once.

No schema change at all. One data statement, and it exists because a code fix
alone cannot undo what the defect wrote.

**What the defect wrote.** A service profile renders the names of the services
it depends on and of those that depend on it. Until this migration's companion
commit, the targeted refresh built that name lookup from the subset of services
it was rebuilding, so a dependency endpoint outside the subset rendered as a
raw ``sys_id``. A full rebuild of the same document rendered the name.

Two texts for one document, and the authoritative revision identical for both -
because the pollution came from *how* the document was built, not from anything
changing in the database. The publication rule refuses an equal revision
carrying different content, deliberately and correctly, so the corrected text
would have been rejected for as long as the revision stood still. Fixing the
loader is necessary and, on its own, permanently insufficient.

**What this does.** Advances the revision of every service-profile identity
that sits on either end of a dependency edge - exactly the identities whose
rendered text could have contained a raw ``sys_id``. Those documents then read
as owed by one revision, and the next reconciliation republishes them with the
canonical text: an ordinary incremental repair, no rebuild, no new generation,
and no embedding call for the ones whose text turns out to have been right all
along.

Services with no dependency edge are untouched. Their profiles never rendered a
dependency name, so they cannot have been polluted, and advancing them would be
churn dressed up as caution.

Deterministic and safe to re-run: it selects from the edges that exist when it
runs, and a second application would advance the same identities again, costing
one more touch each and changing no text.

An environment with no dependency edges - which is the state of DEVELOPMENT at
the time of writing - touches nothing and is correct to.

Revision ID: 0022_dependency_revision_repair
Revises: 0021_company_revisions
Create Date: 2026-09-09

"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0022_dependency_revision_repair"
down_revision: str | None = "0021_company_revisions"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

#: The logical table of a service-profile document identity. Not a physical
#: table: the profile is assembled from five of them.
SERVICE_PROFILE_TABLE = "cloud_service_profile"


def upgrade() -> None:
    op.execute(
        sa.text(
            """
            INSERT INTO company_search_revisions (source_table, source_identity, revision)
            SELECT :profile_table, endpoint, 1
              FROM (
                    SELECT dependent_service_id AS endpoint FROM cloud_service_dependencies
                    UNION
                    SELECT required_service_id AS endpoint FROM cloud_service_dependencies
                   ) AS dependency_endpoints
            ON CONFLICT (source_table, source_identity)
            DO UPDATE SET revision = company_search_revisions.revision + 1
                        , updated_at = now()
            """
        ).bindparams(profile_table=SERVICE_PROFILE_TABLE)
    )


def downgrade() -> None:
    """Nothing to undo.

    The upgrade advanced counters; it created no structure and destroyed no
    data. Decrementing them would be worse than leaving them: a revision is
    only ever compared against what is indexed, and moving one backwards is the
    single thing the ordering rule exists to prevent.
    """
