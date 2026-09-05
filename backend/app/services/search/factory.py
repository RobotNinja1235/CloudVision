"""Building an embedding backend from validated configuration.

Like the gateway factory, this does not re-litigate policy. If a base URL is
configured it has already passed the profile and host rules during settings
validation, at start-up, before a single document existed to send.

What it does decide is whether a backend exists at all, and it says ``None``
rather than raising when one does not. No embedding backend is an ordinary
state: CloudVision's synchronisation, correlation and dashboards never need a
vector, and a deployment with search switched off should not fail to start.
"""

from __future__ import annotations

import httpx

from app.core.config import Settings
from app.services.ai.embedding_types import BACKEND_DISABLED, EmbeddingBackend
from app.services.search.embedding import (
    FAKE_BACKEND,
    FAKE_DIMENSION,
    DeterministicFakeEmbeddingBackend,
)
from app.services.search.exceptions import EmbeddingBackendError
from app.services.search.http_embedding import (
    HTTP_BACKEND,
    OpenAICompatibleEmbeddingBackend,
)

#: Backends this factory can build.
#:
#: ``openai-compatible`` is the real one: an HTTP service speaking the
#: OpenAI-shaped ``/v1/embeddings`` body, which covers a locally hosted model,
#: a LiteLLM proxy and the company's own deployment without the caller knowing
#: which is which. It was added when the assistant needed retrieval a person
#: would call relevant; before it, the only buildable backend hashed text.
KNOWN_BACKENDS = (BACKEND_DISABLED, FAKE_BACKEND, HTTP_BACKEND)


def build_embedding_backend(
    settings: Settings, *, transport: httpx.BaseTransport | None = None
) -> EmbeddingBackend | None:
    """The configured backend, or None when search is switched off.

    ``transport`` is the same seam the gateway factory offers: it lets a test
    exercise the real client - its batching, its ordering, its error mapping -
    against a scripted service rather than a mock of the client itself.
    """
    backend = settings.embedding_backend
    if backend == BACKEND_DISABLED:
        return None

    if backend == FAKE_BACKEND:
        if settings.embedding_base_url:
            # A deterministic hash does not call anything, so a URL beside it
            # means somebody expected a real service and did not get one.
            # Silently ignoring it would produce an index full of meaningless
            # vectors that nothing distinguishes from a working one.
            raise EmbeddingBackendError(
                f"EMBEDDING_BACKEND={FAKE_BACKEND} produces deterministic non-semantic "
                "vectors locally and contacts nothing; EMBEDDING_BASE_URL must not be set."
            )
        return DeterministicFakeEmbeddingBackend(
            dimension=settings.embedding_dimension or FAKE_DIMENSION,
            model_id=settings.embedding_model or "fake-embedding-v1",
        )

    if backend == HTTP_BACKEND:
        if not settings.embedding_base_url:
            raise EmbeddingBackendError(
                f"EMBEDDING_BACKEND={HTTP_BACKEND} needs EMBEDDING_BASE_URL. "
                "There is no default endpoint, and inventing one would send "
                "operational text somewhere nobody approved."
            )
        if not settings.embedding_model:
            raise EmbeddingBackendError(
                f"EMBEDDING_BACKEND={HTTP_BACKEND} needs EMBEDDING_MODEL. The "
                "model is part of the index's compatibility identity, so an "
                "index built without naming one could not be proven comparable "
                "to anything."
            )
        return OpenAICompatibleEmbeddingBackend(
            # Already validated against the deployment profile and the host
            # allowlist while settings loaded. Nothing here re-litigates that.
            base_url=settings.embedding_base_url,
            model=settings.embedding_model,
            api_key=settings.embedding_api_key,
            timeout_seconds=settings.embedding_timeout_seconds,
            batch_size=settings.embedding_batch_size,
            expected_dimension=settings.embedding_dimension,
            transport=transport,
        )

    raise EmbeddingBackendError(
        f"EMBEDDING_BACKEND={backend!r} is not implemented. Supported values: "
        + ", ".join(KNOWN_BACKENDS)
        + "."
    )


def require_embedding_backend(
    settings: Settings, *, transport: httpx.BaseTransport | None = None
) -> EmbeddingBackend:
    """The configured backend, or an explicit refusal.

    Used by the index jobs, where "no backend" is not something to work
    around - there is nothing to build an index with.
    """
    backend = build_embedding_backend(settings, transport=transport)
    if backend is None:
        raise EmbeddingBackendError(
            "No embedding backend is configured. Set EMBEDDING_BACKEND before "
            "building or refreshing the search index."
        )
    return backend


def semantic_backend_available(settings: Settings) -> bool:
    """Whether the configured backend can rank text by meaning.

    ``deterministic-fake`` answers every call successfully and ranks nothing,
    so "a backend exists" and "search works" are different questions and this
    is the second one. Readiness reports them separately for that reason.
    """
    return settings.embedding_is_semantic


__all__ = [
    "KNOWN_BACKENDS",
    "build_embedding_backend",
    "require_embedding_backend",
    "semantic_backend_available",
]
