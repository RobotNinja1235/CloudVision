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

from collections.abc import Sequence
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


@dataclass(frozen=True)
class EmbeddingResult:
    """One batch of vectors, with the identity that makes them comparable.

    The identity travels *with* the vectors rather than being assumed from
    configuration, because configuration can be edited between a build and a
    query while the stored vectors cannot. What answered is what gets
    recorded.
    """

    vectors: tuple[tuple[float, ...], ...]
    model_id: str
    model_version: str | None
    dimension: int


@runtime_checkable
class EmbeddingBackend(Protocol):
    """A source of vectors, whatever produces them.

    The identity properties are what stop two incompatible spaces being
    compared: a stored vector is only comparable to a query vector from the
    same model, version and dimension.
    """

    @property
    def backend_type(self) -> str:
        """Which implementation this is. Part of compatibility identity."""
        ...

    @property
    def model_id(self) -> str:
        """Identifier recorded as index provenance. Never a credential."""
        ...

    @property
    def model_version(self) -> str | None:
        """What the service reports, when it reports anything."""
        ...

    @property
    def dimension(self) -> int:
        """Vector width, discovered from the backend - never assumed.

        The company model's width is settled in Phase 25; nothing may hard-code
        it before then.
        """
        ...

    def embed(self, texts: Sequence[str]) -> EmbeddingResult:
        """Embed a batch of **passages**, in order.

        Document text, as it will be stored and searched. Never a question -
        see :meth:`embed_query`, which is a different contract against an
        asymmetric model.

        Raises
        :class:`~app.services.search.exceptions.EmbeddingBackendError` for a
        transport failure. Whether the *answer* is usable is the caller's to
        validate - a wrong count or a mixed dimension is a contract violation,
        not an outage, and merging the two would file a working backend under
        the same counter as a dead one.
        """
        ...

    def embed_query(self, text: str) -> EmbeddingResult:
        """Embed one retrieval question.

        Separate from :meth:`embed` because an instruct-tuned model treats the
        two sides differently, and a single method could not express that. The
        formatting lives in one place -
        :mod:`app.services.search.query_semantics` - and is part of the
        generation's compatibility identity, so a change to it invalidates
        indexes built under the old contract instead of quietly altering what
        a similarity score means.
        """
        ...


__all__ = [
    "BACKEND_DISABLED",
    "EmbeddingBackend",
    "EmbeddingBackendConfig",
    "EmbeddingResult",
]
