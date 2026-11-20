"""A retired article is not retrieved, whether or not the index has been rebuilt yet (A22).

Retiring a document (a pack that lists its key under ``retired``) marks every version of it
not-current. The index, though, is built from a moment and keeps its chunks and vectors until the
next generation is built. These tests hold the two together: in the window between "retired" and
"rebuilt" the old chunks are still in the database and are **not** returned, and after the rebuild
they are gone.

Production planning, retrieval and the assistant service run against PostgreSQL; only the model and
the embedding arithmetic are fakes.
"""

from __future__ import annotations

import json
from collections.abc import Iterator
from dataclasses import dataclass, field
from pathlib import Path

import pytest
from sqlalchemy import Engine, func, select, text
from sqlalchemy.orm import Session, sessionmaker

from app.models.offline_knowledge import KnowledgeDocument
from app.models.search import SearchDocument, SearchIndexGeneration
from app.services.ai.gateway_types import GatewayCompletion
from app.services.assistant import retrieval_adapter
from app.services.assistant.knowledge_registry import KnowledgeRegistry
from app.services.assistant.plans import QuestionPlan, Route
from app.services.assistant.service import AssistantService
from app.services.knowledge.importer import import_pack
from app.services.knowledge.pack import read_pack
from app.services.search.embedding import DeterministicFakeEmbeddingBackend
from tests.database_safety import assert_dedicated_test_database
from tests.schema.search.conftest import builder

pytestmark = pytest.mark.integration

REDIS = "redis/overview"
BODY = "Redis הוא מאגר נתונים בזיכרון המשמש למטמון ולמונים."


@pytest.fixture(autouse=True)
def _clean_local(schema_engine: Engine) -> Iterator[None]:
    def clear() -> None:
        assert_dedicated_test_database(schema_engine.url)
        with schema_engine.begin() as connection:
            connection.execute(
                text(
                    "TRUNCATE ai_message_sources, ai_messages, ai_conversations, "
                    "knowledge_documents, knowledge_imports, cloud_service_knowledge, "
                    "cmdb_ci_service RESTART IDENTITY CASCADE"
                )
            )

    clear()
    yield
    clear()


@dataclass
class Gateway:
    reply: str = '{"selected":[1],"insufficient_evidence":false}'
    prompts: list[str] = field(default_factory=list)

    def complete(self, prompt: str) -> GatewayCompletion:
        self.prompts.append(prompt)
        return GatewayCompletion(content=self.reply, model_id="test", latency_ms=1)


def a_current_article(db: Session, key: str = REDIS) -> KnowledgeDocument:
    import_id = db.execute(
        text(
            "INSERT INTO knowledge_imports (pack_id, pack_version, manifest_hash, status) "
            "VALUES ('cloud-technologies', '2026.10.14', :hash, 'succeeded') RETURNING id"
        ),
        {"hash": key.ljust(64, "0")[:64]},
    ).scalar_one()
    document = KnowledgeDocument(
        canonical_key=key,
        version=1,
        title="Redis",
        technology="Redis",
        body=BODY,
        source_title="Curated technical reference",
        content_hash=key.ljust(64, "f")[:64],
        import_id=import_id,
        is_current=True,
    )
    db.add(document)
    db.commit()
    return document


def retire(session_factory: sessionmaker[Session], tmp_path: Path, *keys: str) -> None:
    """What `knowledge_import --confirm` does with a pack that lists these keys under `retired`."""
    (tmp_path / "vocabulary.md").write_text("# מונחי CloudVision\n\nפעילות, טיקט.\n", "utf-8")
    (tmp_path / "manifest.json").write_text(
        json.dumps(
            {
                "pack_id": "cloud-technologies",
                "pack_version": "2026.10.16",
                "prepared_at": "2026-10-16",
                "documents": [
                    {
                        "key": "cloudvision/terminology",
                        "path": "vocabulary.md",
                        "title": "מונחי CloudVision",
                        "technology": "CloudVision Terminology",
                        "license": "CC0-1.0",
                    }
                ],
                "retired": list(keys),
            }
        ),
        encoding="utf-8",
    )
    with session_factory() as session:
        outcome = import_pack(session, read_pack(tmp_path))
        session.commit()
    assert outcome.retired == len(keys)


def indexed_general(session: Session, key: str) -> int:
    """Chunk-bearing index documents of the general-knowledge article, in the active generation."""
    active = session.execute(
        select(SearchIndexGeneration.id).where(SearchIndexGeneration.status == "active")
    ).scalar_one()
    return session.execute(
        select(func.count())
        .select_from(SearchDocument)
        .where(
            SearchDocument.generation_id == active,
            SearchDocument.source_kind == "general_knowledge",
            SearchDocument.source_identity == key,
        )
    ).scalar_one()


def the_article_plan() -> QuestionPlan:
    """The plan a question made before the retirement would still be carrying."""
    return QuestionPlan(
        route=Route.SEMANTIC,
        question="מהו Redis",
        normalized_question="מהו Redis",
        technology_subject="Redis",
        knowledge_keys=(REDIS,),
        primary_key=REDIS,
        technical_kind="definition",
    )


def test_the_article_is_answered_while_it_is_current(
    db: Session,
    session_factory: sessionmaker[Session],
    backend: DeterministicFakeEmbeddingBackend,
) -> None:
    a_current_article(db)
    assert builder(session_factory, backend).build().activated

    answer = AssistantService(session_factory, Gateway(), backend, timezone="Asia/Jerusalem").ask(
        "מהו Redis"
    )

    assert "Redis הוא מאגר" in answer.answer


def test_a_retired_article_is_not_retrieved_before_the_index_is_rebuilt(
    db: Session,
    session_factory: sessionmaker[Session],
    backend: DeterministicFakeEmbeddingBackend,
    tmp_path: Path,
) -> None:
    a_current_article(db)
    assert builder(session_factory, backend).build().activated
    assert indexed_general(db, REDIS) == 1

    retire(session_factory, tmp_path, REDIS)

    # The chunk is physically still there ...
    db.expire_all()
    assert indexed_general(db, REDIS) == 1
    # ... and the assistant neither names the subject nor finds the text.
    gateway = Gateway()
    answer = AssistantService(session_factory, gateway, backend, timezone="Asia/Jerusalem").ask(
        "מהו Redis"
    )
    assert "Redis הוא מאגר" not in answer.answer
    assert all(source.get("source_identity") != REDIS for source in answer.sources)
    assert not any("Redis הוא מאגר" in prompt for prompt in gateway.prompts)


def test_a_plan_made_before_the_retirement_cannot_get_the_old_chunks_either(
    db: Session,
    session_factory: sessionmaker[Session],
    backend: DeterministicFakeEmbeddingBackend,
    tmp_path: Path,
) -> None:
    a_current_article(db)
    assert builder(session_factory, backend).build().activated
    retire(session_factory, tmp_path, REDIS)

    outcome = retrieval_adapter.retrieve(session_factory, backend, the_article_plan())

    assert outcome.results == []
    assert outcome.unavailable_reason == "knowledge_not_indexed"


def test_an_open_concept_question_does_not_find_it_by_its_words(
    db: Session,
    session_factory: sessionmaker[Session],
    backend: DeterministicFakeEmbeddingBackend,
    tmp_path: Path,
) -> None:
    a_current_article(db)
    assert builder(session_factory, backend).build().activated
    retire(session_factory, tmp_path, REDIS)
    open_plan = QuestionPlan(
        route=Route.SEMANTIC,
        question="מאגר נתונים בזיכרון למטמון",
        normalized_question="מאגר נתונים בזיכרון למטמון",
        open_concept=True,
    )

    outcome = retrieval_adapter.retrieve(session_factory, backend, open_plan)

    assert outcome.results == []


def test_the_library_no_longer_knows_the_subject(
    db: Session, session_factory: sessionmaker[Session], tmp_path: Path
) -> None:
    a_current_article(db)
    assert KnowledgeRegistry.load(db).resolve("Redis") is not None

    retire(session_factory, tmp_path, REDIS)
    db.expire_all()

    assert KnowledgeRegistry.load(db).resolve("Redis") is None


def test_the_next_generation_does_not_carry_the_article_at_all(
    db: Session,
    session_factory: sessionmaker[Session],
    backend: DeterministicFakeEmbeddingBackend,
    tmp_path: Path,
) -> None:
    a_current_article(db)
    assert builder(session_factory, backend).build().activated
    retire(session_factory, tmp_path, REDIS)

    assert builder(session_factory, backend).build().activated

    db.expire_all()
    assert indexed_general(db, REDIS) == 0


def test_its_history_stays_readable(
    db: Session, session_factory: sessionmaker[Session], tmp_path: Path
) -> None:
    """Retiring does not delete: an answer given last month cited it, and that stays checkable."""
    a_current_article(db)

    retire(session_factory, tmp_path, REDIS)

    db.expire_all()
    row = db.execute(
        select(KnowledgeDocument).where(KnowledgeDocument.canonical_key == REDIS)
    ).one()[0]
    assert row.is_current is False and row.retired_at is not None
    assert row.body == BODY


def test_a_technology_in_the_catalogue_is_answered_from_the_catalogue_alone(
    db: Session,
    session_factory: sessionmaker[Session],
    backend: DeterministicFakeEmbeddingBackend,
    tmp_path: Path,
) -> None:
    from app.models.servicenow import CmdbCiService
    from tests.schema.search.conftest import NOW

    a_current_article(db)
    db.add(CmdbCiService(sys_id="a" * 32, name="Redis", number="BSN0001057", sys_updated_on=NOW))
    db.commit()
    assert builder(session_factory, backend).build().activated
    retire(session_factory, tmp_path, REDIS)

    answer = AssistantService(session_factory, Gateway(), backend, timezone="Asia/Jerusalem").ask(
        "מהו שירות Redis"
    )

    explanation, _, company = answer.answer.partition("\n\nלגבי הארגון: ")
    assert "Redis הוא מאגר" not in answer.answer
    assert "BSN0001057" in company
    assert "BSN0001057" not in explanation
    assert answer.status == "partial"


def test_a_technology_the_catalogue_does_not_have_is_said_not_explained(
    db: Session,
    session_factory: sessionmaker[Session],
    backend: DeterministicFakeEmbeddingBackend,
    tmp_path: Path,
) -> None:
    a_current_article(db)
    assert builder(session_factory, backend).build().activated
    retire(session_factory, tmp_path, REDIS)

    answer = AssistantService(session_factory, Gateway(), backend, timezone="Asia/Jerusalem").ask(
        "מה זה Kubernetes"
    )

    assert "לא נמצא מסמך ידע טכני מאומת על Kubernetes" in answer.answer
    assert "לא נמצא שירות בשם Kubernetes" in answer.answer
    assert answer.status == "no_evidence"


def test_reconciliation_retires_the_old_representation_in_the_active_generation(
    db: Session,
    session_factory: sessionmaker[Session],
    backend: DeterministicFakeEmbeddingBackend,
    tmp_path: Path,
) -> None:
    """The forward refresh only adds; the reverse pass is what removes a retired article."""
    from tests.schema.search.conftest import service

    a_current_article(db)
    assert builder(session_factory, backend).build().activated
    retire(session_factory, tmp_path, REDIS)

    outcome = service(session_factory, backend).reconcile()

    db.expire_all()
    assert outcome.reconciliation is not None and outcome.reconciliation.retired >= 1
    still_current = db.execute(
        select(func.count())
        .select_from(SearchDocument)
        .where(
            SearchDocument.source_kind == "general_knowledge",
            SearchDocument.source_identity == REDIS,
            SearchDocument.status == "current",
        )
    ).scalar_one()
    assert still_current == 0
