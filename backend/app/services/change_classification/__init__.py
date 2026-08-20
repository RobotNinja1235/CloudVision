"""Local AI classification of change activities into the seven project types.

``change_request.change_type_db`` is CloudVision's own conclusion about what a
change is *about*. ServiceNow's own ``type`` column is untouched and remains a
source fact.

Everything runs against a local or private model. No public inference service
is reachable from this package: :func:`~.model.validate_endpoint_policy`
refuses anything that is not loopback, private or an approved internal host,
and it runs when the client is built rather than when the first record is
sent.

Layered so the parts that need no model can be tested without one:

``taxonomy``
    The seven categories, bound to the seeded lookup table.
``normalization``
    Canonical text plus the SHA-256 fingerprint that decides whether the model
    needs to be called at all.
``prompt``
    Instructions, taxonomy and the untrusted-content boundary.
``model``
    The one-method inference protocol, and the local-endpoint policy.
``parser``
    Strict validation of what came back.
``service`` / ``repository``
    Acceptance policy, provenance and current-value semantics.
"""

from app.services.change_classification.exceptions import (
    ChangeClassificationError,
    ClassificationResponseError,
    LocalModelError,
    LocalModelPolicyError,
    LocalModelTimeoutError,
    LocalModelUnavailableError,
)
from app.services.change_classification.model import (
    HttpLocalModel,
    LocalClassificationModel,
    validate_endpoint_policy,
)
from app.services.change_classification.service import (
    DEFAULT_MIN_CONFIDENCE,
    ChangeClassificationService,
)
from app.services.change_classification.taxonomy import ChangeType
from app.services.change_classification.types import (
    ClassificationAttempt,
    ClassificationInput,
    ClassificationOutcome,
)

__all__ = [
    "DEFAULT_MIN_CONFIDENCE",
    "ChangeClassificationError",
    "ChangeClassificationService",
    "ChangeType",
    "ClassificationAttempt",
    "ClassificationInput",
    "ClassificationOutcome",
    "ClassificationResponseError",
    "HttpLocalModel",
    "LocalClassificationModel",
    "LocalModelError",
    "LocalModelPolicyError",
    "LocalModelTimeoutError",
    "LocalModelUnavailableError",
    "validate_endpoint_policy",
]
