"""Independent expectations: numbers and names read straight from PostgreSQL.

The assistant's counts come from its planner and its structured executor. A test
that asked the assistant for the expected count would be checking the assistant
against itself, so each numeric case carries one hand-written ``SELECT`` that
answers the same question without any of that machinery. The two are allowed to
disagree - that is the finding.

Read-only by construction: one statement, ``SELECT`` only, executed inside a
``READ ONLY`` transaction that is rolled back, so no oracle can change the data
it measures even if a case file were edited carelessly.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from zoneinfo import ZoneInfo

from sqlalchemy import text
from sqlalchemy.orm import Session, sessionmaker

_FORBIDDEN = re.compile(
    r"\b(?:insert|update|delete|drop|alter|create|grant|revoke|truncate|copy|call|do)\b",
    re.IGNORECASE,
)
_PLACEHOLDER = re.compile(r"\{([a-z0-9_]+)\}")


class OracleError(ValueError):
    pass


def _months_back(moment: datetime, months: int) -> datetime:
    year = moment.year
    month = moment.month - months
    while month <= 0:
        month += 12
        year -= 1
    day = min(moment.day, 28)
    return moment.replace(year=year, month=month, day=day)


@dataclass(frozen=True)
class OracleClock:
    """The moment a run happened, in the vocabulary the SQL placeholders use."""

    now: datetime
    timezone: str = "Asia/Jerusalem"

    def placeholders(self) -> dict[str, str]:
        zone = ZoneInfo(self.timezone)
        local = self.now.astimezone(zone)
        week_start = (local - timedelta(days=(local.weekday() + 1) % 7)).replace(
            hour=0, minute=0, second=0, microsecond=0
        )
        this_month = local.replace(day=1, hour=0, minute=0, second=0, microsecond=0)
        previous_month = _months_back(this_month, 1)

        def stamp(moment: datetime) -> str:
            return f"TIMESTAMPTZ '{moment.astimezone(UTC).isoformat()}'"

        def local_stamp(moment: datetime) -> str:
            return f"TIMESTAMP '{moment.replace(tzinfo=None).isoformat(sep=' ')}'"

        return {
            "now": stamp(self.now),
            "d7": stamp(self.now - timedelta(days=7)),
            "d30": stamp(self.now - timedelta(days=30)),
            "d90": stamp(self.now - timedelta(days=90)),
            "m3": stamp(_months_back(local, 3)),
            "d_plus7": stamp(self.now + timedelta(days=7)),
            "week_start": stamp(week_start),
            "this_month_start_il": local_stamp(this_month),
            "prev_month_start_il": local_stamp(previous_month),
        }


def render(sql: str, clock: OracleClock) -> str:
    """The statement with its ``{placeholders}`` filled in, after it has been vetted."""
    statement = sql.strip().rstrip(";").strip()
    if not statement.lower().startswith("select"):
        raise OracleError("an oracle is a single SELECT")
    if ";" in statement or _FORBIDDEN.search(re.sub(r"'[^']*'", "''", statement)):
        raise OracleError("an oracle may not contain more than one statement or any write")
    values = clock.placeholders()

    def fill(match: re.Match[str]) -> str:
        name = match.group(1)
        if name not in values:
            raise OracleError(f"unknown oracle placeholder {{{name}}}")
        return values[name]

    return _PLACEHOLDER.sub(fill, statement)


def run(session_factory: sessionmaker[Session], sql: str, clock: OracleClock) -> list[tuple]:
    """Rows of one vetted oracle statement, in a read-only transaction."""
    statement = render(sql, clock)
    with session_factory() as session:
        session.execute(text("SET TRANSACTION READ ONLY"))
        rows = [tuple(row) for row in session.execute(text(statement)).all()]
        session.rollback()
    return rows


__all__ = ["OracleClock", "OracleError", "render", "run"]
