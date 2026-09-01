"""AI classification of change activities into the seven project types.

``change_request.db_change_type`` is CloudVision's own conclusion about what a
change is *about*. ServiceNow's own ``type`` column is untouched and remains a
source fact.

Where the model runs is not this package's decision. The deployment profile,
the HTTPS requirement and the internal allowlist are validated once at
start-up by :mod:`app.core.ai_policy`, and the classifier reaches whatever was
approved through the shared LLM gateway. This package used to carry an
endpoint policy of its own that resolved hostnames and trusted private
answers; one policy, checked before any record exists to send, replaced it.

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
    ClassificationModelError,
    ClassificationModelTimeoutError,
    ClassificationModelUnavailableError,
    ClassificationResponseError,
)
from app.services.change_classification.model import (
    ClassificationModel,
    GatewayBackedClassificationModel,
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
    "ClassificationModel",
    "ClassificationModelError",
    "ClassificationModelTimeoutError",
    "ClassificationModelUnavailableError",
    "ClassificationOutcome",
    "ClassificationResponseError",
    "GatewayBackedClassificationModel",
]
