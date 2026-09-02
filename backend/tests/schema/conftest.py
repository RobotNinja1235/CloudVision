"""Fixtures for Phase 03 schema tests.

These run against real PostgreSQL. SQLite cannot stand in: the schema depends
on JSONB, INTERVAL, partial indexes and ``NULLS NOT DISTINCT``, and a passing
SQLite test would prove nothing about the constraints that matter.

Every test runs inside a transaction that is rolled back, so the suite never
leaves rows behind and test order cannot matter.
"""

from __future__ import annotations

import json
import os
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
from sqlalchemy import Engine, create_engine, text
from sqlalchemy.orm import Session

from tests.database_safety import assert_dedicated_test_database

FIXTURES = Path(__file__).resolve().parents[1] / "fixtures"
DISCOVERY_FIXTURE = FIXTURES / "servicenow_discovery.json"

pytestmark = pytest.mark.integration


@pytest.fixture(scope="session")
def discovery() -> dict[str, Any]:
    """The sanitised Phase 02 discovery artifact.

    Schema tests assert against this rather than the live artifact so they
    stay deterministic and need no ServiceNow credentials.
    """
    return json.loads(DISCOVERY_FIXTURE.read_text(encoding="utf-8"))


@pytest.fixture(scope="session")
def schema_engine() -> Iterator[Engine]:
    url = os.environ.get("TEST_DATABASE_URL")
    if not url:
        pytest.skip("TEST_DATABASE_URL is not set; skipping schema integration tests")

    # Before the engine exists, let alone a destructive fixture. Every schema
    # test reaches its database through this one, so this is the single place
    # the whole suite can be gated - and a failure here is louder than a skip
    # on purpose: a misconfigured target is a mistake to fix, not a capability
    # this environment happens to lack.
    assert_dedicated_test_database(url, what="schema integration tests")

    engine = create_engine(url, pool_pre_ping=True, future=True)
    with engine.connect() as connection:
        migrated = connection.execute(
            text("SELECT to_regclass('public.alembic_version') IS NOT NULL")
        ).scalar_one()
        applied = (
            connection.execute(text("SELECT version_num FROM alembic_version")).scalar_one_or_none()
            if migrated
            else None
        )
    if applied is None:
        engine.dispose()
        pytest.skip(
            "Test database has no migrations applied. Run: "
            "DATABASE_URL=<test db> alembic upgrade head"
        )
    try:
        yield engine
    finally:
        engine.dispose()


@pytest.fixture
def db(schema_engine: Engine) -> Iterator[Session]:
    """A session whose work is always rolled back."""
    connection = schema_engine.connect()
    transaction = connection.begin()
    session = Session(bind=connection, expire_on_commit=False)
    try:
        yield session
    finally:
        # A test that deliberately triggers an IntegrityError leaves the
        # transaction aborted; roll the session back first so the outer
        # rollback does not warn about an already-deassociated transaction.
        session.rollback()
        session.close()
        if transaction.is_active:
            transaction.rollback()
        connection.close()
