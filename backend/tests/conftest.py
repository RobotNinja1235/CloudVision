"""Shared pytest fixtures.

Unit tests never touch a real database: the engine is created lazily, so a
syntactically valid DSN is enough to import and exercise the application.
"""

from __future__ import annotations

import os
from collections.abc import Iterator

import pytest

# Must be set before `app.core.config` is imported anywhere.
os.environ.setdefault(
    "DATABASE_URL",
    "postgresql+psycopg://fake-user:not-a-real-password@127.0.0.1:5432/cloudvision_unit_tests",
)
os.environ.setdefault("APP_ENV", "test")
os.environ.setdefault("FRONTEND_ORIGIN", "http://localhost:5173")

from fastapi import FastAPI  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402

from app.api.deps import get_database_status  # noqa: E402
from app.core.config import Settings, get_settings, reset_settings_cache  # noqa: E402
from app.db.health import DatabaseStatus  # noqa: E402
from app.main import create_app  # noqa: E402


@pytest.fixture(autouse=True)
def _clear_settings_cache() -> Iterator[None]:
    reset_settings_cache()
    yield
    reset_settings_cache()


@pytest.fixture
def settings() -> Settings:
    return get_settings()


@pytest.fixture
def app(settings: Settings) -> FastAPI:
    return create_app(settings)


def _client_with_database_status(app: FastAPI, status: DatabaseStatus) -> TestClient:
    app.dependency_overrides[get_database_status] = lambda: status
    return TestClient(app, raise_server_exceptions=False)


@pytest.fixture
def healthy_client(app: FastAPI) -> Iterator[TestClient]:
    with _client_with_database_status(app, "ok") as client:
        yield client
    app.dependency_overrides.clear()


@pytest.fixture
def degraded_client(app: FastAPI) -> Iterator[TestClient]:
    with _client_with_database_status(app, "unavailable") as client:
        yield client
    app.dependency_overrides.clear()
