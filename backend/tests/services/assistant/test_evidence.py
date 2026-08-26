"""Assembling the evidence package, and refusing what the model adds to it.

The safety property under test is one-directional: the backend supplies the
numbered sources, and the model may point at them. A citation the backend did
not supply is not a weaker source - it is not a source, and it must not reach
the response or the stored trail.
"""

from __future__ import annotations

from app.services.assistant.evidence import (
    EXACT_RECORD,
    SEMANTIC,
    EvidencePackage,
    RecordEvidence,
    from_results,
)
from app.services.assistant.plans import PlanFilters, StructuredOperation
from app.services.assistant.structured_queries import StructuredFact
from app.services.search.retrieval import SearchResult


def _result(
    identity: str,
    *,
    chunk: int,
    content: str,
    distance: float = 0.1,
    table: str = "change_request",
    reference: str | None = None,
) -> SearchResult:
    return SearchResult(
        source_kind="servicenow",
        source_table=table,
        source_identity=identity,
        source_reference=reference or "CHG0012345",
        chunk_index=chunk,
        content=content,
        distance=distance,
        metric="cosine",
        generation_id=7,
        document_id=1,
        metadata={"title": "database migration"},
    )


class TestCollapsingChunks:
    def test_several_chunks_of_one_record_become_one_source(self) -> None:
        """The reader is looking at records, not at chunking decisions.

        Chunk-level provenance stays underneath rather than being discarded -
        "which part of the record said that" is the first thing an operator
        asks when an answer surprises them.
        """
        records = from_results(
            [
                _result("a" * 32, chunk=0, content="first part"),
                _result("a" * 32, chunk=1, content="second part"),
            ]
        )
        assert len(records) == 1
        assert records[0].chunk_indexes == [0, 1]
        assert records[0].excerpts == ["first part", "second part"]

    def test_distinct_records_stay_distinct(self) -> None:
        records = from_results(
            [
                _result("a" * 32, chunk=0, content="one"),
                _result("b" * 32, chunk=0, content="two"),
            ]
        )
        assert len(records) == 2
        assert {record.source_identity for record in records} == {"a" * 32, "b" * 32}

    def test_the_same_identity_in_two_tables_is_two_records(self) -> None:
        """Identity alone is not the key; the table is part of it."""
        records = from_results(
            [
                _result("a" * 32, chunk=0, content="one", table="change_request"),
                _result("a" * 32, chunk=0, content="two", table="incident"),
            ]
        )
        assert len(records) == 2


class TestNumbering:
    def test_the_best_match_is_the_first_citation(self) -> None:
        """Ranking order is preserved, so ``S1`` means what a reader expects."""
        records = from_results(
            [
                _result("a" * 32, chunk=0, content="best", distance=0.01),
                _result("b" * 32, chunk=0, content="next", distance=0.5),
            ]
        )
        assert [record.evidence_id for record in records] == ["S1", "S2"]
        assert records[0].excerpts == ["best"]

    def test_numbering_can_start_past_one(self) -> None:
        records = from_results([_result("a" * 32, chunk=0, content="x")], start=3)
        assert records[0].evidence_id == "S3"

    def test_no_results_produce_no_evidence(self) -> None:
        assert from_results([]) == []


class TestProvenanceMarking:
    def test_a_named_record_is_marked_exact(self) -> None:
        """The distinction matters to a reader weighing a citation.

        A record reached because the question named it outright carries more
        weight than one that merely ranked well.
        """
        records = from_results(
            [_result("a" * 32, chunk=0, content="x")], exact_identities={"a" * 32}
        )
        assert records[0].evidence_type == EXACT_RECORD

    def test_an_unnamed_record_is_marked_semantic(self) -> None:
        records = from_results(
            [_result("b" * 32, chunk=0, content="x")], exact_identities={"a" * 32}
        )
        assert records[0].evidence_type == SEMANTIC

    def test_phase_ten_provenance_is_carried_through(self) -> None:
        """Generation and document id keep the answer inspectable."""
        records = from_results([_result("a" * 32, chunk=0, content="x")])
        assert records[0].search_generation_id == 7
        assert records[0].search_document_id == 1
        assert records[0].source_kind == "servicenow"


def _package() -> EvidencePackage:
    package = EvidencePackage()
    package.records.append(
        RecordEvidence(
            evidence_id="S1",
            evidence_type=SEMANTIC,
            source_kind="servicenow",
            source_table="change_request",
            source_identity="a" * 32,
        )
    )
    package.facts.append(
        StructuredFact(
            evidence_id="Q1",
            operation=StructuredOperation.COUNT_RECORDS,
            table="change_request",
            value=4,
            filters=PlanFilters(),
            contributing_count=4,
        )
    )
    return package


class TestAcceptingCitations:
    def test_a_citation_the_package_contains_is_kept(self) -> None:
        assert _package().accept(["S1", "Q1"]) == ["S1", "Q1"]

    def test_a_citation_the_package_does_not_contain_is_dropped(self) -> None:
        """``S7`` against a package that stops at ``S1`` is a plausible string.

        The answer text may still be sound - the source list is built from the
        package regardless - but the invented identifier must not survive into
        the response or the stored sources.
        """
        assert _package().accept(["S1", "S7", "Q9"]) == ["S1"]

    def test_a_fabricated_citation_alone_leaves_nothing(self) -> None:
        assert _package().accept(["S42"]) == []

    def test_order_follows_the_model_not_the_package(self) -> None:
        """Filtering is the only change made; the model's emphasis survives."""
        assert _package().accept(["Q1", "S1"]) == ["Q1", "S1"]

    def test_an_empty_package_accepts_nothing(self) -> None:
        assert EvidencePackage().accept(["S1", "Q1"]) == []


class TestEmptiness:
    def test_a_package_with_neither_kind_is_empty(self) -> None:
        assert EvidencePackage().is_empty

    def test_a_package_with_only_a_fact_is_not_empty(self) -> None:
        """A count is evidence even when nothing was retrieved beside it."""
        package = _package()
        package.records.clear()
        assert not package.is_empty


class TestSerialisation:
    def test_records_come_before_facts(self) -> None:
        dicts = _package().as_dicts()
        assert [item["evidence_type"] for item in dicts] == [SEMANTIC, "structured"]

    def test_a_record_card_carries_its_provenance(self) -> None:
        card = from_results([_result("a" * 32, chunk=0, content="x")])[0].as_dict()
        assert card["search_generation_id"] == 7
        assert card["source_identity"] == "a" * 32
        assert card["chunk_indexes"] == [0]
