"""Shared pytest fixtures.

Unit tests never touch a real database: the engine is created lazily, so a
syntactically valid DSN is enough to import and exercise the application.

They also never read the developer's `.env`. `Settings` loads one by design -
that is how the application is configured - but a test that inherits it asserts
against whatever the person running it happens to have configured locally. The
suite passed for a long time only because nobody's `.env` held any AI
configuration; the day one did, twenty-one tests failed on values they had
never set and could not see.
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
# The scheduler tests run interval jobs with nobody looking; the browser gate has its own tests.
os.environ.setdefault("SERVICENOW_SYNC_REQUIRES_BROWSER", "false")
# The product writes the time of every address in Israel's clock (a `gs.dateGenerate` expression);
# most of the suite asserts the plain-text form that the zone UTC sends, so it runs on that,
# whatever the shell or a `.env` says. The tests of the Israel form set the zone themselves.
os.environ["SERVICENOW_QUERY_LITERAL_ZONE"] = "UTC"

from fastapi import FastAPI  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402

from app.api.deps import get_database_status  # noqa: E402
from app.core.config import Settings, get_settings, reset_settings_cache  # noqa: E402
from app.db.health import DatabaseStatus  # noqa: E402
from app.main import create_app  # noqa: E402
from app.services.servicenow import access  # noqa: E402


def pytest_configure() -> None:
    """Cut the `.env` files out of `Settings` for the whole session.

    Done once, at configure time, rather than per test: `model_config` is class
    state, and a fixture that restored it between tests would leave a window
    where an import-time `Settings()` saw the real files.

    OS environment variables still apply - that is how the integration DSN
    arrives - so this removes exactly one source of hidden input: the file on
    this machine.
    """
    Settings.model_config["env_file"] = ()


#: Every request URL the code under test handed to the transport in this session (they all passed
#: ``request_rules.require_valid``, or the test that sent them failed). Written out at the end as
#: the inventory of request templates the suite actually exercises.
SEEN_REQUESTS: list[str] = []


@pytest.fixture(scope="session", autouse=True)
def _record_requests_that_reach_the_transport() -> Iterator[None]:
    from app.services.servicenow import request_rules

    original = request_rules.require_valid

    def recording(url: str) -> None:
        original(url)
        SEEN_REQUESTS.append(str(url))

    request_rules.require_valid = recording  # type: ignore[assignment]
    yield
    request_rules.require_valid = original  # type: ignore[assignment]
    if SEEN_REQUESTS:
        from tests.request_inventory import write_inventory

        write_inventory(SEEN_REQUESTS)


@pytest.fixture(autouse=True)
def _clear_settings_cache() -> Iterator[None]:
    reset_settings_cache()
    yield
    reset_settings_cache()


@pytest.fixture(autouse=True)
def _servicenow_manual_context() -> Iterator[None]:
    """Run every test as an operator's manual command, the one authorized context a test can be.

    ServiceNow access is default-deny (``app.services.servicenow.access``): a request leaves
    only from code that entered a synchronisation context. Tests that exercise a client
    against a fake transport are not the thing under test there, so they enter ``manual``,
    exactly as a command-line tool does. The boundary's own tests override this fixture to
    run with no context, and the HTTP layer clears it for every request a ``TestClient``
    makes - so API tests still prove that serving a page reaches nothing.
    """
    with access.synchronization(access.CONTEXT_MANUAL):
        yield


@pytest.fixture
def variables_plan_on() -> Iterator[None]:
    """Switch the request-variables plan (``sc_item_option_mtom``) on for a test.

    The registry has it off since 2026-11-07 (the variables are asked for by name in the request's
    own read); its code stays, and the tests that pin the plan itself run with it on, exactly as the
    people plan's do.
    """
    import dataclasses

    from app.services.servicenow.registry import get_registry, use_registry

    source = dataclasses.replace(get_registry().source("request_variables"), enabled=True)
    with use_registry(request_variables=source):
        yield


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
