"""Migration 0044 retires the staged copies and nothing else.

On a database that holds what the earlier design staged (the journal, the users, the request
tables) it removes exactly those rows, their baselines and their positions, and the three indexes
that served them; it leaves ``task_sla`` and ``contract_sla`` staging, the request-variables
baseline and position, and every mirror row alone. The downgrade restores the indexes. The
database is put back at head whether the test passes or fails.
"""

from __future__ import annotations

from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
from alembic import command
from alembic.config import Config
from sqlalchemy import Engine, text

pytestmark = pytest.mark.integration


@pytest.fixture
def alembic_config(schema_engine: Engine) -> Config:
    """Alembic bound to the test database, taken from the engine and nowhere else."""
    database = schema_engine.url.database or ""
    if "test" not in database.lower():
        raise RuntimeError(f"refusing to run migrations against {database!r}")
    config = Config(str(Path(__file__).resolve().parents[2] / "alembic.ini"))
    config.attributes["target_url"] = schema_engine.url.render_as_string(hide_password=False)
    return config


PREVIOUS = "0043_registry_variables_claims"
INDEXES = (
    "ix_feed_rows_journal_element",
    "ix_feed_rows_mtom_request_item",
    "ix_feed_rows_mtom_option",
)
RETIRED = ("sys_journal_field", "sys_user", "sc_item_option", "item_option_new")


def indexes(connection: Any) -> set[str]:
    return set(
        connection.execute(
            text("SELECT indexname FROM pg_indexes WHERE tablename = 'servicenow_feed_rows'")
        ).scalars()
    )


@pytest.fixture
def staged(schema_engine: Engine, alembic_config: Any) -> Iterator[None]:
    """The database at 0043 with what the earlier design staged, then back at head."""
    command.downgrade(alembic_config, PREVIOUS)
    try:
        with schema_engine.begin() as connection:
            connection.execute(text("DELETE FROM servicenow_feed_rows"))
            connection.execute(text("DELETE FROM servicenow_feed_baselines"))
            connection.execute(text("DELETE FROM sync_state WHERE source_name = 'servicenow_feed'"))
            for table in (*RETIRED, "sc_item_option_mtom", "task_sla", "contract_sla"):
                connection.execute(
                    text(
                        "INSERT INTO servicenow_feed_rows (source_table, sys_id, payload) "
                        "VALUES (:t, :id, '{}'::jsonb)"
                    ),
                    {"t": table, "id": table[:8].ljust(32, "0")},
                )
                connection.execute(
                    text(
                        "INSERT INTO servicenow_feed_baselines "
                        "(source_table, baseline_at, mode) VALUES (:t, now(), 'from_now')"
                    ),
                    {"t": table},
                )
                connection.execute(
                    text(
                        "INSERT INTO sync_state (source_name, source_table, "
                        "last_successful_watermark) VALUES ('servicenow_feed', :t, now())"
                    ),
                    {"t": table},
                )
        yield
    finally:
        with schema_engine.begin() as connection:
            connection.execute(text("DELETE FROM servicenow_feed_rows"))
            connection.execute(text("DELETE FROM servicenow_feed_baselines"))
            connection.execute(text("DELETE FROM sync_state WHERE source_name = 'servicenow_feed'"))
        command.upgrade(alembic_config, "head")


def tables(connection: Any, sql: str) -> set[str]:
    return set(connection.execute(text(sql)).scalars())


class TestRetireTheStagedCopies:
    def test_before_it_the_indexes_exist(self, schema_engine: Engine, staged: None) -> None:
        with schema_engine.connect() as connection:
            assert set(INDEXES) <= indexes(connection)

    def test_it_removes_the_retired_rows_baselines_and_positions_only(
        self, schema_engine: Engine, alembic_config: Any, staged: None
    ) -> None:
        command.upgrade(alembic_config, "0044_retire_staged_copies")

        with schema_engine.connect() as connection:
            rows = tables(connection, "SELECT DISTINCT source_table FROM servicenow_feed_rows")
            baselines = tables(connection, "SELECT source_table FROM servicenow_feed_baselines")
            positions = tables(
                connection,
                "SELECT source_table FROM sync_state WHERE source_name = 'servicenow_feed'",
            )
        # Still staged: the SLA tables, which the owner may switch on.
        assert rows == {"task_sla", "contract_sla"}
        # The variables plan reads by the request-variable baseline and position: they stay.
        assert baselines == {"sc_item_option_mtom", "task_sla", "contract_sla"}
        assert positions == {"sc_item_option_mtom", "task_sla", "contract_sla"}

    def test_it_drops_the_indexes_that_only_served_them(
        self, schema_engine: Engine, alembic_config: Any, staged: None
    ) -> None:
        command.upgrade(alembic_config, "0044_retire_staged_copies")

        with schema_engine.connect() as connection:
            remaining = indexes(connection)
        assert not set(INDEXES) & remaining
        assert "ix_feed_rows_task_sla_task" in remaining  # the one the SLA step still uses

    def test_it_touches_no_mirror_row(
        self, schema_engine: Engine, alembic_config: Any, staged: None
    ) -> None:
        with schema_engine.begin() as connection:
            connection.execute(
                text(
                    "INSERT INTO incident (sys_id, sys_updated_on, number) "
                    "VALUES (:id, now(), 'INC0000001')"
                ),
                {"id": "a" * 32},
            )
        try:
            command.upgrade(alembic_config, "0044_retire_staged_copies")
            with schema_engine.connect() as connection:
                assert connection.execute(text("SELECT count(*) FROM incident")).scalar_one() == 1
        finally:
            with schema_engine.begin() as connection:
                connection.execute(
                    text("DELETE FROM incident WHERE sys_id = :id"), {"id": "a" * 32}
                )

    def test_the_downgrade_restores_the_indexes(
        self, schema_engine: Engine, alembic_config: Any, staged: None
    ) -> None:
        command.upgrade(alembic_config, "0044_retire_staged_copies")
        command.downgrade(alembic_config, PREVIOUS)

        with schema_engine.connect() as connection:
            assert set(INDEXES) <= indexes(connection)

    def test_running_it_twice_is_harmless(
        self, schema_engine: Engine, alembic_config: Any, staged: None
    ) -> None:
        command.upgrade(alembic_config, "0044_retire_staged_copies")
        command.downgrade(alembic_config, PREVIOUS)
        command.upgrade(alembic_config, "0044_retire_staged_copies")

        with schema_engine.connect() as connection:
            assert not set(INDEXES) & indexes(connection)
