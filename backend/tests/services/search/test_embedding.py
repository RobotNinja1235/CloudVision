"""The embedding contract: what may be persisted, and what must be refused.

The vector column is declared without a width, so PostgreSQL will accept
anything. Every one of these checks is therefore load-bearing: a vector of the
wrong width or from the wrong model is not a bad result, it is a value that
corrupts every future similarity score in that space, silently and
permanently.
"""

from __future__ import annotations

import math

import pytest

from app.services.ai.embedding_types import EmbeddingResult
from app.services.search.embedding import (
    FAKE_BACKEND,
    DeterministicFakeEmbeddingBackend,
    compatibility_key,
    validate_embeddings,
)
from app.services.search.exceptions import EmbeddingContractError

MODEL = "fake-embedding-v1"


def result(
    vectors: tuple[tuple[float, ...], ...],
    *,
    dimension: int = 4,
    model_id: str = MODEL,
    model_version: str | None = "1",
) -> EmbeddingResult:
    return EmbeddingResult(
        vectors=vectors, model_id=model_id, model_version=model_version, dimension=dimension
    )


def validate(res: EmbeddingResult, **overrides: object):  # type: ignore[no-untyped-def]
    kwargs = {
        "expected_count": len(res.vectors),
        "generation_dimension": res.dimension,
        "generation_model": MODEL,
        "generation_model_version": "1",
    }
    kwargs.update(overrides)
    return validate_embeddings(res, **kwargs)  # type: ignore[arg-type]


class TestDeterministicFake:
    def test_the_same_text_always_yields_the_same_vector(self) -> None:
        backend = DeterministicFakeEmbeddingBackend()
        assert backend.embed(["hello"]).vectors == backend.embed(["hello"]).vectors

    def test_different_text_yields_a_different_vector(self) -> None:
        backend = DeterministicFakeEmbeddingBackend()
        answer = backend.embed(["hello", "world"])
        assert answer.vectors[0] != answer.vectors[1]

    def test_the_declared_width_is_produced(self) -> None:
        backend = DeterministicFakeEmbeddingBackend(dimension=37)
        answer = backend.embed(["a", "b"])
        assert answer.dimension == 37
        assert {len(vector) for vector in answer.vectors} == {37}

    def test_every_value_is_finite_and_bounded(self) -> None:
        backend = DeterministicFakeEmbeddingBackend(dimension=64)
        values = backend.embed(["anything at all"]).vectors[0]
        assert all(math.isfinite(value) for value in values)
        assert all(-1.0 <= value <= 1.0 for value in values)

    def test_it_reports_itself_as_non_semantic(self) -> None:
        """Nothing may claim retrieval quality from these vectors."""
        assert DeterministicFakeEmbeddingBackend().backend_type == FAKE_BACKEND
        assert "fake" in FAKE_BACKEND

    def test_calls_are_countable(self) -> None:
        """The phase's main claim is that embedding is *avoided*.

        A test that cannot count calls cannot prove the hash prevented one.
        """
        backend = DeterministicFakeEmbeddingBackend()
        backend.embed(["a"])
        backend.embed(["b", "c"])
        assert backend.calls == 2
        assert backend.embedded_texts == ["a", "b", "c"]

    def test_it_contacts_nothing(self, monkeypatch: pytest.MonkeyPatch) -> None:
        import socket

        def explode(*_args: object, **_kwargs: object) -> None:
            raise AssertionError("the deterministic backend must not open a socket")

        monkeypatch.setattr(socket.socket, "connect", explode)
        monkeypatch.setattr(socket, "create_connection", explode)
        DeterministicFakeEmbeddingBackend().embed(["x"])


class TestCompatibilityKey:
    def test_it_carries_everything_that_changes_meaning(self) -> None:
        backend = DeterministicFakeEmbeddingBackend()
        key = compatibility_key(backend, "docs-v1", "chunks-v1")
        assert FAKE_BACKEND in key
        assert MODEL in key
        assert "16" in key
        assert "docs-v1" in key
        assert "chunks-v1" in key

    @pytest.mark.parametrize(
        "kwargs",
        [
            {"dimension": 32},
            {"model_id": "other-model"},
            {"model_version": "2"},
        ],
    )
    def test_any_identity_change_changes_the_key(self, kwargs: dict[str, object]) -> None:
        base = DeterministicFakeEmbeddingBackend()
        other = DeterministicFakeEmbeddingBackend(**kwargs)  # type: ignore[arg-type]
        assert compatibility_key(base, "d", "c") != compatibility_key(other, "d", "c")

    @pytest.mark.parametrize(
        ("document_version", "chunk_version"),
        [("docs-v2", "chunks-v1"), ("docs-v1", "chunks-v2")],
    )
    def test_document_and_chunk_semantics_are_part_of_it(
        self, document_version: str, chunk_version: str
    ) -> None:
        backend = DeterministicFakeEmbeddingBackend()
        assert compatibility_key(backend, "docs-v1", "chunks-v1") != compatibility_key(
            backend, document_version, chunk_version
        )

    def test_a_missing_model_version_cannot_be_impersonated(self) -> None:
        """Null and any string stay distinguishable.

        A delimiter-joined key has to render "no version" as some placeholder,
        and a backend could legitimately report that same placeholder - the two
        spaces would then share an identity while holding vectors from
        different builds of the model.
        """
        absent = DeterministicFakeEmbeddingBackend(model_version=None)
        for impostor in ("-", "null", "None", ""):
            other = DeterministicFakeEmbeddingBackend(model_version=impostor)
            if impostor == "":
                # An empty string is *also* "the backend told us nothing", and
                # is normalised to null in the key and in the response check
                # alike, so these two genuinely are the same space.
                assert compatibility_key(absent, "d", "c") == compatibility_key(other, "d", "c")
                continue
            assert compatibility_key(absent, "d", "c") != compatibility_key(other, "d", "c")

    def test_a_model_id_containing_the_delimiter_cannot_forge_a_key(self) -> None:
        """Identity survives a hostile-looking model name."""
        plain = DeterministicFakeEmbeddingBackend(model_id="a", model_version="b")
        smuggled = DeterministicFakeEmbeddingBackend(model_id='a","b', model_version=None)
        assert compatibility_key(plain, "d", "c") != compatibility_key(smuggled, "d", "c")


class TestResponseValidation:
    def test_a_well_formed_answer_passes(self) -> None:
        assert validate(result(((0.1, 0.2, 0.3, 0.4),))) == ((0.1, 0.2, 0.3, 0.4),)

    def test_a_short_answer_is_refused(self) -> None:
        with pytest.raises(EmbeddingContractError, match="vectors for"):
            validate(result(((0.1, 0.2, 0.3, 0.4),)), expected_count=2)

    def test_a_non_positive_dimension_is_refused(self) -> None:
        with pytest.raises(EmbeddingContractError, match="non-positive"):
            validate(result(((),), dimension=0))

    def test_a_dimension_that_disagrees_with_the_generation_is_refused(self) -> None:
        """The check the unfixed vector column cannot make."""
        with pytest.raises(EmbeddingContractError, match="generation holds"):
            validate(result(((0.1, 0.2, 0.3, 0.4),)), generation_dimension=1024)

    def test_a_different_model_is_refused(self) -> None:
        with pytest.raises(EmbeddingContractError, match="different model than"):
            validate(result(((0.1, 0.2, 0.3, 0.4),), model_id="another"))

    def test_a_different_model_version_is_refused(self) -> None:
        with pytest.raises(EmbeddingContractError, match="model version"):
            validate(result(((0.1, 0.2, 0.3, 0.4),), model_version="2"))

    def test_a_mixed_width_batch_is_refused(self) -> None:
        """The case a metadata-only check waves straight through.

        The response *says* four; one vector is three long. Trusting the
        header would put a ragged batch into a column happy to accept it.
        """
        with pytest.raises(EmbeddingContractError, match="differing widths"):
            validate(result(((0.1, 0.2, 0.3, 0.4), (0.1, 0.2, 0.3))))

    @pytest.mark.parametrize("bad", [float("nan"), float("inf"), float("-inf")])
    def test_non_finite_values_are_refused(self, bad: float) -> None:
        with pytest.raises(EmbeddingContractError, match="non-finite"):
            validate(result(((0.1, 0.2, 0.3, bad),)))

    def test_an_absent_model_version_matches_an_absent_one(self) -> None:
        assert validate(
            result(((0.1, 0.2, 0.3, 0.4),), model_version=None),
            generation_model_version=None,
        )
