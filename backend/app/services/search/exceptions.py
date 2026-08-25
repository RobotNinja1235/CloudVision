"""Search index errors.

None of these carries source text, a vector, or a provider body. An indexing
error is read in a log and a status report, and the source text is customer
operational content.
"""

from __future__ import annotations


class SearchIndexError(RuntimeError):
    """Base class for every search/index failure."""


class EmbeddingBackendError(SearchIndexError):
    """The embedding backend could not be reached, or answered unusably."""


class EmbeddingContractError(SearchIndexError):
    """The backend answered, but not in a shape that may be persisted.

    Separate from a transport failure on purpose. A wrong count, a mixed
    dimension, or a model that does not match the generation is not an outage
    - it is an answer that must never become retrievable, and the two need
    different operator responses.
    """


class GenerationStateError(SearchIndexError):
    """A generation was asked to do something its lifecycle forbids.

    Activating one that is still building, completing one whose boundary is
    not covered, or running two rebuilds at once.
    """


class ActivationBusyError(SearchIndexError):
    """Another cutover holds the activation lock.

    Not a failure of the generation itself. A build that loses this race is
    still complete and still a perfectly good rollback candidate; it simply did
    not become the active one, and an operator can promote it explicitly.
    """


class CutoverUnavailableError(SearchIndexError):
    """No cutover coordinator is available, so nothing may be activated.

    Raised rather than quietly proceeding without the barriers. An
    activation that skipped them would look identical to one that took
    them, right up until the day an authoritative commit landed in the
    window - which is the failure the barriers exist to remove.
    """


class IncompatibleGenerationError(SearchIndexError):
    """The configured backend does not match the active generation.

    Retrieval refuses rather than comparing across spaces: a similarity score
    computed between two embedding models is a plausible number that means
    nothing.
    """


class NoActiveGenerationError(SearchIndexError):
    """Nothing is indexed yet, or every generation was superseded.

    Not a corruption: a fresh deployment has no index until the first build,
    and the rest of CloudVision works throughout.
    """


class DocumentBuildError(SearchIndexError):
    """A source row could not be turned into a searchable document."""


__all__ = [
    "ActivationBusyError",
    "DocumentBuildError",
    "EmbeddingBackendError",
    "EmbeddingContractError",
    "GenerationStateError",
    "IncompatibleGenerationError",
    "NoActiveGenerationError",
    "SearchIndexError",
]
