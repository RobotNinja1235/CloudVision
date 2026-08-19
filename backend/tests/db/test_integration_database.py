"""Opt-in checks against a real PostgreSQL instance.

Skipped unless TEST_DATABASE_URL is set. They establish the pattern later
phases use for schema and constraint tests.
"""

from __future__ import annotations

import pytest
from sqlalchemy import text
from sqlalchemy.orm import Session

from app.db.health import check_database_connection

pytestmark = pytest.mark.integration


def test_select_one_succeeds_against_a_live_database(db_session: Session) -> None:
    assert check_database_connection(db_session) == "ok"


def test_pgvector_extension_is_available(db_session: Session) -> None:
    available = db_session.execute(
        text("SELECT 1 FROM pg_available_extensions WHERE name = 'vector'")
    ).scalar_one_or_none()

    assert available == 1, "the PostgreSQL image must provide the pgvector extension"
