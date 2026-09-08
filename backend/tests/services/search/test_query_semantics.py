"""A retrieval question is instructed. A stored passage is not.

`intfloat/multilingual-e5-large-instruct` is asymmetric: it is trained so that
a query carrying a task instruction lands near a passage carrying none.
CloudVision sent both sides raw, which is a third arrangement the model was not
trained for - consistent with itself, and not the pairing the model was built
to answer.

Every test here drives the real call path rather than asserting on the constant.
The interesting failures are all in the wiring: a caller that embeds a question
as a passage, a backend that prefixes both sides, a compatibility key that does
not notice the difference. A test that only compared strings would pass through
every one of them.
"""

from __future__ import annotations

import httpx
import pytest

from app.services.ai.embedding_types import EmbeddingBackend
from app.services.search.builders import INDEX_DOCUMENT_VERSION
from app.services.search.documents import CHUNK_VERSION
from app.services.search.embedding import (
    DeterministicFakeEmbeddingBackend,
    compatibility_key,
)
from app.services.search.http_embedding import OpenAICompatibleEmbeddingBackend
from app.services.search.query_semantics import (
    RETRIEVAL_QUERY_INSTRUCTION,
    RETRIEVAL_SEMANTICS_VERSION,
    format_retrieval_query,
)

HEBREW = "מה סוגי הפעילויות שזוהו על ידי ה-AI?"


def compatibility_key_of(backend: EmbeddingBackend) -> str:
    return compatibility_key(backend, INDEX_DOCUMENT_VERSION, CHUNK_VERSION)


class Recorder:
    """A scripted embeddings service that remembers what it was sent."""

    def __init__(self, dimension: int = 4) -> None:
        self.inputs: list[list[str]] = []
        self.dimension = dimension

    def backend(self) -> OpenAICompatibleEmbeddingBackend:
        def handle(request: httpx.Request) -> httpx.Response:
            import json

            payload = json.loads(request.content)
            self.inputs.append(payload["input"])
            return httpx.Response(
                200,
                json={
                    "model": "e5",
                    "data": [
                        {"index": position, "embedding": [float(position + 1)] * self.dimension}
                        for position in range(len(payload["input"]))
                    ],
                },
            )

        return OpenAICompatibleEmbeddingBackend(
            base_url="http://127.0.0.1:8081",
            model="intfloat/multilingual-e5-large-instruct",
            transport=httpx.MockTransport(handle),
        )


class TestTheQueryIsInstructed:
    def test_the_real_backend_sends_the_instruction(self) -> None:
        """Through the client, not through the formatter."""
        recorder = Recorder()
        backend = recorder.backend()

        backend.embed_query(HEBREW)

        # The identity probe, then the query.
        sent = recorder.inputs[-1][0]
        assert sent.startswith(f"Instruct: {RETRIEVAL_QUERY_INSTRUCTION}")
        assert sent.endswith(f"Query: {HEBREW}")

    def test_the_hebrew_survives_exactly(self) -> None:
        """No normalisation, no reordering, no stripping.

        The question carries its own punctuation and its own script; anything
        applied here would be a second unversioned rule on one side of a
        similarity comparison.
        """
        recorder = Recorder()

        recorder.backend().embed_query(HEBREW)

        assert HEBREW in recorder.inputs[-1][0]

    def test_the_callers_string_is_not_mutated(self) -> None:
        """Only the embedding input is transformed."""
        question = HEBREW

        format_retrieval_query(question)

        assert question == HEBREW

    def test_the_fake_backend_follows_the_same_contract(self) -> None:
        """Structurally supported, so a test index behaves like a real one."""
        backend = DeterministicFakeEmbeddingBackend()

        instructed = backend.embed_query(HEBREW).vectors[0]
        raw = backend.embed([HEBREW]).vectors[0]

        assert instructed != raw

    def test_a_query_and_a_passage_of_the_same_text_differ(self) -> None:
        """The asymmetry, observed rather than asserted."""
        recorder = Recorder()
        backend = recorder.backend()

        backend.embed_query(HEBREW)
        query_input = recorder.inputs[-1][0]
        backend.embed([HEBREW])
        passage_input = recorder.inputs[-1][0]

        assert query_input != passage_input
        assert passage_input == HEBREW


class TestPassagesAreNotInstructed:
    def test_document_embedding_sends_the_text_as_it_is(self) -> None:
        recorder = Recorder()

        recorder.backend().embed(["Change: CHG0030153\nTitle: Migrate the database"])

        assert recorder.inputs[-1] == ["Change: CHG0030153\nTitle: Migrate the database"]

    def test_no_passage_carries_the_instruction(self) -> None:
        recorder = Recorder()

        recorder.backend().embed(["one", "two", HEBREW])

        for text in recorder.inputs[-1]:
            assert "Instruct:" not in text

    def test_the_indexer_embeds_passages_not_queries(self) -> None:
        """The seam that matters: indexing must never call `embed_query`.

        Asserted against the source because the alternative - building a
        generation and inspecting vectors - would not say *why* they were
        wrong.
        """
        from pathlib import Path

        from app.core.config import BACKEND_DIR

        indexing = Path(BACKEND_DIR / "app/services/search/indexing.py").read_text(encoding="utf-8")

        assert "embed_query" not in indexing


class TestOneModelForBothSides:
    def test_the_query_carries_the_same_identity_as_a_passage(self) -> None:
        """A query embedded by a different model would be uncomparable."""
        recorder = Recorder()
        backend = recorder.backend()

        query = backend.embed_query(HEBREW)
        passage = backend.embed(["some passage"])

        assert query.model_id == passage.model_id
        assert query.dimension == passage.dimension
        assert query.model_version == passage.model_version


class TestCompatibilityNoticesQuerySemantics:
    def test_the_key_carries_the_retrieval_version(self) -> None:
        key = compatibility_key(
            DeterministicFakeEmbeddingBackend(), INDEX_DOCUMENT_VERSION, CHUNK_VERSION
        )

        assert RETRIEVAL_SEMANTICS_VERSION in key

    def test_changing_query_semantics_invalidates_a_generation(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """The property the whole version exists for.

        Everything else about the two spaces is identical - same backend, same
        model, same width, same document text, same chunking. Without this
        component the key could not tell them apart, and a generation built
        while queries were raw would keep answering instructed ones.
        """
        backend = DeterministicFakeEmbeddingBackend()
        before = compatibility_key(backend, INDEX_DOCUMENT_VERSION, CHUNK_VERSION)

        monkeypatch.setattr(
            "app.services.search.embedding.RETRIEVAL_SEMANTICS_VERSION",
            "retrieval-something-else-v9",
        )
        after = compatibility_key(backend, INDEX_DOCUMENT_VERSION, CHUNK_VERSION)

        assert before != after

    def test_retrieval_refuses_a_generation_from_other_semantics(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """Refused, not silently searched.

        `resolve_generation` compares the stored key against the one the
        configured backend produces now, and raises rather than ranking a
        query from one contract against vectors from another.
        """
        from app.services.search import repository, retrieval
        from app.services.search.exceptions import IncompatibleGenerationError

        backend: EmbeddingBackend = DeterministicFakeEmbeddingBackend()

        class Generation:
            id = 1
            # Built while the current semantics were in force.
            compatibility_key = compatibility_key_of(backend)
            dimension = 16
            embedding_model = "fake-embedding-v1"
            embedding_model_version = "1"

        monkeypatch.setattr(repository, "active_generation", lambda _session: Generation())
        # ...and then the query contract changes underneath it.
        monkeypatch.setattr(
            "app.services.search.embedding.RETRIEVAL_SEMANTICS_VERSION",
            "retrieval-something-else-v9",
        )

        with pytest.raises(IncompatibleGenerationError):
            retrieval.resolve_generation(None, backend)  # type: ignore[arg-type]
