"""Engine and session management.

The engine is created lazily so that importing the application (for example in
unit tests) never requires a reachable database.
"""

from __future__ import annotations

from collections.abc import Callable, Iterator
from functools import lru_cache

from sqlalchemy import Engine, create_engine
from sqlalchemy.orm import Session, sessionmaker

from app.core.config import Settings, get_settings


def engine_options(settings: Settings) -> dict[str, object]:
    """Keyword arguments used to build the engine.

    Separated from :func:`create_database_engine` so the connection policy can
    be asserted in tests without opening a connection.
    """
    return {
        "pool_pre_ping": True,
        # Room for the threads FastAPI runs a synchronous endpoint on (the default 5 + 10 left a
        # busy page waiting ten seconds for a connection): a closed network, one database beside it.
        "pool_size": 20,
        "max_overflow": 20,
        "pool_recycle": 1800,
        "pool_timeout": settings.database_pool_timeout_seconds,
        "echo": settings.database_echo,
        "future": True,
        # libpq parameter: caps how long a single connection attempt may take.
        "connect_args": {"connect_timeout": settings.database_connect_timeout_seconds},
    }


def create_database_engine(settings: Settings) -> Engine:
    """Build a SQLAlchemy engine for the configured database.

    ``pool_pre_ping`` keeps long-lived local deployments resilient to
    connections dropped by the database or an intermediate network device.

    Both the libpq connect timeout and the pool checkout timeout are bounded:
    a stopped or unreachable PostgreSQL must surface as a fast, explicit
    failure - the health endpoint reports 503 - rather than hanging a request
    until the operating system gives up on the TCP connection.
    """
    return create_engine(settings.database_url.get_secret_value(), **engine_options(settings))


@lru_cache
def get_engine() -> Engine:
    """Return the process-wide engine, creating it on first use."""
    return create_database_engine(get_settings())


@lru_cache
def get_session_factory() -> sessionmaker[Session]:
    """Return the process-wide session factory."""
    return sessionmaker(
        bind=get_engine(),
        autoflush=False,
        autocommit=False,
        expire_on_commit=False,
        class_=Session,
    )


def get_db() -> Iterator[Session]:
    """FastAPI dependency yielding a session with explicit transaction bounds.

    The caller owns the transaction: nothing is committed implicitly, and any
    in-flight transaction is rolled back if the request fails.
    """
    session = get_session_factory()()
    try:
        yield session
    except Exception:
        session.rollback()
        raise
    finally:
        session.close()


#: One snapshot for the whole transaction, and no writes.
SNAPSHOT_OPTIONS: dict[str, object] = {
    "isolation_level": "REPEATABLE READ",
    "postgresql_readonly": True,
}


def open_snapshot_session(factory: Callable[[], Session]) -> Session:
    """A read-only session that sees **one** database snapshot.

    For responses assembled from several SELECTs that must describe the same
    moment. Under PostgreSQL's default READ COMMITTED every statement takes a
    fresh snapshot, so a writer committing between two of them - even a writer
    whose own transaction is perfectly atomic - leaves the response half before
    and half after. REPEATABLE READ takes the snapshot at the first statement
    and keeps it for the whole transaction.

    READ ONLY as well: the session cannot write by accident, and a read-only
    REPEATABLE READ transaction never fails with a serialization error, so no
    retry loop is needed. Both settings are reset when the connection returns
    to the pool. The caller closes the session.
    """
    session = factory()
    session.connection(execution_options=SNAPSHOT_OPTIONS)
    return session


def get_snapshot_db() -> Iterator[Session]:
    """FastAPI dependency yielding `open_snapshot_session` for one request."""
    session = open_snapshot_session(get_session_factory())
    try:
        yield session
    finally:
        session.close()


def dispose_engine() -> None:
    """Dispose the cached engine and factory. Intended for tests and shutdown."""
    if get_engine.cache_info().currsize:
        get_engine().dispose()
    get_session_factory.cache_clear()
    get_engine.cache_clear()


__all__ = [
    "SNAPSHOT_OPTIONS",
    "create_database_engine",
    "open_snapshot_session",
    "engine_options",
    "dispose_engine",
    "get_db",
    "get_engine",
    "get_session_factory",
    "get_snapshot_db",
]
