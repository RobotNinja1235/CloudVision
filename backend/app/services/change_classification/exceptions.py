"""Classification errors.

The transport errors were named ``LocalModel*`` when the classifier owned
a private endpoint of its own. It now reaches a model through the shared
deployment-profile gateway, which may be an approved internal service, so
"local" stopped being true and the names say what they mean instead.

Split by whether a retry could plausibly succeed. A timeout is worth trying
again; a response that named a category outside the taxonomy will say the same
thing next time, and retrying it immediately just burns the local model.
"""

from __future__ import annotations


class ChangeClassificationError(RuntimeError):
    """Base class for every classification failure."""


class ClassificationModelError(ChangeClassificationError):
    """Transport-shaped failure: the model could not be reached or answered.

    Bounded retries apply. These never touch the accepted classification, so
    a model outage leaves the previous label exactly where it was.
    """


class ClassificationModelUnavailableError(ClassificationModelError):
    """The gateway refused, errored, or answered in an unusable envelope."""


class ClassificationModelTimeoutError(ClassificationModelError):
    """The model accepted the request but did not answer in time."""


class ClassificationResponseError(ChangeClassificationError):
    """The model answered, but not in the required shape.

    Semantic, not transport: an immediate retry would produce the same
    malformed answer, so it is recorded and left for a later attempt.
    """


__all__ = [
    "ChangeClassificationError",
    "ClassificationModelError",
    "ClassificationModelTimeoutError",
    "ClassificationModelUnavailableError",
    "ClassificationResponseError",
]
