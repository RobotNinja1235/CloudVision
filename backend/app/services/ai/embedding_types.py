"""The embedding backend contract.

Separate from the LLM gateway on purpose. They are different capabilities
with different transports: in the intended company deployment the LLMs are
reached through an internal LiteLLM service, while text embeddings come from
a locally deployed ``Multilingual-e5-Large-Instruct``. Forcing the embedding
model through LiteLLM because the LLMs use it would couple two things that
have no reason to move together.

**Nothing here produces a vector.** Phase 10 owns the calls, the dimension,
the pgvector storage and indexes, the provenance columns, and the rebuild
path taken when a model or version changes. What matters now is that the
boundary exists, so Phase 10 can swap the implementation between development
and the company environment without touching retrieval logic.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Protocol, runtime_checkable

#: No backend configured. The default, and never an error: search is a later
#: phase, and CloudVision's ingestion and dashboards do not depend on it.
BACKEND_DISABLED = "disabled"


@dataclass(frozen=True)
class EmbeddingBackendConfig:
    """Validated description of an embedding backend. Carries no secret."""

    backend: str = BACKEND_DISABLED
    model: str | None = None
    base_url: str | None = None

    @property
    def is_enabled(self) -> bool:
        return self.backend != BACKEND_DISABLED


@runtime_checkable
class EmbeddingBackend(Protocol):
    """What Phase 10 will implement. Uninvoked in this amendment.

    The identity properties are declared now because they are what stops two
    incompatible vector spaces being compared: a stored vector is only
    comparable to a query vector from the same model, version and dimension.
    """

    @property
    def model_id(self) -> str:
        """Identifier recorded as index provenance. Never a credential."""
        ...

    @property
    def dimension(self) -> int:
        """Vector width. Validated against the real backend in Phase 25."""
        ...


__all__ = [
    "BACKEND_DISABLED",
    "EmbeddingBackend",
    "EmbeddingBackendConfig",
]
