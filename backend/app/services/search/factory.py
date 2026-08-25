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

from app.core.config import Settings
from app.services.ai.embedding_types import BACKEND_DISABLED, EmbeddingBackend
from app.services.search.embedding import (
    FAKE_BACKEND,
    FAKE_DIMENSION,
    DeterministicFakeEmbeddingBackend,
)
from app.services.search.exceptions import EmbeddingBackendError

#: Backends this phase can build. The company target -
#: ``Multilingual-e5-Large-Instruct``, reached over HTTP - is Phase 25's, and
#: it is deliberately absent rather than stubbed: a speculative client written
#: against an unavailable service could not be tested, and an untested network
#: path in the position that handles operational content is worse than none.
KNOWN_BACKENDS = (BACKEND_DISABLED, FAKE_BACKEND)


def build_embedding_backend(settings: Settings) -> EmbeddingBackend | None:
    """The configured backend, or None when search is switched off."""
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

    raise EmbeddingBackendError(
        f"EMBEDDING_BACKEND={backend!r} is not implemented. Phase 10 ships the "
        f"contract and a deterministic local backend ({FAKE_BACKEND}); the company "
        "embedding service arrives in Phase 25."
    )


def require_embedding_backend(settings: Settings) -> EmbeddingBackend:
    """The configured backend, or an explicit refusal.

    Used by the index jobs, where "no backend" is not something to work
    around - there is nothing to build an index with.
    """
    backend = build_embedding_backend(settings)
    if backend is None:
        raise EmbeddingBackendError(
            "No embedding backend is configured. Set EMBEDDING_BACKEND before "
            "building or refreshing the search index."
        )
    return backend


__all__ = ["KNOWN_BACKENDS", "build_embedding_backend", "require_embedding_backend"]
