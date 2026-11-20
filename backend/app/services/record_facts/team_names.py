"""Who is each assignment group? - answered from the records themselves.

Incident, problem and request item store ``assignment_group`` as the group's ``sys_id``, and every
dashboard, search and answer of the assistant names a team by looking that identity up in
``sys_user_group``. Until 2026-11-07 that table was a mirror read from ServiceNow every hour. The
owner cancelled the read: the record already says it. The same two-sided answer that carries the
identity carries the group's display name, kept under ``attributes['assignment_group_ref']``
(``{"value": sys_id, "label": name}``), and a request's read also walks ``assignment_group.parent``
(``attributes['group_parent']``). This step turns what the records say into the dictionary, with
**no request to ServiceNow** - it reads PostgreSQL and writes PostgreSQL.

**What it writes.** One row per group a record names: its identity and its name (the newest
record's, so a rename shows with the next record that carries it); for a group a *request* names,
its parent, read as ServiceNow stores it (one level, a group with no parent is stored with none);
and a row for each parent a request names that has none yet. A group no record names is left as it
is - the dictionary is only ever added to or corrected, never emptied, so the rows the old mirror
left stay until a record says otherwise.

**What it never does.** It does not overwrite a name with an empty one, does not touch a group a
record does not mention, and writes nothing for the Change table: a change stores its team as the
display name already (``change_request.assignment_group``), with no identity to key a row on.
"""

from __future__ import annotations

from sqlalchemy import text
from sqlalchemy.orm import Session, sessionmaker

from app.core.logging import get_logger
from app.services.record_facts.results import StepResult

logger = get_logger(__name__)

STEP = "team_names"

#: The record tables whose rows carry ``assignment_group_ref``.
RECORD_TABLES = ("incident", "problem", "sc_req_item")

_ID = "^[0-9a-f]{32}$"

#: Every group a record names, with its name from the newest record that carries it. A name is
#: cut to the width of the column (a group name is a short label; the instance's limit is the same).
_NAMES = f"""
WITH named AS (
    {
    " UNION ALL ".join(
        f"SELECT attributes -> 'assignment_group_ref' ->> 'value' AS group_id,"
        f" attributes -> 'assignment_group_ref' ->> 'label' AS label, sys_updated_on FROM {table}"
        for table in RECORD_TABLES
    )
}
), latest AS (
    SELECT DISTINCT ON (group_id) group_id, left(btrim(label), 80) AS name, sys_updated_on
      FROM named
     WHERE group_id ~ '{_ID}' AND btrim(coalesce(label, '')) <> ''
     ORDER BY group_id, sys_updated_on DESC
)
INSERT INTO sys_user_group (sys_id, sys_updated_on, name)
SELECT group_id, sys_updated_on, name FROM latest
ON CONFLICT (sys_id) DO UPDATE
   SET name = EXCLUDED.name, sys_updated_on = EXCLUDED.sys_updated_on
 WHERE sys_user_group.name IS DISTINCT FROM EXCLUDED.name
RETURNING (xmax = 0) AS inserted
"""

#: The parent each group a request names has, from the newest request that carries one. A parent is
#: read from ``group_parent`` (``{"value", "label"}``; JSON null for a group with none).
_PARENTS = f"""
WITH seen AS (
    SELECT DISTINCT ON (group_id) group_id, parent, sys_updated_on
      FROM (
        SELECT attributes -> 'assignment_group_ref' ->> 'value' AS group_id,
               attributes -> 'group_parent' AS parent, sys_updated_on
          FROM sc_req_item
         WHERE (attributes -> 'assignment_group_ref') IS NOT NULL
           AND (attributes -> 'group_parent') IS NOT NULL
      ) records
     WHERE group_id ~ '{_ID}'
     ORDER BY group_id, sys_updated_on DESC
)
SELECT group_id,
       NULLIF(parent ->> 'value', '') AS parent_id,
       left(btrim(coalesce(parent ->> 'label', '')), 80) AS parent_name,
       sys_updated_on
  FROM seen
"""

_ADD_PARENT = """
INSERT INTO sys_user_group (sys_id, sys_updated_on, name)
VALUES (:sys_id, :moment, :name)
ON CONFLICT (sys_id) DO UPDATE SET name = EXCLUDED.name WHERE sys_user_group.name IS NULL
RETURNING (xmax = 0) AS inserted
"""

_SET_PARENT = """
UPDATE sys_user_group SET parent = :parent
 WHERE sys_id = :sys_id AND parent IS DISTINCT FROM :parent
"""

_COUNT = f"""
SELECT count(DISTINCT group_id) FROM (
    {
    " UNION ALL ".join(
        f"SELECT attributes -> 'assignment_group_ref' ->> 'value' AS group_id FROM {table}"
        for table in RECORD_TABLES
    )
}
) seen WHERE group_id ~ '{_ID}'
"""


class TeamNamesService:
    """Fills ``sys_user_group`` from what the records say. Local only: no request, no ServiceNow."""

    def __init__(self, session_factory: sessionmaker[Session]) -> None:
        self._session_factory = session_factory

    def run(self) -> StepResult:
        with self._session_factory() as session, session.begin():
            considered = int(session.execute(text(_COUNT)).scalar_one())
            written = session.execute(text(_NAMES)).all()
            new = sum(1 for row in written if row.inserted)
            renamed = len(written) - new

            parents_added = 0
            reparented = 0
            for row in session.execute(text(_PARENTS)).all():
                if row.parent_id and row.parent_name:
                    added = session.execute(
                        text(_ADD_PARENT),
                        {
                            "sys_id": row.parent_id,
                            "moment": row.sys_updated_on,
                            "name": row.parent_name,
                        },
                    ).all()
                    parents_added += sum(1 for item in added if item.inserted)
                moved = session.execute(
                    text(_SET_PARENT), {"sys_id": row.group_id, "parent": row.parent_id}
                )
                reparented += moved.rowcount or 0
        if new or renamed or parents_added or reparented:
            logger.info(
                "team_names_refreshed",
                extra={
                    "component": "record_facts",
                    "groups_new": new,
                    "groups_renamed": renamed,
                    "parents_added": parents_added,
                    "groups_reparented": reparented,
                },
            )
        return StepResult(
            step=STEP,
            considered=considered,
            written=new + renamed + parents_added + reparented,
            detail={
                "new": new,
                "renamed": renamed,
                "parents_added": parents_added,
                "reparented": reparented,
            },
        )


__all__ = ["RECORD_TABLES", "STEP", "TeamNamesService"]
