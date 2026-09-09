"""A `cmdb_ci_service` page, through the real sync service, reaches the profile.

The other freshness tests mark revisions the way the sync does. This one does
not simulate anything: it builds the actual :class:`ServiceNowSyncService`
against a mocked HTTP instance, lets it resolve the real ``services`` dataset
from the live discovery artifact, and watches a renamed service travel all the
way from a GET response to the searchable text of the document assembled around
it.

That path had a gap. ``cmdb_ci_service`` is a source table whose *document* is
something else - the assembled ``company_knowledge / cloud_service_profile`` -
so the post-page ``refresh_targets`` hook, which only knows about tables that
are documents in their own right, returned without doing anything. ServiceNow
could rename a service or move its owning team and the index would go on
answering with the old one.

The fix is not to make the catalogue a direct RAG document. It is to advance the
derived document's revision inside the page transaction, and refresh the derived
document after it - which is what the assertions below check, including the
negative one that no bare catalogue row appears in retrieval.

The discovery artifact rather than the sanitised fixture, because the fixture
does not carry the ``services`` dataset and inventing field names for it would
be testing a mapping this instance does not have.
"""

from __future__ import annotations

import json
from collections.abc import Iterator
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import httpx
import pytest
from sqlalchemy import Engine, select, text
from sqlalchemy.orm import Session, sessionmaker

from app.models.knowledge import Customer, CustomerSystem, CustomerSystemService
from app.models.search import SearchDocument
from app.models.servicenow import SERVICE_TABLE, CmdbCiService
from app.services.company_knowledge import publication
from app.services.search import company_revision
from app.services.search.embedding import DeterministicFakeEmbeddingBackend
from app.services.search.generations import GenerationBuilder
from app.services.search.knowledge_builders import (
    SERVICE_PROFILE_TABLE,
    SOURCE_COMPANY_KNOWLEDGE,
)
from app.services.search.knowledge_refresh import outstanding_knowledge
from app.services.search.service import SearchIndexService
from app.services.servicenow.client import ServiceNowClient
from app.services.servicenow.config import ServiceNowConfig
from app.services.servicenow.models import LogicalDataset, ServiceNowDiscoveryResult
from app.services.servicenow.source_schema import resolve_schema
from app.services.sync.servicenow_sync import ServiceNowSyncService
from app.services.sync.watermark import set_watermark

pytestmark = pytest.mark.integration

DISCOVERY = Path(__file__).resolve().parents[2].parent / "docs" / "servicenow" / "discovery.json"

PG = "p" * 32
WATERMARK = datetime(2026, 9, 9, 12, 0, tzinfo=UTC)
SYNC_TO = datetime(2026, 9, 9, 12, 30, tzinfo=UTC)

TABLES = (
    "company_search_revisions",
    "search_chunks",
    "search_documents",
    "search_index_generations",
    "cloud_service_knowledge",
    "cloud_service_dependencies",
    "customer_system_services",
    "customer_systems",
    "customers",
    "cmdb_ci_service",
    "source_records",
    "sync_state",
    "sync_runs",
)


@pytest.fixture
def live_schema() -> Any:
    """The real resolved mapping, so the sync reads the fields the instance has."""
    if not DISCOVERY.exists():  # pragma: no cover - the artifact is committed
        pytest.skip("discovery artifact is absent")
    payload = json.loads(DISCOVERY.read_text(encoding="utf-8"))
    if "services" not in payload.get("tables", {}):
        pytest.skip("this discovery artifact predates the services dataset")
    return resolve_schema(ServiceNowDiscoveryResult.model_validate(payload))


@pytest.fixture
def session_factory(schema_engine: Engine) -> Iterator[sessionmaker[Session]]:
    def wipe() -> None:
        with schema_engine.begin() as connection:
            for table in TABLES:
                connection.execute(text(f"DELETE FROM {table}"))  # noqa: S608 - fixed list

    wipe()
    yield sessionmaker(bind=schema_engine, expire_on_commit=False)
    wipe()


class ServiceInstance:
    """One page of `cmdb_ci_service`, and a record of every request made."""

    def __init__(self, rows: list[dict[str, Any]]) -> None:
        self.rows = rows
        self.requests: list[httpx.Request] = []

    def __call__(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        offset = int(request.url.params.get("sysparm_offset", 0) or 0)
        result = self.rows if offset == 0 else []
        return httpx.Response(
            200,
            content=json.dumps({"result": result}).encode(),
            headers={"Content-Type": "application/json"},
        )

    @property
    def methods(self) -> set[str]:
        return {request.method for request in self.requests}


def service_row(name: str, *, updated: datetime) -> dict[str, Any]:
    """A ServiceNow payload, in the wire shapes the adapter expects."""
    stamp = updated.strftime("%Y-%m-%d %H:%M:%S")
    return {
        "sys_id": PG,
        "name": name,
        "number": "BSN0001051",
        "short_description": "Managed relational database",
        "operational_status": "1",
        "assignment_group": {"display_value": "Cloud Data", "value": "g" * 32},
        "sys_created_on": stamp,
        "sys_updated_on": stamp,
    }


@pytest.fixture
def graph(session_factory: sessionmaker[Session]) -> dict[str, int]:
    """The mirrored service, and one customer system that consumes it."""
    with session_factory() as session:
        session.add(
            CmdbCiService(
                sys_id=PG,
                sys_updated_on=WATERMARK,
                name="PostgreSQL",
                number="BSN0001051",
                short_description="Managed relational database",
                operational_status=1,
                assignment_group="Cloud Data",
            )
        )
        customer = Customer(customer_key="acme", name="Acme")
        session.add(customer)
        session.flush()
        system = CustomerSystem(customer_id=customer.id, name="Billing")
        session.add(system)
        session.flush()
        session.add(CustomerSystemService(system_id=system.id, service_id=PG))
        publication.record(session, publication.closure(session, system_ids=[system.id]))
        session.commit()
        return {"customer": customer.id, "system": system.id}


def sync_service(
    instance: ServiceInstance,
    session_factory: sessionmaker[Session],
    live_schema: Any,
    *,
    engine: Engine,
    search: SearchIndexService | None,
) -> ServiceNowSyncService:
    config = ServiceNowConfig(
        base_url="https://cloudvision-demo.invalid",
        username="fake-user",
        password="not-a-real-servicenow-password",
        max_retries=0,
        retry_backoff_seconds=0.0,
    )
    client = ServiceNowClient(
        config, transport=httpx.MockTransport(instance), sleep=lambda _s: None
    )
    return ServiceNowSyncService(
        client,
        session_factory,
        live_schema,
        engine=engine,
        page_size=10,
        overlap_seconds=0,
        clock=lambda: SYNC_TO,
        search_service=search,
    )


def build_index(
    session_factory: sessionmaker[Session], backend: DeterministicFakeEmbeddingBackend
) -> int:
    outcome = GenerationBuilder(session_factory, backend, engine=session_factory.kw["bind"]).build()
    assert outcome.activated
    assert outcome.generation_id is not None
    return outcome.generation_id


def profile(session: Session, generation_id: int) -> SearchDocument:
    return session.execute(
        select(SearchDocument).where(
            SearchDocument.generation_id == generation_id,
            SearchDocument.source_table == SERVICE_PROFILE_TABLE,
            SearchDocument.source_identity == PG,
        )
    ).scalar_one()


def chunk_text(session: Session, document_id: int) -> str:
    return " ".join(
        session.execute(
            text("SELECT content FROM search_chunks WHERE document_id = :id ORDER BY chunk_index"),
            {"id": document_id},
        )
        .scalars()
        .all()
    )


def run_sync(service: ServiceNowSyncService, session_factory: sessionmaker[Session]) -> None:
    with session_factory() as session:
        set_watermark(session, source_table=SERVICE_TABLE, watermark=WATERMARK)
        session.commit()
    service.run_cycle(datasets=[LogicalDataset.SERVICES])


class TestARenamedServiceReachesTheIndex:
    def test_the_mirror_takes_the_new_name(
        self,
        session_factory: sessionmaker[Session],
        live_schema: Any,
        schema_engine: Engine,
        graph: dict[str, int],
    ) -> None:
        instance = ServiceInstance([service_row("PostgreSQL (managed)", updated=SYNC_TO)])
        run_sync(
            sync_service(instance, session_factory, live_schema, engine=schema_engine, search=None),
            session_factory,
        )

        with session_factory() as session:
            assert session.get(CmdbCiService, PG).name == "PostgreSQL (managed)"

    def test_servicenow_is_only_read(
        self,
        session_factory: sessionmaker[Session],
        live_schema: Any,
        schema_engine: Engine,
        graph: dict[str, int],
    ) -> None:
        """The whole exchange, and not one request that could change anything."""
        instance = ServiceInstance([service_row("PostgreSQL (managed)", updated=SYNC_TO)])
        run_sync(
            sync_service(instance, session_factory, live_schema, engine=schema_engine, search=None),
            session_factory,
        )

        assert instance.methods == {"GET"}

    def test_the_profile_revision_advances_in_the_page_transaction(
        self,
        session_factory: sessionmaker[Session],
        live_schema: Any,
        schema_engine: Engine,
        graph: dict[str, int],
    ) -> None:
        """No search service at all, so nothing but the commit can have done it.

        This is the restart guarantee: the mirror row and the statement that
        indexing is owed land together, so a process dying immediately after
        leaves a database that already knows.
        """
        with session_factory() as session:
            before = company_revision.current(session)[(SERVICE_PROFILE_TABLE, PG)]

        instance = ServiceInstance([service_row("PostgreSQL (managed)", updated=SYNC_TO)])
        run_sync(
            sync_service(instance, session_factory, live_schema, engine=schema_engine, search=None),
            session_factory,
        )

        with session_factory() as session:
            assert company_revision.current(session)[(SERVICE_PROFILE_TABLE, PG)] > before

    def test_the_change_becomes_owed_without_any_hook(
        self,
        session_factory: sessionmaker[Session],
        live_schema: Any,
        schema_engine: Engine,
        graph: dict[str, int],
    ) -> None:
        backend = DeterministicFakeEmbeddingBackend()
        generation_id = build_index(session_factory, backend)

        instance = ServiceInstance([service_row("PostgreSQL (managed)", updated=SYNC_TO)])
        run_sync(
            sync_service(instance, session_factory, live_schema, engine=schema_engine, search=None),
            session_factory,
        )

        with session_factory() as session:
            assert outstanding_knowledge(session, generation_id).get(SERVICE_PROFILE_TABLE) == 1

    def test_the_searchable_text_is_republished(
        self,
        session_factory: sessionmaker[Session],
        live_schema: Any,
        schema_engine: Engine,
        graph: dict[str, int],
    ) -> None:
        """End to end, with the post-page hook doing its job."""
        backend = DeterministicFakeEmbeddingBackend()
        generation_id = build_index(session_factory, backend)
        search = SearchIndexService(session_factory, backend, engine=schema_engine)

        instance = ServiceInstance([service_row("PostgreSQL (managed)", updated=SYNC_TO)])
        run_sync(
            sync_service(
                instance, session_factory, live_schema, engine=schema_engine, search=search
            ),
            session_factory,
        )

        with session_factory() as session:
            assert "PostgreSQL (managed)" in chunk_text(session, profile(session, generation_id).id)
            assert outstanding_knowledge(session, generation_id) == {}

    def test_the_generation_is_not_rebuilt(
        self,
        session_factory: sessionmaker[Session],
        live_schema: Any,
        schema_engine: Engine,
        graph: dict[str, int],
    ) -> None:
        """A catalogue page must not cost a cutover."""
        backend = DeterministicFakeEmbeddingBackend()
        generation_id = build_index(session_factory, backend)
        search = SearchIndexService(session_factory, backend, engine=schema_engine)

        instance = ServiceInstance([service_row("PostgreSQL (managed)", updated=SYNC_TO)])
        run_sync(
            sync_service(
                instance, session_factory, live_schema, engine=schema_engine, search=search
            ),
            session_factory,
        )

        with session_factory() as session:
            active = session.execute(
                text("SELECT id FROM search_index_generations WHERE status = 'active'")
            ).scalar_one()
            generations = session.execute(
                text("SELECT count(*) FROM search_index_generations")
            ).scalar_one()

        assert active == generation_id
        assert generations == 1

    def test_no_bare_catalogue_row_enters_retrieval(
        self,
        session_factory: sessionmaker[Session],
        live_schema: Any,
        schema_engine: Engine,
        graph: dict[str, int],
    ) -> None:
        """The fix that was deliberately not taken.

        Adding `cmdb_ci_service` to the indexed tables would have made the
        refresh happen and put a bare catalogue row into retrieval beside the
        assembled profile that already describes it.
        """
        backend = DeterministicFakeEmbeddingBackend()
        generation_id = build_index(session_factory, backend)
        search = SearchIndexService(session_factory, backend, engine=schema_engine)

        instance = ServiceInstance([service_row("PostgreSQL (managed)", updated=SYNC_TO)])
        run_sync(
            sync_service(
                instance, session_factory, live_schema, engine=schema_engine, search=search
            ),
            session_factory,
        )

        with session_factory() as session:
            kinds = set(
                session.execute(
                    select(SearchDocument.source_kind, SearchDocument.source_table).where(
                        SearchDocument.generation_id == generation_id
                    )
                ).all()
            )

        assert ("servicenow", SERVICE_TABLE) not in kinds
        assert (SOURCE_COMPANY_KNOWLEDGE, SERVICE_PROFILE_TABLE) in kinds

    def test_an_unchanged_page_costs_no_embedding(
        self,
        session_factory: sessionmaker[Session],
        live_schema: Any,
        schema_engine: Engine,
        graph: dict[str, int],
    ) -> None:
        """Marking every writable row is safe because the hash still gates the model."""
        backend = DeterministicFakeEmbeddingBackend()
        build_index(session_factory, backend)
        search = SearchIndexService(session_factory, backend, engine=schema_engine)
        calls = backend.calls

        # The same name it already has, arriving with a newer timestamp.
        instance = ServiceInstance([service_row("PostgreSQL", updated=SYNC_TO)])
        run_sync(
            sync_service(
                instance, session_factory, live_schema, engine=schema_engine, search=search
            ),
            session_factory,
        )

        assert backend.calls == calls


class TestTheHistoricalImportMarksTheCatalogueToo:
    """The other path that writes `cmdb_ci_service`, closing the same gap.

    A re-import can move a service name. If only the incremental sync marked
    the derived documents, a re-import would change the content while the
    revision stood still - and publication would then refuse the correction,
    because content moving without a revision moving is exactly what the
    ordering rule treats as a stale worker.
    """

    def test_a_page_advances_the_profile_revision(
        self,
        session_factory: sessionmaker[Session],
        live_schema: Any,
        graph: dict[str, int],
    ) -> None:
        from app.services.servicenow.importer import InitialServiceNowImporter

        with session_factory() as session:
            before = company_revision.current(session)[(SERVICE_PROFILE_TABLE, PG)]

        instance = ServiceInstance([service_row("PostgreSQL (imported)", updated=SYNC_TO)])
        config = ServiceNowConfig(
            base_url="https://cloudvision-demo.invalid",
            username="fake-user",
            password="not-a-real-servicenow-password",
            max_retries=0,
            retry_backoff_seconds=0.0,
        )
        importer = InitialServiceNowImporter(
            ServiceNowClient(
                config, transport=httpx.MockTransport(instance), sleep=lambda _s: None
            ),
            session_factory,
            live_schema,
            page_size=10,
        )
        resolved = live_schema.table(LogicalDataset.SERVICES)
        importer._write_page(resolved, instance.rows)

        with session_factory() as session:
            assert session.get(CmdbCiService, PG).name == "PostgreSQL (imported)"
            assert company_revision.current(session)[(SERVICE_PROFILE_TABLE, PG)] > before


REDIS = "r" * 32
SSO = "s" * 32


@pytest.fixture
def dependency_graph(session_factory: sessionmaker[Session], graph: dict[str, int]) -> None:
    """SSO depends on PostgreSQL, which depends on Redis.

    Laid on top of the consuming system, so PostgreSQL now has a dependency in
    each direction. A rename arriving from ServiceNow has to reach three
    profiles: its own, the one that depends on it, and the one it depends on.
    """
    from app.models.knowledge import CloudServiceDependency

    with session_factory() as session:
        session.add_all(
            [
                CmdbCiService(sys_id=REDIS, sys_updated_on=WATERMARK, name="Redis"),
                CmdbCiService(sys_id=SSO, sys_updated_on=WATERMARK, name="SSO"),
            ]
        )
        session.flush()
        session.add_all(
            [
                CloudServiceDependency(dependent_service_id=SSO, required_service_id=PG),
                CloudServiceDependency(dependent_service_id=PG, required_service_id=REDIS),
            ]
        )
        publication.record(session, publication.closure(session, service_ids=[PG, REDIS, SSO]))
        session.commit()


class TestARenameReachesDependencyConnectedProfiles:
    """CV-15.5-003, driven end to end through the normal sync path."""

    def test_cmdb_service_rename_advances_dependent_profile_revision(
        self,
        session_factory: sessionmaker[Session],
        live_schema: Any,
        schema_engine: Engine,
        dependency_graph: None,
    ) -> None:
        """SSO depends on PostgreSQL, so SSO's profile renders its name."""
        with session_factory() as session:
            before = company_revision.current(session)[(SERVICE_PROFILE_TABLE, SSO)]

        instance = ServiceInstance([service_row("PostgreSQL (managed)", updated=SYNC_TO)])
        run_sync(
            sync_service(instance, session_factory, live_schema, engine=schema_engine, search=None),
            session_factory,
        )

        with session_factory() as session:
            assert company_revision.current(session)[(SERVICE_PROFILE_TABLE, SSO)] > before

    def test_cmdb_service_rename_advances_reverse_dependency_profile_revision(
        self,
        session_factory: sessionmaker[Session],
        live_schema: Any,
        schema_engine: Engine,
        dependency_graph: None,
    ) -> None:
        """PostgreSQL depends on Redis, so Redis lists it as a dependent."""
        with session_factory() as session:
            before = company_revision.current(session)[(SERVICE_PROFILE_TABLE, REDIS)]

        instance = ServiceInstance([service_row("PostgreSQL (managed)", updated=SYNC_TO)])
        run_sync(
            sync_service(instance, session_factory, live_schema, engine=schema_engine, search=None),
            session_factory,
        )

        with session_factory() as session:
            assert company_revision.current(session)[(SERVICE_PROFILE_TABLE, REDIS)] > before

    def test_the_new_name_is_published_to_every_connected_profile(
        self,
        session_factory: sessionmaker[Session],
        live_schema: Any,
        schema_engine: Engine,
        dependency_graph: None,
    ) -> None:
        backend = DeterministicFakeEmbeddingBackend()
        generation_id = build_index(session_factory, backend)
        search = SearchIndexService(session_factory, backend, engine=schema_engine)

        instance = ServiceInstance([service_row("PostgreSQL (managed)", updated=SYNC_TO)])
        run_sync(
            sync_service(
                instance, session_factory, live_schema, engine=schema_engine, search=search
            ),
            session_factory,
        )

        with session_factory() as session:
            for identity in (PG, SSO, REDIS):
                document = session.execute(
                    select(SearchDocument).where(
                        SearchDocument.generation_id == generation_id,
                        SearchDocument.source_table == SERVICE_PROFILE_TABLE,
                        SearchDocument.source_identity == identity,
                    )
                ).scalar_one()
                assert "PostgreSQL (managed)" in chunk_text(session, document.id)

    def test_cmdb_dependency_refresh_survives_missing_post_commit_hook(
        self,
        session_factory: sessionmaker[Session],
        live_schema: Any,
        schema_engine: Engine,
        dependency_graph: None,
    ) -> None:
        """No search service at all, then a fresh one reconciles it."""
        backend = DeterministicFakeEmbeddingBackend()
        generation_id = build_index(session_factory, backend)

        instance = ServiceInstance([service_row("PostgreSQL (managed)", updated=SYNC_TO)])
        run_sync(
            sync_service(instance, session_factory, live_schema, engine=schema_engine, search=None),
            session_factory,
        )

        with session_factory() as session:
            assert outstanding_knowledge(session, generation_id).get(SERVICE_PROFILE_TABLE) == 3

        restarted = sessionmaker(bind=schema_engine, expire_on_commit=False)
        SearchIndexService(
            restarted, DeterministicFakeEmbeddingBackend(), engine=schema_engine
        ).reconcile()

        with restarted() as session:
            assert outstanding_knowledge(session, generation_id) == {}
            for identity in (PG, SSO, REDIS):
                document = session.execute(
                    select(SearchDocument).where(
                        SearchDocument.generation_id == generation_id,
                        SearchDocument.source_table == SERVICE_PROFILE_TABLE,
                        SearchDocument.source_identity == identity,
                    )
                ).scalar_one()
                assert "PostgreSQL (managed)" in chunk_text(session, document.id)

    def test_repeated_reconciliation_reaches_zero_outstanding(
        self,
        session_factory: sessionmaker[Session],
        live_schema: Any,
        schema_engine: Engine,
        dependency_graph: None,
    ) -> None:
        """Convergent, then idempotent: the second pass pays nothing."""
        backend = DeterministicFakeEmbeddingBackend()
        generation_id = build_index(session_factory, backend)

        instance = ServiceInstance([service_row("PostgreSQL (managed)", updated=SYNC_TO)])
        run_sync(
            sync_service(instance, session_factory, live_schema, engine=schema_engine, search=None),
            session_factory,
        )

        indexing = SearchIndexService(session_factory, backend, engine=schema_engine)
        indexing.reconcile()
        calls = backend.calls

        second = indexing.reconcile()

        assert second.counters.embedded == 0
        assert second.counters.superseded == 0
        assert backend.calls == calls
        with session_factory() as session:
            assert outstanding_knowledge(session, generation_id) == {}
