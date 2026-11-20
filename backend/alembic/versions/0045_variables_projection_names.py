"""Remember which variable names a request's derived facts took from the projection.

``request_item_variables`` keeps, per request, the variables its facts were read from (the
evidence). Until now a name, once stored, stayed: the projection's answers replaced it by name and a
*cleared* answer removed it, but a name that simply **stopped being in the projection** - a variable
renamed on the instance, an ownership re-linked to another request - was never removed, so the old
request kept deciding "urgent production issue" from an answer that is no longer on its form.

``projection_names`` is the set of variable names (lower-cased, trimmed, as the facts step reads
them) the last decision took from ``request_variables``. The next decision removes the names that
were in it and no longer are, and leaves the others alone: a fact that came from the request's title
or description, or from before the plan's baseline, was never projection-owned and is kept.

A request decided before this column existed has ``'{}'``: its names are not known, so nothing is
removed from it until it is decided again (which the step does once, because its names then differ
from what the projection holds). No business table is dropped and nothing is deleted.

Revision ID: 0045_variables_projection_names
Revises: 0044_retire_staged_copies
Create Date: 2026-10-18

"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0045_variables_projection_names"
down_revision: str | None = "0044_retire_staged_copies"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column(
        "request_item_variables",
        sa.Column(
            "projection_names",
            postgresql.ARRAY(sa.Text()),
            server_default=sa.text("'{}'::text[]"),
            nullable=False,
        ),
    )


def downgrade() -> None:
    op.drop_column("request_item_variables", "projection_names")
