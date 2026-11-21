"""The "Postgres DB" category: the server, and every table with its rows and its room.

Real PostgreSQL. Pinned:

* every table of the schema is listed once, in name order, with an exact count where one is quick;
* the sizes come from the catalogue and add up: a table's total is its rows, its large values and
  its indexes, and the database is at least as large as its tables;
* a table is filed under a family by its name (and ``incident`` is a mirror while
  ``incident_sla_checks`` is something CloudVision derived);
* what leaves the API is counts, sizes and dates - no column name, no value;
* the server's own facts (its version, its extensions, the migration) are there, and a catalogue the
  role may not read leaves the list whole;
* it reaches nothing but the database.
"""

from __future__ import annotations

from collections.abc import Iterator
from typing import Any

import httpx
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import Engine
from sqlalchemy.orm import Session, sessionmaker

from app.api.deps import get_db
from app.core.config import Settings, get_settings
from app.main import create_app
from app.services.sync import database_tables

pytestmark = pytest.mark.integration

URL = "/api/postgres/overview"


@pytest.fixture
def factory(schema_engine: Engine) -> sessionmaker[Session]:
    return sessionmaker(schema_engine, expire_on_commit=False)


def settings() -> Settings:
    return Settings(  # type: ignore[call-arg]
        database_url="postgresql+psycopg://u:p@127.0.0.1:5432/db",
        frontend_origin="http://localhost:5173",
    )


@pytest.fixture
def client(factory: sessionmaker[Session]) -> Iterator[TestClient]:
    app = create_app()
    app.dependency_overrides[get_settings] = settings

    def _session() -> Iterator[Session]:
        with factory() as session:
            yield session

    app.dependency_overrides[get_db] = _session
    yield TestClient(app)
    app.dependency_overrides.clear()


class TestTheTables:
    def test_every_table_is_listed_once_in_name_order(self, client: TestClient) -> None:
        body = client.get(URL).json()

        names = [item["name"] for item in body["tables"]]
        assert names == sorted(names)
        assert len(names) == len(set(names)) == body["total_tables"]
        assert {"alembic_version", "incident", "servicenow_last_requests"} <= set(names)

    def test_the_sizes_add_up(self, client: TestClient) -> None:
        body = client.get(URL).json()

        for table in body["tables"]:
            assert table["total_bytes"] >= table["index_bytes"]
            assert table["total_bytes"] >= table["heap_bytes"]
            # Rows, large values and indexes are the table (rounding the free-space maps and the
            # visibility map, which the total counts and the rows alone do not).
            assert (
                table["total_bytes"]
                >= table["heap_bytes"] + table["toast_bytes"] + table["index_bytes"] - 1
            )
        assert body["tables_bytes"] == sum(item["total_bytes"] for item in body["tables"])
        assert body["index_bytes"] == sum(item["index_bytes"] for item in body["tables"])
        assert body["size_bytes"] >= body["tables_bytes"]
        assert body["total_rows"] == sum(item["rows"] or 0 for item in body["tables"])

    def test_a_table_says_how_many_columns_and_indexes_it_has(self, client: TestClient) -> None:
        by_name = {item["name"]: item for item in client.get(URL).json()["tables"]}

        # alembic_version: one column, one primary key.
        assert by_name["alembic_version"]["columns"] == 1
        assert by_name["alembic_version"]["indexes"] == 1
        assert by_name["incident"]["columns"] > 10
        assert by_name["alembic_version"]["rows"] == 1
        assert by_name["alembic_version"]["approximate"] is False

    def test_each_table_is_filed_by_its_name(self, client: TestClient) -> None:
        family = {item["name"]: item["family"] for item in client.get(URL).json()["tables"]}

        assert family["incident"] == "servicenow_mirror"
        assert family["incident_sla_checks"] == "derived"
        assert family["servicenow_last_requests"] == "servicenow_sync"
        assert family["activity_child_rows"] == "activity"
        assert family["dci_links"] == "dci"
        assert family["whatsapp_messages"] == "whatsapp"
        assert family["search_chunks"] == "search_ai"
        assert family["alembic_version"] == "system"

    def test_a_name_no_rule_names_is_other_and_never_missing(self) -> None:
        assert database_tables.family_of("a_table_nobody_wrote_a_rule_for") == "other"
        assert database_tables.family_of("") == "other"


class TestTheServer:
    def test_it_names_the_database_the_version_the_migration_and_the_extensions(
        self, client: TestClient
    ) -> None:
        body = client.get(URL).json()

        assert body["database"].endswith("test")
        assert body["schema_name"] == "public"
        assert body["server_version"].split(".")[0].isdigit()
        assert body["migration"]
        assert "vector" in {item["name"] for item in body["extensions"]}
        assert body["connections"] >= 1
        assert body["max_connections"] is None or body["max_connections"] >= body["connections"]
        assert body["started_at"] is not None

    def test_only_counts_sizes_and_dates_leave_the_api(self, client: TestClient) -> None:
        body = client.get(URL).json()

        assert set(body) == {
            "generated_at",
            "database",
            "schema_name",
            "server_version",
            "started_at",
            "size_bytes",
            "connections",
            "max_connections",
            "extensions",
            "migration",
            "total_tables",
            "total_rows",
            "tables_bytes",
            "index_bytes",
            "tables",
        }
        assert all(
            set(item)
            == {
                "name",
                "family",
                "rows",
                "approximate",
                "heap_bytes",
                "toast_bytes",
                "index_bytes",
                "total_bytes",
                "columns",
                "indexes",
                "dead_rows",
                "last_vacuum",
                "last_analyze",
                "comment",
            }
            for item in body["tables"]
        )


class TestWhenTheDatabaseWithholdsSomething:
    def test_a_server_fact_the_role_cannot_read_leaves_the_list_whole(
        self, factory: sessionmaker[Session], monkeypatch: pytest.MonkeyPatch
    ) -> None:
        real = database_tables._scalar

        def withheld(session: Session, statement: str) -> Any:
            if "pg_postmaster_start_time" in statement or "pg_stat_activity" in statement:
                return None
            return real(session, statement)

        monkeypatch.setattr(database_tables, "_scalar", withheld)

        with factory() as session:
            found = database_tables.overview(session)
            session.rollback()

        assert found.started_at is None
        assert found.connections == 0
        assert found.tables
        assert found.server_version

    def test_a_table_that_cannot_be_counted_is_listed_with_its_size_and_no_count(
        self, factory: sessionmaker[Session], monkeypatch: pytest.MonkeyPatch
    ) -> None:
        real = database_tables._quote
        monkeypatch.setattr(
            database_tables,
            "_quote",
            lambda name: '"no_such_table"' if name == "alembic_version" else real(name),
        )

        with factory() as session:
            found = database_tables.overview(session)
            session.rollback()

        by_name = {item.name: item for item in found.tables}
        assert by_name["alembic_version"].rows is None
        assert by_name["alembic_version"].total_bytes > 0
        assert by_name["incident"].rows is not None


class TestItReachesNothing:
    def test_no_request_leaves_the_machine(
        self, client: TestClient, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        def forbidden(*_: object, **__: object) -> httpx.Response:
            raise AssertionError("the overview reached for the network")

        monkeypatch.setattr(httpx.HTTPTransport, "handle_request", forbidden)

        assert client.get(URL).status_code == 200
