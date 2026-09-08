"""An embedding outage must not be reported as "your data has nothing in it".

The two are opposite statements. "Nothing matched" is a fact about the corpus
and sends someone to look at their data; "the embedding service is down" is a
fact about infrastructure and sends someone to restart a process. Collapsing
them is how a system starts lying politely, and the deterministic backend never
surfaced the problem because a hash function cannot fail.

A real backend is a network call, and it fails at a specific place: retrieval
asks the backend for its dimension to prove the active generation is
comparable, and that is the first thing that touches the service.
"""

from __future__ import annotations

import pytest

from app.services.assistant import retrieval_adapter
from app.services.assistant.plans import QuestionPlan, Route
from app.services.search.exceptions import (
    EmbeddingBackendError,
    IncompatibleGenerationError,
    NoActiveGenerationError,
)


class Backend:
    """Stands in for a configured backend. Never actually reached."""

    backend_type = "openai-compatible"
    model_id = "e5-local"
    model_version = None
    dimension = 8

    def embed(self, texts: object) -> object:  # pragma: no cover - not reached
        raise AssertionError("the adapter should not embed directly")


def plan() -> QuestionPlan:
    return QuestionPlan(
        route=Route.SEMANTIC,
        question="מה קרה השבוע?",
        normalized_question="מה קרה השבוע?",
    )


def raising(error: Exception):
    def _search(*_args: object, **_kwargs: object) -> object:
        raise error

    return _search


class TestAnOutageIsNotAnEmptyAnswer:
    @pytest.mark.parametrize(
        ("error", "reason"),
        [
            (EmbeddingBackendError("service down"), "embedding_backend_unavailable"),
            (NoActiveGenerationError(), "no_active_generation"),
            (IncompatibleGenerationError(), "incompatible_generation"),
        ],
    )
    def test_each_failure_reports_itself(
        self, monkeypatch: pytest.MonkeyPatch, error: Exception, reason: str
    ) -> None:
        monkeypatch.setattr(retrieval_adapter.retrieval, "search", raising(error))

        outcome = retrieval_adapter.retrieve(None, Backend(), plan())  # type: ignore[arg-type]

        assert not outcome.available
        assert outcome.unavailable_reason == reason
        # No results, and never presented as "found nothing".
        assert outcome.results == []

    def test_the_reason_carries_nothing_from_the_exception(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """An embedding base URL can hold a deployment key in its path.

        The reason code reaches an operator log, so it is a constant rather
        than anything derived from the failure.
        """
        monkeypatch.setattr(
            retrieval_adapter.retrieval,
            "search",
            raising(EmbeddingBackendError("http://10.0.0.5:8080/deployment-key refused")),
        )

        outcome = retrieval_adapter.retrieve(None, Backend(), plan())  # type: ignore[arg-type]

        assert "deployment-key" not in outcome.unavailable_reason
        assert "10.0.0.5" not in outcome.unavailable_reason

    def test_a_working_backend_returns_its_results(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setattr(retrieval_adapter.retrieval, "search", lambda *_a, **_k: ["one", "two"])

        outcome = retrieval_adapter.retrieve(None, Backend(), plan())  # type: ignore[arg-type]

        assert outcome.available
        assert outcome.unavailable_reason == ""
        assert outcome.results == ["one", "two"]
