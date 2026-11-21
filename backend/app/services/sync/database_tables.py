"""The tables of CloudVision's own database: how many rows each holds and how much room it takes.

Two readings of the same database, both for the window beside the sources (the owner, 2026-11-10
and 2026-11-21): the short one - names and row counts - that the first version of the window drew,
and the longer one, ``overview``, that the "Postgres DB" category draws: the server (its version,
its size, its extensions, its connections) and, for every table, its rows, what its rows, its
indexes and its large values weigh, how many columns and indexes it has, and when it was last
vacuumed and analysed.

No column name, no value, no row: the readings answer "how big is what I have, and is it looked
after" and reveal nothing a table holds.

**Exact where it can be, an estimate where it cannot.** Each count is ``count(*)`` of the table, in
a savepoint with a statement timeout: a table so large that counting it takes longer than that
reports the planner's own estimate (``approximate``) instead of holding the window up, and one that
cannot be counted at all (a permission, a table dropped meanwhile) is listed with no count rather
than failing the list. The sizes come from the catalogue and cost nothing.

Read-only, and local: it asks the database it belongs to and nothing else.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime

from sqlalchemy import text
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from app.core.logging import get_logger

logger = get_logger(__name__)

#: How long one table may take to count before its estimate is reported instead.
COUNT_TIMEOUT_MS = 4_000

#: The family of a table that no rule below names.
FAMILY_OTHER = "other"

#: What each table is *for*, by its name: the keys the window groups by (it owns the words). Exact
#: names first, then prefixes; the first family that names a table wins, so the order is the meaning
#: (``incident`` is a mirror of the instance, ``incident_sla_checks`` CloudVision derived).
FAMILY_RULES: tuple[tuple[str, tuple[str, ...], tuple[str, ...]], ...] = (
    (
        "servicenow_mirror",
        (
            "incident",
            "problem",
            "sc_req_item",
            "change_request",
            "change_state_history",
            "change_type_values",
            "cmdb_ci_service",
            "sys_user_group",
        ),
        ("servicenow_users",),
    ),
    ("activity", (), ("activity_",)),
    (
        "derived",
        ("sla_definitions", "request_variables", "request_item_variables"),
        (
            "record_",
            "classification_",
            "change_classifications",
            "changeforge_",
            "incident_first_",
            "incident_sla",
        ),
    ),
    ("servicenow_sync", ("sync_runs", "sync_state"), ("servicenow_", "source_")),
    ("search_ai", ("company_search_revisions",), ("search_", "ai_", "knowledge_", "cloud_service")),
    ("whatsapp", ("message_record_links",), ("whatsapp_", "conversation_")),
    ("dci", (), ("dci_", "grafana_")),
    (
        "organization",
        ("teams", "team_memberships", "people", "customers"),
        ("org_", "customer_"),
    ),
    ("system", ("alembic_version", "client_presence"), ()),
)


def family_of(name: str) -> str:
    """The family a table belongs to, by its name; ``other`` for one no rule names."""
    for family, exact, prefixes in FAMILY_RULES:
        if name in exact or any(name.startswith(prefix) for prefix in prefixes):
            return family
    return FAMILY_OTHER


_LIST = text(
    """
    SELECT c.relname AS name, GREATEST(c.reltuples, 0)::bigint AS estimate
    FROM pg_class c
    JOIN pg_namespace n ON n.oid = c.relnamespace
    WHERE n.nspname = current_schema()
      AND c.relkind IN ('r', 'p')
      AND NOT c.relispartition
    ORDER BY c.relname
    """
)

_DETAIL = text(
    """
    SELECT
      c.relname AS name,
      pg_relation_size(c.oid)::bigint AS heap_bytes,
      COALESCE(pg_total_relation_size(NULLIF(c.reltoastrelid, 0)), 0)::bigint AS toast_bytes,
      pg_indexes_size(c.oid)::bigint AS index_bytes,
      pg_total_relation_size(c.oid)::bigint AS total_bytes,
      (SELECT count(*) FROM pg_attribute a
        WHERE a.attrelid = c.oid AND a.attnum > 0 AND NOT a.attisdropped)::int AS columns,
      (SELECT count(*) FROM pg_index i WHERE i.indrelid = c.oid)::int AS indexes,
      s.n_dead_tup::bigint AS dead_rows,
      GREATEST(s.last_vacuum, s.last_autovacuum) AS last_vacuum,
      GREATEST(s.last_analyze, s.last_autoanalyze) AS last_analyze,
      obj_description(c.oid, 'pg_class') AS comment
    FROM pg_class c
    JOIN pg_namespace n ON n.oid = c.relnamespace
    LEFT JOIN pg_stat_user_tables s ON s.relid = c.oid
    WHERE n.nspname = current_schema()
      AND c.relkind IN ('r', 'p')
      AND NOT c.relispartition
    """
)


@dataclass(frozen=True)
class DatabaseTable:
    name: str
    #: How many rows the table holds; None when it could not be counted at all.
    rows: int | None
    #: The count is the planner's estimate: the exact one took longer than the timeout.
    approximate: bool = False


@dataclass(frozen=True)
class DatabaseTables:
    database: str
    tables: tuple[DatabaseTable, ...]

    @property
    def total_rows(self) -> int:
        return sum(item.rows or 0 for item in self.tables)


@dataclass(frozen=True)
class TableDetail:
    """One table: how many rows, how much room, and how it is looked after."""

    name: str
    family: str
    rows: int | None
    approximate: bool
    #: The rows themselves (without the large values kept beside them, or the indexes).
    heap_bytes: int
    #: The large values (long text, JSON) PostgreSQL keeps in a table of their own.
    toast_bytes: int
    index_bytes: int
    #: Everything the table takes: rows, large values and indexes.
    total_bytes: int
    columns: int
    indexes: int
    #: Rows deleted or replaced and not yet reclaimed; None when the statistics hold none.
    dead_rows: int | None
    last_vacuum: datetime | None
    last_analyze: datetime | None
    #: The table's own ``COMMENT``, when somebody wrote one.
    comment: str | None


@dataclass(frozen=True)
class Extension:
    name: str
    version: str


@dataclass(frozen=True)
class DatabaseOverview:
    """The server, and every table of the database with its sizes."""

    database: str
    schema: str
    server_version: str
    started_at: datetime | None
    size_bytes: int
    connections: int
    max_connections: int | None
    extensions: tuple[Extension, ...]
    #: The newest migration the database is at, or None when there is no such record.
    migration: str | None
    tables: tuple[TableDetail, ...]

    @property
    def total_rows(self) -> int:
        return sum(item.rows or 0 for item in self.tables)

    @property
    def table_bytes(self) -> int:
        return sum(item.total_bytes for item in self.tables)

    @property
    def index_bytes(self) -> int:
        return sum(item.index_bytes for item in self.tables)


def _quote(name: str) -> str:
    return '"' + name.replace('"', '""') + '"'


def _count(session: Session, name: str, estimate: int, timeout_ms: int) -> DatabaseTable:
    """One table's row count: exact in a savepoint with a timeout, else the planner's estimate."""
    try:
        with session.begin_nested():
            session.execute(text(f"SET LOCAL statement_timeout = {int(timeout_ms)}"))
            rows = session.execute(text(f"SELECT count(*) FROM {_quote(name)}")).scalar_one()  # noqa: S608
        return DatabaseTable(name=name, rows=int(rows))
    except SQLAlchemyError as exc:
        # The savepoint rolled back: the statement timeout (or the failure) did not outlive it.
        timed_out = "statement timeout" in str(exc).lower() or "canceling statement" in str(exc)
        if not timed_out:
            logger.warning(
                "database_table_not_counted",
                extra={"component": "database_tables", "table": name},
            )
        return DatabaseTable(
            name=name, rows=int(estimate) if timed_out else None, approximate=timed_out
        )


def read(session: Session, *, timeout_ms: int = COUNT_TIMEOUT_MS) -> DatabaseTables:
    """Every table of the current schema, with its row count."""
    database = session.execute(text("SELECT current_database()")).scalar_one()
    listed = session.execute(_LIST).all()
    tables = [_count(session, str(name), int(estimate), timeout_ms) for name, estimate in listed]
    return DatabaseTables(database=str(database), tables=tuple(tables))


def _scalar(session: Session, statement: str) -> object | None:
    """A catalogue value, or None when this role may not ask (a nicety, not the list)."""
    try:
        with session.begin_nested():
            return session.execute(text(statement)).scalar_one_or_none()
    except SQLAlchemyError:
        return None


def overview(session: Session, *, timeout_ms: int = COUNT_TIMEOUT_MS) -> DatabaseOverview:
    """The server and the tables, with their rows and their sizes."""
    counted = {item.name: item for item in read(session, timeout_ms=timeout_ms).tables}
    details = {str(row.name): row for row in session.execute(_DETAIL).all()}

    tables: list[TableDetail] = []
    for name in sorted(counted):
        row = details.get(name)
        count = counted[name]
        tables.append(
            TableDetail(
                name=name,
                family=family_of(name),
                rows=count.rows,
                approximate=count.approximate,
                heap_bytes=int(row.heap_bytes) if row else 0,
                toast_bytes=int(row.toast_bytes) if row else 0,
                index_bytes=int(row.index_bytes) if row else 0,
                total_bytes=int(row.total_bytes) if row else 0,
                columns=int(row.columns) if row else 0,
                indexes=int(row.indexes) if row else 0,
                dead_rows=int(row.dead_rows) if row and row.dead_rows is not None else None,
                last_vacuum=row.last_vacuum if row else None,
                last_analyze=row.last_analyze if row else None,
                comment=(str(row.comment).strip() or None) if row and row.comment else None,
            )
        )

    database = str(session.execute(text("SELECT current_database()")).scalar_one())
    schema = str(session.execute(text("SELECT current_schema()")).scalar_one())
    version = _scalar(session, "SHOW server_version")
    started = _scalar(session, "SELECT pg_postmaster_start_time()")
    size = _scalar(session, "SELECT pg_database_size(current_database())")
    connections = _scalar(
        session, "SELECT count(*) FROM pg_stat_activity WHERE datname = current_database()"
    )
    max_connections = _scalar(session, "SHOW max_connections")
    migration = _scalar(session, "SELECT max(version_num) FROM alembic_version")
    try:
        extensions = tuple(
            Extension(name=str(name), version=str(found))
            for name, found in session.execute(
                text("SELECT extname, extversion FROM pg_extension ORDER BY extname")
            ).all()
        )
    except SQLAlchemyError:
        extensions = ()

    return DatabaseOverview(
        database=database,
        schema=schema,
        server_version=str(version) if version is not None else "",
        started_at=started if isinstance(started, datetime) else None,
        size_bytes=int(size) if isinstance(size, int) else 0,
        connections=int(connections) if isinstance(connections, int) else 0,
        max_connections=int(str(max_connections)) if max_connections is not None else None,
        extensions=extensions,
        migration=str(migration) if migration is not None else None,
        tables=tuple(tables),
    )


__all__ = [
    "COUNT_TIMEOUT_MS",
    "FAMILY_OTHER",
    "FAMILY_RULES",
    "DatabaseOverview",
    "DatabaseTable",
    "DatabaseTables",
    "Extension",
    "TableDetail",
    "family_of",
    "overview",
    "read",
]
