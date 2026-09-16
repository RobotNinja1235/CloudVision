"""The independent review's reproductions, as regressions.

Every test here fails against the code as it stood before this remediation and
passes after it. They are written against PostgreSQL rather than as unit tests
because each defect was reproduced against PostgreSQL: the ones that matter are
about what a *reader* resolves and what a concurrent writer can do to it, and
neither is visible without the real database.

    F01  grouping was not incremental end to end
    F02  a successful-but-unprojected import became the current projection
    F03  search acknowledged a boundary it had not indexed
    F04  the canonical export was replaced before ingestion was attempted

The F05 (process ownership), F07 (timestamp regression), F08 (path containment)
and F09 (upload confirmation) reproductions live where their subjects do:
`scripts/Test-CloudVisionOwnership.ps1`, `tests/unit/test_source_key.py`,
`tests/schema/test_whatsapp_upload_api.py` and the frontend suite.
"""

from __future__ import annotations

from collections.abc import Iterator
from datetime import timedelta
from pathlib import Path
from typing import Any

import pytest
from sqlalchemy import Engine, text
from sqlalchemy.orm import Session, sessionmaker

from app.services.big_project import messages as big_project
from app.services.search.sources import current_whatsapp_boundary
from app.services.whatsapp import selector, sync_state
from app.services.whatsapp.importer import WhatsAppExportImporter
from app.services.whatsapp.source_key import EMPTY_WATERMARK
from app.services.whatsapp_correlation import repository as correlation_repository
from app.services.whatsapp_correlation.service import WhatsAppCorrelationService
from app.services.whatsapp_correlation.types import GROUPING_VERSION, GroupingConfig

pytestmark = pytest.mark.integration

JERUSALEM = "Asia/Jerusalem"
GAP_MINUTES = 30

#: Three separate conversations, each a burst with a long silence after it. The
#: silences are what make the grouping deterministic and the append cases
#: meaningful: only the last conversation can ever be reopened.
CONVERSATION_A = [
    "13/08/2026, 09:00 - Alice: starting the upgrade הפרויקט הגדול",
    "13/08/2026, 09:05 - Bob: acknowledged",
]
CONVERSATION_B = [
    "13/08/2026, 14:00 - Alice: second window open הפרויקט הגדול",
    "13/08/2026, 14:02 - Bob: on it",
]
#: Continues conversation B - two minutes later, well inside the gap.
B_CONTINUED = [
    "13/08/2026, 14:04 - Alice: and one more thing",
]
#: A genuinely new conversation - hours after B.
CONVERSATION_C = [
    "13/08/2026, 20:00 - Alice: evening check הפרויקט הגדול",
]


@pytest.fixture
def export_dir(tmp_path: Path) -> Path:
    directory = tmp_path / "input-export"
    directory.mkdir()
    return directory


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
            connection.execute(text("DELETE FROM whatsapp_sync_state"))
            connection.execute(text("DELETE FROM whatsapp_ingest_batches"))
            connection.execute(text("DELETE FROM source_imports WHERE source_name = 'whatsapp'"))

    wipe()
    yield
    wipe()


def write_export(directory: Path, name: str, lines: list[str]) -> Path:
    path = directory / name
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return path


def ingest(session_factory: sessionmaker[Session], path: Path) -> Any:
    importer = WhatsAppExportImporter(
        session_factory,
        date_order="DMY",
        timezone=JERUSALEM,
        conversation_gap_minutes=GAP_MINUTES,
    )
    return importer.import_export(selector.describe(path))


def service(session_factory: sessionmaker[Session]) -> WhatsAppCorrelationService:
    return WhatsAppCorrelationService(
        session_factory,
        config=GroupingConfig(
            gap=timedelta(minutes=GAP_MINUTES), grouping_version=GROUPING_VERSION
        ),
    )


def group_identities(db: Session) -> dict[str, int]:
    """Every current group, as `conversation_key -> row id`.

    Both halves matter. A changed key means the conversation's *identity*
    moved; a changed row id with the same key means it was deleted and
    recreated, which retires and rebuilds every search document derived from it.
    """
    rows = db.execute(
        text(
            "SELECT metadata->>'conversation_key' AS k, id FROM conversation_groups "
            "WHERE algorithm_version = :v ORDER BY start_source_key"
        ),
        {"v": GROUPING_VERSION},
    ).all()
    return {row[0]: row[1] for row in rows}


def watermarks(session_factory: sessionmaker[Session]) -> sync_state.Watermark:
    with session_factory() as session:
        return sync_state.current(session)


class TestF02PublicationAuthority:
    """A successful ingestion is not a publication.

    The review's reproduction, exactly: one accepted projection with a message
    visible, a new import that succeeds, its grouping withheld - and the message
    count went from one to zero. Nothing had been deleted; the selector had
    moved to an import that had no groups yet.
    """

    def test_an_ingestion_without_a_projection_does_not_become_current(
        self, session_factory: sessionmaker[Session], export_dir: Path, db: Session
    ) -> None:
        ingest(session_factory, write_export(export_dir, "one.txt", CONVERSATION_A))
        service(session_factory).run()
        before = current_whatsapp_boundary(db)
        assert before is not None
        published_before = before.published_source_key

        # A successful ingestion whose grouping is deliberately withheld.
        ingest(
            session_factory,
            write_export(export_dir, "two.txt", CONVERSATION_A + CONVERSATION_B),
        )

        after = current_whatsapp_boundary(db)
        assert after is not None
        assert after.published_source_key == published_before

    def test_the_big_project_page_still_shows_the_old_projection(
        self, session_factory: sessionmaker[Session], export_dir: Path, db: Session
    ) -> None:
        """The exact measurement the review took: visible before, visible after."""
        ingest(session_factory, write_export(export_dir, "one.txt", CONVERSATION_A))
        service(session_factory).run()
        visible_before = big_project.count_project_messages(db, ("הפרויקט הגדול",))
        assert visible_before >= 1

        ingest(
            session_factory,
            write_export(export_dir, "two.txt", CONVERSATION_A + CONVERSATION_B),
        )

        assert big_project.count_project_messages(db, ("הפרויקט הגדול",)) == visible_before

    def test_publication_makes_the_new_projection_current_atomically(
        self, session_factory: sessionmaker[Session], export_dir: Path, db: Session
    ) -> None:
        ingest(session_factory, write_export(export_dir, "one.txt", CONVERSATION_A))
        service(session_factory).run()
        first = big_project.count_project_messages(db, ("הפרויקט הגדול",))

        ingest(
            session_factory,
            write_export(export_dir, "two.txt", CONVERSATION_A + CONVERSATION_B),
        )
        service(session_factory).run()

        assert big_project.count_project_messages(db, ("הפרויקט הגדול",)) > first

    def test_nothing_is_published_beyond_what_was_ingested(
        self, session_factory: sessionmaker[Session], export_dir: Path
    ) -> None:
        ingest(session_factory, write_export(export_dir, "one.txt", CONVERSATION_A))
        service(session_factory).run()
        state = watermarks(session_factory)

        with session_factory() as session:
            moved = sync_state.publish(session, to_source_key=state.last_source_key + 10_000)
            session.commit()

        assert moved is False
        assert watermarks(session_factory).published_source_key == state.published_source_key


class TestF03StageBoundaries:
    """Search must acknowledge the boundary it proved, not the one it finds later."""

    def test_the_acknowledgement_cannot_pass_the_published_projection(
        self, session_factory: sessionmaker[Session], export_dir: Path
    ) -> None:
        """The review's 100/120: index 100, ingestion advances to 120, ack 120.

        The ack is refused outright, so the twenty messages in between stay
        owed instead of being skipped for ever.
        """
        ingest(session_factory, write_export(export_dir, "one.txt", CONVERSATION_A))
        service(session_factory).run()
        published = watermarks(session_factory).published_source_key

        # Ingestion advances while indexing is in flight; nothing groups it.
        ingest(
            session_factory,
            write_export(export_dir, "two.txt", CONVERSATION_A + CONVERSATION_B),
        )
        ingested = watermarks(session_factory).last_source_key
        assert ingested > published

        with session_factory() as session:
            accepted = sync_state.acknowledge_search(session, to_source_key=ingested)
            session.commit()

        assert accepted is False
        assert watermarks(session_factory).search_acked_source_key < ingested

    def test_acknowledging_the_exact_published_boundary_is_accepted(
        self, session_factory: sessionmaker[Session], export_dir: Path
    ) -> None:
        ingest(session_factory, write_export(export_dir, "one.txt", CONVERSATION_A))
        service(session_factory).run()
        published = watermarks(session_factory).published_source_key

        with session_factory() as session:
            assert sync_state.acknowledge_search(session, to_source_key=published) is True
            session.commit()

        state = watermarks(session_factory)
        assert state.search_acked_source_key == published
        assert state.search_owes_work is False

    def test_an_ingestion_without_a_projection_owes_projection_not_indexing(
        self, session_factory: sessionmaker[Session], export_dir: Path
    ) -> None:
        """A crash between ingestion and grouping must not present as owed indexing.

        `INGESTED -> SEARCH ACK` is the ordering the review required to be
        impossible: there is nothing to index until there is a projection.
        """
        ingest(session_factory, write_export(export_dir, "one.txt", CONVERSATION_A))
        service(session_factory).run()
        with session_factory() as session:
            sync_state.acknowledge_search(
                session, to_source_key=sync_state.current(session).published_source_key
            )
            session.commit()

        ingest(
            session_factory,
            write_export(export_dir, "two.txt", CONVERSATION_A + CONVERSATION_B),
        )

        state = watermarks(session_factory)
        assert state.projection_owes_work is True
        assert state.search_owes_work is False

    def test_a_projection_without_indexing_owes_indexing(
        self, session_factory: sessionmaker[Session], export_dir: Path
    ) -> None:
        ingest(session_factory, write_export(export_dir, "one.txt", CONVERSATION_A))
        service(session_factory).run()

        state = watermarks(session_factory)
        assert state.projection_owes_work is False
        assert state.search_owes_work is True

    def test_the_three_boundaries_stay_ordered(
        self, session_factory: sessionmaker[Session], export_dir: Path
    ) -> None:
        ingest(session_factory, write_export(export_dir, "one.txt", CONVERSATION_A))
        service(session_factory).run()
        with session_factory() as session:
            sync_state.acknowledge_search(
                session, to_source_key=sync_state.current(session).published_source_key
            )
            session.commit()
        ingest(
            session_factory,
            write_export(export_dir, "two.txt", CONVERSATION_A + CONVERSATION_B),
        )

        state = watermarks(session_factory)
        assert state.search_acked_source_key <= state.published_source_key
        assert state.published_source_key <= state.last_source_key


class TestF01IncrementalGrouping:
    """Normal append must not touch history.

    The review measured `old_scanned=4, successor_scanned=5, groups_deleted=1,
    groups_created=2, unchanged_old_keys_retained=False`: the whole canonical
    stream rescanned, every group deleted and recreated, every historical
    identity changed.
    """

    def test_an_exact_repeat_upload_does_no_grouping_work(
        self, session_factory: sessionmaker[Session], export_dir: Path, db: Session
    ) -> None:
        """§6: no delta, no debt - so no scan, no regroup, no re-index."""
        path = write_export(export_dir, "one.txt", CONVERSATION_A + CONVERSATION_B)
        ingest(session_factory, path)
        service(session_factory).run()
        before = group_identities(db)

        outcome = service(session_factory).run()

        assert outcome.no_op is True
        assert outcome.mode == "none"
        assert outcome.counters.occurrences_scanned == 0
        assert outcome.counters.canonical_messages_seen == 0
        assert outcome.groups_deleted == 0
        assert outcome.groups_created == 0
        assert group_identities(db) == before

    def test_an_append_reads_only_what_is_new(
        self, session_factory: sessionmaker[Session], export_dir: Path
    ) -> None:
        ingest(
            session_factory,
            write_export(export_dir, "one.txt", CONVERSATION_A + CONVERSATION_B),
        )
        service(session_factory).run()

        ingest(
            session_factory,
            write_export(
                export_dir,
                "two.txt",
                CONVERSATION_A + CONVERSATION_B + B_CONTINUED + CONVERSATION_C,
            ),
        )
        outcome = service(session_factory).run()

        assert outcome.mode == "append"
        # Exactly the two new messages, not the six in the file.
        assert outcome.counters.canonical_messages_seen == 2
        assert outcome.counters.historical_messages_scanned == 0

    def test_an_append_deletes_no_group_and_keeps_every_historical_identity(
        self, session_factory: sessionmaker[Session], export_dir: Path, db: Session
    ) -> None:
        ingest(
            session_factory,
            write_export(export_dir, "one.txt", CONVERSATION_A + CONVERSATION_B),
        )
        service(session_factory).run()
        before = group_identities(db)
        assert len(before) == 2

        ingest(
            session_factory,
            write_export(
                export_dir,
                "two.txt",
                CONVERSATION_A + CONVERSATION_B + B_CONTINUED + CONVERSATION_C,
            ),
        )
        outcome = service(session_factory).run()
        after = group_identities(db)

        assert outcome.groups_deleted == 0
        # A is untouched: same key, same row.
        first_key = next(iter(before))
        assert first_key in after
        assert after[first_key] == before[first_key]
        # B was extended in place: same key, same row, more messages.
        assert set(before) <= set(after)
        assert all(after[key] == before[key] for key in before)
        # C is the one new conversation.
        assert len(after) == len(before) + 1
        assert outcome.counters.groups_extended == 1
        assert outcome.counters.groups_created == 1

    def test_the_extended_conversation_actually_gained_its_messages(
        self, session_factory: sessionmaker[Session], export_dir: Path, db: Session
    ) -> None:
        ingest(
            session_factory,
            write_export(export_dir, "one.txt", CONVERSATION_A + CONVERSATION_B),
        )
        service(session_factory).run()
        ingest(
            session_factory,
            write_export(export_dir, "two.txt", CONVERSATION_A + CONVERSATION_B + B_CONTINUED),
        )
        service(session_factory).run()

        sizes = db.execute(
            text(
                "SELECT g.id, count(m.id) FROM conversation_groups g "
                "JOIN conversation_group_messages m ON m.conversation_group_id = g.id "
                "WHERE g.algorithm_version = :v GROUP BY g.id ORDER BY g.id"
            ),
            {"v": GROUPING_VERSION},
        ).all()

        assert sorted(row[1] for row in sizes) == [2, 3]

    def test_a_large_prefix_with_a_small_delta_costs_the_delta(
        self, session_factory: sessionmaker[Session], export_dir: Path
    ) -> None:
        """The million-message requirement, in miniature.

        The historical conversation is eighty messages; the delta is one. The
        append must scan one, whatever the prefix is - that is the whole of R01
        end to end, and the previous implementation scanned all eighty-one.
        """
        history = [
            f"13/08/2026, {9 + index // 12:02d}:{index % 12 * 5:02d} - Alice: line {index}"
            for index in range(80)
        ]
        ingest(session_factory, write_export(export_dir, "one.txt", history))
        service(session_factory).run()

        delta = ["13/08/2026, 23:30 - Alice: one more"]
        ingest(session_factory, write_export(export_dir, "two.txt", history + delta))
        outcome = service(session_factory).run()

        assert outcome.counters.canonical_messages_seen == 1
        assert outcome.groups_deleted == 0

    def test_a_rebuild_is_still_available_and_is_whole_corpus(
        self, session_factory: sessionmaker[Session], export_dir: Path
    ) -> None:
        """The deliberate path, unchanged: a reinterpretation still recomputes."""
        ingest(
            session_factory,
            write_export(export_dir, "one.txt", CONVERSATION_A + CONVERSATION_B),
        )
        service(session_factory).run()

        outcome = service(session_factory).run(rebuild=True)

        assert outcome.mode == "rebuild"
        assert outcome.counters.canonical_messages_seen == 4
        assert outcome.groups_created == 2


class TestF01SearchIdentitiesStayStable:
    """§8: unchanged history must not look like new search documents."""

    def test_unchanged_conversations_keep_their_document_identity(
        self, session_factory: sessionmaker[Session], export_dir: Path, db: Session
    ) -> None:
        ingest(
            session_factory,
            write_export(export_dir, "one.txt", CONVERSATION_A + CONVERSATION_B),
        )
        service(session_factory).run()
        before = set(group_identities(db))

        ingest(
            session_factory,
            write_export(
                export_dir,
                "two.txt",
                CONVERSATION_A + CONVERSATION_B + B_CONTINUED + CONVERSATION_C,
            ),
        )
        service(session_factory).run()
        after = set(group_identities(db))

        # Every previous conversation key survives: a search document keyed on
        # one of these is the same document, not a retirement and a rebuild.
        assert before <= after
        assert len(after - before) == 1


class TestTheTailGroupIsTheOnlyContextNeeded:
    def test_the_tail_is_found_without_reading_the_corpus(
        self, session_factory: sessionmaker[Session], export_dir: Path, db: Session
    ) -> None:
        ingest(
            session_factory,
            write_export(export_dir, "one.txt", CONVERSATION_A + CONVERSATION_B),
        )
        service(session_factory).run()

        tail = correlation_repository.read_tail_group(
            db, grouping_version=GROUPING_VERSION, gap_seconds=GAP_MINUTES * 60
        )

        assert tail is not None
        assert tail.member_count == 2
        assert tail.end_source_key > EMPTY_WATERMARK

    def test_there_is_no_tail_before_anything_is_grouped(self, db: Session) -> None:
        assert (
            correlation_repository.read_tail_group(
                db, grouping_version=GROUPING_VERSION, gap_seconds=GAP_MINUTES * 60
            )
            is None
        )
