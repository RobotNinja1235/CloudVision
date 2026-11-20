"""Retire the staged copies the request variables and the first response no longer need.

The hourly feeds first staged four more source tables in ``servicenow_feed_rows`` for the local
steps to join: the ticket journal, the user table, and the request-variable tables. They are not
staged any more. The request variables are read once from ``sc_item_option_mtom`` with the answer and
the question dot-walked into the one projection ``request_variables``; the first answer to an Urgent
ticket is found by reading its journal once per round and keeping only the result
(``incident_first_responses``); no user table is read at all (a name and a phone arrive with the
record that needs them). So this migration removes the leftovers of the earlier design:

* the rows staged for ``sys_journal_field``, ``sys_user``, ``sc_item_option``,
  ``item_option_new`` and ``sc_item_option_mtom`` in ``servicenow_feed_rows`` (local copies; nothing
  in ServiceNow is touched, and every one of them can be read again);
* the baselines and positions that described those staged tables (``sc_item_option_mtom`` keeps
  its own: the variables plan reads by it);
* the three partial indexes that only served them.

``servicenow_feed_rows`` itself stays: it still holds ``task_sla`` and ``contract_sla`` when the
owner switches those pulls on. No business table is dropped and nothing is moved into JSON.

The downgrade recreates the three indexes. The staged rows are not restored: they are copies of
source rows, and the earlier design would read them again.

Revision ID: 0044_retire_staged_copies
Revises: 0043_registry_variables_claims
Create Date: 2026-10-16

"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0044_retire_staged_copies"
down_revision: str | None = "0043_registry_variables_claims"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

#: Tables whose staged rows are gone: the projection or a plain result replaced them.
RETIRED_STAGED = ("sys_journal_field", "sys_user", "sc_item_option", "item_option_new")
#: ... and ``sc_item_option_mtom``, whose rows are no longer staged but whose baseline remains.
RETIRED_ROWS_ONLY = ("sc_item_option_mtom",)
FEED_SOURCE = "servicenow_feed"

INDEXES = (
    ("ix_feed_rows_journal_element", "element_id", "sys_journal_field"),
    ("ix_feed_rows_mtom_request_item", "request_item", "sc_item_option_mtom"),
    ("ix_feed_rows_mtom_option", "sc_item_option", "sc_item_option_mtom"),
)


def upgrade() -> None:
    names = ", ".join(f"'{name}'" for name in (*RETIRED_STAGED, *RETIRED_ROWS_ONLY))
    op.execute(f"DELETE FROM servicenow_feed_rows WHERE source_table IN ({names})")  # noqa: S608
    retired = ", ".join(f"'{name}'" for name in RETIRED_STAGED)
    op.execute(f"DELETE FROM servicenow_feed_baselines WHERE source_table IN ({retired})")  # noqa: S608
    op.execute(
        "DELETE FROM sync_state "  # noqa: S608
        f"WHERE source_name = '{FEED_SOURCE}' AND source_table IN ({retired})"
    )
    for name, _field, _table in INDEXES:
        op.execute(f"DROP INDEX IF EXISTS {name}")


def downgrade() -> None:
    for name, field, table in INDEXES:
        op.create_index(
            name,
            "servicenow_feed_rows",
            [sa.text(f"(payload ->> '{field}')")],
            postgresql_where=sa.text(f"source_table = '{table}'"),
        )
