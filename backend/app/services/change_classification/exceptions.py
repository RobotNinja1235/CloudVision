"""Classification errors.

Split by whether a retry could plausibly succeed. A timeout is worth trying
again; a response that named a category outside the taxonomy will say the same
thing next time, and retrying it immediately just burns the local model.
"""

from __future__ import annotations


class ChangeClassificationError(RuntimeError):
    """Base class for every classification failure."""


class LocalModelError(ChangeClassificationError):
    """Transport-shaped failure: the model could not be reached or answered.

    Bounded retries apply. These never touch the accepted classification, so
    a model outage leaves the previous label exactly where it was.
    """


class LocalModelUnavailableError(LocalModelError):
    """The endpoint refused the connection, or is not configured."""


class LocalModelTimeoutError(LocalModelError):
    """The model accepted the request but did not answer in time."""


class ClassificationResponseError(ChangeClassificationError):
    """The model answered, but not in the required shape.

    Semantic, not transport: an immediate retry would produce the same
    malformed answer, so it is recorded and left for a later attempt.
    """


class LocalModelPolicyError(ChangeClassificationError):
    """The configured endpoint is not an approved local/private address.

    Raised at configuration time rather than request time. CloudVision must
    remain operable in a closed network, and a public inference URL would
    both break that and send customer change descriptions off-site.
    """


__all__ = [
    "ChangeClassificationError",
    "ClassificationResponseError",
    "LocalModelError",
    "LocalModelPolicyError",
    "LocalModelTimeoutError",
    "LocalModelUnavailableError",
]
