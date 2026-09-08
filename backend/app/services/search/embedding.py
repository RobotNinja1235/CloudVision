"""Embedding backends, and the contract every answer must satisfy.

Two things live here. A deterministic **fake** backend, so the whole index can
be tested without company infrastructure and without claiming anything about
retrieval quality. And the **validation** that stands between a backend's
answer and the database.

That validation is where the unfixed vector dimension is paid for. The column
accepts any width because the company model's is unknown, so nothing in
PostgreSQL will catch a backend that returns 768 floats into a 1024-wide
generation. The check has to happen here, before anything becomes
retrievable - a vector of the wrong width is not a bad result, it is a value
that would silently corrupt every future similarity score in that space.
"""

from __future__ import annotations

import hashlib
import json
import struct
from collections.abc import Sequence

from app.services.ai.embedding_types import EmbeddingBackend, EmbeddingResult
from app.services.search.exceptions import EmbeddingContractError
from app.services.search.query_semantics import (
    RETRIEVAL_SEMANTICS_VERSION,
    QueryEmbeddingMixin,
)

#: What the deterministic test backend calls itself.
FAKE_BACKEND = "deterministic-fake"

#: Width the fake produces unless a test asks for another. Small enough to keep
#: fixtures readable, and deliberately *not* any real model's width so nobody
#: mistakes a fixture for the company dimension.
FAKE_DIMENSION = 16


class DeterministicFakeEmbeddingBackend(QueryEmbeddingMixin):
    """Vectors from a hash. Reproducible, and meaningless on purpose.

    Same text always yields the same vector, which is what lets a test assert
    that a rerun changed nothing. Different text yields a different vector,
    which is enough to prove the plumbing carries the right rows to the right
    places.

    It says nothing whatsoever about semantic relevance, and no test may claim
    retrieval quality from it. Proving that "restart the database" retrieves
    ahead of "renew the certificate" needs a real model, which arrives in
    Phase 25.
    """

    def __init__(
        self,
        *,
        dimension: int = FAKE_DIMENSION,
        model_id: str = "fake-embedding-v1",
        model_version: str | None = "1",
    ) -> None:
        self._dimension = dimension
        self._model_id = model_id
        self._model_version = model_version
        #: Tests assert on this. "Was the backend called at all" is the single
        #: most important question in this phase: the document hash exists to
        #: prevent the call, and a test that cannot count calls cannot prove it.
        self.calls = 0
        self.embedded_texts: list[str] = []

    @property
    def backend_type(self) -> str:
        return FAKE_BACKEND

    @property
    def model_id(self) -> str:
        return self._model_id

    @property
    def model_version(self) -> str | None:
        return self._model_version

    @property
    def dimension(self) -> int:
        return self._dimension

    def embed(self, texts: Sequence[str]) -> EmbeddingResult:
        self.calls += 1
        self.embedded_texts.extend(texts)
        return EmbeddingResult(
            vectors=tuple(self._vector(text) for text in texts),
            model_id=self._model_id,
            model_version=self._model_version,
            dimension=self._dimension,
        )

    def _vector(self, text: str) -> tuple[float, ...]:
        """Expand a digest into as many finite floats as the width needs."""
        values: list[float] = []
        counter = 0
        while len(values) < self._dimension:
            digest = hashlib.sha256(f"{counter}\n{text}".encode()).digest()
            for offset in range(0, len(digest), 4):
                if len(values) >= self._dimension:
                    break
                (raw,) = struct.unpack(">I", digest[offset : offset + 4])
                # Into [-1, 1]. Bounded and finite by construction, so the
                # contract check below is never satisfied by luck.
                values.append((raw / 0xFFFFFFFF) * 2 - 1)
            counter += 1
        return tuple(values)


def compatibility_key(backend: EmbeddingBackend, document_version: str, chunk_version: str) -> str:
    """The identity of one comparable vector space.

    Everything that changes what a vector *means* belongs here: which
    implementation produced it, which model, which build of that model, how
    wide it is, how the text it saw was constructed and split, and **how a
    query is phrased against it**. Two generations sharing this string hold
    comparable vectors. Two that differ in any part do not, and must never be
    compared - a similarity score across two embedding spaces is a plausible
    number with no meaning behind it.

    The retrieval-semantics component is the one that is easy to leave out,
    and the one whose absence is hardest to see. A generation built while
    queries were sent raw is not answering the same question as one built
    while they carry an instruction - yet the backend, the model, the width,
    the document text and the chunking rules are identical on both sides of
    that change. Without it, altering the query contract would silently
    repurpose every stored vector.

    Encoded as JSON rather than joined with a delimiter. A delimiter-joined
    key has to render a missing model version as *something*, and whatever
    that something is, a backend could legitimately report it: a run with no
    version would then be indistinguishable from a run whose version happened
    to be that placeholder. JSON keeps null and every string apart, and stays
    readable in a status report, which a digest would not.

    An empty model version is normalised to null, matching
    :func:`validate_embeddings`. One rule for "the backend told us nothing",
    applied in both places, so the key and the check can never disagree.
    """
    return json.dumps(
        [
            backend.backend_type,
            backend.model_id,
            backend.model_version or None,
            backend.dimension,
            document_version,
            chunk_version,
            RETRIEVAL_SEMANTICS_VERSION,
        ],
        separators=(",", ":"),
        ensure_ascii=False,
    )


def validate_embeddings(
    result: EmbeddingResult,
    *,
    expected_count: int,
    generation_dimension: int,
    generation_model: str,
    generation_model_version: str | None,
) -> tuple[tuple[float, ...], ...]:
    """Refuse anything that must not become retrievable.

    Each check exists because the column cannot make it. `Vector()` with no
    width accepts whatever it is given, so a backend that quietly changed
    model or dimension would poison the space rather than fail, and the damage
    would only surface as answers slowly getting worse.
    """
    if len(result.vectors) != expected_count:
        raise EmbeddingContractError(
            f"the embedding backend returned {len(result.vectors)} vectors for "
            f"{expected_count} inputs"
        )
    if result.dimension <= 0:
        raise EmbeddingContractError("the embedding backend reported a non-positive dimension")
    if result.dimension != generation_dimension:
        raise EmbeddingContractError(
            f"the embedding backend returned dimension {result.dimension}, but this "
            f"generation holds {generation_dimension}-wide vectors"
        )
    if result.model_id != generation_model:
        raise EmbeddingContractError(
            "the embedding backend reports a different model than this generation was built with"
        )
    if (result.model_version or None) != (generation_model_version or None):
        raise EmbeddingContractError(
            "the embedding backend reports a different model version than this "
            "generation was built with"
        )

    for vector in result.vectors:
        if len(vector) != result.dimension:
            # A mixed batch. Reported width and actual width disagreeing is
            # the case a metadata-only check would wave through.
            raise EmbeddingContractError(
                "the embedding backend returned vectors of differing widths"
            )
        for value in vector:
            if value != value or value in (float("inf"), float("-inf")):  # NaN or infinity
                raise EmbeddingContractError(
                    "the embedding backend returned a non-finite vector value"
                )
    return result.vectors


__all__ = [
    "FAKE_BACKEND",
    "FAKE_DIMENSION",
    "DeterministicFakeEmbeddingBackend",
    "compatibility_key",
    "validate_embeddings",
]
