"""Database connectivity helper, exercised without a live PostgreSQL."""

from __future__ import annotations

from typing import Any

from sqlalchemy.exc import OperationalError

from app.db.health import check_database_connection


class _StubSession:
    """Minimal stand-in for ``sqlalchemy.orm.Session``."""

    def __init__(self, error: Exception | None = None) -> None:
        self.error = error
        self.executed: list[Any] = []

    def execute(self, statement: Any) -> Any:
        self.executed.append(statement)
        if self.error is not None:
            raise self.error
        return object()


def test_reachable_database_reports_ok() -> None:
    session = _StubSession()

    assert check_database_connection(session) == "ok"  # type: ignore[arg-type]
    assert str(session.executed[0]) == "SELECT 1"


def test_driver_failure_is_reduced_to_unavailable() -> None:
    error = OperationalError(
        "SELECT 1",
        {},
        Exception("connection to server at db.internal:5432 failed"),
    )
    session = _StubSession(error=error)

    assert check_database_connection(session) == "unavailable"  # type: ignore[arg-type]


def test_driver_failure_is_logged_without_being_raised(caplog: Any) -> None:
    error = OperationalError("SELECT 1", {}, Exception("boom"))
    session = _StubSession(error=error)

    with caplog.at_level("WARNING", logger="app.db.health"):
        assert check_database_connection(session) == "unavailable"  # type: ignore[arg-type]

    assert "database_health_check_failed" in caplog.text
