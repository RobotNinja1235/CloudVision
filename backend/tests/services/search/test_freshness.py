"""The freshness rule, as a pure function.

This is the decision the phase exists to get right, so it is proved without a
database, an embedding backend or a generation. Every case below maps to a
scenario an operator will actually hit.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from types import SimpleNamespace

import pytest

from app.services.search.documents import SearchableDocument
from app.services.search.freshness import IndexAction, decide

NOW = datetime(2026, 8, 1, 12, 0, tzinfo=UTC)
LATER = NOW + timedelta(hours=1)
VERSION = "search-change-v1"


def document(
    text: str = "Title: x", *, source_version: datetime | None = NOW
) -> SearchableDocument:
    return SearchableDocument(
        source_kind="servicenow",
        source_table="change_request",
        source_identity="a" * 32,
        source_reference="CHG0031234",
        source_version=source_version,
        document_version=VERSION,
        text=text,
    )


def stored(
    document_hash: str,
    *,
    status: str = "current",
    source_version: datetime | None = NOW,
    document_version: str = VERSION,
) -> SimpleNamespace:
    return SimpleNamespace(
        id=1,
        status=status,
        document_hash=document_hash,
        document_version=document_version,
        source_version=source_version,
    )


class TestNothingIndexedYet:
    def test_a_record_with_no_representation_is_indexed(self) -> None:
        assert decide(document(), None).action is IndexAction.INDEX

    def test_an_old_record_nobody_ever_indexed_is_indexed(self) -> None:
        """Creation date is provenance, never index state.

        A record created two years before search existed has an ancient
        `sys_created_on` and no index row. Anything that filtered on recency
        would skip it forever.
        """
        ancient = document(source_version=datetime(2024, 1, 1, tzinfo=UTC))
        assert decide(ancient, None).action is IndexAction.INDEX


class TestUnchangedRecords:
    def test_an_identical_record_at_the_same_version_is_skipped(self) -> None:
        current = document()
        assert decide(current, stored(current.document_hash)).action is IndexAction.SKIP

    def test_a_non_semantic_update_records_the_version_without_embedding(self) -> None:
        """The invariant that keeps the 30-minute cycle affordable.

        `sys_updated_on` moved; the searchable text did not. Recording the new
        version is what stops this record being rebuilt and compared on every
        cycle from now until the deployment ends.
        """
        current = document(source_version=LATER)
        decision = decide(current, stored(current.document_hash, source_version=NOW))
        assert decision.action is IndexAction.TOUCH

    def test_a_source_version_going_backwards_is_not_work(self) -> None:
        """Phase 05 refuses to write a stale version; nothing to chase here."""
        current = document(source_version=NOW)
        decision = decide(current, stored(current.document_hash, source_version=LATER))
        assert decision.action is IndexAction.SKIP


class TestChangedRecords:
    def test_a_searchable_change_replaces_the_representation(self) -> None:
        assert decide(document("Title: new"), stored("old-hash")).action is IndexAction.REPLACE

    def test_a_document_version_bump_is_caught_by_the_hash(self) -> None:
        """New builder semantics re-index that table, incrementally.

        The version is inside the hash, so a record whose `sys_updated_on`
        never moves still gets rebuilt when the builder changes - without a
        full generation rebuild.
        """
        current = document()
        old = stored("hash-under-old-semantics", document_version="search-change-v0")
        assert decide(current, old).action is IndexAction.REPLACE

    def test_the_hash_is_consulted_before_the_source_version(self) -> None:
        """Order matters, and the wrong order hides the previous case.

        Here the hash differs but the source version has not advanced. A rule
        that checked the timestamp first would call this unchanged and leave
        the record on stale semantics indefinitely.
        """
        decision = decide(
            document("Title: new", source_version=NOW), stored("old", source_version=NOW)
        )
        assert decision.action is IndexAction.REPLACE


class TestUnfinishedWork:
    @pytest.mark.parametrize("status", ["pending", "failed"])
    def test_an_unpublished_representation_is_retried(self, status: str) -> None:
        """A failed embedding must stay visible and retryable.

        Note the hash matches: even so, there is nothing retrievable behind
        the row, so "unchanged" would be a lie that permanently skips it.
        """
        current = document()
        decision = decide(current, stored(current.document_hash, status=status))
        assert decision.action is IndexAction.INDEX
        assert decision.reason == "previous_attempt_incomplete"

    def test_a_retired_representation_is_rebuilt_if_it_becomes_eligible_again(self) -> None:
        current = document()
        decision = decide(current, stored(current.document_hash, status="stale"))
        assert decision.action is IndexAction.INDEX
        assert decision.reason == "representation_stale"


class TestNoGlobalWatermark:
    def test_the_rule_reads_nothing_but_this_record(self) -> None:
        """No global 'last indexed at' exists, and none could be smuggled in.

        `decide` takes one document and one stored row. There is no third
        argument a watermark could arrive through, which is the structural
        version of the rule rather than a promise about it.
        """
        import inspect

        parameters = list(inspect.signature(decide).parameters)
        assert parameters == ["document", "existing"]
