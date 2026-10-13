"""The revision that stores the files' bytes, on a database that already holds files.

A migration test on an empty schema proves little: the revision exists to change a mirror
that is already populated. These start from the shape before it (one step back, on the
dedicated test database), put real rows in that shape, and check what upgrading does to them:

* nothing is lost, and no metadata-only file is labelled complete - each is *pending*, which
  is the backfill: the next synchronisation fetches its bytes without moving any watermark;
* a file's identity gains its instance, taken from what the mirror was built from;
* the database itself rejects bytes that do not match their recorded length or digest, and
  nothing indexes the binary column;
* the downgrade works on populated data and the upgrade can follow it again.
"""

from __future__ import annotations

from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
from alembic import command
from alembic.config import Config
from sqlalchemy import inspect, text
from sqlalchemy.engine import Engine
from sqlalchemy.exc import IntegrityError

pytestmark = pytest.mark.integration

PREVIOUS = "0033_child_pending_removals"
HOST = "dev12345.service-now.test"
OLD = "2026-10-02 08:15:00"


@pytest.fixture
def alembic_config(schema_engine: Engine) -> Config:
    """Alembic bound to the *test* database, explicitly - never the development one."""
    database = schema_engine.url.database or ""
    if "test" not in database.lower():
        raise RuntimeError(f"refusing to run migrations against {database!r}")
    config = Config(str(Path(__file__).resolve().parents[2] / "alembic.ini"))
    config.attributes["target_url"] = schema_engine.url.render_as_string(hide_password=False)
    return config


def file_row(n: int, activity: str, name: str, *, updated: str | None = OLD) -> dict[str, Any]:
    return {
        "sys_id": f"{n:032x}",
        "activity": activity,
        "name": name,
        "updated": updated,
    }


@pytest.fixture
def before_the_revision(schema_engine: Engine, alembic_config: Config) -> Iterator[None]:
    """One step back, with files in the old shape; put back at head whatever happens."""
    command.downgrade(alembic_config, PREVIOUS)
    try:
        with schema_engine.begin() as connection:
            connection.execute(text("DELETE FROM activity_attachment_files"))
            connection.execute(text("DELETE FROM activity_child_sources"))
            connection.execute(
                text(
                    "INSERT INTO activity_child_sources "
                    "(section_key, table_name, state, mapping_version, instance_host, verified_at) "
                    "VALUES ('execution', 'u_perform_change', 'mapped', 1, :host, now())"
                ),
                {"host": HOST},
            )
            for row in (
                file_row(1, "a" * 32, "plan.pdf"),
                file_row(2, "a" * 32, "diagram.png"),
                file_row(3, "b" * 32, "plan.pdf"),  # the same name on another activity
                file_row(4, "b" * 32, "no-version.bin", updated=None),
            ):
                connection.execute(
                    text(
                        "INSERT INTO activity_attachment_files "
                        "(sys_id, activity_sys_id, table_name, file_name, content_type, "
                        " size_bytes, source_updated_at, collected_at) "
                        "VALUES (:sys_id, :activity, 'change_request', :name, 'text/plain', 12, "
                        "        CASE WHEN CAST(:updated AS text) IS NULL THEN NULL "
                        "        ELSE CAST(:updated AS timestamptz) END, now())"
                    ),
                    row,
                )
        yield
    finally:
        command.upgrade(alembic_config, "head")
        with schema_engine.begin() as connection:
            connection.execute(text("DELETE FROM activity_attachment_files"))
            connection.execute(text("DELETE FROM activity_child_sources"))


class TestUpgradingAPopulatedMirror:
    def test_every_file_is_kept_and_none_is_called_complete(
        self, schema_engine: Engine, alembic_config: Config, before_the_revision: None
    ) -> None:
        command.upgrade(alembic_config, "head")

        with schema_engine.connect() as connection:
            rows = connection.execute(
                text(
                    "SELECT sys_id, source_instance, content_status, content_failure, "
                    "       content_failure_count, content_retry_after, source_updated_raw, "
                    "       file_name "
                    "FROM activity_attachment_files ORDER BY sys_id"
                )
            ).all()
            stored = connection.execute(
                text("SELECT count(*) FROM activity_attachment_content")
            ).scalar_one()

        assert [r.file_name for r in rows] == [
            "plan.pdf",
            "diagram.png",
            "plan.pdf",
            "no-version.bin",
        ]
        # The instance the mirror was built from; the same name stays two files.
        assert {r.source_instance for r in rows} == {HOST}
        # Metadata only: pending, which is what makes the next cycle fetch the bytes.
        assert {r.content_status for r in rows} == {"pending"}
        assert {
            (r.content_failure, r.content_failure_count, r.content_retry_after) for r in rows
        } == {(None, 0, None)}
        assert stored == 0
        # The version as the source writes it is recovered from the parsed one; a file that
        # never had one still has none (and is reported, never fetched blind).
        assert [r.source_updated_raw for r in rows] == [OLD, OLD, OLD, None]

    def test_the_identity_is_the_instance_and_the_sys_id_and_the_checks_are_there(
        self, schema_engine: Engine, alembic_config: Config, before_the_revision: None
    ) -> None:
        command.upgrade(alembic_config, "head")
        inspector = inspect(schema_engine)

        files_key = inspector.get_pk_constraint("activity_attachment_files")
        content_key = inspector.get_pk_constraint("activity_attachment_content")
        assert files_key["constrained_columns"] == ["source_instance", "sys_id"]
        assert content_key["constrained_columns"] == ["source_instance", "sys_id"]
        foreign = inspector.get_foreign_keys("activity_attachment_content")
        assert [(fk["referred_table"], fk["options"].get("ondelete")) for fk in foreign] == [
            ("activity_attachment_files", "CASCADE")
        ]
        # Nothing indexes the bytes; the lists and the pending work have their own indexes.
        indexed = {
            c
            for ix in inspector.get_indexes("activity_attachment_content")
            for c in ix["column_names"]
        }
        assert "content" not in indexed
        files_indexes = {ix["name"] for ix in inspector.get_indexes("activity_attachment_files")}
        assert {
            "ix_activity_attachment_files_activity",
            "ix_activity_attachment_files_pending",
        } <= files_indexes

    def test_the_database_refuses_bytes_that_do_not_match_what_is_recorded(
        self, schema_engine: Engine, alembic_config: Config, before_the_revision: None
    ) -> None:
        command.upgrade(alembic_config, "head")
        good = (
            "INSERT INTO activity_attachment_content "
            "(source_instance, sys_id, content, byte_count, sha256, source_updated_at) "
            "VALUES (:i, :s, :c, :n, :h, now())"
        )
        digest_of_abc = "ba7816bf8f01cfea414140de5dae2223b00361a396177a9cb410ff61f20015ad"
        values = {"i": HOST, "s": f"{1:032x}", "c": b"abc", "n": 3, "h": digest_of_abc}

        for broken in (
            {**values, "n": 4},  # not the length of the bytes
            {**values, "h": "0" * 64},  # not their digest
            {**values, "n": -3},
            {**values, "i": "another.service-now.test"},  # no such file under that instance
        ):
            with pytest.raises(IntegrityError), schema_engine.begin() as connection:
                connection.execute(text(good), broken)
        with schema_engine.begin() as connection:
            connection.execute(text(good), values)  # the matching one is accepted
        with pytest.raises(IntegrityError), schema_engine.begin() as connection:
            connection.execute(text("UPDATE activity_attachment_files SET content_status = 'done'"))

    def test_removing_a_file_removes_its_bytes(
        self, schema_engine: Engine, alembic_config: Config, before_the_revision: None
    ) -> None:
        command.upgrade(alembic_config, "head")
        with schema_engine.begin() as connection:
            connection.execute(
                text(
                    "INSERT INTO activity_attachment_content "
                    "(source_instance, sys_id, content, byte_count, sha256, source_updated_at) "
                    "VALUES (:i, :s, :c, 3, :h, now())"
                ),
                {
                    "i": HOST,
                    "s": f"{1:032x}",
                    "c": b"abc",
                    "h": "ba7816bf8f01cfea414140de5dae2223b00361a396177a9cb410ff61f20015ad",
                },
            )
            connection.execute(
                text("DELETE FROM activity_attachment_files WHERE sys_id = :s"), {"s": f"{1:032x}"}
            )

        with schema_engine.connect() as connection:
            assert (
                connection.execute(
                    text("SELECT count(*) FROM activity_attachment_content")
                ).scalar_one()
                == 0
            )


class TestDowngradingAfterUse:
    def test_it_works_on_populated_data_and_the_upgrade_can_follow(
        self, schema_engine: Engine, alembic_config: Config, before_the_revision: None
    ) -> None:
        command.upgrade(alembic_config, "head")
        with schema_engine.begin() as connection:
            connection.execute(
                text(
                    "INSERT INTO activity_attachment_content "
                    "(source_instance, sys_id, content, byte_count, sha256, source_updated_at) "
                    "VALUES (:i, :s, :c, 3, :h, now())"
                ),
                {
                    "i": HOST,
                    "s": f"{1:032x}",
                    "c": b"abc",
                    "h": "ba7816bf8f01cfea414140de5dae2223b00361a396177a9cb410ff61f20015ad",
                },
            )
            # The same sys_id under a second instance - the one thing the old key cannot hold.
            connection.execute(
                text(
                    "INSERT INTO activity_attachment_files "
                    "(source_instance, sys_id, activity_sys_id, table_name, file_name) "
                    "VALUES ('another.service-now.test', :s, :a, 'change_request', 'clone.pdf')"
                ),
                {"s": f"{1:032x}", "a": "c" * 32},
            )

        command.downgrade(alembic_config, PREVIOUS)
        try:
            inspector = inspect(schema_engine)
            assert "activity_attachment_content" not in inspector.get_table_names()
            columns = {c["name"] for c in inspector.get_columns("activity_attachment_files")}
            assert "source_instance" not in columns and "content_status" not in columns
            assert inspector.get_pk_constraint("activity_attachment_files")[
                "constrained_columns"
            ] == ["sys_id"]
            with schema_engine.connect() as connection:
                kept = connection.execute(
                    text("SELECT count(*) FROM activity_attachment_files")
                ).scalar_one()
            assert kept == 4  # the four distinct files; the later duplicate of one is the loss
        finally:
            command.upgrade(alembic_config, "head")

        inspector = inspect(schema_engine)
        assert "activity_attachment_content" in inspector.get_table_names()
        with schema_engine.connect() as connection:
            statuses = (
                connection.execute(
                    text("SELECT DISTINCT content_status FROM activity_attachment_files")
                )
                .scalars()
                .all()
            )
        assert statuses == ["pending"]  # every file is work again; the bytes are fetched anew


class TestAMirrorThatNeverRecordedItsInstance:
    def test_its_files_get_an_empty_instance_which_no_instance_matches(
        self, schema_engine: Engine, alembic_config: Config, before_the_revision: None
    ) -> None:
        # A mapping without a host: the instance of these files is unknown, not guessed.
        command.upgrade(alembic_config, "head")
        command.downgrade(alembic_config, PREVIOUS)
        with schema_engine.begin() as connection:
            connection.execute(text("UPDATE activity_child_sources SET instance_host = NULL"))
        command.upgrade(alembic_config, "head")

        with schema_engine.connect() as connection:
            instances = (
                connection.execute(
                    text("SELECT DISTINCT source_instance FROM activity_attachment_files")
                )
                .scalars()
                .all()
            )
        assert instances == [""]
