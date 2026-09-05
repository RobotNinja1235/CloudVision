"""AI readiness: what the page says instead of "AI unavailable".

The endpoint exists because one sentence covered four unrelated situations.
Every test here is about keeping them apart, and about the endpoint never
becoming the thing that leaks configuration or costs a model call.

Index compatibility is checked here too, and it is the finding these tests
exist to make impossible to reintroduce: a generation built with the
deterministic backend must never be reported as searchable once a real
embedding model is configured. The vectors are not comparable, a similarity
score across two embedding spaces is a plausible number with no meaning, and
nothing further downstream would notice.
"""

from __future__ import annotations

from typing import Any

import pytest
from fastapi.testclient import TestClient

from app.api.deps import get_database_status
from app.core.config import Settings, get_settings
from app.main import create_app
from app.services.ai import readiness
from app.services.search.builders import INDEX_DOCUMENT_VERSION
from app.services.search.documents import CHUNK_VERSION
from app.services.search.embedding import (
    FAKE_BACKEND,
    DeterministicFakeEmbeddingBackend,
    compatibility_key,
)
from app.services.search.http_embedding import HTTP_BACKEND

DSN = "postgresql+psycopg://cloudvision:local@127.0.0.1:5432/cloudvision"


def settings(**overrides: Any) -> Settings:
    return Settings(database_url=DSN, frontend_origin="http://localhost:5173", **overrides)  # type: ignore[arg-type]


class Generation:
    """The stored generation, as readiness reads it."""

    def __init__(self, key: str, backend: str = FAKE_BACKEND) -> None:
        self.id = 1
        self.compatibility_key = key
        self.embedding_backend = backend
        self.embedding_model = "fake-embedding-v1"
        self.dimension = 16


def evaluate(monkeypatch: pytest.MonkeyPatch, configured: Settings, generation: Any) -> Any:
    monkeypatch.setattr(readiness, "active_generation", lambda _session: generation)
    return readiness.evaluate(session=None, settings=configured)  # type: ignore[arg-type]


def fake_key() -> str:
    return compatibility_key(
        DeterministicFakeEmbeddingBackend(), INDEX_DOCUMENT_VERSION, CHUNK_VERSION
    )


class TestTheReasonIsSpecific:
    def test_no_gateway_says_so(self, monkeypatch: pytest.MonkeyPatch) -> None:
        state = evaluate(monkeypatch, settings(), Generation(fake_key()))

        assert readiness.REASON_LLM_NOT_CONFIGURED in state.reasons
        assert not state.assistant_ready

    def test_an_endpoint_without_a_model_is_its_own_reason(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """The remedy is a different variable.

        An operator told only "not configured" right after setting the URL
        would go back and check the URL.
        """
        configured = settings(ai_llm_base_url="http://127.0.0.1:4000")
        state = evaluate(monkeypatch, configured, Generation(fake_key()))

        assert readiness.REASON_ASSISTANT_MODEL_NOT_CONFIGURED in state.reasons

    def test_a_configured_assistant_is_ready(self, monkeypatch: pytest.MonkeyPatch) -> None:
        configured = settings(
            ai_llm_base_url="http://127.0.0.1:4000", ai_assistant_model="qwen-local"
        )
        state = evaluate(monkeypatch, configured, Generation(fake_key()))

        llm = next(c for c in state.components if c.name == "llm")
        assert llm.state == readiness.STATE_READY
        assert llm.detail["assistant_model"] == "qwen-local"

    def test_a_disabled_embedding_backend_says_so(self, monkeypatch: pytest.MonkeyPatch) -> None:
        configured = settings(embedding_backend="disabled")
        state = evaluate(monkeypatch, configured, Generation(fake_key()))

        assert readiness.REASON_EMBEDDING_NOT_CONFIGURED in state.reasons

    def test_a_missing_index_is_not_reported_as_an_empty_one(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        state = evaluate(monkeypatch, settings(), None)

        assert readiness.REASON_RAG_INDEX_UNAVAILABLE in state.reasons


class TestTheFakeBackendIsNeverCalledReady:
    """It answers every call and ranks nothing. A green light would be a lie."""

    def test_it_is_degraded_not_ready(self, monkeypatch: pytest.MonkeyPatch) -> None:
        state = evaluate(
            monkeypatch, settings(embedding_backend=FAKE_BACKEND), Generation(fake_key())
        )

        embedding = next(c for c in state.components if c.name == "embedding")
        assert embedding.state == readiness.STATE_DEGRADED
        assert embedding.reason == readiness.REASON_EMBEDDING_NOT_PRODUCTION_READY

    def test_degraded_still_counts_as_usable(self, monkeypatch: pytest.MonkeyPatch) -> None:
        """The assistant answers; the answers are worse.

        Reporting it as unusable would take a working demo offline over a
        quality judgement, which is the user's to make.
        """
        configured = settings(
            ai_llm_base_url="http://127.0.0.1:4000",
            ai_assistant_model="qwen-local",
            embedding_backend=FAKE_BACKEND,
        )
        state = evaluate(monkeypatch, configured, Generation(fake_key()))

        assert state.assistant_ready
        # ...and the reason is still reported, so nobody concludes it is fine.
        assert readiness.REASON_EMBEDDING_NOT_PRODUCTION_READY in state.reasons


class TestIndexCompatibility:
    """A fake-built index must not be searched with a real model."""

    def test_a_fake_built_index_is_incompatible_with_a_real_backend(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        configured = settings(
            embedding_backend=HTTP_BACKEND,
            embedding_base_url="http://127.0.0.1:8080",
            embedding_model="e5-local",
        )
        # The stored generation was built by the deterministic backend.
        state = evaluate(monkeypatch, configured, Generation(fake_key()))

        index = next(c for c in state.components if c.name == "rag_index")
        assert index.state == readiness.STATE_UNAVAILABLE
        assert index.reason == readiness.REASON_RAG_INDEX_INCOMPATIBLE

    def test_a_matching_index_is_ready(self, monkeypatch: pytest.MonkeyPatch) -> None:
        state = evaluate(
            monkeypatch, settings(embedding_backend=FAKE_BACKEND), Generation(fake_key())
        )

        index = next(c for c in state.components if c.name == "rag_index")
        assert index.state == readiness.STATE_READY

    def test_switching_backend_changes_the_compatibility_key(self) -> None:
        """The mechanism the check above depends on.

        Asserted directly so a change to the key's contents cannot silently
        make two spaces look interchangeable.
        """
        fake = DeterministicFakeEmbeddingBackend()

        class Real:
            backend_type = HTTP_BACKEND
            model_id = "fake-embedding-v1"
            model_version = "1"
            dimension = 16

        assert compatibility_key(fake, INDEX_DOCUMENT_VERSION, CHUNK_VERSION) != compatibility_key(
            Real(),  # type: ignore[arg-type]
            INDEX_DOCUMENT_VERSION,
            CHUNK_VERSION,
        )


class TestTheEndpoint:
    def client(self, configured: Settings, database: str = "ok") -> TestClient:
        app = create_app()
        app.dependency_overrides[get_settings] = lambda: configured
        app.dependency_overrides[get_database_status] = lambda: database
        return TestClient(app)

    def test_it_answers_200_even_when_nothing_is_ready(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """ "Not configured" is a true answer, not a server fault.

        A 503 here would make a correctly configured deployment with search
        switched off look broken to every uptime check pointed at this path.
        """
        monkeypatch.setattr(readiness, "active_generation", lambda _session: None)
        response = self.client(settings()).get("/api/ai/readiness")

        assert response.status_code == 200
        assert response.json()["assistant_ready"] is False

    def test_it_names_every_component(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setattr(readiness, "active_generation", lambda _session: None)
        body = self.client(settings()).get("/api/ai/readiness").json()

        assert {c["name"] for c in body["components"]} == {
            "llm",
            "embedding",
            "rag_index",
            # Reported because it fails separately: its own endpoint, its own
            # model, and one condition the assistant does not have - whether
            # record text may be sent to that endpoint at all.
            "classifier",
        }

    def test_an_unavailable_database_is_reported_as_itself(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """Without PostgreSQL the index question is unanswerable.

        Guessing "index unavailable" would send an operator to rebuild an
        index that may be perfectly fine.
        """
        response = self.client(settings(), database="unavailable").get("/api/ai/readiness")
        body = response.json()

        assert body["database"] == "unavailable"
        assert body["reasons"] == [readiness.REASON_DATABASE_UNAVAILABLE]

    def test_it_never_returns_an_endpoint_or_a_key(self, monkeypatch: pytest.MonkeyPatch) -> None:
        """The API is unauthenticated. What a diagnostic may say is narrower
        than what it knows."""
        monkeypatch.setattr(readiness, "active_generation", lambda _session: None)
        configured = settings(
            ai_llm_base_url="http://127.0.0.1:4000/deployment-key-in-path",
            ai_assistant_model="qwen-local",
            ai_llm_api_key="s3cret-key",
            embedding_backend=FAKE_BACKEND,
        )

        raw = self.client(configured).get("/api/ai/readiness").text

        assert "s3cret-key" not in raw
        assert "deployment-key-in-path" not in raw
        assert "127.0.0.1" not in raw

    def test_it_contacts_no_gateway(self, monkeypatch: pytest.MonkeyPatch) -> None:
        """Readiness must never cost a model call.

        A UI may poll it, and an endpoint that called out would make the page
        reporting an outage as slow as the outage.
        """
        monkeypatch.setattr(readiness, "active_generation", lambda _session: None)

        def explode(*_args: object, **_kwargs: object) -> None:
            raise AssertionError("readiness built a gateway")

        monkeypatch.setattr("app.services.ai.factory.LiteLLMGateway", explode)
        configured = settings(
            ai_llm_base_url="http://127.0.0.1:4000", ai_assistant_model="qwen-local"
        )

        assert self.client(configured).get("/api/ai/readiness").status_code == 200
