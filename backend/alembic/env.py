"""Alembic environment.

The database URL comes from the application settings, never from alembic.ini,
so that credentials stay in the environment. The target metadata is the very
same object the application uses.
"""

from __future__ import annotations

import sys
from logging.config import fileConfig
from pathlib import Path

from alembic import context
from sqlalchemy import engine_from_config, pool

# Allow `alembic` to run without the backend package being pip-installed.
BACKEND_DIR = Path(__file__).resolve().parents[1]
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

# Importing `app.models` registers every ORM model on Base.metadata.
# Phase 01 defines none; later phases rely on this import for autogeneration.
import app.models  # noqa: E402,F401
from app.core.config import get_settings  # noqa: E402
from app.db.base import Base  # noqa: E402

config = context.config

#: A programmatic caller identifies itself by supplying ``target_url``. When it
#: does, alembic leaves logging alone.
#:
#: ``fileConfig`` reconfigures the *root* logger from alembic.ini, which is the
#: right thing for the CLI - alembic is the whole process there - and the wrong
#: thing inside a host that has already configured its own. It silently
#: detaches every existing handler, so a test harness capturing logs stops
#: capturing them, and an application driving a migration in-process loses its
#: log routing for the rest of its life.
_driven_programmatically = config.attributes.get("target_url") is not None

if config.config_file_name is not None and not _driven_programmatically:
    fileConfig(config.config_file_name)

#: The same opt-in names the database. It exists so a test can downgrade
#: against the dedicated test database: without it, `set_main_option` from the
#: caller would be silently overwritten here and the migration would run
#: against *development* - the kind of thing only discovered afterwards.
_explicit_url = config.attributes.get("target_url")
config.set_main_option(
    "sqlalchemy.url",
    (_explicit_url or get_settings().database_url.get_secret_value()).replace("%", "%%"),
)

target_metadata = Base.metadata


def run_migrations_offline() -> None:
    """Emit SQL to stdout without connecting to a database."""
    context.configure(
        url=config.get_main_option("sqlalchemy.url"),
        target_metadata=target_metadata,
        literal_binds=True,
        dialect_opts={"paramstyle": "named"},
        compare_type=True,
        compare_server_default=True,
    )
    with context.begin_transaction():
        context.run_migrations()


def run_migrations_online() -> None:
    """Apply migrations against a live database connection."""
    connectable = engine_from_config(
        config.get_section(config.config_ini_section, {}),
        prefix="sqlalchemy.",
        poolclass=pool.NullPool,
    )
    with connectable.connect() as connection:
        context.configure(
            connection=connection,
            target_metadata=target_metadata,
            compare_type=True,
            compare_server_default=True,
        )
        with context.begin_transaction():
            context.run_migrations()


if context.is_offline_mode():
    run_migrations_offline()
else:
    run_migrations_online()
