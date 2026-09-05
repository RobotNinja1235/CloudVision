"""Lock namespaces, the backend factory, and the no-startup-work rule."""

from __future__ import annotations

import pytest

from app.core.config import Settings
from app.services.ai.embedding_types import BACKEND_DISABLED
from app.services.search.embedding import FAKE_BACKEND, DeterministicFakeEmbeddingBackend
from app.services.search.exceptions import EmbeddingBackendError
from app.services.search.factory import build_embedding_backend, require_embedding_backend
from app.services.search.http_embedding import (
    HTTP_BACKEND,
    OpenAICompatibleEmbeddingBackend,
)
from app.services.search.locks import SEARCH_LOCK_KEYS
from app.services.sync.locking import (
    SERVICENOW_SYNC_LOCK_KEY,
    WHATSAPP_CORRELATION_LOCK_KEY,
    advisory_lock_key,
)

DSN = "postgresql+psycopg://u:p@127.0.0.1:5432/db"


def settings(**overrides: object) -> Settings:
    return Settings(database_url=DSN, frontend_origin="http://localhost:5173", **overrides)  # type: ignore[arg-type]


class TestLockNamespaces:
    def test_the_four_search_locks_are_distinct(self) -> None:
        assert len(set(SEARCH_LOCK_KEYS.values())) == len(SEARCH_LOCK_KEYS) == 4

    def test_no_search_lock_collides_with_another_phase(self) -> None:
        """A collision would make one job silently block an unrelated one."""
        from app.jobs.classify_changes import CLASSIFICATION_LOCK_KEY

        others = {
            SERVICENOW_SYNC_LOCK_KEY,
            WHATSAPP_CORRELATION_LOCK_KEY,
            CLASSIFICATION_LOCK_KEY,
        }
        assert not (set(SEARCH_LOCK_KEYS.values()) & others)

    def test_every_name_is_namespaced_to_this_phase(self) -> None:
        assert all(name.startswith("cloudvision:search:") for name in SEARCH_LOCK_KEYS)

    def test_keys_are_derived_deterministically_from_the_names(self) -> None:
        """Two processes must compute the same key.

        `hash()` is randomised per process by PYTHONHASHSEED, so a key derived
        from it would let two runs each believe they held the lock.
        """
        for name, key in SEARCH_LOCK_KEYS.items():
            assert advisory_lock_key(name) == key

    def test_keys_fit_a_signed_bigint(self) -> None:
        for key in SEARCH_LOCK_KEYS.values():
            assert -(2**63) <= key < 2**63


class TestBackendFactory:
    def test_no_backend_is_an_ordinary_state(self) -> None:
        """Ingestion, sync and the dashboards never need a vector."""
        assert build_embedding_backend(settings(embedding_backend=BACKEND_DISABLED)) is None

    def test_the_deterministic_backend_is_built_on_request(self) -> None:
        backend = build_embedding_backend(settings(embedding_backend=FAKE_BACKEND))
        assert isinstance(backend, DeterministicFakeEmbeddingBackend)

    def test_the_dimension_is_configurable_and_never_guessed(self) -> None:
        """The company E5 width is unknown until Phase 25."""
        backend = build_embedding_backend(
            settings(embedding_backend=FAKE_BACKEND, embedding_dimension=1024)
        )
        assert backend is not None
        assert backend.dimension == 1024

    def test_a_url_beside_the_local_backend_is_refused(self) -> None:
        """A hash function does not call anything, so a URL means confusion.

        Ignoring it would fill an index with meaningless vectors that nothing
        distinguishes from a working one.
        """
        with pytest.raises(EmbeddingBackendError, match="must not be set"):
            build_embedding_backend(
                settings(
                    embedding_backend=FAKE_BACKEND,
                    embedding_base_url="http://127.0.0.1:8080",
                )
            )

    def test_an_unimplemented_backend_says_so_plainly(self) -> None:
        with pytest.raises(EmbeddingBackendError) as error:
            build_embedding_backend(settings(embedding_backend="something-else"))

        # It names what *is* supported. A refusal that only says no leaves an
        # operator guessing at the spelling.
        assert HTTP_BACKEND in str(error.value)
        assert FAKE_BACKEND in str(error.value)

    def test_the_http_backend_is_built_when_configured(self) -> None:
        """The real one: an OpenAI-shaped embeddings service.

        Constructing it contacts nothing - the identity probe happens on first
        use - so this is a configuration test, not a network one.
        """
        backend = build_embedding_backend(
            settings(
                embedding_backend=HTTP_BACKEND,
                embedding_base_url="http://127.0.0.1:8080",
                embedding_model="e5-local",
            )
        )
        assert isinstance(backend, OpenAICompatibleEmbeddingBackend)
        assert backend.backend_type == HTTP_BACKEND
        assert backend.model_id == "e5-local"

    def test_the_http_backend_needs_an_endpoint(self) -> None:
        """There is no default, and inventing one would send operational text
        somewhere nobody approved."""
        with pytest.raises(EmbeddingBackendError, match="EMBEDDING_BASE_URL"):
            build_embedding_backend(
                settings(embedding_backend=HTTP_BACKEND, embedding_model="e5-local")
            )

    def test_the_http_backend_needs_a_model(self) -> None:
        """The model is part of the index's compatibility identity."""
        with pytest.raises(EmbeddingBackendError, match="EMBEDDING_MODEL"):
            build_embedding_backend(
                settings(
                    embedding_backend=HTTP_BACKEND,
                    embedding_base_url="http://127.0.0.1:8080",
                )
            )

    def test_only_the_http_backend_is_semantic(self) -> None:
        """ "A backend exists" and "search works" are different questions."""
        assert not settings(embedding_backend=BACKEND_DISABLED).embedding_is_semantic
        assert not settings(embedding_backend=FAKE_BACKEND).embedding_is_semantic
        assert settings(
            embedding_backend=HTTP_BACKEND,
            embedding_base_url="http://127.0.0.1:8080",
            embedding_model="e5-local",
        ).embedding_is_semantic

    def test_the_jobs_refuse_to_run_without_a_backend(self) -> None:
        with pytest.raises(EmbeddingBackendError, match="No embedding backend"):
            require_embedding_backend(settings(embedding_backend=BACKEND_DISABLED))

    def test_a_zero_dimension_is_refused_at_configuration_time(self) -> None:
        with pytest.raises(ValueError, match="greater than zero"):
            settings(embedding_backend=FAKE_BACKEND, embedding_dimension=0)


class TestEmbeddingEndpointPolicy:
    """The embedding backend has its own boundary, under the same rule."""

    def test_an_external_embedding_endpoint_needs_explicit_opt_in(self) -> None:
        with pytest.raises(ValueError, match="EMBEDDING_BASE_URL host is external"):
            settings(embedding_base_url="https://api.openai.com/v1")

    def test_the_message_names_the_embedding_setting_not_the_gateway(self) -> None:
        """An operator must be told which variable to fix."""
        with pytest.raises(ValueError) as error:
            settings(embedding_base_url="https://api.openai.com/v1")
        assert "AI_LLM_BASE_URL" not in str(error.value)

    def test_a_local_embedding_endpoint_is_permitted(self) -> None:
        assert settings(embedding_base_url="http://127.0.0.1:8080").embedding_base_url

    def test_credentials_in_the_url_are_refused_without_echoing_them(self) -> None:
        with pytest.raises(ValueError) as error:
            settings(embedding_base_url="https://user:s3cret@127.0.0.1:8080")
        assert "s3cret" not in str(error.value)

    def test_the_endpoint_is_excluded_from_diagnostics(self) -> None:
        """A base URL can carry a deployment key in its path."""
        configured = settings(embedding_base_url="http://127.0.0.1:8080/secret-path")
        assert "secret-path" not in repr(configured)
        assert "embedding_base_url" not in configured.model_dump()


class TestNoStartupWork:
    def test_importing_the_package_scans_nothing(self, monkeypatch: pytest.MonkeyPatch) -> None:
        """Import must not read source rows, embed, or activate anything."""
        import importlib
        import socket

        def explode(*_args: object, **_kwargs: object) -> None:
            raise AssertionError("importing the search package must not open a socket")

        monkeypatch.setattr(socket.socket, "connect", explode)
        monkeypatch.setattr(socket, "create_connection", explode)

        for name in (
            "app.services.search.generations",
            "app.services.search.indexing",
            "app.services.search.reconciliation",
            "app.services.search.retrieval",
            "app.services.search.service",
            "app.services.search.status",
        ):
            importlib.reload(importlib.import_module(name))

    def test_creating_the_app_starts_no_index_work(self, monkeypatch: pytest.MonkeyPatch) -> None:
        from app.main import create_app
        from app.services.search import indexing

        def explode(*_args: object, **_kwargs: object) -> None:
            raise AssertionError("application startup must not index")

        monkeypatch.setattr(indexing.DocumentIndexer, "index", explode)
        create_app(settings())
