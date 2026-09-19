"""Small builders shared by the assistant unit tests.

Kept here rather than in ``conftest`` because these are constructors, not
fixtures: a test that wants two packages should be able to say so, and a fixture
that can only be requested once would force the same shape on every case.
"""

from __future__ import annotations

from collections.abc import Sequence

from app.services.assistant.evidence import EvidencePackage, RecordEvidence
from app.services.assistant.structured_queries import StructuredFact


def package_of(
    *facts: StructuredFact, records: Sequence[RecordEvidence] | None = None
) -> EvidencePackage:
    """An evidence package holding exactly what the caller names."""
    return EvidencePackage(records=list(records or []), facts=list(facts))
