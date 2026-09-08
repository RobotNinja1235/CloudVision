"""A real embedding backend: OpenAI-compatible ``/v1/embeddings`` over HTTP.

Until this module existed the only backend CloudVision could build was
:class:`~app.services.search.embedding.DeterministicFakeEmbeddingBackend`,
which hashes text into a vector. That backend is honest about being
meaningless, and it is the right tool for proving the index plumbing carries
the right rows to the right places. It cannot rank "restart the broker" above
"renew the certificate", so a corpus built with it is not searchable in any
sense a person would recognise.

This one calls a model. The protocol is the same OpenAI-shaped body that
LiteLLM, vLLM, Ollama, llama.cpp's server and text-embeddings-inference all
accept, so one small client covers a local development model and the company
deployment without a vendor SDK and without the caller knowing which is which.

**Identity is discovered, never assumed.** The vector width decides which
vectors are comparable, and the company model's width is a Phase 25 question -
so this asks the service rather than trusting a constant. ``EMBEDDING_DIMENSION``
is honoured as a *cross-check*: if it disagrees with what the service returns,
that is a configuration error worth failing on, not a value to prefer. A
generation built against a width nobody verified is the failure this avoids.

**Vectors are stored exactly as returned.** No re-normalisation. pgvector's
cosine distance normalises internally, so rescaling here would change nothing
about ranking while making the stored vectors differ from what the model
produced - and a stored vector that is not the model's output is one nobody
can reproduce.

Errors never carry the URL, the key, the payload or the response body. An
httpx exception message routinely includes the full request URL, an embedding
base URL can hold a deployment key in its path, and the request body is the
searchable text of real changes and incidents.
"""

from __future__ import annotations

import time
from collections.abc import Iterator, Sequence
from typing import Any

import httpx
from pydantic import SecretStr

from app.core.logging import get_logger
from app.services.ai.embedding_types import EmbeddingResult
from app.services.search.exceptions import EmbeddingBackendError
from app.services.search.query_semantics import QueryEmbeddingMixin

logger = get_logger(__name__)

#: What this backend calls itself. Part of the compatibility identity, so a
#: generation built here can never be searched with the deterministic fake.
HTTP_BACKEND = "openai-compatible"

#: The OpenAI-compatible path. The same one LiteLLM, vLLM and
#: text-embeddings-inference expose.
EMBEDDINGS_PATH = "/v1/embeddings"

#: How many texts go in one request. Bounded rather than unbounded because the
#: failure mode of "send the whole corpus" is a request body large enough to be
#: rejected by a proxy, after which every batch fails identically and the
#: reason looks like a model problem.
DEFAULT_BATCH_SIZE = 16

#: Sent once, to learn the width and what actually answered. Deliberately not
#: operational content: the probe runs before any deployment policy question
#: about *this corpus* has been asked, and a canary that carried a real change
#: description would be sending customer data to answer a metadata question.
_PROBE_TEXT = "cloudvision embedding probe"


class OpenAICompatibleEmbeddingBackend(QueryEmbeddingMixin):
    """Embeddings from an OpenAI-shaped HTTP service.

    The identity - backend type, model, version, dimension - is resolved once
    on first use and then frozen for the life of the object. That matters
    because the identity is what decides which stored vectors a query may be
    compared against: an identity that could change mid-build would let one
    generation hold two incomparable spaces while every metadata check passed.
    """

    def __init__(
        self,
        *,
        base_url: str,
        model: str,
        api_key: SecretStr | None = None,
        timeout_seconds: float = 60.0,
        batch_size: int = DEFAULT_BATCH_SIZE,
        expected_dimension: int | None = None,
        transport: httpx.BaseTransport | None = None,
    ) -> None:
        if not model:
            raise EmbeddingBackendError(
                "EMBEDDING_MODEL must name the model to embed with. The service "
                "cannot be asked to guess, and an index whose model is unknown "
                "cannot be proven comparable to anything."
            )
        self._model = model
        self._api_key = api_key
        self._batch_size = max(1, batch_size)
        self._expected_dimension = expected_dimension
        self._client = httpx.Client(
            base_url=base_url.rstrip("/"),
            timeout=timeout_seconds,
            transport=transport,
        )
        #: Resolved on first contact, then never again.
        self._dimension: int | None = None
        self._model_version: str | None = None
        self._identified = False

    # -- identity ----------------------------------------------------------

    @property
    def backend_type(self) -> str:
        return HTTP_BACKEND

    @property
    def model_id(self) -> str:
        """The configured alias, always - never what the service reported.

        The alias is stable; a resolved build name is not. Since this string is
        part of the compatibility key, letting it follow the service would
        invalidate a perfectly good index the first time the provider renamed a
        build. What answered is recorded as the *version* instead, where a
        change genuinely does mean the vectors are no longer comparable.
        """
        return self._model

    @property
    def model_version(self) -> str | None:
        """What answered, when the service says something different.

        The embeddings protocol has no version field, so this is the reported
        ``model`` - and only when it differs from the configured alias, since
        an echo of the alias carries no information a reader could use.
        """
        self._identify()
        return self._model_version

    @property
    def dimension(self) -> int:
        self._identify()
        assert self._dimension is not None  # set by _identify or it raised
        return self._dimension

    def close(self) -> None:
        self._client.close()

    def __enter__(self) -> OpenAICompatibleEmbeddingBackend:
        return self

    def __exit__(self, *exc_info: object) -> None:
        self.close()

    # -- embedding ---------------------------------------------------------

    def embed(self, texts: Sequence[str]) -> EmbeddingResult:
        """Embed a batch, in order, in as many requests as the batch size needs.

        Order is a contract, not a convenience: the caller pairs the returned
        vectors with its own list positionally, so a reordered response would
        attach every vector to the wrong document while looking entirely
        healthy.
        """
        if not texts:
            # Not an error, and not a request. Asking a model to embed nothing
            # burns a round trip to be told nothing.
            self._identify()
            return EmbeddingResult(
                vectors=(),
                model_id=self._model,
                model_version=self._model_version,
                dimension=self.dimension,
            )

        self._identify()
        vectors: list[tuple[float, ...]] = []
        for batch in _batched(texts, self._batch_size):
            vectors.extend(self._embed_one_batch(batch))

        return EmbeddingResult(
            vectors=tuple(vectors),
            model_id=self._model,
            model_version=self._model_version,
            dimension=self.dimension,
        )

    def _embed_one_batch(self, texts: Sequence[str]) -> list[tuple[float, ...]]:
        body = self._post(list(texts))
        vectors = _read_vectors(body, expected=len(texts))
        return vectors

    # -- transport ---------------------------------------------------------

    def _headers(self) -> dict[str, str]:
        """Authorization is built here and nowhere else.

        The secret is unwrapped at the last possible moment, into a value that
        goes onto the wire and is never stored, logged or returned.
        """
        if self._api_key is None:
            return {}
        return {"Authorization": f"Bearer {self._api_key.get_secret_value()}"}

    def _post(self, texts: list[str]) -> Any:
        payload = {"model": self._model, "input": texts}
        started = time.perf_counter()
        try:
            response = self._client.post(EMBEDDINGS_PATH, json=payload, headers=self._headers())
        except httpx.TimeoutException:
            # `from None` throughout: an httpx message can carry the full
            # request URL, and `raise ... from exc` puts that into every
            # rendered traceback. The type is the part worth keeping.
            raise EmbeddingBackendError("the embedding service did not answer in time") from None
        except httpx.HTTPError as exc:
            raise EmbeddingBackendError(
                f"the embedding service could not be reached ({type(exc).__name__})"
            ) from None

        if response.status_code >= 400:
            # 401 and 403 land here too. The status is enough to diagnose an
            # authentication problem; echoing the body could return the key.
            raise EmbeddingBackendError(
                f"the embedding service rejected the request with HTTP {response.status_code}"
            )

        logger.debug(
            "embedding_batch_completed",
            extra={
                "component": "embedding",
                "backend": HTTP_BACKEND,
                # Counts and timing only. The inputs are operational text and
                # the vectors are large; neither belongs in a log line.
                "inputs": len(texts),
                "elapsed_ms": round((time.perf_counter() - started) * 1000, 2),
            },
        )

        try:
            return response.json()
        except ValueError:
            # A JSON decode error quotes the document it failed on, and that
            # document is a provider response.
            raise EmbeddingBackendError(
                "the embedding service returned a body that is not JSON"
            ) from None

    def _identify(self) -> None:
        """Learn the width and what answered, once.

        Deliberately a real request. The alternative - trusting
        ``EMBEDDING_DIMENSION`` - defines the shape of a vector space from a
        value nobody verified, and `Vector()` accepts any width, so the first
        thing to notice would be answers quietly getting worse.
        """
        if self._identified:
            return

        body = self._post([_PROBE_TEXT])
        vectors = _read_vectors(body, expected=1)
        dimension = len(vectors[0])
        if dimension <= 0:
            raise EmbeddingBackendError("the embedding service returned an empty vector")

        if self._expected_dimension is not None and self._expected_dimension != dimension:
            raise EmbeddingBackendError(
                f"EMBEDDING_DIMENSION is set to {self._expected_dimension}, but the "
                f"service returned {dimension}-wide vectors. One of the two is wrong, "
                "and guessing which would define an incomparable vector space."
            )

        reported = body.get("model") if isinstance(body, dict) else None
        if isinstance(reported, str) and reported.strip() and reported.strip() != self._model:
            self._model_version = reported.strip()

        self._dimension = dimension
        self._identified = True
        logger.info(
            "embedding_backend_identified",
            extra={
                "component": "embedding",
                "backend": HTTP_BACKEND,
                # The model alias is configuration, never a credential. The
                # base URL is not logged: its path can carry a deployment key.
                "model": self._model,
                "model_version": self._model_version,
                "dimension": dimension,
            },
        )


def _batched(texts: Sequence[str], size: int) -> Iterator[Sequence[str]]:
    for start in range(0, len(texts), size):
        yield texts[start : start + size]


def _read_vectors(body: Any, *, expected: int) -> list[tuple[float, ...]]:
    """Pull the vectors out of an OpenAI-shaped response, in input order.

    The response carries an ``index`` per item and the specification does not
    promise the list is sorted by it. Sorting explicitly costs nothing and
    removes the failure where every vector is attached to the wrong document -
    which no later check could catch, because each vector is individually
    valid.
    """
    if not isinstance(body, dict):
        raise EmbeddingBackendError("the embedding service returned an unrecognised envelope")
    data = body.get("data")
    if not isinstance(data, list) or len(data) != expected:
        raise EmbeddingBackendError(
            f"the embedding service returned {_count(data)} embeddings for {expected} inputs"
        )

    ordered: list[tuple[int, tuple[float, ...]]] = []
    for position, item in enumerate(data):
        if not isinstance(item, dict):
            raise EmbeddingBackendError("the embedding service returned an unrecognised envelope")
        raw = item.get("embedding")
        if not isinstance(raw, list) or not raw:
            raise EmbeddingBackendError("the embedding service returned an item with no vector")
        try:
            vector = tuple(float(value) for value in raw)
        except (TypeError, ValueError):
            raise EmbeddingBackendError(
                "the embedding service returned a vector containing a non-numeric value"
            ) from None
        index = item.get("index")
        ordered.append((index if isinstance(index, int) else position, vector))

    ordered.sort(key=lambda pair: pair[0])
    return [vector for _, vector in ordered]


def _count(data: object) -> str:
    return str(len(data)) if isinstance(data, list) else "no"


__all__ = [
    "DEFAULT_BATCH_SIZE",
    "EMBEDDINGS_PATH",
    "HTTP_BACKEND",
    "OpenAICompatibleEmbeddingBackend",
]
