"""Engine construction: connectivity failures must be bounded in time."""

from __future__ import annotations

from app.core.config import Settings
from app.db.session import create_database_engine, engine_options

VALID_DSN = "postgresql+psycopg://user:s3cr3t-pw@db.internal:5432/cloudvision"


def make_settings(**overrides: object) -> Settings:
    values: dict[str, object] = {"database_url": VALID_DSN, "_env_file": None}
    values.update(overrides)
    return Settings(**values)  # type: ignore[arg-type]


def test_engine_bounds_connect_and_pool_timeouts() -> None:
    options = engine_options(make_settings(database_connect_timeout_seconds=3))

    assert options["pool_timeout"] == 3
    assert options["connect_args"] == {"connect_timeout": 3}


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
        assert "s3cr3t-pw" not in repr(engine)
        assert "s3cr3t-pw" not in str(engine.url)
    finally:
        engine.dispose()
