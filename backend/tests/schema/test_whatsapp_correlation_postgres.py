"""Conversation grouping and ServiceNow correlation against real PostgreSQL.

A real database, real constraints, and no network at all. What is under test
is almost entirely relational behaviour - which import is selected, which
occurrence belongs to which group, which (message, record) pairs exist and
what evidence holds them up - so a mocked repository would prove nothing.

The fixtures build the world explicitly rather than going through the Phase 08
parser: these tests are about correlation, and constructing timestamps and
occurrence positions directly is what makes the boundary cases legible.
"""

from __future__ import annotations

import json
from collections.abc import Iterator
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from typing import Any

import pytest
from sqlalchemy import Engine, text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session, sessionmaker

from app.models.servicenow import (
    CHANGE_TABLE,
    CHANGE_U_STATE_CANCELED,
    INCIDENT_TABLE,
    PROBLEM_TABLE,
    REQUEST_ITEM_TABLE,
)
from app.services.whatsapp import repository as ingestion
from app.services.whatsapp.source_key import encode
from app.services.whatsapp.types import MESSAGE_VERSION, PARSER_VERSION
from app.services.whatsapp_correlation.exceptions import (
    ImportNotEligibleError,
    NoEligibleImportError,
)
from app.services.whatsapp_correlation.service import (
    CorrelationOutcome,
    WhatsAppCorrelationService,
)
from app.services.whatsapp_correlation.types import (
    CONFIDENCE_CONTEXT,
    CONFIDENCE_EXPLICIT,
    EVIDENCE_OWNER,
    GROUPING_VERSION,
    SIGNAL_CONVERSATION_CONTEXT,
    SIGNAL_EXPLICIT_NUMBER,
    SIGNAL_EXPLICIT_SYS_ID,
    GroupingConfig,
)

pytestmark = pytest.mark.integration

BASE = datetime(2026, 8, 13, 9, 0, tzinfo=UTC)

CHANGE_NUMBER = "CHG0012345"
INCIDENT_NUMBER = "INC0010001"
PROBLEM_NUMBER = "PRB0040001"
REQUEST_NUMBER = "RITM0010002"

#: Test sys_ids are real 32-character hex, so the extractor treats them the
#: way it treats a production one. The shared prefix makes cleanup exact.
TEST_SYS_ID_PREFIX = "0000000000000000000000000000"


def sys_id(index: int) -> str:
    return f"{index:032x}"


@pytest.fixture
def session_factory(schema_engine: Engine) -> Iterator[sessionmaker[Session]]:
    yield sessionmaker(bind=schema_engine, expire_on_commit=False)


@pytest.fixture(autouse=True)
def clean_tables(schema_engine: Engine) -> Iterator[None]:
    def wipe() -> None:
        with schema_engine.begin() as connection:
            connection.execute(text("DELETE FROM message_record_links"))
            connection.execute(text("DELETE FROM conversation_group_messages"))
            connection.execute(text("DELETE FROM conversation_groups"))
            connection.execute(text("DELETE FROM whatsapp_message_occurrences"))
            connection.execute(text("DELETE FROM whatsapp_messages"))
            # Every import these tests create carries a zero-padded digest, so
            # this removes them whatever source name they were filed under.
            connection.execute(
                text(
                    "DELETE FROM source_imports WHERE source_name = 'whatsapp' "
                    "OR content_hash LIKE :d"
                ),
                {"d": f"{'0' * 20}%"},
            )
            for table in (CHANGE_TABLE, INCIDENT_TABLE, PROBLEM_TABLE, REQUEST_ITEM_TABLE):
                connection.execute(
                    text(f"DELETE FROM {table} WHERE sys_id LIKE :p"),  # noqa: S608
                    {"p": f"{TEST_SYS_ID_PREFIX}%"},
                )
            connection.execute(
                text("DELETE FROM source_records WHERE source_record_id LIKE :p"),
                {"p": f"{TEST_SYS_ID_PREFIX}%"},
            )

    wipe()
    yield
    wipe()


# -- building the world -----------------------------------------------------


@dataclass
class World:
    """Explicit fixture builder. Everything it writes is committed."""

    factory: sessionmaker[Session]
    _imports: int = 0
    _messages: int = 0
    _records: int = 0
    #: Ordinals already handed out per epoch second, so two messages placed at
    #: the same instant get different keys instead of colliding on the unique
    #: constraint. `source_key` is `(epoch_seconds << 20) | ordinal`, and the
    #: ordinal is exactly the "two messages in one second" case it exists for.
    _ordinals: dict[int, int] = field(default_factory=dict)

    def source_key(self, minutes: float) -> int:
        """A distinct key at `BASE + minutes`, in the order calls are made."""
        moment = BASE + timedelta(minutes=minutes)
        second = int(moment.timestamp())
        ordinal = self._ordinals.get(second, 0)
        self._ordinals[second] = ordinal + 1
        return encode(moment, ordinal)

    def whatsapp_import(
        self,
        *,
        status: str = ingestion.STATUS_SUCCEEDED,
        parser_version: str = PARSER_VERSION,
        message_version: str = MESSAGE_VERSION,
        finished_minutes: int = 0,
        source_name: str = ingestion.SOURCE_WHATSAPP,
        source_identifier: str | None = None,
    ) -> int:
        self._imports += 1
        digest = f"{self._imports:064x}"
        # Built by the production helper rather than by restating its format.
        # The literal that used to be here drifted the moment Phase 17.1 added
        # the noise version to the identifier: every import this fixture wrote
        # became invisible to the selector, and forty tests failed describing
        # symptoms of a fixture rather than of the code under test.
        identifier = source_identifier or (
            f"{ingestion.source_identifier_prefix(parser_version, message_version)}{digest}"
            if source_name == ingestion.SOURCE_WHATSAPP
            else digest
        )
        with self.factory() as session:
            row = session.execute(
                text(
                    "INSERT INTO source_imports (source_name, source_identifier, "
                    "content_hash, status, started_at, finished_at, metadata) "
                    "VALUES (:s, :i, :h, :st, :started, :finished, :meta) RETURNING id"
                ),
                {
                    "s": source_name,
                    "i": identifier,
                    "h": digest,
                    "st": status,
                    "started": BASE,
                    "finished": BASE + timedelta(minutes=finished_minutes),
                    "meta": json.dumps(
                        {
                            "parser_version": parser_version,
                            "message_version": message_version,
                        }
                    ),
                },
            ).scalar_one()
            session.commit()
        return row

    def message(self, body: str, minutes: float, *, kind: str = "authored") -> int:
        """One canonical message.

        `kind` reads the way the export does - "authored" or "system" - but it
        no longer writes a column. The parser *defines* kind as
        `SYSTEM if sender_raw is None else AUTHORED`, so what distinguishes a
        system line in the database is that it has no sender, and that is what
        this writes. Keeping the argument keeps the call sites legible.
        """
        self._messages += 1
        with self.factory() as session:
            row = session.execute(
                text(
                    "INSERT INTO whatsapp_messages (source_key, sender_raw, message_text) "
                    "VALUES (:k, :s, :b) RETURNING id"
                ),
                {
                    "k": self.source_key(minutes),
                    "s": "Alice" if kind == "authored" else None,
                    "b": body,
                },
            ).scalar_one()
            session.commit()
        return row

    def occurrence(self, source_import_id: int, index: int, message_id: int) -> int:
        with self.factory() as session:
            row = session.execute(
                text(
                    "INSERT INTO whatsapp_message_occurrences (whatsapp_message_id, "
                    "source_import_id, source_message_index) VALUES (:m, :i, :x) RETURNING id"
                ),
                {"m": message_id, "i": source_import_id, "x": index},
            ).scalar_one()
            session.commit()
        return row

    def say(
        self,
        source_import_id: int,
        index: int,
        minutes: float,
        body: str,
        *,
        kind: str = "authored",
        message_id: int | None = None,
    ) -> int:
        """One message at one position. Reuses a canonical row if given one."""
        if message_id is None:
            message_id = self.message(body, minutes, kind=kind)
        self.occurrence(source_import_id, index, message_id)
        return message_id

    def record(
        self,
        table: str,
        number: str | None,
        *,
        state: str | None = None,
        register: bool = True,
    ) -> tuple[str, int | None]:
        """A mirror row plus, unless suppressed, its cross-source identity.

        ``state`` is the caller's *concept* - the lifecycle value - and lands in
        whichever column this mirror keeps it in. Change was realigned onto the
        instance's custom ``u_state``; the other three keep the built-in
        ``state``. Hardcoding one name here would write to a column
        ``change_request`` does not have.
        """
        self._records += 1
        record_sys_id = sys_id(self._records)
        lifecycle_column = "u_state" if table == CHANGE_TABLE else "state"
        with self.factory() as session:
            session.execute(
                text(
                    f"INSERT INTO {table} "  # noqa: S608
                    f"(sys_id, sys_updated_on, number, {lifecycle_column}) "
                    "VALUES (:id, :ts, :n, :st)"
                ),
                {"id": record_sys_id, "ts": BASE, "n": number, "st": state},
            )
            source_record_id = None
            if register:
                source_record_id = session.execute(
                    text(
                        "INSERT INTO source_records (source_name, source_table, "
                        "source_record_id, source_record_number) "
                        "VALUES ('servicenow', :t, :id, :n) RETURNING id"
                    ),
                    {"t": table, "id": record_sys_id, "n": number},
                ).scalar_one()
            session.commit()
        return record_sys_id, source_record_id


@pytest.fixture
def world(session_factory: sessionmaker[Session]) -> World:
    return World(factory=session_factory)


def run(
    session_factory: sessionmaker[Session],
    *,
    dry_run: bool = False,
    source_import_id: int | None = None,
    gap_minutes: int = 30,
    grouping_version: str = GROUPING_VERSION,
    batch_size: int = 500,
    resolve_batch: int = 500,
    parser_version: str = PARSER_VERSION,
    message_version: str = MESSAGE_VERSION,
) -> CorrelationOutcome:
    service = WhatsAppCorrelationService(
        session_factory,
        config=GroupingConfig(
            gap=timedelta(minutes=gap_minutes), grouping_version=grouping_version
        ),
        parser_version=parser_version,
        message_version=message_version,
        batch_size=batch_size,
        resolve_batch=resolve_batch,
    )
    return service.run(dry_run=dry_run, source_import_id=source_import_id)


# -- reading it back --------------------------------------------------------


def count(db: Session, table: str, where: str = "") -> int:
    clause = f" WHERE {where}" if where else ""
    return db.execute(text(f"SELECT count(*) FROM {table}{clause}")).scalar_one()  # noqa: S608


def groups(db: Session) -> list[Any]:
    return db.execute(
        text(
            "SELECT id, source_import_id, algorithm_version, effective_gap_seconds, "
            "start_source_message_index, end_source_message_index, started_at, ended_at, "
            "group_type, metadata FROM conversation_groups "
            "ORDER BY source_import_id, start_source_message_index"
        )
    ).all()


def members(db: Session, group_id: int) -> list[Any]:
    return db.execute(
        text(
            "SELECT m.position, m.whatsapp_message_id, m.whatsapp_message_occurrence_id, "
            "o.source_message_index FROM conversation_group_messages m "
            "JOIN whatsapp_message_occurrences o "
            "  ON o.id = m.whatsapp_message_occurrence_id "
            "WHERE m.conversation_group_id = :g ORDER BY m.position"
        ),
        {"g": group_id},
    ).all()


def links(db: Session) -> list[Any]:
    return db.execute(
        text(
            "SELECT whatsapp_message_id, source_record_id, confidence, "
            "correlation_status, evidence FROM message_record_links "
            "ORDER BY whatsapp_message_id, source_record_id"
        )
    ).all()


def signal_kinds(evidence: dict[str, Any]) -> set[str]:
    return {signal["kind"] for signal in evidence["signals"]}


def linked_records(db: Session, message_id: int) -> set[int]:
    return {row.source_record_id for row in links(db) if row.whatsapp_message_id == message_id}


# -- A, B: which snapshot ---------------------------------------------------


class TestSnapshotSelection:
    def test_an_import_under_an_older_noise_policy_stays_eligible(
        self, session_factory: sessionmaker[Session], world: World, db: Session
    ) -> None:
        """Eligibility is about message *identity*, not about the noise policy.

        This is a real regression, caught on live data. Phase 17.1 added the
        ingestion-noise version to the import identifier - correctly, so that a
        deliberate policy change can reprocess identical bytes. The selector
        matched imports on that whole identifier, so the moment the constant
        existed, every previously-imported export stopped matching: a perfectly
        healthy projection was orphaned and the page reading it went empty
        without a single row moving.

        A different noise policy does not corrupt identity. A different parser
        or fingerprint scheme does, which is what the check is for and what
        `test_an_import_under_other_semantics_is_never_selected` pins.
        """
        legacy = world.whatsapp_import(
            # The two-part form written before the noise version existed.
            source_identifier=f"{PARSER_VERSION}+{MESSAGE_VERSION}:{'a' * 64}",
        )
        world.say(legacy, 0, 0, "written under the old ingestion policy")

        outcome = run(session_factory)

        assert outcome.source_import_id == legacy
        assert outcome.counters.occurrences_scanned == 1

    def test_a_version_that_merely_shares_a_prefix_is_not_eligible(
        self, session_factory: sessionmaker[Session], world: World, db: Session
    ) -> None:
        """`whatsapp-message-v20` is not `whatsapp-message-v2`.

        Accepting both prefix forms is what makes the legacy identifier
        eligible; requiring the separator after the stem is what stops that
        widening into a substring match on a version number.
        """
        world.whatsapp_import(
            source_identifier=f"{PARSER_VERSION}+{MESSAGE_VERSION}0:{'b' * 64}",
        )

        with pytest.raises(NoEligibleImportError):
            run(session_factory)

    def test_the_newest_eligible_import_is_selected(
        self, session_factory: sessionmaker[Session], world: World, db: Session
    ) -> None:
        older = world.whatsapp_import(finished_minutes=0)
        newer = world.whatsapp_import(finished_minutes=60)
        world.say(older, 0, 0, "old export line")
        world.say(newer, 0, 0, "new export line")

        outcome = run(session_factory)

        assert outcome.source_import_id == newer
        # Both messages, not just the newer import's.
        #
        # This assertion used to be `== 1`, and the change is Phase 17.1 §25.
        # Selecting the newest import still decides which run the grouping is
        # attributed to; it no longer decides *which messages exist*. An import
        # now records only the messages it introduced, so reading one import
        # would mean the conversation was whatever the last upload happened to
        # add - and every message older than it would disappear from the Big
        # Project page and the search index.
        assert outcome.counters.occurrences_scanned == 2

    def test_an_overlapping_older_export_is_not_processed_twice(
        self, session_factory: sessionmaker[Session], world: World, db: Session
    ) -> None:
        """Exports overlap by design; only one of them is the snapshot.

        The same canonical message sits in both imports. Correlating every
        occurrence row in the database would count that afternoon twice.
        """
        _, record = world.record(CHANGE_TABLE, CHANGE_NUMBER)
        older = world.whatsapp_import(finished_minutes=0)
        newer = world.whatsapp_import(finished_minutes=60)
        shared = world.say(older, 0, 0, f"closing {CHANGE_NUMBER}")
        world.say(newer, 0, 0, f"closing {CHANGE_NUMBER}", message_id=shared)

        outcome = run(session_factory)

        assert outcome.counters.occurrences_scanned == 1
        assert count(db, "conversation_groups") == 1
        assert len(links(db)) == 1

    def test_a_failed_import_is_never_selected(
        self, session_factory: sessionmaker[Session], world: World
    ) -> None:
        world.whatsapp_import(status=ingestion.STATUS_FAILED, finished_minutes=60)

        with pytest.raises(NoEligibleImportError, match="No successful WhatsApp import"):
            run(session_factory)

    def test_an_import_under_other_semantics_is_never_selected(
        self, session_factory: sessionmaker[Session], world: World
    ) -> None:
        # Rows written under a different fingerprint scheme are history, not
        # current operational messages.
        world.whatsapp_import(message_version="whatsapp-message-v0", finished_minutes=60)

        with pytest.raises(NoEligibleImportError):
            run(session_factory)

    def test_an_explicit_valid_override_is_honoured(
        self, session_factory: sessionmaker[Session], world: World
    ) -> None:
        older = world.whatsapp_import(finished_minutes=0)
        newer = world.whatsapp_import(finished_minutes=60)
        world.say(older, 0, 0, "old export line")
        world.say(newer, 0, 0, "new export line")

        assert run(session_factory, source_import_id=older).source_import_id == older

    def test_an_override_pointing_at_a_failed_import_is_refused(
        self, session_factory: sessionmaker[Session], world: World
    ) -> None:
        failed = world.whatsapp_import(status=ingestion.STATUS_FAILED)

        with pytest.raises(ImportNotEligibleError, match="status 'failed'"):
            run(session_factory, source_import_id=failed)

    def test_an_override_pointing_at_another_source_is_refused(
        self, session_factory: sessionmaker[Session], world: World
    ) -> None:
        foreign = world.whatsapp_import(source_name="servicenow")

        with pytest.raises(ImportNotEligibleError, match="not WhatsApp"):
            run(session_factory, source_import_id=foreign)

    @pytest.mark.parametrize(
        "semantics",
        [
            {"parser_version": "whatsapp-parser-v0"},
            {"message_version": "whatsapp-message-v0"},
            {
                "parser_version": "whatsapp-parser-v0",
                "message_version": "whatsapp-message-v0",
            },
        ],
        ids=["old parser", "old fingerprint", "both old"],
    )
    def test_an_override_under_other_semantics_is_refused(
        self, session_factory: sessionmaker[Session], world: World, semantics: dict[str, str]
    ) -> None:
        """Either version alone is enough to make an import ineligible.

        Parsing decides what the messages are; fingerprinting decides what
        makes two of them the same. A projection built across a change in
        either is built on identities this run does not share.
        """
        stale = world.whatsapp_import(**semantics)

        with pytest.raises(ImportNotEligibleError, match="different ingestion semantics"):
            run(session_factory, source_import_id=stale)

    @pytest.mark.parametrize(
        "semantics",
        [
            {"parser_version": "whatsapp-parser-v0"},
            {"message_version": "whatsapp-message-v0"},
        ],
        ids=["old parser", "old fingerprint"],
    )
    def test_neither_old_version_is_reachable_by_default_either(
        self, session_factory: sessionmaker[Session], world: World, semantics: dict[str, str]
    ) -> None:
        # Even as the only import in the database, and even as the newest.
        world.whatsapp_import(finished_minutes=999, **semantics)

        with pytest.raises(NoEligibleImportError):
            run(session_factory)

    def test_another_sources_import_is_ignored_even_if_its_identifier_collides(
        self, session_factory: sessionmaker[Session], world: World
    ) -> None:
        """`source_name` is a predicate in its own right, not a formality.

        `UNIQUE(source_name, source_identifier)` is scoped per source, so
        another subsystem may legitimately file an import under a string that
        looks exactly like WhatsApp ingestion semantics. This one is also
        newer, so it would win on ordering alone.
        """
        whatsapp = world.whatsapp_import(finished_minutes=0)
        world.say(whatsapp, 0, 0, "the real conversation")
        world.whatsapp_import(
            source_name="servicenow",
            finished_minutes=600,
            source_identifier=(
                f"{ingestion.source_identifier_prefix(PARSER_VERSION, MESSAGE_VERSION)}{'f' * 64}"
            ),
        )

        assert run(session_factory).source_import_id == whatsapp

    def test_a_tie_on_finish_time_is_broken_deterministically(
        self, session_factory: sessionmaker[Session], world: World
    ) -> None:
        """Selection must not depend on which row PostgreSQL returns first.

        Two imports finishing in the same instant is ordinary at second
        precision. The later id wins, so repeated runs agree.
        """
        first = world.whatsapp_import(finished_minutes=60)
        second = world.whatsapp_import(finished_minutes=60)
        world.say(first, 0, 0, "from the earlier import")
        world.say(second, 0, 0, "from the later import")

        chosen = {run(session_factory).source_import_id for _ in range(3)}

        assert chosen == {max(first, second)}

    def test_an_override_pointing_at_nothing_is_refused(
        self, session_factory: sessionmaker[Session], world: World
    ) -> None:
        with pytest.raises(ImportNotEligibleError, match="does not exist"):
            run(session_factory, source_import_id=999_999_999)


# -- AG: fingerprint-version isolation --------------------------------------


class TestFingerprintIsolation:
    def test_one_real_world_message_still_gets_one_canonical_link(
        self, session_factory: sessionmaker[Session], world: World, db: Session
    ) -> None:
        """The hazard the scheme isolation existed for, prevented structurally.

        The old rule was "only the selected import's messages are in the
        projection", and it protected against one real-world message being
        counted twice: under a fingerprint identity, the same message ingested
        under two schemes was two canonical rows, and grouping both would give
        one afternoon two links.

        Two things changed, and together they replace the rule:

        * `source_key` is structural, so the same message under any scheme is
          one canonical row - there is no second row to exclude;
        * the projection now spans every import (§25), because an import holds
          only the messages it introduced and excluding the others would delete
          the corpus's history from the page rather than protect it.

        So this asserts what the isolation was actually for: one message, one
        link, however many imports it appears in.
        """
        _, record = world.record(CHANGE_TABLE, CHANGE_NUMBER)
        legacy = world.whatsapp_import(message_version="whatsapp-message-v0", finished_minutes=0)
        current = world.whatsapp_import(finished_minutes=60)
        # One canonical row, reached from both imports - which is exactly what
        # re-importing an export under new semantics produces now.
        shared = world.say(legacy, 0, 0, f"closing {CHANGE_NUMBER}")
        world.say(current, 0, 0, f"closing {CHANGE_NUMBER}", message_id=shared)

        outcome = run(session_factory)

        assert outcome.source_import_id == current
        assert linked_records(db, shared) == {record}
        assert len(links(db)) == 1


# -- C-G: grouping ----------------------------------------------------------


class TestGrouping:
    def test_a_burst_becomes_one_conversation(
        self, session_factory: sessionmaker[Session], world: World, db: Session
    ) -> None:
        import_id = world.whatsapp_import()
        for index, minutes in enumerate((0, 5, 12)):
            world.say(import_id, index, minutes, f"line {index}")

        run(session_factory)

        stored = groups(db)
        assert len(stored) == 1
        assert (stored[0].start_source_message_index, stored[0].end_source_message_index) == (0, 2)
        assert stored[0].effective_gap_seconds == 1800
        assert stored[0].algorithm_version == GROUPING_VERSION

    def test_a_long_silence_splits_the_timeline(
        self, session_factory: sessionmaker[Session], world: World, db: Session
    ) -> None:
        import_id = world.whatsapp_import()
        for index, minutes in enumerate((0, 5, 120, 125)):
            world.say(import_id, index, minutes, f"line {index}")

        run(session_factory)

        assert [(g.start_source_message_index, g.end_source_message_index) for g in groups(db)] == [
            (0, 1),
            (2, 3),
        ]

    def test_exactly_at_the_threshold_stays_together(
        self, session_factory: sessionmaker[Session], world: World, db: Session
    ) -> None:
        import_id = world.whatsapp_import()
        world.say(import_id, 0, 0, "first")
        world.say(import_id, 1, 30, "second")

        run(session_factory)

        assert count(db, "conversation_groups") == 1

    def test_membership_is_occurrence_based_and_ordered(
        self, session_factory: sessionmaker[Session], world: World, db: Session
    ) -> None:
        import_id = world.whatsapp_import()
        for index in range(3):
            world.say(import_id, index, index, f"line {index}")

        run(session_factory)

        rows = members(db, groups(db)[0].id)
        assert [row.position for row in rows] == [0, 1, 2]
        assert [row.source_message_index for row in rows] == [0, 1, 2]
        assert all(row.whatsapp_message_occurrence_id is not None for row in rows)

    def test_equal_timestamps_keep_occurrence_order(
        self, session_factory: sessionmaker[Session], world: World, db: Session
    ) -> None:
        # Minute precision makes ties ordinary; the export's order is the
        # only authority for what came first.
        import_id = world.whatsapp_import()
        for index in range(3):
            world.say(import_id, index, 0, f"line {index}")

        run(session_factory)

        rows = members(db, groups(db)[0].id)
        assert [row.source_message_index for row in rows] == [0, 1, 2]

    def test_one_canonical_message_takes_one_place_in_the_conversation(
        self, session_factory: sessionmaker[Session], world: World, db: Session
    ) -> None:
        """A stronger guarantee than the one this replaces.

        It used to assert the opposite: one canonical row occupying *two*
        membership positions, which is why membership had to stop being keyed on
        the message. Two identical lines in one minute shared a fingerprint, so
        they were one row at two positions, and a message-keyed constraint would
        have silently dropped the second.

        Neither half of that is true now. Two identical lines get two
        `source_key` values and so are two messages; and a canonical row reached
        through several occurrences enters the grouping stream once, because the
        stream is deduplicated on the message. One canonical message is in
        exactly one conversation - which is what the repeat-conflict machinery
        used to have to reconcile after the fact.
        """
        import_id = world.whatsapp_import()
        repeated = world.say(import_id, 0, 0, "on it")
        # The same canonical row, reached again through a second occurrence.
        world.say(import_id, 1, 0, "on it", message_id=repeated)

        run(session_factory)

        rows = members(db, groups(db)[0].id)
        assert len(rows) == 1
        assert rows[0].whatsapp_message_id == repeated

    def test_the_stream_is_chronological_whatever_order_rows_were_written_in(
        self, session_factory: sessionmaker[Session], world: World, db: Session
    ) -> None:
        """A backwards step cannot reach the grouper any more.

        This used to assert `timestamp_regressions == 1`: occurrences were read
        in the export's own positional order, so an out-of-order timestamp
        arrived out of order, and the grouper refused to reorder it - closing
        the window instead, because gap arithmetic across a backwards step is
        meaningless.

        The stream is ordered by `source_key` now, which *is* the timestamp, so
        it is chronological by construction. The third occurrence below is
        written last and sits an hour earlier; it arrives first.

        The grouper's regression handling is kept rather than deleted: it is a
        pure function over any stream, and the guarantee here belongs to the
        query that feeds it.
        """
        import_id = world.whatsapp_import()
        world.say(import_id, 0, 0, "first")
        world.say(import_id, 1, 5, "second")
        world.say(import_id, 2, -60, "written last, an hour earlier")

        outcome = run(session_factory)

        assert outcome.counters.timestamp_regressions == 0
        # An hour of silence splits them: the earlier message, then the pair.
        assert len(groups(db)) == 2
        assert [row.started_at for row in groups(db)] == sorted(
            row.started_at for row in groups(db)
        )

    def test_a_system_event_takes_part_in_grouping(
        self, session_factory: sessionmaker[Session], world: World, db: Session
    ) -> None:
        # It belongs to the timeline; it just never gets a context link.
        import_id = world.whatsapp_import()
        world.say(import_id, 0, 0, "hello")
        world.say(import_id, 1, 1, "Alice added Bob", kind="system")

        run(session_factory)

        assert len(members(db, groups(db)[0].id)) == 2

    def test_an_occurrence_cannot_lose_its_timestamp(
        self, session_factory: sessionmaker[Session], world: World
    ) -> None:
        """The case the run used to have to refuse is now unrepresentable.

        This replaces `test_an_occurrence_without_a_timestamp_stops_the_run`,
        which set `message_timestamp` to NULL and asserted the run raised
        `CorrelationDataError` rather than assigning the occurrence to whichever
        conversation happened to be open. That column is gone: the instant is
        the high bits of `source_key`, which is NOT NULL and is the row's
        identity. So the defence moved from a check in the service to a
        constraint in the schema, and this asserts the constraint.
        """
        import_id = world.whatsapp_import()
        message_id = world.say(import_id, 0, 0, "has a timestamp")

        with session_factory() as session, pytest.raises(IntegrityError):
            session.execute(
                text("UPDATE whatsapp_messages SET source_key = NULL WHERE id = :i"),
                {"i": message_id},
            )

        # And the run is unaffected: the row still has its instant.
        outcome = run(session_factory)
        assert outcome.source_import_id == import_id


# -- H-S: explicit correlation ----------------------------------------------


class TestExplicitNumbers:
    @pytest.mark.parametrize(
        ("table", "number"),
        [
            (CHANGE_TABLE, CHANGE_NUMBER),
            (INCIDENT_TABLE, INCIDENT_NUMBER),
            (PROBLEM_TABLE, PROBLEM_NUMBER),
            (REQUEST_ITEM_TABLE, REQUEST_NUMBER),
        ],
    )
    def test_an_exact_number_resolves_for_every_mirror(
        self,
        session_factory: sessionmaker[Session],
        world: World,
        db: Session,
        table: str,
        number: str,
    ) -> None:
        _, record = world.record(table, number)
        import_id = world.whatsapp_import()
        message_id = world.say(import_id, 0, 0, f"working on {number}")

        run(session_factory)

        stored = links(db)
        assert len(stored) == 1
        assert (stored[0].whatsapp_message_id, stored[0].source_record_id) == (message_id, record)
        assert signal_kinds(stored[0].evidence) == {SIGNAL_EXPLICIT_NUMBER}
        assert stored[0].confidence == CONFIDENCE_EXPLICIT

    def test_case_insensitive_exact_matching(
        self, session_factory: sessionmaker[Session], world: World, db: Session
    ) -> None:
        _, record = world.record(CHANGE_TABLE, CHANGE_NUMBER)
        import_id = world.whatsapp_import()
        world.say(import_id, 0, 0, f"closing {CHANGE_NUMBER.lower()}")

        run(session_factory)

        assert [row.source_record_id for row in links(db)] == [record]

    def test_a_hebrew_sentence_resolves_its_reference(
        self, session_factory: sessionmaker[Session], world: World, db: Session
    ) -> None:
        _, record = world.record(CHANGE_TABLE, CHANGE_NUMBER)
        import_id = world.whatsapp_import()
        world.say(import_id, 0, 0, f"סיימנו את {CHANGE_NUMBER} בהצלחה 🚀")

        run(session_factory)

        assert [row.source_record_id for row in links(db)] == [record]

    def test_an_unknown_number_creates_nothing(
        self, session_factory: sessionmaker[Session], world: World, db: Session
    ) -> None:
        world.record(CHANGE_TABLE, CHANGE_NUMBER)
        import_id = world.whatsapp_import()
        world.say(import_id, 0, 0, "please look at CHG0099999")

        outcome = run(session_factory)

        assert links(db) == []
        assert outcome.counters.unresolved_candidates == 1

    def test_a_number_matching_two_tables_creates_nothing(
        self, session_factory: sessionmaker[Session], world: World, db: Session
    ) -> None:
        """A record number is not globally unique across ServiceNow tables.

        Picking one by prefix would be a guess dressed as a resolution.
        """
        world.record(CHANGE_TABLE, "SHARED001")
        world.record(INCIDENT_TABLE, "SHARED001")
        import_id = world.whatsapp_import()
        world.say(import_id, 0, 0, "see SHARED001")

        outcome = run(session_factory)

        assert links(db) == []
        assert outcome.counters.ambiguous_candidates == 1

    def test_a_substring_does_not_resolve(
        self, session_factory: sessionmaker[Session], world: World, db: Session
    ) -> None:
        world.record(CHANGE_TABLE, CHANGE_NUMBER)
        import_id = world.whatsapp_import()
        world.say(import_id, 0, 0, f"reference X{CHANGE_NUMBER}")

        run(session_factory)

        assert links(db) == []

    def test_a_cancelled_record_still_correlates(
        self, session_factory: sessionmaker[Session], world: World, db: Session
    ) -> None:
        # Correlation identifies the referenced record. Whether a dashboard
        # shows it is a separate decision.
        _, record = world.record(CHANGE_TABLE, CHANGE_NUMBER, state=CHANGE_U_STATE_CANCELED)
        import_id = world.whatsapp_import()
        world.say(import_id, 0, 0, f"{CHANGE_NUMBER} was cancelled")

        run(session_factory)

        assert [row.source_record_id for row in links(db)] == [record]


class TestExplicitSysIds:
    def test_a_bare_sys_id_resolves(
        self, session_factory: sessionmaker[Session], world: World, db: Session
    ) -> None:
        record_sys_id, record = world.record(CHANGE_TABLE, CHANGE_NUMBER)
        import_id = world.whatsapp_import()
        world.say(import_id, 0, 0, f"record {record_sys_id}")

        run(session_factory)

        stored = links(db)
        assert [row.source_record_id for row in stored] == [record]
        assert signal_kinds(stored[0].evidence) == {SIGNAL_EXPLICIT_SYS_ID}

    def test_a_pasted_servicenow_url_resolves_with_no_network(
        self, session_factory: sessionmaker[Session], world: World, db: Session, monkeypatch: Any
    ) -> None:
        """The URL is text that contains a sys_id. It is never fetched."""
        import socket

        def explode(*_args: Any, **_kwargs: Any) -> None:
            raise AssertionError("correlation must not open a network socket")

        monkeypatch.setattr(socket.socket, "connect", explode)

        record_sys_id, record = world.record(CHANGE_TABLE, CHANGE_NUMBER)
        import_id = world.whatsapp_import()
        world.say(
            import_id,
            0,
            0,
            f"https://example.service-now.com/change_request.do?sys_id={record_sys_id}",
        )

        run(session_factory)

        assert [row.source_record_id for row in links(db)] == [record]

    def test_the_same_sys_id_in_two_tables_creates_nothing(
        self, session_factory: sessionmaker[Session], world: World, db: Session
    ) -> None:
        """A sys_id is unique within a table, not across the platform."""
        shared = sys_id(4242)
        with session_factory() as session:
            for table in (CHANGE_TABLE, INCIDENT_TABLE):
                session.execute(
                    text(
                        f"INSERT INTO {table} (sys_id, sys_updated_on) "  # noqa: S608
                        "VALUES (:id, :ts)"
                    ),
                    {"id": shared, "ts": BASE},
                )
                session.execute(
                    text(
                        "INSERT INTO source_records (source_name, source_table, "
                        "source_record_id) VALUES ('servicenow', :t, :id)"
                    ),
                    {"t": table, "id": shared},
                )
            session.commit()

        import_id = world.whatsapp_import()
        world.say(import_id, 0, 0, f"see {shared}")

        outcome = run(session_factory)

        assert links(db) == []
        assert outcome.counters.ambiguous_candidates == 1


class TestMultipleReferences:
    def test_two_records_in_one_message_create_two_links(
        self, session_factory: sessionmaker[Session], world: World, db: Session
    ) -> None:
        _, change = world.record(CHANGE_TABLE, CHANGE_NUMBER)
        _, incident = world.record(INCIDENT_TABLE, INCIDENT_NUMBER)
        import_id = world.whatsapp_import()
        message_id = world.say(import_id, 0, 0, f"{CHANGE_NUMBER} caused {INCIDENT_NUMBER}")

        run(session_factory)

        assert linked_records(db, message_id) == {change, incident}

    def test_a_number_and_a_sys_id_for_one_record_are_one_link(
        self, session_factory: sessionmaker[Session], world: World, db: Session
    ) -> None:
        """The anti-double-counting rule: one pair, one link, two reasons."""
        record_sys_id, record = world.record(CHANGE_TABLE, CHANGE_NUMBER)
        import_id = world.whatsapp_import()
        world.say(import_id, 0, 0, f"{CHANGE_NUMBER} = {record_sys_id}")

        outcome = run(session_factory)

        stored = links(db)
        assert len(stored) == 1
        assert signal_kinds(stored[0].evidence) == {
            SIGNAL_EXPLICIT_NUMBER,
            SIGNAL_EXPLICIT_SYS_ID,
        }
        assert outcome.counters.explicit_unique_links == 1
        assert outcome.counters.evidence_signals_added == 2


# -- V-AA: conversation context ---------------------------------------------


class TestContextPropagation:
    def test_a_single_record_conversation_carries_its_replies(
        self, session_factory: sessionmaker[Session], world: World, db: Session
    ) -> None:
        """Replies routinely omit the change number.

        Every explicit reference in the conversation points at one record, so
        the rest of the exchange is about it too.
        """
        _, record = world.record(CHANGE_TABLE, CHANGE_NUMBER)
        import_id = world.whatsapp_import()
        world.say(import_id, 0, 0, f"starting {CHANGE_NUMBER}")
        reply = world.say(import_id, 1, 5, "looks good, proceeding")
        done = world.say(import_id, 2, 10, "finished")

        outcome = run(session_factory)

        assert linked_records(db, reply) == {record}
        assert linked_records(db, done) == {record}
        assert outcome.counters.context_unique_links == 2
        context_link = next(row for row in links(db) if row.whatsapp_message_id == reply)
        assert signal_kinds(context_link.evidence) == {SIGNAL_CONVERSATION_CONTEXT}
        assert context_link.confidence == CONFIDENCE_CONTEXT

    def test_a_multi_record_conversation_propagates_nothing(
        self, session_factory: sessionmaker[Session], world: World, db: Session
    ) -> None:
        """Guessing which reply belongs to which record is fabrication."""
        _, change = world.record(CHANGE_TABLE, CHANGE_NUMBER)
        _, incident = world.record(INCIDENT_TABLE, INCIDENT_NUMBER)
        import_id = world.whatsapp_import()
        world.say(import_id, 0, 0, f"starting {CHANGE_NUMBER}")
        world.say(import_id, 1, 2, f"also {INCIDENT_NUMBER}")
        reply = world.say(import_id, 2, 5, "on it")

        outcome = run(session_factory)

        assert linked_records(db, reply) == set()
        assert outcome.counters.multi_record_conversations == 1
        assert outcome.counters.context_skipped_ambiguous == 1
        assert outcome.counters.context_unique_links == 0

    def test_a_conversation_naming_nothing_creates_nothing(
        self, session_factory: sessionmaker[Session], world: World, db: Session
    ) -> None:
        world.record(CHANGE_TABLE, CHANGE_NUMBER)
        import_id = world.whatsapp_import()
        world.say(import_id, 0, 0, "good morning")
        world.say(import_id, 1, 5, "coffee first")

        run(session_factory)

        assert links(db) == []
        assert count(db, "conversation_groups") == 1

    def test_a_system_event_receives_no_context_link(
        self, session_factory: sessionmaker[Session], world: World, db: Session
    ) -> None:
        """A system line is recognised by having no sender.

        That is the parser's own definition of `kind`, which is why the column
        could go: `SYSTEM if sender_raw is None else AUTHORED`. A
        group-membership notice is not somebody discussing a change, and giving
        it a link would put housekeeping into operational analytics.
        """
        world.record(CHANGE_TABLE, CHANGE_NUMBER)
        import_id = world.whatsapp_import()
        world.say(import_id, 0, 0, f"starting {CHANGE_NUMBER}")
        event = world.say(import_id, 1, 2, "Alice added Bob", kind="system")

        run(session_factory)

        assert linked_records(db, event) == set()

    def test_context_does_not_cross_a_conversation_boundary(
        self, session_factory: sessionmaker[Session], world: World, db: Session
    ) -> None:
        world.record(CHANGE_TABLE, CHANGE_NUMBER)
        import_id = world.whatsapp_import()
        world.say(import_id, 0, 0, f"starting {CHANGE_NUMBER}")
        unrelated = world.say(import_id, 1, 300, "different afternoon entirely")

        run(session_factory)

        assert linked_records(db, unrelated) == set()

    def test_an_explicitly_contradictory_message_keeps_only_its_own_record(
        self, session_factory: sessionmaker[Session], world: World, db: Session
    ) -> None:
        _, change = world.record(CHANGE_TABLE, CHANGE_NUMBER)
        _, incident = world.record(INCIDENT_TABLE, INCIDENT_NUMBER)
        import_id = world.whatsapp_import()
        world.say(import_id, 0, 0, f"starting {CHANGE_NUMBER}")
        contradicting = world.say(import_id, 1, 2, f"unrelated: {INCIDENT_NUMBER}")

        run(session_factory)

        # Explicit evidence always survives; the conversation is now
        # multi-record, so nothing is propagated to anybody.
        assert linked_records(db, contradicting) == {incident}

    def test_an_explicit_message_is_not_given_a_redundant_context_signal(
        self, session_factory: sessionmaker[Session], world: World, db: Session
    ) -> None:
        world.record(CHANGE_TABLE, CHANGE_NUMBER)
        import_id = world.whatsapp_import()
        named = world.say(import_id, 0, 0, f"starting {CHANGE_NUMBER}")

        run(session_factory)

        stored = next(row for row in links(db) if row.whatsapp_message_id == named)
        assert signal_kinds(stored.evidence) == {SIGNAL_EXPLICIT_NUMBER}


class TestRepeatedCanonicalGuard:
    """One canonical row, several occurrences, possibly several conversations.

    A repeated canonical message always carries the *same* timestamp - the
    instant is the high bits of `source_key`, which is the row's identity - so
    a second occurrence reaches a
    different conversation through the regression path: the export interleaves
    it after a later message, grouping refuses to reorder, and a new window
    opens. That is exactly the situation these two tests build.
    """

    def test_a_repeat_cannot_place_one_message_in_two_conversations(
        self, session_factory: sessionmaker[Session], world: World, db: Session
    ) -> None:
        """The conflict is now prevented rather than reconciled.

        These two tests used to build the hazard and assert the reconciliation:
        one canonical row reached at two positions far apart, so it belonged to
        two conversations at once. When both conversations implied the same
        record the context link survived; when they implied different records
        the message got no context link at all, because a canonical row
        asserting two mutually exclusive subjects is something no consumer can
        resolve.

        The grouping stream is deduplicated on the canonical message now, so the
        row enters it once and belongs to one conversation. The guard in
        `_apply_context` is kept - it is cheap, and it is the kind of check that
        should outlive the specific way the state used to arise - but it has
        nothing left to reconcile, which is what this asserts.
        """
        _, record = world.record(CHANGE_TABLE, CHANGE_NUMBER)
        world.record(INCIDENT_TABLE, INCIDENT_NUMBER)
        import_id = world.whatsapp_import()
        world.say(import_id, 0, 0, f"starting {CHANGE_NUMBER}")
        repeated = world.say(import_id, 1, 2, "on it")
        world.say(import_id, 2, 200, "unrelated afternoon chatter")
        # The same canonical row again, hours later and in a conversation that
        # names a different record. Under the old stream this was the conflict.
        world.say(import_id, 3, 2, "on it", message_id=repeated)
        world.say(import_id, 4, 201, f"looking at {INCIDENT_NUMBER}")

        outcome = run(session_factory)

        memberships = [
            row
            for group in groups(db)
            for row in members(db, group.id)
            if row.whatsapp_message_id == repeated
        ]
        assert len(memberships) == 1, "a canonical message belongs to one conversation"
        assert outcome.counters.canonical_repeat_context_conflicts == 0
        # And it keeps the link its own conversation implies.
        assert linked_records(db, repeated) == {record}

    def test_explicit_evidence_survives_a_repeat_conflict(
        self, session_factory: sessionmaker[Session], world: World, db: Session
    ) -> None:
        """Only the *inference* is withdrawn.

        A message that names a record names it in every occurrence, because
        the text is the same text. Nothing about a conflicting context can
        make that reference untrue.
        """
        _, change = world.record(CHANGE_TABLE, CHANGE_NUMBER)
        _, incident = world.record(INCIDENT_TABLE, INCIDENT_NUMBER)
        import_id = world.whatsapp_import()
        world.say(import_id, 0, 0, f"starting {CHANGE_NUMBER}")
        repeated = world.say(import_id, 1, 2, f"see {PROBLEM_NUMBER} too")
        world.record(PROBLEM_TABLE, PROBLEM_NUMBER)
        world.say(import_id, 2, 200, "unrelated afternoon chatter")
        world.say(import_id, 3, 2, f"see {PROBLEM_NUMBER} too", message_id=repeated)
        world.say(import_id, 4, 3, f"looking at {INCIDENT_NUMBER}")

        run(session_factory)

        # The problem reference is explicit and stands; no context-only link
        # to the change or the incident was added on top of it.
        stored = links(db)
        problem_record = next(
            row.source_record_id for row in stored if row.whatsapp_message_id == repeated
        )
        assert linked_records(db, repeated) == {problem_record}
        assert problem_record not in {change, incident}


# -- AB-AE: rebuild ---------------------------------------------------------


class TestRebuild:
    def test_a_rerun_changes_nothing(
        self, session_factory: sessionmaker[Session], world: World, db: Session
    ) -> None:
        world.record(CHANGE_TABLE, CHANGE_NUMBER)
        import_id = world.whatsapp_import()
        world.say(import_id, 0, 0, f"starting {CHANGE_NUMBER}")
        world.say(import_id, 1, 5, "on it")

        run(session_factory)
        before = [
            (row.whatsapp_message_id, row.source_record_id, row.evidence) for row in links(db)
        ]
        group_count = count(db, "conversation_groups")
        member_count = count(db, "conversation_group_messages")

        second = run(session_factory)

        assert [
            (row.whatsapp_message_id, row.source_record_id, row.evidence) for row in links(db)
        ] == before
        assert count(db, "conversation_groups") == group_count
        assert count(db, "conversation_group_messages") == member_count
        assert second.counters.links_inserted == 0
        assert second.counters.links_updated == 0
        assert second.counters.evidence_signals_added == 0

    def test_a_rerun_persists_byte_identical_evidence(
        self, session_factory: sessionmaker[Session], world: World, db: Session
    ) -> None:
        record_sys_id, _ = world.record(CHANGE_TABLE, CHANGE_NUMBER)
        import_id = world.whatsapp_import()
        world.say(import_id, 0, 0, f"{CHANGE_NUMBER} and {record_sys_id}")
        world.say(import_id, 1, 5, "on it")

        run(session_factory)
        first = sorted(json.dumps(row.evidence, sort_keys=True) for row in links(db))
        run(session_factory)
        second = sorted(json.dumps(row.evidence, sort_keys=True) for row in links(db))

        assert first == second

    def test_a_corrected_gap_replaces_the_grouping(
        self, session_factory: sessionmaker[Session], world: World, db: Session
    ) -> None:
        # Two contradictory groupings of one import must not both look
        # current, so the previous one is replaced rather than kept beside it.
        import_id = world.whatsapp_import()
        for index, minutes in enumerate((0, 10, 20)):
            world.say(import_id, index, minutes, f"line {index}")

        run(session_factory, gap_minutes=30)
        assert len(groups(db)) == 1

        outcome = run(session_factory, gap_minutes=5)

        assert outcome.groups_deleted == 1
        assert len(groups(db)) == 3
        assert {g.effective_gap_seconds for g in groups(db)} == {300}

    def test_a_corrected_grouping_withdraws_a_context_link(
        self, session_factory: sessionmaker[Session], world: World, db: Session
    ) -> None:
        """The reason stale-evidence removal has to exist.

        "on it" was inferred to be about the change because it sat in the
        same conversation. Narrow the gap and it no longer does, so the
        inference is withdrawn and the link - held up by nothing else -
        disappears.
        """
        _, record = world.record(CHANGE_TABLE, CHANGE_NUMBER)
        import_id = world.whatsapp_import()
        world.say(import_id, 0, 0, f"starting {CHANGE_NUMBER}")
        reply = world.say(import_id, 1, 10, "on it")

        run(session_factory, gap_minutes=30)
        assert linked_records(db, reply) == {record}

        outcome = run(session_factory, gap_minutes=5)

        assert linked_records(db, reply) == set()
        assert outcome.counters.links_deleted == 1
        assert outcome.counters.evidence_signals_removed == 1
        # The explicit link is untouched: its evidence never depended on the
        # grouping.
        assert len(links(db)) == 1

    def test_evidence_this_phase_does_not_own_survives_a_rebuild(
        self, session_factory: sessionmaker[Session], world: World, db: Session
    ) -> None:
        """A rebuild must be rebuildable without being destructive."""
        _, record = world.record(CHANGE_TABLE, CHANGE_NUMBER)
        import_id = world.whatsapp_import()
        world.say(import_id, 0, 0, f"starting {CHANGE_NUMBER}")
        reply = world.say(import_id, 1, 10, "on it")
        run(session_factory, gap_minutes=30)

        manual = {"owner": "human", "kind": "reviewed", "value": "confirmed on the bridge"}
        with session_factory() as session:
            session.execute(
                text(
                    "UPDATE message_record_links SET evidence = jsonb_set(evidence, "
                    "'{signals}', evidence->'signals' || CAST(:extra AS jsonb)) "
                    "WHERE whatsapp_message_id = :m"
                ),
                {"extra": json.dumps([manual]), "m": reply},
            )
            session.commit()

        # The context inference is withdrawn, but a human put something on
        # this link and a recompute is not entitled to remove it.
        run(session_factory, gap_minutes=5)

        stored = next(row for row in links(db) if row.whatsapp_message_id == reply)
        assert stored.evidence["signals"] == [manual]
        assert stored.source_record_id == record

    def test_a_record_that_arrives_later_is_linked_by_a_rerun(
        self, session_factory: sessionmaker[Session], world: World, db: Session
    ) -> None:
        """No WhatsApp reimport is needed - the projection is recomputable."""
        import_id = world.whatsapp_import()
        world.say(import_id, 0, 0, f"waiting on {CHANGE_NUMBER}")

        first = run(session_factory)
        assert links(db) == []
        assert first.counters.unresolved_candidates == 1

        _, record = world.record(CHANGE_TABLE, CHANGE_NUMBER)
        second = run(session_factory)

        assert [row.source_record_id for row in links(db)] == [record]
        assert second.counters.links_inserted == 1

    def test_a_mirror_row_without_a_cross_source_identity_is_reported_not_guessed(
        self, session_factory: sessionmaker[Session], world: World, db: Session
    ) -> None:
        world.record(CHANGE_TABLE, CHANGE_NUMBER, register=False)
        import_id = world.whatsapp_import()
        world.say(import_id, 0, 0, f"closing {CHANGE_NUMBER}")

        before = count(db, "source_records")
        outcome = run(session_factory)

        # No link under a guessed identity, and no identity conjured to hang
        # one on. A missing `source_records` row is a local integrity problem
        # to report, not a gap for correlation to paper over.
        assert links(db) == []
        assert count(db, "source_records") == before
        assert outcome.counters.source_records_missing == 1
        assert any(reason == "source_record_missing" for _, reason in outcome.counters.warnings)
        subject, _ = next(
            item for item in outcome.counters.warnings if item[1] == "source_record_missing"
        )
        # The report names the table-scoped identity, which is what a repair
        # needs; `number` alone would not identify the row.
        assert subject.startswith(f"{CHANGE_TABLE}:")


# -- AH, AJ, AK: safety -----------------------------------------------------


class TestSafety:
    def test_a_dry_run_writes_nothing(
        self, session_factory: sessionmaker[Session], world: World, db: Session
    ) -> None:
        _, record = world.record(CHANGE_TABLE, CHANGE_NUMBER)
        import_id = world.whatsapp_import()
        world.say(import_id, 0, 0, f"starting {CHANGE_NUMBER}")
        world.say(import_id, 1, 5, "on it")

        outcome = run(session_factory, dry_run=True)

        assert count(db, "conversation_groups") == 0
        assert count(db, "conversation_group_messages") == 0
        assert count(db, "message_record_links") == 0
        # It still reports exactly what a real run would do.
        assert outcome.counters.conversations == 1
        # One explicit and one context link - exactly what a real run does.
        assert outcome.counters.links_inserted == 2
        assert record is not None

    def test_a_failure_leaves_the_previous_projection_intact(
        self, session_factory: sessionmaker[Session], world: World, db: Session, monkeypatch: Any
    ) -> None:
        """Half a rebuild must never be published as current."""
        _, record = world.record(CHANGE_TABLE, CHANGE_NUMBER)
        import_id = world.whatsapp_import()
        world.say(import_id, 0, 0, f"starting {CHANGE_NUMBER}")
        run(session_factory)
        before = [(row.whatsapp_message_id, row.source_record_id) for row in links(db)]
        assert before

        from app.services.whatsapp_correlation import repository as correlation_repo

        def explode(*_args: Any, **_kwargs: Any) -> None:
            raise RuntimeError("injected failure mid-publish")

        monkeypatch.setattr(correlation_repo, "insert_conversation", explode)

        with pytest.raises(RuntimeError, match="injected failure"):
            run(session_factory, gap_minutes=5)

        assert [(row.whatsapp_message_id, row.source_record_id) for row in links(db)] == before
        assert len(groups(db)) == 1
        assert groups(db)[0].effective_gap_seconds == 1800
        assert record is not None

    def test_a_second_rebuild_cannot_hold_the_lock(self, schema_engine: Engine) -> None:
        from app.services.sync.locking import WHATSAPP_CORRELATION_LOCK_KEY, advisory_lock

        with advisory_lock(schema_engine, WHATSAPP_CORRELATION_LOCK_KEY, component="t") as first:
            assert first is True
            with advisory_lock(
                schema_engine, WHATSAPP_CORRELATION_LOCK_KEY, component="t"
            ) as second:
                # Non-blocking: the second run is told immediately rather
                # than queueing behind work already in progress.
                assert second is False

        with advisory_lock(schema_engine, WHATSAPP_CORRELATION_LOCK_KEY, component="t") as after:
            assert after is True

    def test_the_command_refuses_to_publish_while_another_rebuild_holds_the_lock(
        self,
        schema_engine: Engine,
        session_factory: sessionmaker[Session],
        world: World,
        db: Session,
        monkeypatch: Any,
    ) -> None:
        """The lock guards the real entry point, not just the helper.

        The command is the only way to publish a projection - there is no
        scheduler and no write route - so this is where two rebuilds would
        actually meet.
        """
        from app.jobs import build_whatsapp_correlations as cli
        from app.services.sync.locking import WHATSAPP_CORRELATION_LOCK_KEY, advisory_lock

        world.record(CHANGE_TABLE, CHANGE_NUMBER)
        import_id = world.whatsapp_import()
        world.say(import_id, 0, 0, f"starting {CHANGE_NUMBER}")
        monkeypatch.setattr(cli, "get_engine", lambda: schema_engine)
        monkeypatch.setattr(cli, "get_session_factory", lambda: session_factory)

        with advisory_lock(schema_engine, WHATSAPP_CORRELATION_LOCK_KEY, component="test") as held:
            assert held is True
            blocked = cli.main(["--confirm"])

        assert blocked == cli.EXIT_LOCKED
        assert count(db, "conversation_groups") == 0
        assert count(db, "message_record_links") == 0

        # And once the other rebuild finishes, the same command works.
        assert cli.main(["--confirm"]) == cli.EXIT_OK
        assert count(db, "conversation_groups") == 1

    def test_a_dry_run_is_not_blocked_by_a_rebuild_in_flight(
        self,
        schema_engine: Engine,
        session_factory: sessionmaker[Session],
        world: World,
        db: Session,
        monkeypatch: Any,
    ) -> None:
        """It publishes nothing, so it cannot compete.

        Refusing it while a rebuild is running would remove the diagnostic
        exactly when an operator most wants it.
        """
        from app.jobs import build_whatsapp_correlations as cli
        from app.services.sync.locking import WHATSAPP_CORRELATION_LOCK_KEY, advisory_lock

        world.record(CHANGE_TABLE, CHANGE_NUMBER)
        import_id = world.whatsapp_import()
        world.say(import_id, 0, 0, f"starting {CHANGE_NUMBER}")
        monkeypatch.setattr(cli, "get_engine", lambda: schema_engine)
        monkeypatch.setattr(cli, "get_session_factory", lambda: session_factory)

        with advisory_lock(schema_engine, WHATSAPP_CORRELATION_LOCK_KEY, component="test"):
            assert cli.main(["--dry-run"]) == cli.EXIT_OK

        assert count(db, "conversation_groups") == 0
        assert count(db, "message_record_links") == 0

    def test_the_deterministic_group_identity_is_enforced_by_the_database(
        self, session_factory: sessionmaker[Session], world: World, db: Session
    ) -> None:
        import_id = world.whatsapp_import()
        world.say(import_id, 0, 0, "hello")
        run(session_factory)

        from sqlalchemy.exc import IntegrityError

        with session_factory() as session:
            start_key = session.execute(
                text("SELECT start_source_key FROM conversation_groups LIMIT 1")
            ).scalar_one()

        # A second conversation claiming the same first message. It is the same
        # conversation, so the database refuses it - and it refuses it whatever
        # import claims to have written it, which is the change: identity is the
        # conversation's own, not the run's.
        with pytest.raises(IntegrityError), session_factory() as session:
            session.execute(
                text(
                    "INSERT INTO conversation_groups (group_type, algorithm_version, "
                    "source_import_id, effective_gap_seconds, start_source_key, "
                    "start_source_message_index, metadata) "
                    "VALUES ('whatsapp_conversation', :v, :i, 1800, :k, 0, '{}')"
                ),
                {"v": GROUPING_VERSION, "i": import_id, "k": start_key},
            )
            session.commit()


# -- AL-AN: isolation -------------------------------------------------------


class TestIsolation:
    def test_the_whole_job_runs_with_the_network_unavailable(
        self, session_factory: sessionmaker[Session], world: World, db: Session, monkeypatch: Any
    ) -> None:
        _, record = world.record(CHANGE_TABLE, CHANGE_NUMBER)
        import_id = world.whatsapp_import()
        world.say(import_id, 0, 0, f"starting {CHANGE_NUMBER}")
        world.say(import_id, 1, 5, "on it")

        import socket

        def explode(*_args: Any, **_kwargs: Any) -> None:
            raise AssertionError("correlation must not open a network socket")

        monkeypatch.setattr(socket.socket, "connect", explode)

        run(session_factory)

        assert len(links(db)) == 2
        assert record is not None

    def test_no_whatsapp_source_row_is_modified(
        self, session_factory: sessionmaker[Session], world: World, db: Session
    ) -> None:
        world.record(CHANGE_TABLE, CHANGE_NUMBER)
        import_id = world.whatsapp_import()
        world.say(import_id, 0, 0, f"starting {CHANGE_NUMBER}")
        world.say(import_id, 1, 5, "on it")

        def snapshot() -> list[Any]:
            return db.execute(
                text(
                    # Every column the canonical row still has, which after
                    # migration 0027 is the whole row. `created_at` rather than
                    # the `updated_at` Phase 17.1 removed: a row re-inserted
                    # rather than reused shows a new `created_at`, which
                    # `updated_at` could not have revealed. `source_key` is the
                    # identity the dropped `fingerprint`, `message_version`,
                    # `kind` and `message_timestamp` columns used to spread
                    # across four, so a changed identity still shows up here.
                    "SELECT m.id, m.source_key, m.sender_raw, m.message_text, "
                    "m.created_at, m.noc_origin, m.ingest_batch_id, o.id, "
                    "o.source_message_index FROM whatsapp_messages m "
                    "JOIN whatsapp_message_occurrences o ON o.whatsapp_message_id = m.id "
                    "ORDER BY o.source_message_index"
                )
            ).all()

        before = snapshot()
        run(session_factory)

        assert snapshot() == before

    def test_no_servicenow_mirror_row_is_modified(
        self, session_factory: sessionmaker[Session], world: World, db: Session
    ) -> None:
        world.record(CHANGE_TABLE, CHANGE_NUMBER)
        import_id = world.whatsapp_import()
        world.say(import_id, 0, 0, f"closing {CHANGE_NUMBER}")

        def snapshot() -> list[Any]:
            return db.execute(
                text(
                    "SELECT sys_id, sys_updated_on, number, u_state, db_change_type, "
                    "db_actual_start_date FROM change_request ORDER BY sys_id"
                )
            ).all()

        before = snapshot()
        run(session_factory)

        assert snapshot() == before

    def test_no_source_import_provenance_is_modified(
        self, session_factory: sessionmaker[Session], world: World, db: Session
    ) -> None:
        import_id = world.whatsapp_import()
        world.say(import_id, 0, 0, "hello")

        def snapshot() -> list[Any]:
            return db.execute(
                text(
                    "SELECT id, source_identifier, content_hash, status, finished_at, "
                    "metadata FROM source_imports ORDER BY id"
                )
            ).all()

        before = snapshot()
        run(session_factory)

        assert snapshot() == before

    def test_every_link_is_a_candidate_not_a_confirmation(
        self, session_factory: sessionmaker[Session], world: World, db: Session
    ) -> None:
        # `confirmed` is reserved for a human decision. Exact evidence is
        # strong; it is not review.
        world.record(CHANGE_TABLE, CHANGE_NUMBER)
        import_id = world.whatsapp_import()
        world.say(import_id, 0, 0, f"closing {CHANGE_NUMBER}")

        run(session_factory)

        assert {row.correlation_status for row in links(db)} == {"candidate"}

    def test_no_person_row_is_created_from_a_sender(
        self, session_factory: sessionmaker[Session], world: World, db: Session
    ) -> None:
        """Identity resolution is deliberately not attempted here."""
        before = count(db, "people")
        import_id = world.whatsapp_import()
        world.say(import_id, 0, 0, "hello")

        run(session_factory)

        assert count(db, "people") == before


# -- batching ---------------------------------------------------------------


class TestBatching:
    def test_candidate_lookups_do_not_scale_with_the_number_of_tokens(
        self, session_factory: sessionmaker[Session], world: World, db: Session
    ) -> None:
        """One query per candidate would be an N+1 waiting to be discovered.

        Sixty messages each naming a record: the mirror lookups must stay a
        fixed handful of statements, not sixty of them.
        """
        _, record = world.record(CHANGE_TABLE, CHANGE_NUMBER)
        import_id = world.whatsapp_import()
        for index in range(60):
            world.say(import_id, index, index, f"update on {CHANGE_NUMBER}")

        statements: list[str] = []

        from sqlalchemy import event

        def record_statement(_conn, _cursor, statement, *_args: Any) -> None:
            statements.append(statement)

        engine = session_factory.kw["bind"]
        event.listen(engine, "before_cursor_execute", record_statement)
        try:
            run(session_factory, resolve_batch=500)
        finally:
            event.remove(engine, "before_cursor_execute", record_statement)

        mirror_lookups = [s for s in statements if "FROM change_request" in s]
        assert len(mirror_lookups) <= 4
        # Sixty distinct messages naming one record are sixty links: the
        # unique pair is (message, record), not (record).
        assert len(links(db)) == 60
        assert {row.source_record_id for row in links(db)} == {record}

    def test_a_small_page_size_produces_the_same_projection(
        self, session_factory: sessionmaker[Session], world: World, db: Session
    ) -> None:
        _, record = world.record(CHANGE_TABLE, CHANGE_NUMBER)
        import_id = world.whatsapp_import()
        world.say(import_id, 0, 0, f"starting {CHANGE_NUMBER}")
        for index in range(1, 8):
            world.say(import_id, index, index * 2, f"line {index}")

        run(session_factory, batch_size=2, resolve_batch=1)

        assert len(groups(db)) == 1
        assert count(db, "conversation_group_messages") == 8
        assert {row.source_record_id for row in links(db)} == {record}


# -- counters ---------------------------------------------------------------


class TestCounters:
    def test_the_stream_counts_identities_once(
        self, session_factory: sessionmaker[Session], world: World
    ) -> None:
        """The two counters now agree, and that is the change rather than a bug.

        They were separate dimensions - three appearances of two identities -
        because the stream was every occurrence row. It is deduplicated on the
        canonical message now, so a message reached through two occurrences is
        scanned once, and `occurrences_scanned` counts what the grouper actually
        saw rather than how many provenance rows existed.

        Both are kept: they answer the same question today and would diverge
        again the moment the stream stopped being one-row-per-message.
        """
        import_id = world.whatsapp_import()
        repeated = world.say(import_id, 0, 0, "on it")
        world.say(import_id, 1, 1, "on it", message_id=repeated)
        world.say(import_id, 2, 2, "something else")

        counters = run(session_factory).counters

        assert counters.occurrences_scanned == 2
        assert counters.canonical_messages_seen == 2

    def test_link_counts_and_signal_counts_are_separate_dimensions(
        self, session_factory: sessionmaker[Session], world: World
    ) -> None:
        record_sys_id, _ = world.record(CHANGE_TABLE, CHANGE_NUMBER)
        import_id = world.whatsapp_import()
        world.say(import_id, 0, 0, f"{CHANGE_NUMBER} is {record_sys_id}")

        counters = run(session_factory).counters

        assert counters.links_inserted == 1
        assert counters.evidence_signals_added == 2

    def test_the_evidence_owner_is_recorded_on_every_signal(
        self, session_factory: sessionmaker[Session], world: World, db: Session
    ) -> None:
        world.record(CHANGE_TABLE, CHANGE_NUMBER)
        import_id = world.whatsapp_import()
        world.say(import_id, 0, 0, f"closing {CHANGE_NUMBER}")

        run(session_factory)

        owners = {signal["owner"] for row in links(db) for signal in row.evidence["signals"]}
        assert owners == {EVIDENCE_OWNER}

    def test_confidence_is_two_discrete_tiers(
        self, session_factory: sessionmaker[Session], world: World, db: Session
    ) -> None:
        world.record(CHANGE_TABLE, CHANGE_NUMBER)
        import_id = world.whatsapp_import()
        world.say(import_id, 0, 0, f"starting {CHANGE_NUMBER}")
        world.say(import_id, 1, 5, "on it")

        run(session_factory)

        assert {Decimal(row.confidence) for row in links(db)} == {
            CONFIDENCE_EXPLICIT,
            CONFIDENCE_CONTEXT,
        }
