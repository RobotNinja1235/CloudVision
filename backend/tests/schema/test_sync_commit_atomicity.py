"""CV-15-TEST-001: the page transaction, failed at the database.

The existing atomicity test fails an HTTP fetch on the second page. That proves
the *walk* stops, which is worth proving and is not the same claim: it never
reaches a commit, so it cannot show what happens when one is refused.

These do. The commit itself is made to fail inside PostgreSQL - the transaction
aborts the way a deadlock, a constraint or a lost connection would abort it -
and durability is then read back through a session that was not part of it.
A session that participated in the transaction can report rows the database
never kept.
"""

from __future__ import annotations

from collections.abc import Iterator
from datetime import UTC, datetime
from typing import Any

import httpx
import pytest
from sqlalchemy import Engine, text
from sqlalchemy.orm import Session, sessionmaker

from app.services.search.embedding import DeterministicFakeEmbeddingBackend
from app.services.search.freshness import count_candidates, servicenow_candidates
from app.services.search.generations import GenerationBuilder
from app.services.search.service import SearchIndexService
from app.services.servicenow.client import ServiceNowClient
from app.services.servicenow.config import ServiceNowConfig
from app.services.servicenow.models import LogicalDataset, ServiceNowDiscoveryResult
from app.services.servicenow.source_schema import resolve_schema
from app.services.sync.servicenow_sync import ServiceNowSyncService
from app.services.sync.watermark import set_watermark
from tests.schema.test_incremental_sync import change_record

pytestmark = pytest.mark.integration

CHANGE_TABLE = "change_request"
BASE = datetime(2026, 8, 19, 12, 0, tzinfo=UTC)
SYNC_TO = datetime(2026, 8, 19, 12, 30, tzinfo=UTC)
MOMENT = "2026-08-19 12:05:00"
#: Where a window that ends at SYNC_TO is closed: the second it falls in, and the skew, stay open.
CLOSED = datetime(2026, 8, 19, 12, 29, 58, tzinfo=UTC)

TABLES = (
    "search_chunks",
    "search_documents",
    "search_index_generations",
    "change_state_history",
    "source_records",
    "sync_state",
    "change_request",
    "sync_runs",
)


@pytest.fixture
def sync_schema(discovery: dict[str, Any]) -> Any:
    return resolve_schema(ServiceNowDiscoveryResult.model_validate(discovery))


@pytest.fixture
def factory(schema_engine: Engine) -> Iterator[sessionmaker[Session]]:
    def wipe() -> None:
        with schema_engine.begin() as connection:
            for table in TABLES:
                connection.execute(text(f"DELETE FROM {table}"))  # noqa: S608 - fixed list

    wipe()
    yield sessionmaker(bind=schema_engine, expire_on_commit=False)
    wipe()


class RefusingCommit:
    """A session factory whose commits abort in the database.

    Not a patched Python method that raises before doing anything: the session
    runs a statement PostgreSQL rejects, which puts the transaction in the
    aborted state a real failure puts it in, and *then* the error propagates.
    Everything the transaction had written goes with it.
    """

    def __init__(self, inner: sessionmaker[Session]) -> None:
        self._inner = inner
        self.refused = False

    def __call__(self) -> Session:
        session = self._inner()
        original = session.commit
        factory = self

        def commit() -> None:
            # Refused by what the transaction is carrying, not by how many
            # commits have gone before it. The run bookkeeping commits its own
            # sessions, and counting would make this test depend on how many
            # times it happens to do so.
            carries_rows = session.execute(text("SELECT count(*) FROM change_request")).scalar_one()
            if carries_rows and not factory.refused:
                factory.refused = True
                session.execute(text("SELECT 1 / 0"))
            original()

        session.commit = commit  # type: ignore[method-assign]
        return session


def instance(rows: list[dict[str, Any]]) -> Any:
    def handler(request: httpx.Request) -> httpx.Response:
        query = request.url.params.get("sysparm_query", "")
        # Every row is newer than the seeded cursor and inside the window, so
        # the first forward query returns them and the walk then stops.
        served = rows if "sys_id>" not in query else []
        return httpx.Response(
            200,
            json={"result": served},
            headers={"Content-Type": "application/json"},
        )

    return handler


def service(
    handler: Any,
    factory: sessionmaker[Session] | RefusingCommit,
    sync_schema: Any,
    *,
    search_service: Any = None,
) -> ServiceNowSyncService:
    config = ServiceNowConfig(
        base_url="https://cloudvision-demo.invalid",
        username="fake-user",
        password="not-a-real-servicenow-password",
        max_retries=0,
        retry_backoff_seconds=0.0,
    )
    return ServiceNowSyncService(
        ServiceNowClient(config, transport=httpx.MockTransport(handler), sleep=lambda _s: None),
        factory,  # type: ignore[arg-type]
        sync_schema,
        page_size=50,
        overlap_seconds=0,
        clock=lambda: SYNC_TO,
        search_service=search_service,
    )


def seed_cursor(factory: sessionmaker[Session]) -> None:
    with factory() as session:
        set_watermark(session, source_table=CHANGE_TABLE, watermark=BASE)
        session.commit()


def durable(engine: Engine, statement: str) -> Any:
    """Read through a connection that took no part in the transaction."""
    with engine.connect() as connection:
        return connection.execute(text(statement)).scalar_one()


class TestACommitThatFails:
    """Neither the rows nor the position survive a refused commit."""

    def test_nothing_is_durable_when_the_page_commit_aborts(
        self, factory: sessionmaker[Session], schema_engine: Engine, sync_schema: Any
    ) -> None:
        seed_cursor(factory)
        refusing = RefusingCommit(factory)
        row = change_record("a", updated=MOMENT, number="CHG-ATOMIC")

        with pytest.raises(Exception, match="division by zero"):
            service(instance([row]), refusing, sync_schema).sync_all(
                datasets=[LogicalDataset.CHANGES]
            )

        # The mirror row was written inside the transaction that aborted.
        assert (
            durable(
                schema_engine,
                "SELECT count(*) FROM change_request WHERE number = 'CHG-ATOMIC'",
            )
            == 0
        )
        # And so was the cursor. A position without its rows is the permanent
        # skip the whole design exists to prevent.
        assert (
            durable(
                schema_engine,
                "SELECT count(*) FROM sync_state "
                "WHERE source_table = 'change_request' AND watermark_sys_id IS NOT NULL",
            )
            == 0
        )

    def test_the_watermark_is_still_the_one_the_run_started_from(
        self, factory: sessionmaker[Session], schema_engine: Engine, sync_schema: Any
    ) -> None:
        """Not merely inexact - unchanged. The run left no trace of progress."""
        seed_cursor(factory)
        refusing = RefusingCommit(factory)

        with pytest.raises(Exception, match="division by zero"):
            service(
                instance([change_record("a", updated=MOMENT, number="CHG-ATOMIC")]),
                refusing,
                sync_schema,
            ).sync_all(datasets=[LogicalDataset.CHANGES])

        with schema_engine.connect() as connection:
            stored = connection.execute(
                text(
                    "SELECT last_successful_watermark FROM sync_state "
                    "WHERE source_table = 'change_request'"
                )
            ).scalar_one()
        assert stored == BASE

    def test_the_next_run_re_reads_and_commits(
        self, factory: sessionmaker[Session], schema_engine: Engine, sync_schema: Any
    ) -> None:
        """The failure is recoverable, which is the other half of atomicity."""
        seed_cursor(factory)
        row = change_record("a", updated=MOMENT, number="CHG-ATOMIC")
        refusing = RefusingCommit(factory)
        with pytest.raises(Exception, match="division by zero"):
            service(instance([row]), refusing, sync_schema).sync_all(
                datasets=[LogicalDataset.CHANGES]
            )

        # A fresh service and a healthy database, as a restart would give.
        service(instance([row]), factory, sync_schema).sync_all(datasets=[LogicalDataset.CHANGES])

        assert (
            durable(
                schema_engine,
                "SELECT count(*) FROM change_request WHERE number = 'CHG-ATOMIC'",
            )
            == 1
        )


class TestAnInterruptionAfterTheCommit:
    """The commit landed; the work that follows it did not."""

    class Exploding:
        """A search service whose post-commit refresh dies.

        Stands in for the process being killed between the commit and the
        derivative work - the case the mirror must survive, because the commit
        already happened and nothing may take it back.
        """

        def __init__(self) -> None:
            self.calls = 0

        def refresh_targets(self, *args: Any, **kwargs: Any) -> None:
            del args, kwargs
            self.calls += 1
            raise RuntimeError("the process died before indexing")

        def refresh_company_knowledge(self, *args: Any, **kwargs: Any) -> None:
            del args, kwargs
            raise RuntimeError("the process died before indexing")

    def test_the_row_and_its_position_stay_committed(
        self, factory: sessionmaker[Session], schema_engine: Engine, sync_schema: Any
    ) -> None:
        seed_cursor(factory)
        exploding = self.Exploding()

        service(
            instance([change_record("a", updated=MOMENT, number="CHG-COMMITTED")]),
            factory,
            sync_schema,
            search_service=exploding,
        ).sync_all(datasets=[LogicalDataset.CHANGES])

        assert exploding.calls == 1
        assert (
            durable(
                schema_engine,
                "SELECT count(*) FROM change_request WHERE number = 'CHG-COMMITTED'",
            )
            == 1
        )
        # The cursor is where the page that is in the mirror left it: the window was read to its
        # end, so the newest closed second of it. Rolling it back because a derivative failed
        # would re-read work already done and, far worse, make the mirror depend on the index
        # being reachable.
        with schema_engine.connect() as connection:
            stored = connection.execute(
                text(
                    "SELECT last_successful_watermark FROM sync_state "
                    "WHERE source_table = 'change_request'"
                )
            ).scalar_one()
        assert stored == CLOSED

    def test_the_owed_indexing_is_still_there_to_be_found(
        self, factory: sessionmaker[Session], schema_engine: Engine, sync_schema: Any
    ) -> None:
        """A restart repairs what the interruption skipped.

        This is what makes the asymmetry legitimate. The commit is kept and the
        derivative is dropped only because the derivative is *recoverable*: the
        forward pass asks which records lack a current representation, not
        which records were recently synchronised, so a row whose refresh died
        is still owed work afterwards - and running the pass pays it.
        """
        generation = GenerationBuilder(
            factory, DeterministicFakeEmbeddingBackend(), engine=schema_engine
        ).build()
        assert generation.activated
        seed_cursor(factory)

        service(
            instance([change_record("a", updated=MOMENT, number="CHG-COMMITTED")]),
            factory,
            sync_schema,
            search_service=self.Exploding(),
        ).sync_all(datasets=[LogicalDataset.CHANGES])

        candidates = servicenow_candidates(generation.generation_id, CHANGE_TABLE)
        with factory() as session:
            assert count_candidates(session, candidates) == 1

        # The restart: a healthy service, doing nothing special about the
        # interruption because it does not need to know one happened.
        SearchIndexService(
            factory, DeterministicFakeEmbeddingBackend(), engine=schema_engine
        ).refresh()

        with factory() as session:
            assert count_candidates(session, candidates) == 0

    def test_the_run_still_succeeds(self, factory: sessionmaker[Session], sync_schema: Any) -> None:
        """Indexing is derivative; reconciliation repairs it.

        A failed refresh must not fail the table, or ServiceNow freshness would
        depend on the availability of the embedding backend.
        """
        seed_cursor(factory)

        result = service(
            instance([change_record("a", updated=MOMENT, number="CHG-COMMITTED")]),
            factory,
            sync_schema,
            search_service=self.Exploding(),
        ).sync_all(datasets=[LogicalDataset.CHANGES])

        assert result.tables[0].status == "succeeded"


class CommitObserver:
    """A session factory that records what each commit was about to make durable.

    Read *inside* the transaction, immediately before it commits, so the answer
    is "what is this commit carrying" rather than "what does the database look
    like now". Nothing is interrupted: this is a microscope, not a fault.

    The baseline cursor is read once through a separate connection, so "the
    cursor moved" means moved from where the run started rather than from
    whatever the previous statement left.
    """

    ROWS = "SELECT count(*) FROM change_request WHERE number = 'CHG-ATOMIC'"
    CURSOR = (
        "SELECT last_successful_watermark, watermark_sys_id FROM sync_state "
        "WHERE source_table = 'change_request'"
    )

    def __init__(self, inner: sessionmaker[Session], engine: Engine) -> None:
        self._inner = inner
        self._engine = engine
        #: One entry per commit, as (this commit published rows, moved cursor).
        self.commits: list[tuple[bool, bool]] = []

    def __call__(self) -> Session:
        session = self._inner()
        original = session.commit
        observer = self

        def commit() -> None:
            # What this transaction is about to change, which is the difference
            # between its own view and what is already durable. Reading the
            # in-transaction view alone cannot tell "I wrote this row" from
            # "somebody committed it a moment ago", and every commit after the
            # first would then look like it published the page again.
            #
            # A concurrent reader is safe here: PostgreSQL readers never block
            # on a writer's locks, so this cannot deadlock against the
            # transaction it is inspecting.
            with observer._engine.connect() as outside:
                durable_rows = outside.execute(text(observer.ROWS)).scalar_one()
                durable_cursor = outside.execute(text(observer.CURSOR)).one_or_none()
            mine_rows = session.execute(text(observer.ROWS)).scalar_one()
            mine_cursor = session.execute(text(observer.CURSOR)).one_or_none()

            observer.commits.append((mine_rows != durable_rows, mine_cursor != durable_cursor))
            original()

        session.commit = commit  # type: ignore[method-assign]
        return session

    @property
    def publishing(self) -> list[tuple[bool, bool]]:
        """Only the commits that made either half durable."""
        return [entry for entry in self.commits if entry[0] or entry[1]]


class TestTheMirrorAndTheCursorCommitTogether:
    """The property the refused-commit tests cannot see.

    Interrupting the first commit proves a rollback is clean. It says nothing
    about a build that commits the mirror, succeeds, and commits the cursor
    afterwards - there is no failure in that story at all, and every assertion
    about "nothing is durable after an abort" still holds.

    So this asserts the invariant directly: every commit that publishes one
    half publishes the other, in the same transaction.
    """

    def test_no_commit_publishes_one_half_without_the_other(
        self, factory: sessionmaker[Session], schema_engine: Engine, sync_schema: Any
    ) -> None:
        seed_cursor(factory)
        observer = CommitObserver(factory, schema_engine)

        service(
            instance([change_record("a", updated=MOMENT, number="CHG-ATOMIC")]),
            observer,
            sync_schema,
        ).sync_all(datasets=[LogicalDataset.CHANGES])

        assert observer.publishing, "the run published nothing at all"
        for carried_rows, moved_cursor in observer.publishing:
            assert carried_rows and moved_cursor, (
                "a commit made the mirror and the cursor durable separately: "
                f"rows={carried_rows} cursor={moved_cursor}"
            )

    def test_exactly_one_transaction_publishes_the_page(
        self, factory: sessionmaker[Session], schema_engine: Engine, sync_schema: Any
    ) -> None:
        """One page, one publishing commit.

        Two would mean the work was split even if both halves happened to carry
        both flags - the second would be re-publishing what the first already
        made durable.
        """
        seed_cursor(factory)
        observer = CommitObserver(factory, schema_engine)

        service(
            instance([change_record("a", updated=MOMENT, number="CHG-ATOMIC")]),
            observer,
            sync_schema,
        ).sync_all(datasets=[LogicalDataset.CHANGES])

        assert len(observer.publishing) == 1

    def test_both_halves_are_durable_afterwards(
        self, factory: sessionmaker[Session], schema_engine: Engine, sync_schema: Any
    ) -> None:
        """Read back through a connection that took no part in the run."""
        seed_cursor(factory)
        observer = CommitObserver(factory, schema_engine)

        service(
            instance([change_record("a", updated=MOMENT, number="CHG-ATOMIC")]),
            observer,
            sync_schema,
        ).sync_all(datasets=[LogicalDataset.CHANGES])

        assert (
            durable(
                schema_engine,
                "SELECT count(*) FROM change_request WHERE number = 'CHG-ATOMIC'",
            )
            == 1
        )
        # The position is the newest closed second of the window the page ended, written in the
        # transaction that wrote the page.
        assert (
            durable(
                schema_engine,
                "SELECT last_successful_watermark FROM sync_state "
                "WHERE source_table = 'change_request'",
            )
            == CLOSED
        )
