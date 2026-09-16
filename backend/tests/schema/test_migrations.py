"""Migration integrity: constraints and indexes must actually exist.

Model definitions are not proof. These assertions read the live catalogue, so
a constraint that was defined in Python but never migrated is caught here.
"""

from __future__ import annotations

import json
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
            # Identity moved from `fingerprint` to `source_key` in 0027. What
            # the constraint guarantees - one row per canonical message - did
            # not move with it.
            ("whatsapp_messages", {"source_key"}),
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
    """0026 and 0027, exercised against rows rather than an empty table.

    0026 replaced a JSONB payload with typed booleans; 0027 replaced the
    SHA-256 fingerprint and six columns beside it with one ordered `source_key`.
    Both carry data, and a data-carrying migration that survives an empty schema
    by accident is exactly the case `TestChangeForgeDowngradeOnAPopulatedDatabase`
    exists for - this is the same reasoning applied to the same risk.
    """

    #: Four rows covering both provenance cases and both sender cases, so a
    #: backfill that transposed them, or defaulted one, fails rather than
    #: looking right. A NULL sender is the system-line case, which is what the
    #: dropped `kind` column recorded - see `downgrade` in 0027.
    ROWS = (
        ("a", True, "sender-a"),
        ("b", False, "sender-b"),
        ("c", True, None),
        ("d", False, None),
    )

    @pytest.fixture
    def populated(self, schema_engine: Engine) -> Iterator[list[int]]:
        # Distinct within-second ordinals at one instant, which is exactly what
        # `source_key` carries them for.
        keys = [(1_770_000_000 << 20) | index for index in range(len(self.ROWS))]
        with schema_engine.begin() as connection:
            for (seed, noc, sender), key in zip(self.ROWS, keys, strict=True):
                connection.execute(
                    text(
                        "INSERT INTO whatsapp_messages "
                        "(source_key, sender_raw, message_text, noc_origin) "
                        "VALUES (:k, :s, :b, :noc)"
                    ),
                    {"k": key, "s": sender, "b": f"body {seed}", "noc": noc},
                )
        try:
            yield keys
        finally:
            with schema_engine.begin() as connection:
                connection.execute(
                    text("DELETE FROM whatsapp_messages WHERE source_key = ANY(:keys)"),
                    {"keys": keys},
                )

    def test_the_round_trip_preserves_identity_and_both_facts(
        self, schema_engine: Engine, alembic_config: Any, populated: list[int]
    ) -> None:
        """Down to 0025 and back, across both 0026 and 0027, with rows present.

        What has to survive is not the schema shape - that is easy to check -
        but the *facts*: every canonical identity unchanged, the sender
        unchanged, and the provenance boolean still saying what it said.
        """

        def canonical() -> list[Any]:
            with schema_engine.connect() as connection:
                return connection.execute(
                    text(
                        "SELECT source_key, sender_raw, message_text, noc_origin "
                        "FROM whatsapp_messages WHERE source_key = ANY(:keys) ORDER BY source_key"
                    ),
                    {"keys": populated},
                ).all()

        before = canonical()
        assert len(before) == 4

        command.downgrade(alembic_config, "0025_whatsapp_monitor_state")
        try:
            with schema_engine.connect() as connection:
                # 0027's downgrade recovered `kind` exactly, from the only
                # thing that ever decided it.
                restored = connection.execute(
                    text(
                        "SELECT sender_raw, kind, message_timestamp FROM whatsapp_messages "
                        "WHERE fingerprint LIKE 'sourcekey:%' ORDER BY fingerprint"
                    )
                ).all()
                assert {(row.sender_raw is None, row.kind) for row in restored} == {
                    (True, "system"),
                    (False, "authored"),
                }
                assert all(row.message_timestamp is not None for row in restored)

                # 0026's downgrade rebuilt the JSONB from the booleans, and the
                # columns it had dropped are back.
                assert (
                    connection.execute(
                        text(
                            "SELECT count(*) FROM whatsapp_messages "
                            "WHERE fingerprint LIKE 'sourcekey:%' "
                            "AND updated_at = created_at AND reply_to_message_id IS NULL "
                            "AND (metadata->>'noc_origin') IS NOT NULL"
                        )
                    ).scalar_one()
                    == 4
                )
        finally:
            command.upgrade(alembic_config, "head")

        assert canonical() == before, "a canonical identity or fact changed"

    def test_the_removed_columns_are_gone(self, schema_engine: Engine) -> None:
        columns = {
            column["name"] for column in inspect(schema_engine).get_columns("whatsapp_messages")
        }

        assert "noc_origin" in columns
        assert "metadata" not in columns
        assert "updated_at" not in columns
        assert "reply_to_message_id" not in columns

    def test_the_seven_columns_0027_removed_are_gone(self, schema_engine: Engine) -> None:
        """This replaces `test_the_five_blocked_columns_remain`, deliberately.

        That test asserted these columns must *stay*, on the strength of
        `docs/architecture/WHATSAPP_COLUMN_REVIEW.md`, which recorded a
        considered decision to keep five of them. Phase 17.1 reversed that
        decision rather than working around it - identity moved to `source_key`,
        which made each of the five either derivable or meaningless - so the
        guard is inverted here and the document has been updated to match.
        Leaving the old assertion in place would have frozen a conclusion its
        own premise no longer holds.
        """
        columns = {
            column["name"] for column in inspect(schema_engine).get_columns("whatsapp_messages")
        }

        assert {
            "fingerprint",
            "fingerprint_version",
            "kind",
            "message_timestamp",
            "sender_normalized",
            "normalized_text",
            "edited",
        }.isdisjoint(columns)
        # And what replaced them.
        assert "source_key" in columns


class TestPublishedProjectionRepairOnDamagedData:
    """0030, against the damage 0029 leaves on the shape that produced it.

    0029 collapsed the copies the import-scoped identity had accumulated and
    kept the largest, on the stated assumption that a shorter copy's messages
    are a prefix of a longer one's. These fixtures are built the other way round
    on purpose - **overlapping but not nested**, which is what the live database
    actually held - because that is the only arrangement in which "keep the
    biggest" silently loses a canonical message.

    Everything here is driven through Alembic rather than by calling the
    migration's functions: a repair that only works when invoked by a test is
    not a repair of anything.
    """

    GROUPING = "whatsapp-conversation-v1"
    GAP = 1800
    #: A distinct epoch, so these rows cannot be confused with another test's.
    EPOCH = 1_800_000_000

    def key(self, minute: int, ordinal: int = 0) -> int:
        return ((self.EPOCH + minute * 60) << 20) | ordinal

    # -- seeding ------------------------------------------------------------

    def _clear(self, connection: Any) -> None:
        connection.execute(text("DELETE FROM conversation_group_messages"))
        connection.execute(text("DELETE FROM conversation_groups"))
        connection.execute(text("DELETE FROM whatsapp_message_occurrences"))
        connection.execute(text("DELETE FROM whatsapp_messages"))
        connection.execute(text("DELETE FROM whatsapp_sync_state"))
        connection.execute(text("DELETE FROM search_documents"))
        connection.execute(text("DELETE FROM search_index_generations"))
        connection.execute(text("DELETE FROM source_imports WHERE source_name = 'whatsapp'"))

    def _import(self, connection: Any, suffix: str) -> int:
        return connection.execute(
            text(
                "INSERT INTO source_imports (source_name, source_identifier, status, finished_at) "
                "VALUES ('whatsapp', :identifier, 'succeeded', NOW()) RETURNING id"
            ),
            {"identifier": f"whatsapp-parser-v2+whatsapp-message-v2:{suffix}"},
        ).scalar_one()

    def _message(self, connection: Any, key: int, body: str) -> int:
        return connection.execute(
            text(
                "INSERT INTO whatsapp_messages (source_key, sender_raw, message_text) "
                "VALUES (:key, 'tester', :body) RETURNING id"
            ),
            {"key": key, "body": body},
        ).scalar_one()

    def _occurrence(self, connection: Any, message_id: int, import_id: int, index: int) -> int:
        return connection.execute(
            text(
                "INSERT INTO whatsapp_message_occurrences "
                "(whatsapp_message_id, source_import_id, source_message_index) "
                "VALUES (:m, :i, :n) RETURNING id"
            ),
            {"m": message_id, "i": import_id, "n": index},
        ).scalar_one()

    def _legacy_group(
        self,
        connection: Any,
        *,
        import_id: int,
        start_index: int,
        members: list[tuple[int, int]],
    ) -> int:
        """One pre-0029 group: identified by its run and a position within it.

        ``members`` is (message id, occurrence id) in conversation order, which
        is what the membership table stores and what 0029 reads to derive the
        stable identity it replaces the run-scoped one with.
        """
        group_id = connection.execute(
            text(
                "INSERT INTO conversation_groups "
                "(group_type, algorithm_version, source_import_id, effective_gap_seconds, "
                " start_source_message_index, end_source_message_index, metadata) "
                "VALUES ('whatsapp_conversation', :version, :import_id, :gap, :start, :end, "
                "        CAST(:metadata AS jsonb)) RETURNING id"
            ),
            {
                "version": self.GROUPING,
                "import_id": import_id,
                "gap": self.GAP,
                "start": start_index,
                "end": start_index + len(members) - 1,
                "metadata": json.dumps(
                    {
                        "conversation_key": (
                            f"import={import_id}|{self.GROUPING}|gap={self.GAP}|start={start_index}"
                        )
                    }
                ),
            },
        ).scalar_one()
        for position, (message_id, occurrence_id) in enumerate(members):
            connection.execute(
                text(
                    "INSERT INTO conversation_group_messages "
                    "(conversation_group_id, whatsapp_message_id, "
                    " whatsapp_message_occurrence_id, position) "
                    "VALUES (:g, :m, :o, :p)"
                ),
                {"g": group_id, "m": message_id, "o": occurrence_id, "p": position},
            )
        return group_id

    def _publish(self, connection: Any, key: int) -> None:
        connection.execute(
            text(
                "INSERT INTO whatsapp_sync_state "
                "(stream_name, last_source_key, search_acked_source_key) "
                "VALUES ('default', :key, :key)"
            ),
            {"key": key},
        )

    @pytest.fixture
    def overlapping_not_nested(
        self, schema_engine: Engine, alembic_config: Any
    ) -> Iterator[dict[str, Any]]:
        """The live shape: four copies of one conversation, two of them richer.

        Copies A and B hold two messages that C and D do not, because those two
        were edited in a later export and the later export's grouping recorded
        the edited editions instead. D is the largest, so 0029 keeps D - and the
        two original messages, still canonical, belong to no published group at
        all.
        """
        command.downgrade(alembic_config, "0028_monitor_signature")
        seeded: dict[str, Any] = {}
        try:
            with schema_engine.begin() as connection:
                self._clear(connection)
                imports = [self._import(connection, f"seed-{n}") for n in range(4)]

                # The shared opening, then the pair that gets edited away, then
                # the tail every copy agrees on.
                opening = [self._message(connection, self.key(0), "opening")]
                edited_away = [
                    self._message(connection, self.key(1), "before the edit"),
                    self._message(connection, self.key(2), "also before the edit"),
                ]
                successors = [
                    self._message(connection, self.key(1, 1), "after the edit"),
                    self._message(connection, self.key(2, 1), "also after the edit"),
                ]
                tail = [
                    self._message(connection, self.key(3), "the afternoon continues"),
                    self._message(connection, self.key(4), "and nearly ends"),
                ]
                closing = [self._message(connection, self.key(5), "and ends")]

                def occurrences(import_id: int, message_ids: list[int]) -> list[tuple[int, int]]:
                    return [
                        (message_id, self._occurrence(connection, message_id, import_id, index))
                        for index, message_id in enumerate(message_ids)
                    ]

                # A and B: the exports that carry the original pair. Four and
                # five members - the same shape as the live 22 and 24.
                self._legacy_group(
                    connection,
                    import_id=imports[0],
                    start_index=0,
                    members=occurrences(imports[0], opening + edited_away + tail[:1]),
                )
                self._legacy_group(
                    connection,
                    import_id=imports[1],
                    start_index=0,
                    members=occurrences(imports[1], opening + edited_away + tail),
                )
                # C and D: the later exports, in which the pair was edited. Five
                # and six - so D is the largest, and the copies overlap without
                # any one of them containing another.
                later = opening + successors + tail
                self._legacy_group(
                    connection,
                    import_id=imports[2],
                    start_index=0,
                    members=occurrences(imports[2], later),
                )
                largest = self._legacy_group(
                    connection,
                    import_id=imports[3],
                    start_index=0,
                    members=occurrences(imports[3], later + closing),
                )
                self._publish(connection, self.key(5))
                seeded = {
                    "largest": largest,
                    "edited_away": edited_away,
                    "successors": successors,
                    "all_messages": opening + edited_away + successors + tail + closing,
                }
            yield seeded
        finally:
            with schema_engine.begin() as connection:
                self._clear(connection)
            command.upgrade(alembic_config, "head")

    # -- assertions ---------------------------------------------------------

    def membership(self, engine: Engine) -> list[Any]:
        with engine.connect() as connection:
            return connection.execute(
                text(
                    "SELECT gm.whatsapp_message_id, gm.conversation_group_id, gm.position, "
                    "       m.source_key, m.message_text "
                    "  FROM conversation_group_messages AS gm "
                    "  JOIN whatsapp_messages AS m ON m.id = gm.whatsapp_message_id "
                    " ORDER BY m.source_key"
                )
            ).all()

    def test_no_canonical_message_is_left_outside_the_projection(
        self, schema_engine: Engine, alembic_config: Any, overlapping_not_nested: dict[str, Any]
    ) -> None:
        """The invariant the boundary model implies, restored and checked.

        Not "the two we know about": every canonical message at or below the
        published boundary, which is what makes the published key mean what it
        says.
        """
        command.upgrade(alembic_config, "head")

        rows = self.membership(schema_engine)
        held = [row.whatsapp_message_id for row in rows]

        assert set(held) == set(overlapping_not_nested["all_messages"]), (
            "every canonical message at or below the published boundary must belong "
            "to a published group"
        )
        assert len(held) == len(set(held)), "and to exactly one of them"

    def test_the_messages_the_collapse_dropped_are_back(
        self, schema_engine: Engine, alembic_config: Any, overlapping_not_nested: dict[str, Any]
    ) -> None:
        """The two the largest copy did not have, in the surviving group."""
        command.upgrade(alembic_config, "head")

        rows = self.membership(schema_engine)
        restored = {
            row.whatsapp_message_id: row.conversation_group_id
            for row in rows
            if row.whatsapp_message_id in overlapping_not_nested["edited_away"]
        }
        assert set(restored) == set(overlapping_not_nested["edited_away"])
        assert set(restored.values()) == {overlapping_not_nested["largest"]}

    def test_the_conversation_still_reads_in_the_order_it_happened(
        self, schema_engine: Engine, alembic_config: Any, overlapping_not_nested: dict[str, Any]
    ) -> None:
        """A restored message goes where it belongs, not at the end.

        Every reader orders a conversation by `position`, so a repair that
        appended would show a message from the start of the afternoon after the
        one that closed it.
        """
        command.upgrade(alembic_config, "head")

        rows = self.membership(schema_engine)
        positions = [row.position for row in rows]
        assert positions == sorted(positions), "position must follow source order"
        assert positions == list(range(len(positions))), "and stay dense"

    def test_the_group_bounds_follow_what_it_now_holds(
        self, schema_engine: Engine, alembic_config: Any, overlapping_not_nested: dict[str, Any]
    ) -> None:
        command.upgrade(alembic_config, "head")

        with schema_engine.connect() as connection:
            row = connection.execute(
                text(
                    "SELECT g.started_at, g.ended_at, "
                    "       (SELECT to_timestamp(min(m.source_key) >> 20) "
                    "          FROM conversation_group_messages gm "
                    "          JOIN whatsapp_messages m ON m.id = gm.whatsapp_message_id "
                    "         WHERE gm.conversation_group_id = g.id) AS first_at, "
                    "       (SELECT to_timestamp(max(m.source_key) >> 20) "
                    "          FROM conversation_group_messages gm "
                    "          JOIN whatsapp_messages m ON m.id = gm.whatsapp_message_id "
                    "         WHERE gm.conversation_group_id = g.id) AS last_at "
                    "  FROM conversation_groups g WHERE g.id = :id"
                ),
                {"id": overlapping_not_nested["largest"]},
            ).one()

        assert row.started_at == row.first_at
        assert row.ended_at == row.last_at

    def test_the_search_acknowledgement_stops_claiming_it_is_level(
        self, schema_engine: Engine, alembic_config: Any, overlapping_not_nested: dict[str, Any]
    ) -> None:
        """0029 re-identified every conversation and acknowledged nothing about it.

        The watermark said the index was level with the projection while every
        indexed conversation answered under a name the projection had stopped
        using. Cleared, the next cycle owes the work - and the work is the two
        conversations, not the corpus.
        """
        command.upgrade(alembic_config, "head")

        with schema_engine.connect() as connection:
            row = connection.execute(
                text(
                    "SELECT published_source_key, search_acked_source_key "
                    "  FROM whatsapp_sync_state WHERE stream_name = 'default'"
                )
            ).one()

        assert row.published_source_key is not None, "0029 still publishes the projection"
        assert row.search_acked_source_key is None, "the index is owed, and must say so"

    # -- the cases that must not change anything ----------------------------

    @pytest.fixture
    def nested(self, schema_engine: Engine, alembic_config: Any) -> Iterator[int]:
        """The arrangement 0029 assumed: each copy a prefix of the next.

        Here "keep the biggest" really is lossless, so 0030 has nothing to do -
        and a repair that writes anyway would be inventing membership.
        """
        command.downgrade(alembic_config, "0028_monitor_signature")
        try:
            with schema_engine.begin() as connection:
                self._clear(connection)
                imports = [self._import(connection, f"nested-{n}") for n in range(3)]
                messages = [
                    self._message(connection, self.key(index), f"line {index}")
                    for index in range(4)
                ]
                for count, import_id in enumerate(imports, start=2):
                    self._legacy_group(
                        connection,
                        import_id=import_id,
                        start_index=0,
                        members=[
                            (
                                message_id,
                                self._occurrence(connection, message_id, import_id, position),
                            )
                            for position, message_id in enumerate(messages[:count])
                        ],
                    )
                self._publish(connection, self.key(3))
            yield len(messages)
        finally:
            with schema_engine.begin() as connection:
                self._clear(connection)
            command.upgrade(alembic_config, "head")

    def test_nested_copies_need_no_repair(
        self, schema_engine: Engine, alembic_config: Any, nested: int
    ) -> None:
        command.upgrade(alembic_config, "head")

        with schema_engine.connect() as connection:
            groups = connection.execute(
                text("SELECT count(*) FROM conversation_groups")
            ).scalar_one()
            members = connection.execute(
                text("SELECT count(*) FROM conversation_group_messages")
            ).scalar_one()

        assert groups == 1, "0029 still collapses the copies"
        assert members == nested, "the largest copy already held everything"

    def test_the_identity_transition_alone_is_enough_to_owe_the_index(
        self, schema_engine: Engine, alembic_config: Any, nested: int
    ) -> None:
        """M02 on its own, with no membership to repair.

        Nothing here is damaged in the way the fixtures above are: the copies
        nest, so the collapse loses nothing. What is still untrue is the
        acknowledgement. 0029 renamed every conversation, the generation that is
        answering queries holds documents under the old names, and the watermark
        reports the index level with the projection. That claim is the defect,
        independent of membership.
        """
        with schema_engine.begin() as connection:
            generation = connection.execute(
                text(
                    "INSERT INTO search_index_generations "
                    "(compatibility_key, status, embedding_backend, embedding_model, "
                    " dimension, document_version, activated_at) "
                    "VALUES ('test-key', 'active', 'deterministic-fake', 'fake', 16, "
                    "        'search-documents-v2', NOW()) RETURNING id"
                )
            ).scalar_one()
            connection.execute(
                text(
                    "INSERT INTO search_documents "
                    "(generation_id, source_kind, source_table, source_identity, "
                    " document_hash, document_version, status) "
                    "VALUES (:g, 'whatsapp', 'conversation_groups', :identity, "
                    "        'hash', 'search-whatsapp-conversation-v1', 'current')"
                ),
                # The import-scoped name 0029 abolished, which is exactly what
                # the live index was found holding.
                {"g": generation, "identity": f"import=1|{self.GROUPING}|gap={self.GAP}|start=0"},
            )

        command.upgrade(alembic_config, "head")

        with schema_engine.connect() as connection:
            row = connection.execute(
                text(
                    "SELECT published_source_key, search_acked_source_key "
                    "  FROM whatsapp_sync_state WHERE stream_name = 'default'"
                )
            ).one()
            members = connection.execute(
                text("SELECT count(*) FROM conversation_group_messages")
            ).scalar_one()

        assert members == nested, "no membership was invented to justify the correction"
        assert row.published_source_key is not None
        assert row.search_acked_source_key is None, "the identity transition is owed"

    @pytest.fixture
    def orphan_beyond_the_gap(self, schema_engine: Engine, alembic_config: Any) -> Iterator[None]:
        """An unattached message hours away from the conversation it would join.

        Range containment alone would put it there, and the grouping algorithm
        never would. The migration has to refuse rather than write a projection
        its own rules forbid.
        """
        command.downgrade(alembic_config, "0028_monitor_signature")
        try:
            with schema_engine.begin() as connection:
                self._clear(connection)
                import_id = self._import(connection, "gap")
                # The group spans the whole afternoon, so the published boundary
                # it seeds covers the unattached message too - which is what puts
                # that message in scope for the repair in the first place.
                attached = [
                    self._message(connection, self.key(minute), f"line {minute}")
                    for minute in (0, 1, 2, 200)
                ]
                self._legacy_group(
                    connection,
                    import_id=import_id,
                    start_index=0,
                    members=[
                        (message_id, self._occurrence(connection, message_id, import_id, position))
                        for position, message_id in enumerate(attached)
                    ],
                )
                # Two hours from either neighbour, with a thirty-minute gap: a
                # different conversation by every rule the system has.
                self._message(connection, self.key(120), "much later, and alone")
                self._publish(connection, self.key(200))
            yield None
        finally:
            with schema_engine.begin() as connection:
                self._clear(connection)
            command.upgrade(alembic_config, "head")

    def test_a_placement_the_grouping_rule_forbids_is_refused(
        self, schema_engine: Engine, alembic_config: Any, orphan_beyond_the_gap: None
    ) -> None:
        with pytest.raises(Exception, match="grouping gap"):
            command.upgrade(alembic_config, "head")

        with schema_engine.connect() as connection:
            revision = connection.execute(
                text("SELECT version_num FROM alembic_version")
            ).scalar_one()
            members = connection.execute(
                text("SELECT count(*) FROM conversation_group_messages")
            ).scalar_one()

        assert revision != "0030_repair_published_projection", "the repair must not be recorded"
        assert members == 4, "and it must have written no membership at all"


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
