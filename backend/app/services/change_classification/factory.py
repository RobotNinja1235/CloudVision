"""Building the classification service from configuration.

One place decides whether classification is active, so the sync process, the
scheduler and the backfill command cannot disagree about it. Returning
``None`` when it is not is deliberate: the callers then have nothing to call,
rather than a service that quietly fails on every record.

Nothing here decides whether the endpoint is *permitted*. That was settled
during settings validation by :mod:`app.core.ai_policy`, against the
deployment profile and the internal allowlist. If a `Settings` exists and
names a gateway with a classifier model, the classifier may use it.
"""

from __future__ import annotations

import httpx

from app.core.config import Settings
from app.core.logging import get_logger
from app.db.session import get_session_factory
from app.services.ai.factory import build_classifier_gateway
from app.services.change_classification.model import (
    ClassificationModel,
    GatewayBackedClassificationModel,
)
from app.services.change_classification.service import ChangeClassificationService
from app.services.change_classification.taxonomy import verify_taxonomy_matches_lookup
from app.services.classification_memory import ClassificationMemory

logger = get_logger(__name__)


def build_classification_model(
    settings: Settings, *, transport: httpx.BaseTransport | None = None
) -> ClassificationModel | None:
    """The configured classifier model, or None when none is available.

    ``None`` covers both "no gateway configured" and "no classifier alias
    configured". Neither is a failure: CloudVision must be fully operable with
    no model at all, because classification is enrichment and never a
    prerequisite for the ServiceNow mirror being correct and current.
    """
    gateway = build_classifier_gateway(settings, transport=transport)
    if gateway is None:
        return None
    return GatewayBackedClassificationModel(gateway)


def build_classification_service(
    settings: Settings, *, transport: httpx.BaseTransport | None = None
) -> ChangeClassificationService | None:
    """The classification service, or None when none is configured.

    ``None`` means exactly one thing now: no gateway endpoint, or no classifier
    model alias. Both are ordinary states - CloudVision's ingestion,
    synchronisation and dashboards never need a model.

    Until Phase 15.1 this also refused on a *content* rule: a development
    deployment declaring `synthetic_only` could not classify unless it also
    declared its data invented and pointed at loopback. That blocked a
    correctly configured runtime over what the records contained, and it
    applied to the classifier alone - the assistant and the embedding backend
    were sending the same text to the same service throughout. Which content
    may go where is a deployment decision, made when the endpoint is chosen.
    """
    verify_taxonomy_matches_lookup()

    model = build_classification_model(settings, transport=transport)
    if model is None:
        logger.info(
            "change_classification_disabled",
            extra={
                "component": "change_classification",
                "reason": "no_classifier_gateway_configured",
            },
        )
        return None

    logger.info(
        "change_classification_enabled",
        extra={
            "component": "change_classification",
            # The model alias is provenance. The URL is not logged: a gateway
            # URL can carry a deployment key in its path.
            "model_id": model.model_id,
            "gateway_type": settings.ai_llm_gateway_type,
            "deployment_profile": settings.deployment_profile.value,
            "min_confidence": str(settings.change_classification_min_confidence),
        },
    )
    return ChangeClassificationService(
        model,
        min_confidence=settings.change_classification_min_confidence,
        memory=ClassificationMemory(get_session_factory()),
    )


__all__ = [
    "build_classification_model",
    "build_classification_service",
]
