"""Migration 0059 adds ``incident_sla_responses`` and nothing else.

The first answer to a ticket, from the end of its first SLA cycle: one row per ticket, three
moments and the key. The downgrade drops the table and leaves its neighbours (the journal's
``incident_first_responses`` and the SLA facts) alone. The database is put back at head whether the
test passes or fails.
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

PREVIOUS = "0058_general_sync"
TABLE = "incident_sla_responses"
NEIGHBOURS = ("incident_first_responses", "incident_slas", "incident_sla_checks")


@pytest.fixture
def alembic_config(schema_engine: Engine) -> Config:
    """Alembic bound to the test database, taken from the engine and nowhere else."""
    database = schema_engine.url.database or ""
    if "test" not in database.lower():
        raise RuntimeError(f"refusing to run migrations against {database!r}")
    config = Config(str(Path(__file__).resolve().parents[2] / "alembic.ini"))
    config.attributes["target_url"] = schema_engine.url.render_as_string(hide_password=False)
    return config


def tables(connection: Any) -> set[str]:
    return set(
        connection.execute(
            text("SELECT tablename FROM pg_tables WHERE schemaname = 'public'")
        ).scalars()
    )


@pytest.fixture
def before(schema_engine: Engine, alembic_config: Any) -> Iterator[None]:
    """The database one revision back, then at head again."""
    command.downgrade(alembic_config, PREVIOUS)
    try:
        yield
    finally:
        command.upgrade(alembic_config, "head")


class TestTheTable:
    def test_the_downgrade_removes_it_and_leaves_the_neighbours(
        self, schema_engine: Engine, before: None
    ) -> None:
        with schema_engine.connect() as connection:
            found = tables(connection)

        assert TABLE not in found
        assert set(NEIGHBOURS) <= found

    def test_the_upgrade_makes_a_key_and_three_moments(
        self, schema_engine: Engine, alembic_config: Any
    ) -> None:
        with schema_engine.connect() as connection:
            assert TABLE in tables(connection)
            columns = {
                row.column_name: (row.data_type, row.is_nullable, row.character_maximum_length)
                for row in connection.execute(
                    text(
                        "SELECT column_name, data_type, is_nullable, character_maximum_length "
                        "FROM information_schema.columns WHERE table_name = :t"
                    ),
                    {"t": TABLE},
                )
            }

        assert columns == {
            "incident_sys_id": ("character varying", "NO", 32),
            "cycle_started_at": ("timestamp with time zone", "NO", None),
            "first_response_at": ("timestamp with time zone", "NO", None),
            "sla_updated_on": ("timestamp with time zone", "NO", None),
        }

    def test_the_key_is_the_ticket_and_there_is_no_foreign_key(self, schema_engine: Engine) -> None:
        """The answer may arrive before its ticket (two jobs): it waits, it is not refused."""
        with schema_engine.connect() as connection:
            constraints = {
                row.conname: row.contype
                for row in connection.execute(
                    text(
                        "SELECT conname, contype FROM pg_constraint "
                        "WHERE conrelid = CAST(:t AS regclass)"
                    ),
                    {"t": TABLE},
                )
            }

        assert constraints == {
            "pk_incident_sla_responses": "p",
            "ck_incident_sla_responses_cycle_ends_after_it_starts": "c",
        }

    def test_the_round_trip_loses_nothing_it_did_not_own(
        self, schema_engine: Engine, alembic_config: Any
    ) -> None:
        with schema_engine.begin() as connection:
            before_count = connection.execute(
                text("SELECT count(*) FROM incident_first_responses")
            ).scalar_one()

        command.downgrade(alembic_config, PREVIOUS)
        command.upgrade(alembic_config, "head")

        with schema_engine.connect() as connection:
            assert TABLE in tables(connection)
            assert (
                connection.execute(
                    text("SELECT count(*) FROM incident_first_responses")
                ).scalar_one()
                == before_count
            )
