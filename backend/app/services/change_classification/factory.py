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
from app.services.ai.factory import build_classifier_gateway
from app.services.change_classification.model import (
    ClassificationModel,
    GatewayBackedClassificationModel,
)
from app.services.change_classification.service import ChangeClassificationService
from app.services.change_classification.taxonomy import verify_taxonomy_matches_lookup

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
    settings: Settings,
    *,
    synthetic_data_only: bool = False,
    transport: httpx.BaseTransport | None = None,
) -> ChangeClassificationService | None:
    """The classification service, or None when it may not run.

    ``synthetic_data_only`` is the caller's statement about what it will send.
    It defaults to ``False``, meaning *real operational content*, because that
    is what the synchronisation path and the backfill both handle - and a
    default that assumes the safe case would be the wrong way round.

    A caller that will only ever send invented records - a smoke test against
    a development gateway - passes ``True`` and skips the permission check.
    Nothing in the runtime does; it exists so a deliberate test does not need
    to weaken configuration to run.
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

    if not synthetic_data_only and not settings.ai_classifier_may_send_content:
        # An approved endpoint is not the same as permission to send this
        # content to it. A development gateway declared `synthetic_only` is
        # correctly configured *and* must never receive a real change
        # description. Refusing here rather than at the request keeps the two
        # questions - where may we send, and what may we send - separate, and
        # answered by the one place that owns each.
        #
        # Asked of the *classifier's* endpoint rather than a shared one: the
        # two roles may point at different services, and the synthetic
        # development exception is loopback-only, so answering about another
        # endpoint would answer the wrong question.
        logger.warning(
            "change_classification_disabled",
            extra={
                "component": "change_classification",
                "reason": "data_policy_forbids_operational_content",
                "deployment_profile": settings.deployment_profile.value,
                "ai_data_policy": settings.ai_data_policy.value,
                # The declaration's state, because "nobody declared the data
                # synthetic" and "declared, but the endpoint is not loopback"
                # are different problems with different remedies.
                "development_data_declared_synthetic": settings.ai_development_data_is_synthetic,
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
            # Which rule permitted the content. Reading this after a demo, an
            # operator should be able to tell that it ran under the synthetic
            # declaration rather than under a company approval.
            "content_permitted_by": (
                "company_internal_allowed"
                if settings.ai_may_send_company_data
                else "synthetic_development_loopback"
            ),
        },
    )
    return ChangeClassificationService(
        model, min_confidence=settings.change_classification_min_confidence
    )


__all__ = [
    "build_classification_model",
    "build_classification_service",
]
