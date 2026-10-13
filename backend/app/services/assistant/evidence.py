"""What an answer stood on, assembled by the application.

The model never invents a source. It is handed a numbered package and may
refer to those numbers; anything else it cites is discarded before the response
is built. That asymmetry is the whole safety property here - a citation the
backend did not supply is not a weaker source, it is not a source at all.

Two kinds, kept apart because they are evidence of different things:

``S`` **record evidence** - a real record, reached by exact identity or by
semantic similarity, carrying its Phase 10 generation, document and chunk so an
answer stays inspectable back to what produced it.

``Q`` **structured evidence** - a number and the query that computed it. A
count over two hundred records is evidenced by the query, not by whichever
three chunks happened to be retrieved beside it. Attaching record citations to
an aggregate would misattribute the number to sources that did not produce it.

Several chunks of one record collapse into one source card. The reader is
looking at records, not at the index's chunking decisions; the chunk-level
provenance stays underneath.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
from typing import Any

from app.services.assistant.structured_queries import STRUCTURED_LABEL, StructuredFact
from app.services.search.retrieval import SearchResult

SEMANTIC = "semantic"
EXACT_RECORD = "exact_record"
STRUCTURED = "structured"

#: What each producer is called in front of a reader.
#:
#: ``S1`` and ``Q1`` are citation tokens: they exist so the model can point at a
#: piece of evidence and so the answer text can be checked against the package.
#: They are not names. Shown on a source card they tell a reader nothing about
#: where the fact came from, and "S2" beside a paragraph about a database
#: migration reads as a redaction rather than a citation.
#:
#: So every evidence item also carries a label naming its origin - "ServiceNow ·
#: CHG0030078" - built here rather than in the frontend, because the same label
#: has to appear in a reopened conversation, and a card rendered from stored
#: history must not disagree with the live one.
#: The structured path's label lives beside the fact it describes, in
#: :mod:`structured_queries`, and is re-exported here so both halves of the
#: evidence package are named from one place.
SOURCE_LABELS: dict[str, str] = {
    "servicenow": "ServiceNow",
    "whatsapp": "WhatsApp",
    "company_knowledge": "ידע ארגוני",
    "general_knowledge": "ידע כללי",
}


@dataclass
class RecordEvidence:
    """One record an answer may refer to."""

    evidence_id: str
    evidence_type: str
    source_kind: str
    source_table: str
    source_identity: str
    source_reference: str | None = None
    title: str | None = None
    source_timestamp: datetime | None = None
    search_generation_id: int | None = None
    search_document_id: int | None = None
    #: Every chunk of this record that was retrieved, best first. Kept because
    #: "which part of the record said that" is the question an operator asks
    #: when an answer surprises them.
    chunk_indexes: list[int] = field(default_factory=list)
    excerpts: list[str] = field(default_factory=list)
    score: float | None = None
    metadata: dict[str, Any] = field(default_factory=dict)

    @property
    def display_label(self) -> str:
        """Where this came from, in the words a reader uses.

        The record number when there is one, because that is what an operator
        types into ServiceNow and reads off a ticket. A WhatsApp excerpt has no
        number, so the producer's name stands alone rather than being padded
        with a sys_id nobody can use.
        """
        origin = SOURCE_LABELS.get(self.source_kind, self.source_kind)
        reference = (self.source_reference or "").strip()
        return f"{origin} · {reference}" if reference else origin

    def as_dict(self) -> dict[str, Any]:
        return {
            "evidence_id": self.evidence_id,
            "evidence_type": self.evidence_type,
            "display_label": self.display_label,
            "source_kind": self.source_kind,
            "source_table": self.source_table,
            "source_identity": self.source_identity,
            "source_reference": self.source_reference,
            "title": self.title,
            "source_timestamp": (
                self.source_timestamp.isoformat() if self.source_timestamp else None
            ),
            "search_generation_id": self.search_generation_id,
            "search_document_id": self.search_document_id,
            "chunk_indexes": list(self.chunk_indexes),
            "score": self.score,
            "metadata": dict(self.metadata),
        }


@dataclass
class EvidencePackage:
    """Everything this turn may cite, and nothing it may not."""

    records: list[RecordEvidence] = field(default_factory=list)
    facts: list[StructuredFact] = field(default_factory=list)

    @property
    def is_empty(self) -> bool:
        return not self.records and not self.facts

    @property
    def identifiers(self) -> set[str]:
        return {record.evidence_id for record in self.records} | {
            fact.evidence_id for fact in self.facts
        }

    def accept(self, cited: list[str]) -> list[str]:
        """Keep only the identifiers this package actually contains.

        A model that cites ``S7`` when the package stops at ``S3`` has not
        found a seventh source; it has produced a plausible string. Dropping it
        silently is right - the answer text may still be sound, and the source
        list is built from here regardless.
        """
        known = self.identifiers
        return [identifier for identifier in cited if identifier in known]

    def as_dicts(self) -> list[dict[str, Any]]:
        """Everything in the package, ordered records first, then facts.

        The prompt's view. Not the response's - see :meth:`selected`.
        """
        return [record.as_dict() for record in self.records] + [
            fact.as_dict() for fact in self.facts
        ]

    def selected(self, cited: list[str]) -> list[dict[str, Any]]:
        """The source cards this answer is entitled to show.

        One policy, used for both the live response and the stored trail, so
        what a reader sees now and what they see when they reopen the
        conversation cannot disagree.

        **Retrieved records: only when cited.** Retrieval returns *k* and an
        answer typically uses three. Displaying all of them beside an answer
        that cited none would make an ungrounded reply look source-backed - the
        cards are right there, and nothing in the layout says the answer never
        referred to them.

        **Structured facts: always.** A computed number is not a document the
        model chose to lean on; it is the answer's substance, produced by
        PostgreSQL for this turn. Hiding it because the model forgot to write
        ``Q1`` would strip the provenance from the one part of the answer that
        is genuinely authoritative.
        """
        kept = set(cited)
        return [record.as_dict() for record in self.records if record.evidence_id in kept] + [
            fact.as_dict() for fact in self.facts
        ]


#: The one source kind that is not company truth.
#:
#: Everything else in the corpus - the ServiceNow mirrors, WhatsApp operational
#: evidence, the company knowledge graph - describes this deployment. This
#: describes a technology, and is ordered behind them.
SOURCE_GENERAL_KNOWLEDGE = "general_knowledge"


def split_chunk(chunk: str) -> tuple[str, str]:
    """``(section, body)``: a reference chunk without the identity lines the index put on top.

    Every chunk of an article is stored under the article's name, technology and aliases
    (so it can be found and cited on its own) and under the path of headings above it.
    Those lines are the index's, not the article's: shown to a reader or to a model they
    repeat the same three lines in front of every passage and spend the prompt on them.
    The section is the last heading of the path - where in the article the passage is.
    """
    section = ""
    body: list[str] = []
    for line in chunk.splitlines():
        if line.startswith(("Reference:", "Aliases:")):
            continue
        if line.startswith("Section:"):
            section = line.removeprefix("Section:").strip().split(" > ")[-1]
            continue
        body.append(line)
    return section, "\n".join(body).strip()


def from_results(
    results: list[SearchResult], *, exact_identities: set[str] | None = None, start: int = 1
) -> list[RecordEvidence]:
    """Collapse retrieved chunks into one evidence item per record.

    Order follows the ranking, so the closest match is ``S1`` - **except** that
    general reference material is moved behind everything the company said.

    That single exception is Phase 15.4's precedence rule, and it is applied in
    the ordering rather than left to the prompt because the ordering is what
    survives. A reference page about PostgreSQL replication can easily embed
    closer to "how is PostgreSQL replicated here" than this company's own
    service profile does, and if it arrives as ``S1`` it is the first thing the
    model reads, the first thing a reader sees, and the one most likely to be
    quoted. General knowledge explains a technology; it never describes this
    deployment, and it must not be presented as though it might.

    Within each half the retrieval ranking is untouched. Nothing is dropped:
    the reference material is still offered, still cited, still visible - it is
    simply offered second.
    """
    exact = exact_identities or set()
    by_record: dict[tuple[str, str], RecordEvidence] = {}
    order: list[tuple[str, str]] = []

    for result in results:
        key = (result.source_table, result.source_identity)
        if key not in by_record:
            order.append(key)
            by_record[key] = RecordEvidence(
                evidence_id="",
                evidence_type=EXACT_RECORD if result.source_identity in exact else SEMANTIC,
                source_kind=result.source_kind,
                source_table=result.source_table,
                source_identity=result.source_identity,
                source_reference=result.source_reference,
                title=(result.metadata or {}).get("title"),
                search_generation_id=result.generation_id,
                search_document_id=result.document_id,
                score=result.distance,
                metadata=dict(result.metadata or {}),
            )
        item = by_record[key]
        item.chunk_indexes.append(result.chunk_index)
        item.excerpts.append(result.content)

    # Company evidence first, general reference after, ranking preserved
    # inside each group. `sorted` is stable, so this reorders the two halves
    # and nothing else.
    order.sort(key=lambda key: by_record[key].source_kind == SOURCE_GENERAL_KNOWLEDGE)

    numbered: list[RecordEvidence] = []
    for position, key in enumerate(order, start=start):
        item = by_record[key]
        item.evidence_id = f"S{position}"
        numbered.append(item)
    return numbered


__all__ = [
    "SOURCE_GENERAL_KNOWLEDGE",
    "SOURCE_LABELS",
    "STRUCTURED_LABEL",
    "EXACT_RECORD",
    "SEMANTIC",
    "STRUCTURED",
    "EvidencePackage",
    "RecordEvidence",
    "from_results",
    "split_chunk",
]
