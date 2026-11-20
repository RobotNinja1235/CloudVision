"""The tables of CloudVision's own database, and how many rows each holds.

One of the three lists of the "requests to ServiceNow" window (the owner, 2026-11-10): beside what
is asked of the instance, what the database holds because of it. Names and counts only - no column,
no row - so the list answers "how big is what I have" and nothing else, and reveals nothing a
table holds.

**Exact where it can be, an estimate where it cannot.** Each count is ``count(*)`` of the table, in
a savepoint with a statement timeout: a table so large that counting it takes longer than that
reports the planner's own estimate (``approximate``) instead of holding the window up, and one that
cannot be counted at all (a permission, a table dropped meanwhile) is listed with no count rather
than failing the list.

Read-only, and local: it asks the database it belongs to and nothing else.
"""

from __future__ import annotations

from dataclasses import dataclass

from sqlalchemy import text
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from app.core.logging import get_logger

logger = get_logger(__name__)

#: How long one table may take to count before its estimate is reported instead.
COUNT_TIMEOUT_MS = 4_000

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


def _quote(name: str) -> str:
    return '"' + name.replace('"', '""') + '"'


def read(session: Session, *, timeout_ms: int = COUNT_TIMEOUT_MS) -> DatabaseTables:
    """Every table of the current schema, with its row count."""
    database = session.execute(text("SELECT current_database()")).scalar_one()
    listed = session.execute(_LIST).all()
    tables: list[DatabaseTable] = []
    for name, estimate in listed:
        try:
            with session.begin_nested():
                session.execute(text(f"SET LOCAL statement_timeout = {int(timeout_ms)}"))
                rows = session.execute(text(f"SELECT count(*) FROM {_quote(name)}")).scalar_one()  # noqa: S608
            tables.append(DatabaseTable(name=name, rows=int(rows)))
        except SQLAlchemyError as exc:
            # The savepoint rolled back: the statement timeout (or the failure) did not outlive it.
            timed_out = "statement timeout" in str(exc).lower() or "canceling statement" in str(exc)
            tables.append(
                DatabaseTable(
                    name=name,
                    rows=int(estimate) if timed_out else None,
                    approximate=timed_out,
                )
            )
            if not timed_out:
                logger.warning(
                    "database_table_not_counted",
                    extra={"component": "database_tables", "table": name},
                )
    return DatabaseTables(database=str(database), tables=tuple(tables))


__all__ = ["COUNT_TIMEOUT_MS", "DatabaseTable", "DatabaseTables", "read"]
