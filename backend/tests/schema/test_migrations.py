"""Migration integrity: constraints and indexes must actually exist.

Model definitions are not proof. These assertions read the live catalogue, so
a constraint that was defined in Python but never migrated is caught here.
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

from app.models.servicenow import (
    CHANGE_TABLE,
    INCIDENT_TABLE,
    PROBLEM_TABLE,
    REQUEST_ITEM_TABLE,
    USER_GROUP_TABLE,
)

pytestmark = pytest.mark.integration

EXPECTED_TABLES = {
    # ServiceNow mirrors - internal names, verified in Phase 02
    PROBLEM_TABLE,
    CHANGE_TABLE,
    INCIDENT_TABLE,
    REQUEST_ITEM_TABLE,
    # The assignment-group mirror, added by Phase 17.1 so the three mirrors
    # above can render a team name instead of a bare identity.
    USER_GROUP_TABLE,
    # Derived / classification
    "change_state_history",
    "change_classifications",
    "change_type_values",
    # Provenance and sync
    "sync_runs",
    "sync_state",
    "source_imports",
    "source_records",
    # WhatsApp
    "whatsapp_messages",
    "whatsapp_message_occurrences",
    "conversation_groups",
    "conversation_group_messages",
    # Correlation
    "message_record_links",
    # Organisation
    "people",
    "org_units",
    "teams",
    "team_memberships",
    "org_relationships",
    # DCI
    "dci_sites",
    "dci_links",
    "dci_observations",
    # Search index
    "search_index_generations",
    "search_documents",
    "search_chunks",
}


@pytest.fixture
def alembic_config(schema_engine: Engine) -> Config:
    """Alembic bound to the *test* database, explicitly.

    `schema_engine` already refuses to run without TEST_DATABASE_URL, and the
    URL is taken from that engine rather than from the environment - so a
    downgrade in a test cannot reach the development database even if someone
    later changes how the environment is loaded.
    """
    database = schema_engine.url.database or ""
    if "test" not in database.lower():
        raise RuntimeError(f"refusing to run migrations against {database!r}")

    config = Config(str(Path(__file__).resolve().parents[2] / "alembic.ini"))
    config.attributes["target_url"] = schema_engine.url.render_as_string(hide_password=False)
    return config


def unique_constraint_columns(engine: Engine, table: str) -> list[set[str]]:
    inspector = inspect(engine)
    found = [set(uc["column_names"]) for uc in inspector.get_unique_constraints(table)]
    # PostgreSQL exposes some uniqueness as unique indexes rather than
    # constraints; both count.
    found += [
        set(ix["column_names"])
        for ix in inspector.get_indexes(table)
        if ix.get("unique") and ix["column_names"]
    ]
    return found


class TestMigratedSchema:
    def test_every_expected_table_exists(self, schema_engine: Engine) -> None:
        tables = set(inspect(schema_engine).get_table_names())

        missing = EXPECTED_TABLES - tables
        assert missing == set(), f"missing tables: {sorted(missing)}"

    def test_the_head_revision_is_applied(self, schema_engine: Engine) -> None:
        """The database is at head, whatever head currently is.

        Read from the migration scripts rather than pinned to a literal. A
        pinned revision has to be edited every time a phase adds a migration,
        which makes the edit routine - and a test that is edited by habit stops
        being evidence of anything.
        """
        from alembic.config import Config
        from alembic.script import ScriptDirectory

        head = ScriptDirectory.from_config(
            Config(str(Path(__file__).resolve().parents[2] / "alembic.ini"))
        ).get_current_head()

        with schema_engine.connect() as connection:
            revision = connection.execute(
                text("SELECT version_num FROM alembic_version")
            ).scalar_one()

        assert revision == head

    def test_sync_runs_can_reference_a_parent_run(self, schema_engine: Engine) -> None:
        """Without this a partial multi-table import collapses into one status."""
        columns = {c["name"] for c in inspect(schema_engine).get_columns("sync_runs")}

        assert "parent_run_id" in columns

    def test_pgvector_is_still_available(self, schema_engine: Engine) -> None:
        """Phase 01's extension must survive the Phase 03 migrations."""
        with schema_engine.connect() as connection:
            present = connection.execute(
                text("SELECT count(*) FROM pg_extension WHERE extname = 'vector'")
            ).scalar_one()

        assert present == 1


class TestCriticalUniqueConstraints:
    @pytest.mark.parametrize(
        ("table", "columns"),
        [
            ("sync_state", {"source_name", "source_table"}),
            ("source_records", {"source_name", "source_table", "source_record_id"}),
            ("whatsapp_messages", {"fingerprint"}),
            (
                "whatsapp_message_occurrences",
                {"source_import_id", "source_message_index"},
            ),
            ("message_record_links", {"whatsapp_message_id", "source_record_id"}),
            (
                "conversation_group_messages",
                {"conversation_group_id", "whatsapp_message_occurrence_id"},
            ),
            ("dci_sites", {"site_key"}),
            ("dci_links", {"link_key"}),
            ("dci_observations", {"dci_link_id", "observed_at"}),
            ("org_units", {"unit_key"}),
            ("teams", {"team_key"}),
            ("people", {"external_key"}),
        ],
    )
    def test_constraint_is_present_in_the_database(
        self, schema_engine: Engine, table: str, columns: set[str]
    ) -> None:
        assert columns in unique_constraint_columns(schema_engine, table), (
            f"{table} is missing UNIQUE{sorted(columns)}"
        )

    def test_display_name_is_deliberately_not_unique(self, schema_engine: Engine) -> None:
        """Two colleagues may genuinely share a name."""
        assert {"display_name"} not in unique_constraint_columns(schema_engine, "people")

    def test_dci_links_are_not_unique_by_site_pair(self, schema_engine: Engine) -> None:
        """Several circuits may connect the same two data centres."""
        assert {"site_a_id", "site_b_id"} not in unique_constraint_columns(
            schema_engine, "dci_links"
        )

    def test_source_record_number_is_not_globally_unique(self, schema_engine: Engine) -> None:
        assert {"source_record_number"} not in unique_constraint_columns(
            schema_engine, "source_records"
        )


class TestCriticalIndexes:
    @pytest.mark.parametrize(
        ("table", "column"),
        [
            (CHANGE_TABLE, "sys_updated_on"),
            (INCIDENT_TABLE, "sys_updated_on"),
            (PROBLEM_TABLE, "sys_updated_on"),
            (REQUEST_ITEM_TABLE, "sys_updated_on"),
        ],
    )
    def test_the_sync_watermark_column_is_indexed(
        self, schema_engine: Engine, table: str, column: str
    ) -> None:
        """Incremental sync filters on this column every 30 minutes."""
        indexed: set[str] = set()
        for index in inspect(schema_engine).get_indexes(table):
            indexed.update(index["column_names"] or [])

        assert column in indexed

    def test_the_change_planned_window_is_indexed(self, schema_engine: Engine) -> None:
        """The weekly calendar queries overlapping planned windows."""
        combos = [
            tuple(ix["column_names"] or [])
            for ix in inspect(schema_engine).get_indexes(CHANGE_TABLE)
        ]

        assert ("start_date", "end_date") in combos


class TestChangeForgeDowngradeOnAPopulatedDatabase:
    """CV-CF-IMPL-006. The revision must be reversible after real use.

    Migration tests normally exercise an essentially empty schema, which is
    exactly the case a data-dependent downgrade survives by accident. Within
    one synchronisation cycle a live ChangeForge database has Hebrew values in
    ``db_change_type`` and ``pending_default`` eligibility rows - and an earlier
    version of this downgrade could not run in the presence of either, while
    describing that as a principled refusal.

    Runs against the dedicated test database, and puts the schema back at head
    whether it passes or fails.
    """

    HEBREW = "שדרוג"
    DEFAULT = "תחזוקה"

    @pytest.fixture
    def populated(self, schema_engine: Engine) -> Iterator[tuple[str, str]]:
        accepted = "d1" + "0" * 30
        pending = "d2" + "0" * 30
        with schema_engine.begin() as connection:
            self._insert(connection, accepted, self.HEBREW, "accepted")
            self._insert(connection, pending, self.DEFAULT, "pending_default")
        try:
            yield accepted, pending
        finally:
            with schema_engine.begin() as connection:
                connection.execute(
                    text("DELETE FROM change_classifications WHERE change_sys_id IN (:a, :b)"),
                    {"a": accepted, "b": pending},
                )
                connection.execute(
                    text("DELETE FROM change_request WHERE sys_id IN (:a, :b)"),
                    {"a": accepted, "b": pending},
                )

    @staticmethod
    def _insert(connection: Any, sys_id: str, value: str, status: str) -> None:
        connection.execute(
            text(
                "INSERT INTO change_request "
                "(sys_id, sys_updated_on, number, u_state, db_change_type) "
                "VALUES (:sys_id, now(), :number, 3, :value)"
            ),
            {"sys_id": sys_id, "number": f"CHG-{sys_id[:4]}", "value": value},
        )
        connection.execute(
            text(
                "INSERT INTO change_classifications "
                "(change_sys_id, classification_type, classification_value, status, "
                " is_current, classified_at, metadata) "
                "VALUES (:sys_id, 'change_type', :value, :status, true, now(), '{}'::jsonb)"
            ),
            {"sys_id": sys_id, "value": value, "status": status},
        )

    def test_a_populated_database_downgrades_and_upgrades_again(
        self, schema_engine: Engine, alembic_config: Any, populated: tuple[str, str]
    ) -> None:
        accepted, pending = populated

        command.downgrade(alembic_config, "0012_ai_conversations")
        try:
            with schema_engine.connect() as connection:
                # The ChangeForge answer is retired, not translated: the old
                # schema has no Hebrew key, and inventing an English one would
                # assert a classification that never happened.
                values = (
                    connection.execute(
                        text("SELECT change_type_db FROM change_request WHERE sys_id IN (:a, :b)"),
                        {"a": accepted, "b": pending},
                    )
                    .scalars()
                    .all()
                )
                assert values == [None, None]

                # The accepted result survives as demoted history - it is a
                # real model output, and the point of keeping the lookup rows
                # is that it stays readable.
                surviving = connection.execute(
                    text(
                        "SELECT classification_value, is_current "
                        "FROM change_classifications WHERE change_sys_id = :a"
                    ),
                    {"a": accepted},
                ).one()
                assert surviving.classification_value == self.HEBREW
                assert surviving.is_current is False

                # The eligibility marker is gone. It asserts no measurement,
                # and the concept does not exist in the old schema.
                assert (
                    connection.execute(
                        text(
                            "SELECT count(*) FROM change_classifications WHERE change_sys_id = :b"
                        ),
                        {"b": pending},
                    ).scalar_one()
                    == 0
                )

                # The lookup keeps both vocabularies, so no foreign key dangles.
                active, inactive = connection.execute(
                    text(
                        "SELECT count(*) FILTER (WHERE active), "
                        "count(*) FILTER (WHERE NOT active) FROM change_type_values"
                    )
                ).one()
                assert active == 7, "the pre-amendment taxonomy was not reactivated"
                assert inactive == 7, "the Hebrew rows were deleted, orphaning history"
        finally:
            command.upgrade(alembic_config, "head")

    def test_the_upgrade_is_idempotent_after_a_downgrade(
        self, schema_engine: Engine, alembic_config: Any
    ) -> None:
        """Because the downgrade keeps the lookup rows, the seed must not
        collide with itself the second time round."""
        command.downgrade(alembic_config, "0012_ai_conversations")
        command.upgrade(alembic_config, "head")
        command.downgrade(alembic_config, "0012_ai_conversations")
        command.upgrade(alembic_config, "head")

        with schema_engine.connect() as connection:
            assert (
                connection.execute(
                    text("SELECT count(*) FROM change_type_values WHERE active")
                ).scalar_one()
                == 7
            )


class TestWhatsAppColumnSimplificationOnPopulatedData:
    """0026, exercised against rows rather than an empty table.

    The migration replaces a JSONB payload with two typed booleans and drops two
    columns. What has to survive is not the schema shape - that is easy to
    check - but the *facts*: every canonical identity unchanged, and both
    provenance booleans still saying what the JSONB said.

    A data-carrying migration that survives an empty schema by accident is
    exactly the case `TestChangeForgeDowngradeOnAPopulatedDatabase` exists for,
    and this is the same reasoning applied to the same risk.
    """

    #: Four rows covering every combination of the two booleans, so a backfill
    #: that transposed them, or defaulted one, fails rather than looking right.
    ROWS = (
        ("a", True, True),
        ("b", True, False),
        ("c", False, True),
        ("d", False, False),
    )

    @pytest.fixture
    def populated(self, schema_engine: Engine) -> Iterator[list[str]]:
        fingerprints = [f"phase171-{seed}-{'0' * 40}" for seed, _, _ in self.ROWS]
        with schema_engine.begin() as connection:
            for (seed, edited, noc), fingerprint in zip(self.ROWS, fingerprints, strict=True):
                connection.execute(
                    text(
                        "INSERT INTO whatsapp_messages "
                        "(fingerprint, fingerprint_version, kind, message_timestamp, "
                        " sender_raw, sender_normalized, message_text, normalized_text, "
                        " edited, noc_origin) "
                        "VALUES (:f, 'whatsapp-message-v2', 'authored', now(), "
                        " :s, :s, :b, :b, :edited, :noc)"
                    ),
                    {
                        "f": fingerprint,
                        "s": f"sender-{seed}",
                        "b": f"body {seed}",
                        "edited": edited,
                        "noc": noc,
                    },
                )
        try:
            yield fingerprints
        finally:
            with schema_engine.begin() as connection:
                connection.execute(
                    text("DELETE FROM whatsapp_messages WHERE fingerprint LIKE 'phase171-%'")
                )

    def test_the_round_trip_preserves_identity_and_both_facts(
        self, schema_engine: Engine, alembic_config: Any, populated: list[str]
    ) -> None:
        def canonical() -> list[Any]:
            with schema_engine.connect() as connection:
                return connection.execute(
                    text(
                        "SELECT fingerprint, fingerprint_version, kind, sender_normalized, "
                        "normalized_text FROM whatsapp_messages "
                        "WHERE fingerprint LIKE 'phase171-%' ORDER BY fingerprint"
                    )
                ).all()

        def facts() -> list[Any]:
            with schema_engine.connect() as connection:
                return connection.execute(
                    text(
                        "SELECT fingerprint, edited, noc_origin FROM whatsapp_messages "
                        "WHERE fingerprint LIKE 'phase171-%' ORDER BY fingerprint"
                    )
                ).all()

        before_identity = canonical()
        before_facts = facts()
        assert len(before_identity) == 4

        command.downgrade(alembic_config, "0025_whatsapp_monitor_state")
        try:
            with schema_engine.connect() as connection:
                # Downgraded: the JSONB is back, rebuilt from the booleans.
                restored = connection.execute(
                    text(
                        "SELECT fingerprint, metadata FROM whatsapp_messages "
                        "WHERE fingerprint LIKE 'phase171-%' ORDER BY fingerprint"
                    )
                ).all()
                assert [
                    (row.fingerprint, row.metadata["edited"], row.metadata["noc_origin"])
                    for row in restored
                ] == [tuple(row) for row in before_facts]

                # And the dropped columns are back, with the only value
                # `updated_at` could ever have held.
                assert (
                    connection.execute(
                        text(
                            "SELECT count(*) FROM whatsapp_messages "
                            "WHERE fingerprint LIKE 'phase171-%' "
                            "AND updated_at = created_at AND reply_to_message_id IS NULL"
                        )
                    ).scalar_one()
                    == 4
                )
        finally:
            command.upgrade(alembic_config, "head")

        assert canonical() == before_identity, "a canonical identity changed"
        assert facts() == before_facts, "a provenance fact was lost or transposed"

    def test_the_removed_columns_are_gone(self, schema_engine: Engine) -> None:
        columns = {
            column["name"] for column in inspect(schema_engine).get_columns("whatsapp_messages")
        }

        assert {"edited", "noc_origin"} <= columns
        assert "metadata" not in columns
        assert "updated_at" not in columns
        assert "reply_to_message_id" not in columns

    def test_the_five_blocked_columns_remain(self, schema_engine: Engine) -> None:
        """The other half of the answer, asserted so it cannot be quietly lost.

        Each of these carries a guarantee documented in
        `docs/architecture/WHATSAPP_COLUMN_REVIEW.md`; removing one later
        without revisiting that document should fail here first.
        """
        columns = {
            column["name"] for column in inspect(schema_engine).get_columns("whatsapp_messages")
        }

        assert {
            "fingerprint",
            "fingerprint_version",
            "kind",
            "sender_normalized",
            "normalized_text",
        } <= columns


class TestSeedData:
    def test_only_lookup_values_were_seeded(self, schema_engine: Engine) -> None:
        """No fake operational data may ship in a migration."""
        with schema_engine.connect() as connection:
            counts: dict[str, Any] = {
                table: connection.execute(
                    text(f"SELECT count(*) FROM {table}")  # noqa: S608 - fixed table list
                ).scalar_one()
                for table in (
                    CHANGE_TABLE,
                    INCIDENT_TABLE,
                    PROBLEM_TABLE,
                    REQUEST_ITEM_TABLE,
                    "whatsapp_messages",
                    "people",
                    "dci_sites",
                    "dci_links",
                    "sync_state",
                )
            }
            change_types = connection.execute(
                text("SELECT count(*) FROM change_type_values")
            ).scalar_one()

        # Seven active ChangeForge types, plus the seven retired English keys
        # the pre-amendment classifications still point at. Deleting those to
        # make the count tidy would break a foreign key that is doing its job.
        assert change_types == 14, "seven active types plus seven retired legacy keys"
        assert all(value == 0 for value in counts.values()), (
            f"operational tables must ship empty, got {counts}"
        )
