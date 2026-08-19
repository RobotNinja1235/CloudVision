"""Fixtures for database integration tests.

Integration tests are opt-in: they run only when TEST_DATABASE_URL points at a
disposable PostgreSQL instance. Unit tests must stay runnable with no database
available at all.

Run them with:

    TEST_DATABASE_URL=postgresql+psycopg://cloudvision:...@localhost:5432/cloudvision_test \
        pytest -m integration
"""

from __future__ import annotations

import os
from collections.abc import Iterator

import pytest
from sqlalchemy import Engine, create_engine
from sqlalchemy.orm import Session


def _test_database_url() -> str | None:
    return os.environ.get("TEST_DATABASE_URL") or None


@pytest.fixture(scope="session")
def integration_engine() -> Iterator[Engine]:
    url = _test_database_url()
    if not url:
        pytest.skip("TEST_DATABASE_URL is not set; skipping database integration test")

    engine = create_engine(url, pool_pre_ping=True, future=True)
    try:
        yield engine
    finally:
        engine.dispose()


@pytest.fixture
def db_session(integration_engine: Engine) -> Iterator[Session]:
    """A session whose transaction is always rolled back."""
    connection = integration_engine.connect()
    transaction = connection.begin()
    session = Session(bind=connection, expire_on_commit=False)
    try:
        yield session
    finally:
        session.close()
        transaction.rollback()
        connection.close()
