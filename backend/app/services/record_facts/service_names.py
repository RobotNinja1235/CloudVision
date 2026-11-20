"""Which services are there, and which team is each one's? - answered without the service
catalogue.

Until 2026-11-09 ``cmdb_ci_service`` was read from ServiceNow (every hour, then once a week). Of
a service only two things are wanted: its **name** and its **team**. The owner cancelled that
read:

* the **name** arrives with every record that names the service - ``business_service_ref`` on
  the incident, the problem and the request (``{"value": sys_id, "label": name}``, the same two-
  sided answer as the group's);
* the **team** is, in the company, not a field of the service. It is the *parent* of the
  service's knowledge category: the service ``Object Storage`` is a category under the category
  ``Storage``, and ``Storage`` is the team. So it comes from one small weekly read of
  ``kb_category`` (staged by :mod:`app.services.sync.feeds` into ``servicenow_feed_rows``), in
  which a category directly under a *top-level* category (one whose parent is a knowledge base)
  is a service and its parent's label is its team. The parent's label is found in the same
  table, so the read needs no dot-walk.

This step turns both into the rows the knowledge graph, the search and the assistant already
read (``cmdb_ci_service``), with **no request to ServiceNow** - it reads PostgreSQL and writes
PostgreSQL.

**What it writes.** For each service a record names: a row under the record's identity (so every
page that looks a service up by the record's ``business_service`` finds it) with its name and,
when a category of the same name sits under a team, that team. For each service category no
record names yet: a row too, under the category's identity, so a service nobody has opened a
ticket on can still be asked about; when a record later names it, the row is moved to the
record's identity (or, if something already hangs on the old one, left and the record's gets its
own row). A row the old catalogue left stays; its team is only ever *set* from a category, never
emptied.

**What it never does.** It does not overwrite a name with an empty one, does not touch a service
no record and no category mentions, and does not delete. Names are matched without case or extra
spaces."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, datetime

from sqlalchemy import select, text
from sqlalchemy.exc import DBAPIError
from sqlalchemy.orm import Session, sessionmaker

from app.core.logging import get_logger
from app.models.servicenow import CmdbCiService
from app.models.servicenow_feed import ServiceNowFeedRow
from app.services.record_facts.results import StepResult

logger = get_logger(__name__)

STEP = "service_names"

#: The staged table the categories are read into.
CATEGORY_TABLE = "kb_category"
#: The kind of parent a top-level category (a team) has.
KNOWLEDGE_BASE = "kb_knowledge_base"

#: The record tables whose rows carry ``business_service_ref``.
RECORD_TABLES = ("incident", "problem", "sc_req_item")

_ID = "^[0-9a-f]{32}$"

#: Every service a record names, with its name from the newest record that carries it.
_NAMED = (
    "WITH named AS ("
    + " UNION ALL ".join(
        f"SELECT attributes -> 'business_service_ref' ->> 'value' AS service_id,"
        f" attributes -> 'business_service_ref' ->> 'label' AS label, sys_updated_on FROM {table}"
        for table in RECORD_TABLES
    )
    + ") SELECT DISTINCT ON (service_id) service_id, left(btrim(label), 4000) AS label,"
    f" sys_updated_on FROM named WHERE service_id ~ '{_ID}' AND btrim(coalesce(label, '')) <> ''"
    " ORDER BY service_id, sys_updated_on DESC"
)


def normal(name: str | None) -> str:
    """A name as it is compared: no case, one space between words."""
    return " ".join((name or "").casefold().split())


@dataclass(frozen=True)
class Category:
    sys_id: str
    label: str
    parent_id: str | None
    parent_table: str | None
    updated: datetime | None


def _payload_text(payload: dict[str, object], key: str) -> str | None:
    value = payload.get(key)
    return value.strip() if isinstance(value, str) and value.strip() else None


def categories(session: Session) -> list[Category]:
    """The active categories the weekly read staged."""
    found: list[Category] = []
    for row in session.execute(
        select(ServiceNowFeedRow).where(ServiceNowFeedRow.source_table == CATEGORY_TABLE)
    ).scalars():
        payload = row.payload or {}
        label = _payload_text(payload, "label")
        if label is None or (_payload_text(payload, "active") or "true").lower() == "false":
            continue
        found.append(
            Category(
                sys_id=row.sys_id,
                label=label,
                parent_id=_payload_text(payload, "parent_id"),
                parent_table=_payload_text(payload, "parent_table"),
                updated=row.sys_updated_on,
            )
        )
    return found


def services_of(found: list[Category]) -> dict[str, tuple[Category, str]]:
    """Each service category, by its normal name, with the team it sits under.

    A team is a top-level category (its parent is a knowledge base); a service is a category whose
    parent is a team. Two categories of one name under different teams: the newer one is taken.
    """
    teams = {c.sys_id: c for c in found if c.parent_table == KNOWLEDGE_BASE}
    services: dict[str, tuple[Category, str]] = {}
    for category in found:
        team = teams.get(category.parent_id or "")
        if team is None or category.parent_table == KNOWLEDGE_BASE:
            continue
        key = normal(category.label)
        known = services.get(key)
        stamp = category.updated or datetime.min.replace(tzinfo=UTC)
        if known is None or stamp > (known[0].updated or datetime.min.replace(tzinfo=UTC)):
            services[key] = (category, team.label)
    return services


class ServiceNamesService:
    """Fills ``cmdb_ci_service`` from the records and the categories. Local only: no request."""

    def __init__(self, session_factory: sessionmaker[Session]) -> None:
        self._session_factory = session_factory

    def run(self) -> StepResult:
        new = teamed = moved = 0
        with self._session_factory() as session, session.begin():
            by_category = services_of(categories(session))
            named = session.execute(text(_NAMED)).all()
            rows = {row.sys_id: row for row in session.execute(select(CmdbCiService)).scalars()}
            by_name: dict[str, list[CmdbCiService]] = {}
            for row in rows.values():
                by_name.setdefault(normal(row.name), []).append(row)
            category_ids = {category.sys_id for category, _ in by_category.values()}
            now = datetime.now(UTC)

            # 1. the services the records name
            for record in named:
                key = normal(record.label)
                category, team = by_category.get(key, (None, None))
                row = rows.get(record.service_id)
                if row is None:
                    twins = [r for r in by_name.get(key, []) if r.sys_id in category_ids]
                    row = self._rekey(session, twins[0], record.service_id) if twins else None
                    if row is not None:
                        rows[record.service_id] = row
                        by_name[key] = [row if r is twins[0] else r for r in by_name[key]]
                        moved += 1
                    else:
                        row = CmdbCiService(
                            sys_id=record.service_id,
                            sys_updated_on=record.sys_updated_on or now,
                            name=record.label,
                        )
                        session.add(row)
                        rows[record.service_id] = row
                        by_name.setdefault(key, []).append(row)
                        new += 1
                if not (row.name or "").strip():
                    row.name = record.label
                if team and row.assignment_group != team:
                    row.assignment_group = team
                    teamed += 1

            # 2. every service category: its team on each row of that name, a row where none is
            for key, (category, team) in by_category.items():
                same = by_name.get(key, [])
                for row in same:
                    if row.assignment_group != team:
                        row.assignment_group = team
                        teamed += 1
                if not same:
                    row = CmdbCiService(
                        sys_id=category.sys_id,
                        sys_updated_on=category.updated or now,
                        name=category.label,
                        assignment_group=team,
                    )
                    session.add(row)
                    by_name[key] = [row]
                    new += 1
        if new or teamed or moved:
            logger.info(
                "service_names_refreshed",
                extra={
                    "component": "record_facts",
                    "services_new": new,
                    "teams_set": teamed,
                    "services_moved": moved,
                },
            )
        return StepResult(
            step=STEP,
            considered=len(named) + len(by_category),
            written=new + teamed + moved,
            detail={"new": new, "teams_set": teamed, "moved": moved},
        )

    @staticmethod
    def _rekey(session: Session, row: CmdbCiService, new_id: str) -> CmdbCiService | None:
        """Move a category-born row to the record's identity; None when something hangs on it."""
        old_id = row.sys_id
        try:
            with session.begin_nested():
                session.execute(
                    text("UPDATE cmdb_ci_service SET sys_id = :new WHERE sys_id = :old"),
                    {"new": new_id, "old": old_id},
                )
        except DBAPIError:
            return None
        session.expunge(row)
        return session.get(CmdbCiService, new_id)


__all__ = [
    "CATEGORY_TABLE",
    "STEP",
    "Category",
    "ServiceNamesService",
    "categories",
    "normal",
    "services_of",
]
