"""A question that sets two articles side by side must get both of them back.

Ranked by one vector, the chunks of whichever article reads more like the question fill the page
and the other article never appears - which is how "the difference between metrics, logs and
traces" was answered from the logging article alone while the overview that holds the comparison
table sat one rank outside the page.
"""

from __future__ import annotations

from dataclasses import replace

from pytest import MonkeyPatch

from app.services.assistant import retrieval_adapter
from app.services.assistant.plans import QuestionPlan, Route
from app.services.assistant.retrieval_adapter import _open_concept_candidates, _spread
from app.services.search.retrieval import SearchResult


def hit(identity: str, chunk: int, distance: float) -> SearchResult:
    return SearchResult(
        source_kind="general_knowledge",
        source_table="knowledge_document",
        source_identity=identity,
        source_reference=identity,
        chunk_index=chunk,
        content=f"{identity}:{chunk}",
        distance=distance,
        metric="cosine",
        generation_id=1,
        document_id=1,
        metadata={},
    )


RANKED = [
    hit("logging", 7, 0.09),
    hit("logging", 0, 0.10),
    hit("logging", 3, 0.10),
    hit("logging", 4, 0.10),
    hit("logging", 5, 0.10),
    hit("metrics", 1, 0.100),
    hit("logging", 1, 0.101),
    hit("metrics", 0, 0.102),
    hit("overview", 2, 0.1046),
    hit("overview", 0, 0.1047),
    hit("grafana", 1, 0.12),
]


def test_every_article_gets_its_best_chunks_before_one_gets_all_of_them() -> None:
    chosen = _spread(RANKED, 8, per_document=2)
    assert {item.source_identity for item in chosen} == {
        "logging",
        "metrics",
        "overview",
        "grafana",
    }


def test_the_page_is_the_size_asked_for() -> None:
    assert len(_spread(RANKED, 8, per_document=2)) == 8


def test_the_ranked_order_is_kept() -> None:
    chosen = _spread(RANKED, 8, per_document=2)
    assert [item.distance for item in chosen] == sorted(item.distance for item in chosen)


def test_what_is_left_over_is_filled_from_the_best_of_the_rest() -> None:
    chosen = _spread(RANKED[:5], 4, per_document=2)
    assert [item.chunk_index for item in chosen] == [7, 0, 3, 4]


def test_one_article_alone_is_unchanged() -> None:
    only = [hit("logging", index, 0.1 + index / 100) for index in range(6)]
    assert _spread(only, 4, per_document=2) == only[:4]


def test_open_concept_recovers_exact_answer_beyond_the_first_vector_page() -> None:
    ranked = [hit(f"unrelated-{index}", 0, 0.1 + index / 100) for index in range(22)]
    ranked.append(
        replace(
            hit("networking/load-balancing", 0, 0.4),
            content="בדיקות תקינות מוציאות שרת פגום מהמאגר.",
        )
    )
    chosen = _open_concept_candidates(ranked, "למה שרת פגום צריך לצאת מהמאגר?", 8)
    assert chosen[0].source_identity == "networking/load-balancing"
    assert len(chosen) == 8


def test_open_concept_with_no_shared_vocabulary_preserves_vector_order() -> None:
    ranked = [hit(f"article-{index}", 0, 0.1 + index / 100) for index in range(12)]
    assert _open_concept_candidates(ranked, "jitter", 8) == ranked[:8]


def test_open_concept_filters_out_stale_articles_before_lexical_reranking(
    monkeypatch: MonkeyPatch,
) -> None:
    stale = replace(hit("stale", 0, 0.1), content="jitter jitter")
    current = replace(hit("current", 0, 0.2), content="jitter")
    observed: dict[str, object] = {}

    def search(
        _sessions: object, _backend: object, _query: str, **kwargs: object
    ) -> list[SearchResult]:
        observed.update(kwargs)
        return [stale, current]

    monkeypatch.setattr(retrieval_adapter.retrieval, "search", search)
    monkeypatch.setattr(
        retrieval_adapter,
        "_indexed_current",
        lambda *_args: ({"current"}, ""),
    )
    plan = QuestionPlan(
        route=Route.SEMANTIC,
        question="מה זה jitter?",
        normalized_question="מה זה jitter?",
        open_concept=True,
    )
    result = retrieval_adapter.retrieve(None, object(), plan, top_k=8)  # type: ignore[arg-type]
    assert [row.source_identity for row in result.results] == ["current"]
    assert observed["limit"] == 256
    assert observed["filters"].source_kinds == ("general_knowledge",)  # type: ignore[union-attr]
