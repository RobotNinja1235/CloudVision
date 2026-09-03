"""Fixtures for the search index tests, against real PostgreSQL and pgvector.

SQLite cannot stand in for any of this. The invariants live in a partial unique
index on a constant, in ``ON CONFLICT DO UPDATE ... WHERE``, in JSONB
extraction and in the ``vector`` type itself - a passing SQLite test would
prove nothing about the things that hold the index together.

Every test here uses the deterministic fake backend. Nothing in this package
claims anything about retrieval *quality*: fake vectors prove plumbing,
scoping and lifecycle, and semantic relevance waits for a real model in
Phase 25.
"""

from __future__ import annotations

from collections.abc import Iterator
from datetime import UTC, datetime

import pytest
from sqlalchemy import Engine, select, text
from sqlalchemy.orm import Session, sessionmaker

from app.models.search import SearchChunk, SearchDocument
from app.models.servicenow import ChangeRequest, Incident
from app.models.sync import SourceImport
from app.models.whatsapp import (
    ConversationGroup,
    ConversationGroupMessage,
    WhatsAppMessage,
    WhatsAppMessageOccurrence,
)
from app.services.search.embedding import DeterministicFakeEmbeddingBackend
from app.services.search.generations import GenerationBuilder
from app.services.search.service import SearchIndexService
from app.services.sync.locking import advisory_lock_key
from app.services.whatsapp import repository as ingestion
from app.services.whatsapp.types import FINGERPRINT_VERSION, PARSER_VERSION
from app.services.whatsapp_correlation.types import GROUP_TYPE, GROUPING_VERSION

pytestmark = pytest.mark.integration

NOW = datetime(2026, 8, 1, 12, 0, tzinfo=UTC)

#: Emptied around every test in this package. Reference data - change type
#: values, and anything else a migration seeds - is deliberately absent.
TRUNCATED_TABLES = (
    "search_chunks",
    "search_documents",
    "search_index_generations",
    "message_record_links",
    "conversation_group_messages",
    "conversation_groups",
    "whatsapp_message_occurrences",
    "whatsapp_messages",
    "change_state_history",
    "change_request",
    "incident",
    "problem",
    "sc_req_item",
    "source_records",
    "source_imports",
)


def _empty(engine: Engine) -> None:
    """Empty the source and index tables. Only ever on a test database.

    The name check is not paranoia. This is the one destructive fixture in the
    suite, it is driven by an environment variable, and developer machines run
    more than one PostgreSQL - CloudVision on 5433 beside whatever else is on
    5434. A mistyped ``TEST_DATABASE_URL`` must fail loudly here rather than
    quietly truncate somebody's working data.
    """
    with engine.begin() as connection:
        database = connection.execute(text("SELECT current_database()")).scalar_one()
        if "test" not in database.lower():
            raise RuntimeError(
                f"refusing to truncate database {database!r}: these tests only run "
                "against a disposable database whose name identifies it as one"
            )
        connection.execute(text(f"TRUNCATE {', '.join(TRUNCATED_TABLES)} RESTART IDENTITY CASCADE"))


#: Serialises whole test runs against one database. These tests truncate, so two
#: pytest processes sharing a TEST_DATABASE_URL wipe each other's rows and fail
#: in ways that look exactly like real concurrency bugs. Blocking is the right
#: answer: a second run waits instead of producing a confusing red suite.
_RUN_LOCK_KEY = advisory_lock_key("cloudvision:tests:search_schema")


@pytest.fixture(scope="session", autouse=True)
def _exclusive_test_run(schema_engine: Engine) -> Iterator[None]:
    connection = schema_engine.connect()
    try:
        held = connection.execute(
            text("SELECT pg_try_advisory_lock(:key)"), {"key": _RUN_LOCK_KEY}
        ).scalar_one()
        if not held:
            # Say why we are stopping. Waiting silently for minutes looks like a
            # hang, and the reason - another run owns the database - is not
            # something the reader can guess from a stalled progress line.
            print(
                "waiting: another test run holds the search test database; "
                "this run starts when that one finishes",
                flush=True,
            )
            connection.execute(text("SELECT pg_advisory_lock(:key)"), {"key": _RUN_LOCK_KEY})
        connection.commit()
        yield
    finally:
        connection.execute(text("SELECT pg_advisory_unlock(:key)"), {"key": _RUN_LOCK_KEY})
        connection.commit()
        connection.close()


@pytest.fixture
def session_factory(schema_engine: Engine) -> Iterator[sessionmaker[Session]]:
    """Sessions on independent connections, exactly as in production.

    The rest of the schema suite wraps each test in one transaction and rolls
    it back, which cannot work here. The indexer opens its own sessions and
    commits them - that separation is the failure-isolation design, and it is
    what keeps an embedding outage from rolling back a ServiceNow commit. Put
    those sessions on one shared connection as nested savepoints and the outer
    read-only session, closing without a commit, silently discards everything
    the inner ones committed: the fixture would be testing the exact opposite
    of the property under test.

    So these are real connections and real commits, and the tables are emptied
    around each test instead. That is safe here and nowhere else: this runs
    only against ``TEST_DATABASE_URL``, which is a disposable database.
    """
    _empty(schema_engine)
    factory = sessionmaker(bind=schema_engine, expire_on_commit=False)
    try:
        yield factory
    finally:
        _empty(schema_engine)


@pytest.fixture
def db(session_factory: sessionmaker[Session]) -> Iterator[Session]:
    """A session for arranging source rows and asserting on stored state."""
    session = session_factory()
    try:
        yield session
    finally:
        session.rollback()
        session.close()


@pytest.fixture
def backend() -> DeterministicFakeEmbeddingBackend:
    return DeterministicFakeEmbeddingBackend()


@pytest.fixture
def indexed(
    db: Session,
    session_factory: sessionmaker[Session],
    backend: DeterministicFakeEmbeddingBackend,
) -> Iterator[tuple[int, ChangeRequest]]:
    """One activated generation holding one change at its original version."""
    row = add_change(db, "a" * 32, number="CHG0000001", title="V0 original title")
    db.commit()
    outcome = builder(session_factory, backend).build()
    assert outcome.activated
    assert outcome.generation_id is not None
    yield outcome.generation_id, row


# -- construction helpers ---------------------------------------------------


def builder(
    session_factory: sessionmaker[Session], backend: DeterministicFakeEmbeddingBackend
) -> GenerationBuilder:
    """A builder wired to the same engine its sessions are bound to.

    The engine is taken from the session factory rather than passed in by every
    caller. It is not a convenience: activation now requires a real cutover
    coordinator, so a builder without an engine refuses to activate. Deriving
    it here means these tests drive the production path - real barriers, real
    boundary recapture - instead of a variant that skips them.
    """
    return GenerationBuilder(session_factory, backend, engine=session_factory.kw["bind"])


def service(
    session_factory: sessionmaker[Session], backend: DeterministicFakeEmbeddingBackend
) -> SearchIndexService:
    return SearchIndexService(session_factory, backend)


def add_change(
    db: Session,
    sys_id: str,
    *,
    number: str = "CHG0000001",
    title: str = "Migrate the payments database",
    updated: datetime = NOW,
    created: datetime | None = None,
    description: str | None = "Move the primary to the new cluster.",
) -> ChangeRequest:
    row = ChangeRequest(
        sys_id=sys_id,
        number=number,
        short_description=title,
        description=description,
        sys_updated_on=updated,
        sys_created_on=created or updated,
        u_state=3,
        u_type=0,
    )
    db.add(row)
    db.flush()
    return row


def add_incident(db: Session, sys_id: str, *, number: str = "INC0000001") -> Incident:
    row = Incident(
        sys_id=sys_id,
        number=number,
        short_description="Checkout returns 500",
        description="Started after the deploy.",
        sys_updated_on=NOW,
        sys_created_on=NOW,
        state=2,
    )
    db.add(row)
    db.flush()
    return row


def add_whatsapp_projection(
    db: Session,
    *,
    identifier_suffix: str,
    bodies: list[str],
    finished_at: datetime = NOW,
) -> tuple[SourceImport, ConversationGroup]:
    """One successful import with one conversation. The Phase 09 shape."""
    prefix = ingestion.source_identifier_prefix(PARSER_VERSION, FINGERPRINT_VERSION)
    record = SourceImport(
        source_name=ingestion.SOURCE_WHATSAPP,
        source_identifier=f"{prefix}{identifier_suffix}",
        status=ingestion.STATUS_SUCCEEDED,
        finished_at=finished_at,
        extra={
            "parser_version": PARSER_VERSION,
            "fingerprint_version": FINGERPRINT_VERSION,
        },
    )
    db.add(record)
    db.flush()

    group = ConversationGroup(
        group_type=GROUP_TYPE,
        algorithm_version=GROUPING_VERSION,
        source_import_id=record.id,
        effective_gap_seconds=1800,
        start_source_message_index=0,
        end_source_message_index=len(bodies) - 1,
        started_at=NOW,
        ended_at=NOW,
        extra={"conversation_key": f"import={record.id}|{GROUPING_VERSION}|gap=1800|start=0"},
    )
    db.add(group)
    db.flush()

    for position, body in enumerate(bodies):
        message = WhatsAppMessage(
            fingerprint=f"{identifier_suffix}-{position}",
            fingerprint_version=FINGERPRINT_VERSION,
            kind="authored",
            message_timestamp=NOW,
            message_text=body,
            normalized_text=body,
        )
        db.add(message)
        db.flush()
        occurrence = WhatsAppMessageOccurrence(
            whatsapp_message_id=message.id,
            source_import_id=record.id,
            source_message_index=position,
        )
        db.add(occurrence)
        db.flush()
        db.add(
            ConversationGroupMessage(
                conversation_group_id=group.id,
                whatsapp_message_id=message.id,
                whatsapp_message_occurrence_id=occurrence.id,
                position=position,
            )
        )
    db.flush()
    return record, group


# -- inspection helpers -----------------------------------------------------


def documents_of(db: Session, generation_id: int) -> list[SearchDocument]:
    return list(
        db.execute(
            select(SearchDocument)
            .where(SearchDocument.generation_id == generation_id)
            .order_by(SearchDocument.id)
        )
        .scalars()
        .all()
    )


def chunk_texts(db: Session, document_id: int) -> list[str]:
    return [
        row[0]
        for row in db.execute(
            select(SearchChunk.content)
            .where(SearchChunk.document_id == document_id)
            .order_by(SearchChunk.chunk_index)
        ).all()
    ]
