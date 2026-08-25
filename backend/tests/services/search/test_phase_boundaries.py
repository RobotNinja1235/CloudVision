"""What Phase 10 must not become, and what it must not disturb.

Guard tests, all of them structural. They are cheap and they fail loudly the
day somebody reaches for the nearest convenient thing - a ServiceNow client in
the indexer, a classifier rerun on the indexing path, an assistant call inside
retrieval.
"""

from __future__ import annotations

import ast
import inspect
from pathlib import Path

import pytest

from app.services.search import (
    builders,
    documents,
    embedding,
    freshness,
    generations,
    indexing,
    reconciliation,
    repository,
    retrieval,
    service,
    sources,
    status,
)

PACKAGE = Path(indexing.__file__).parent
MODULES = (
    builders,
    documents,
    embedding,
    freshness,
    generations,
    indexing,
    reconciliation,
    repository,
    retrieval,
    service,
    sources,
    status,
)


def code_only(source: str) -> str:
    """The module with its prose removed.

    These guards search for names that must not appear. Searching raw source
    would match the docstrings that *explain* why they must not appear, which
    is how a guard test starts failing for being right - and, worse, how one
    gets loosened until it stops guarding anything.

    ``ast.unparse`` drops comments, and the docstrings are stripped
    explicitly, leaving executable code.
    """
    tree = ast.parse(source)
    for node in ast.walk(tree):
        if not isinstance(node, ast.Module | ast.FunctionDef | ast.AsyncFunctionDef | ast.ClassDef):
            continue
        first = node.body[0] if node.body else None
        if (
            isinstance(first, ast.Expr)
            and isinstance(first.value, ast.Constant)
            and isinstance(first.value.value, str)
        ):
            node.body.pop(0)
    return ast.unparse(tree)


def package_code() -> str:
    return "\n".join(
        code_only(path.read_text(encoding="utf-8")) for path in sorted(PACKAGE.glob("*.py"))
    )


def module_code(module: object) -> str:
    return code_only(inspect.getsource(module))  # type: ignore[arg-type]


class TestServiceNowIsolation:
    def test_the_search_package_never_imports_a_servicenow_client(self) -> None:
        """Phase 10 reads the mirror. It has no reason to reach the instance.

        The GET-only policy is untouched because there is no ServiceNow call
        here at all - which is a stronger statement than "we only use GET".
        """
        source = package_code()
        assert "servicenow.client" not in source
        assert "ServiceNowClient" not in source

    @pytest.mark.parametrize("module", MODULES, ids=lambda m: m.__name__)
    def test_no_module_imports_httpx(self, module: object) -> None:
        assert "httpx" not in module_code(module)

    def test_no_write_verb_reaches_a_mirror_table(self) -> None:
        """Phase 10 introduces no ServiceNow write path of any kind.

        Not to the instance, and not to the local mirror either: the mirror is
        Phase 05's, and an index that edited its own source would destroy the
        one authority the whole system rests on.
        """
        source = package_code()
        for statement in ("update(ChangeRequest", "delete(ChangeRequest", "insert(mirror"):
            assert statement not in source


class TestPhase07Separation:
    def test_indexing_never_triggers_classification(self) -> None:
        """Two derived projections, two triggers, no shared cause.

        A classification fingerprint and a document hash answer different
        questions about the same record. Rerunning the classifier because
        indexing happened would spend model calls on a conclusion nothing
        asked to revisit.

        What this forbids is *causing* a classification: importing the Phase 07
        service, its factory, or anything that calls a model. It deliberately
        does not forbid **reading** the classification Phase 07 has already
        accepted. Phase 10 puts the accepted label into the searchable text, so
        it owes that input a freshness signal - and reading the current
        accepted revision from the mirror-side schema is how it gets one. That
        read spends nothing and triggers nothing.

        The distinction is the point: an earlier version of this guard rejected
        the substring ``change_classification`` outright, which cannot tell a
        model call from a table read.
        """
        source = package_code()
        assert "app.services.change_classification" not in source
        assert "classify" not in source
        assert "ClassificationService" not in source
        assert "build_classification" not in source

    def test_the_classifier_does_not_depend_on_the_index(self) -> None:
        from app.services.change_classification import service as classification

        assert "search" not in module_code(classification)


class TestPhase11IsNotStarted:
    def test_retrieval_returns_rows_rather_than_answers(self) -> None:
        """No prompt assembly, no chat, no conversation memory."""
        source = module_code(retrieval)
        for absent in ("LLMGateway", "prompt", "assistant", "chat", "complete("):
            assert absent not in source

    def test_the_package_does_not_reach_the_llm_gateway(self) -> None:
        source = package_code()
        assert "litellm" not in source
        assert "LLMGateway" not in source
        assert "build_classifier_gateway" not in source

    def test_no_search_api_route_is_exposed_yet(self) -> None:
        """Phase 10 is infrastructure. The AI Home page is Phase 11's."""
        from app.core.config import Settings
        from app.main import create_app

        app = create_app(
            Settings(  # type: ignore[call-arg]
                database_url="postgresql+psycopg://u:p@127.0.0.1:5432/db",
                frontend_origin="http://localhost:5173",
            )
        )
        paths = {getattr(route, "path", "") for route in app.routes}
        assert not any("search" in path or "assistant" in path for path in paths)


class TestNoGlobalWatermark:
    def test_no_module_records_a_global_indexing_timestamp(self) -> None:
        """Freshness is per record. A watermark cannot answer the question.

        "When did indexing last run" says nothing about whether a particular
        record has a current representation, which is what actually decides
        whether work is owed.
        """
        source = package_code()
        for forbidden in (
            "last_model_learned_at",
            "last_indexed_at",
            "last_embedded_at",
            "index_watermark",
        ):
            assert forbidden not in source

    def test_the_search_schema_holds_no_global_state_table(self) -> None:
        from app.models import search as models

        tables = {
            value.__tablename__
            for value in vars(models).values()
            if hasattr(value, "__tablename__")
        }
        assert tables == {"search_index_generations", "search_documents", "search_chunks"}


class TestSecrecy:
    @pytest.mark.parametrize("module", MODULES, ids=lambda m: m.__name__)
    def test_no_module_handles_a_credential(self, module: object) -> None:
        source = module_code(module)
        for forbidden in ("api_key", "SecretStr", "Authorization", "bearer"):
            assert forbidden not in source

    def test_failure_reasons_are_codes_rather_than_messages(self) -> None:
        """A provider body can quote the very text that was being embedded."""
        for code in (
            indexing.FAILURE_BACKEND,
            indexing.FAILURE_CONTRACT,
            indexing.FAILURE_PERSISTENCE,
        ):
            assert code.replace("_", "").isalnum()
            assert len(code) <= 64

    def test_the_status_view_exposes_no_text_or_vectors(self) -> None:
        """Counters, identifiers and versions. Never a document or a vector.

        Asserted against the rendered payload rather than the source, because
        the source legitimately mentions `embedding_model` - model identity is
        provenance and belongs in a status view. What must never appear is a
        document's text or a chunk's vector.
        """
        rendered = status.GenerationStatus(
            generation_id=1,
            status="active",
            compatibility_key="key",
            embedding_backend="deterministic-fake",
            embedding_model="fake-embedding-v1",
            embedding_model_version="1",
            dimension=16,
            document_version="search-documents-v1",
            source_boundary={},
            documents_current=3,
            documents_pending=0,
            documents_failed=0,
            documents_stale=1,
            chunks=4,
            activated_at=None,
            completed_at=None,
            failure_reason=None,
        ).as_dict()

        for key, value in rendered.items():
            assert not any(word in key for word in ("content", "text", "vector", "embed_")), key
            assert not isinstance(value, list | tuple), key

        # `chunks` is a count, not the chunks themselves.
        assert rendered["chunks"] == 4
