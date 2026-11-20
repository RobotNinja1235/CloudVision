"""Engine construction: connectivity failures must be bounded in time."""

from __future__ import annotations

from app.core.config import Settings
from app.db.session import create_database_engine, engine_options

VALID_DSN = "postgresql+psycopg://fake-user:not-a-real-password@db.invalid:5432/cloudvision"


def make_settings(**overrides: object) -> Settings:
    values: dict[str, object] = {"database_url": VALID_DSN, "_env_file": None}
    values.update(overrides)
    return Settings(**values)  # type: ignore[arg-type]


def test_engine_bounds_connect_and_pool_timeouts() -> None:
    options = engine_options(
        make_settings(database_connect_timeout_seconds=2, database_pool_timeout_seconds=7)
    )

    assert options["connect_args"] == {"connect_timeout": 2}
    assert options["pool_timeout"] == 7


def test_connect_timeout_defaults_below_the_pool_timeout() -> None:
    """A down database must be reported before a queued request gives up."""
    settings = make_settings()

    assert settings.database_connect_timeout_seconds < settings.database_pool_timeout_seconds


def test_engine_enables_pre_ping_and_does_not_echo_by_default() -> None:
    options = engine_options(make_settings())

    assert options["pool_pre_ping"] is True
    assert options["echo"] is False

    engine = create_database_engine(make_settings())
    try:
        assert engine.pool._pre_ping is True  # type: ignore[attr-defined]
        assert engine.echo is False
    finally:
        engine.dispose()


def test_engine_password_is_not_exposed_by_repr() -> None:
    engine = create_database_engine(make_settings())

    try:
        assert "not-a-real-password" not in repr(engine)
        assert "not-a-real-password" not in str(engine.url)
    finally:
        engine.dispose()


def test_the_pool_has_room_for_the_threads_a_busy_page_runs() -> None:
    """The default 5 + 10 made the 16th simultaneous request wait ten seconds for a connection."""
    options = engine_options(make_settings())

    assert options["pool_size"] == 20
    assert options["max_overflow"] == 20
