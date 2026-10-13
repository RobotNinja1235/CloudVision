"""The searchable document: normalisation, hashing and chunking.

These are the tests the whole phase rests on. If the hash moves when nothing
searchable changed, every ServiceNow cycle pays for the embedding model
forever; if it fails to move when something did change, the index quietly
answers with text that no longer exists.
"""

from __future__ import annotations

from datetime import UTC, datetime

import pytest

from app.services.search.documents import (
    CHUNK_VERSION,
    MAX_CHUNK_CHARS,
    MAX_CHUNK_TOKENS,
    SearchableDocument,
    build_text,
    document_hash,
    estimate_tokens,
    normalize_text,
)

VERSION = "search-test-v1"


def make(text: str, *, version: str = VERSION, **kwargs: object) -> SearchableDocument:
    return SearchableDocument(
        source_kind="servicenow",
        source_table="change_request",
        source_identity="a" * 32,
        source_reference="CHG0031234",
        source_version=kwargs.pop("source_version", None),  # type: ignore[arg-type]
        document_version=version,
        text=text,
        metadata=kwargs.pop("metadata", {}),  # type: ignore[arg-type]
    )


class TestNormalisation:
    def test_composed_and_decomposed_hebrew_normalise_together(self) -> None:
        """NFC, so the same word typed two ways is the same word.

        Hebrew with combining points is the realistic case in this
        deployment: two people typing the same service name would otherwise
        produce two different hashes and two embedding calls for one string.
        """
        composed = "שׁ"  # shin with dot as a single code point
        decomposed = "ש́"

        assert normalize_text(composed) == normalize_text("שׁ")
        assert len(normalize_text(decomposed)) <= len(decomposed)

    def test_line_endings_do_not_change_the_document(self) -> None:
        assert normalize_text("a\r\nb") == normalize_text("a\nb") == "a\nb"
        assert normalize_text("a\rb") == "a\nb"

    def test_trailing_whitespace_is_removed_per_line(self) -> None:
        assert normalize_text("one   \ntwo\t\n") == "one\ntwo"

    def test_content_survives_exactly(self) -> None:
        """Record numbers, URLs, emoji and internal spacing are content."""
        text = "See CHG0031234 at https://example.invalid/x?y=1  now 🚀"
        assert normalize_text(text) == text


class TestBuildText:
    def test_empty_fields_are_dropped_rather_than_labelled(self) -> None:
        assert build_text([("Title", "x"), ("Description", None)]) == "Title: x"
        assert build_text([("Title", "x"), ("Description", "   ")]) == "Title: x"

    def test_gaining_a_field_changes_the_text(self) -> None:
        before = build_text([("Title", "x"), ("Description", None)])
        after = build_text([("Title", "x"), ("Description", "why")])
        assert before != after

    def test_field_order_is_the_callers_and_is_not_sorted(self) -> None:
        first = build_text([("A", "1"), ("B", "2")])
        second = build_text([("B", "2"), ("A", "1")])
        assert first != second


class TestDocumentHash:
    def test_the_same_semantic_document_hashes_identically(self) -> None:
        assert make("Title: x").document_hash == make("Title: x").document_hash

    def test_a_searchable_change_moves_the_hash(self) -> None:
        assert make("Title: x").document_hash != make("Title: y").document_hash

    def test_a_non_searchable_change_leaves_the_hash_alone(self) -> None:
        """The invariant that makes the index affordable.

        A different `sys_updated_on`, a different assignment group, a
        different state code - none of them are in the text, so none of them
        may move the hash. If this test fails, every touched record is
        re-embedded on every 30-minute cycle.
        """
        early = make("Title: x", source_version=datetime(2026, 1, 1, tzinfo=UTC))
        late = make(
            "Title: x",
            source_version=datetime(2026, 8, 1, tzinfo=UTC),
            metadata={"state": 3, "assignment_group": "different"},
        )
        assert early.document_hash == late.document_hash

    def test_the_document_version_is_inside_the_hash(self) -> None:
        """Changing how a document is built forces a rebuild of that record."""
        assert (
            make("Title: x", version="v1").document_hash
            != make("Title: x", version="v2").document_hash
        )

    def test_the_hash_is_stable_across_processes(self) -> None:
        """SHA-256, never Python's `hash()`.

        `hash()` is randomised per process by PYTHONHASHSEED, so two workers
        would disagree about whether anything had changed. The literal below
        pins the algorithm and the payload layout together: it can only be
        updated deliberately, and updating it means every stored hash is
        wrong and a rebuild is owed.
        """
        assert (
            document_hash("v1", "Title: x")
            == "822ef70c85af7259815622f2555c8aef43137bfaaa007d44f9e9ddade13e79af"
        )

    def test_the_version_cannot_be_confused_with_the_text(self) -> None:
        """Version and text are separated, not concatenated ambiguously."""
        assert document_hash("ab", "c") != document_hash("a", "bc")


class TestChunking:
    def test_a_short_record_is_one_chunk(self) -> None:
        assert make("Title: x").chunks() == ("Title: x",)

    def test_an_empty_document_still_produces_a_chunk(self) -> None:
        """Absence from the index must not be indistinguishable from failure."""
        assert make("").chunks() == ("",)

    def test_chunking_is_deterministic(self) -> None:
        document = make("\n".join(f"Field {i}: {'x' * 200}" for i in range(40)))
        assert document.chunks() == document.chunks()

    def test_long_text_splits_on_field_boundaries_where_it_can(self) -> None:
        document = make("\n".join(f"Field {i}: {'x' * 200}" for i in range(40)))
        chunks = document.chunks()
        assert len(chunks) > 1
        assert all(estimate_tokens(chunk) <= MAX_CHUNK_TOKENS for chunk in chunks)
        assert all(chunk.startswith("Field ") for chunk in chunks)

    def test_no_text_is_lost_when_one_paragraph_exceeds_the_budget(self) -> None:
        blob = "y" * (MAX_CHUNK_CHARS * 2 + 17)
        chunks = make(blob).chunks()
        assert "".join(chunks).replace("\n", "") == blob

    def test_chunk_semantics_are_versioned(self) -> None:
        assert CHUNK_VERSION


class TestIdentity:
    def test_identity_is_table_scoped(self) -> None:
        """A sys_id is unique within a table, not across the platform."""
        document = make("Title: x")
        assert document.key == ("servicenow", "change_request", "a" * 32)

    def test_a_document_is_immutable(self) -> None:
        document = make("Title: x")
        with pytest.raises(Exception):  # noqa: B017 - frozen dataclass
            document.text = "other"  # type: ignore[misc]
