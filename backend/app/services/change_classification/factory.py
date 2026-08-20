"""Building the classification service from configuration.

One place decides whether local AI is active, so the sync process, the
scheduler and the backfill command cannot disagree about it. Returning
``None`` when it is disabled is deliberate: the callers then have nothing to
call, rather than a service that quietly fails on every record.
"""

from __future__ import annotations

from app.core.config import Settings
from app.core.logging import get_logger
from app.services.change_classification.exceptions import LocalModelPolicyError
from app.services.change_classification.model import HttpLocalModel
from app.services.change_classification.service import ChangeClassificationService
from app.services.change_classification.taxonomy import verify_taxonomy_matches_lookup

logger = get_logger(__name__)


def build_local_model(settings: Settings) -> HttpLocalModel | None:
    """Construct the configured local model client, or None if disabled.

    The endpoint policy is checked here, at construction, so an accidentally
    public URL fails before a single change description is sent anywhere.
    """
    if not settings.local_ai_enabled:
        return None
    if not settings.local_ai_base_url or not settings.local_ai_model:
        # Unreachable through Settings validation; kept so a directly
        # constructed Settings cannot produce a half-configured client.
        return None

    return HttpLocalModel(
        settings.local_ai_base_url,
        settings.local_ai_model,
        timeout_seconds=settings.local_ai_timeout_seconds,
        allowed_hosts=settings.local_ai_allowed_host_list,
    )


def build_classification_service(
    settings: Settings,
) -> ChangeClassificationService | None:
    """The classification service, or None when local AI is switched off.

    A policy violation is not swallowed: an endpoint pointing at a public
    inference service is a configuration error worth stopping for, not a
    reason to silently carry on unclassified.
    """
    verify_taxonomy_matches_lookup()

    model = build_local_model(settings)
    if model is None:
        logger.info(
            "change_classification_disabled",
            extra={"component": "change_classification", "reason": "local_ai_disabled"},
        )
        return None

    logger.info(
        "change_classification_enabled",
        extra={
            "component": "change_classification",
            # The model identifier is provenance. The URL is not logged: a
            # future internal endpoint may carry a token in it.
            "model_id": model.model_id,
            "min_confidence": str(settings.change_classification_min_confidence),
        },
    )
    return ChangeClassificationService(
        model, min_confidence=settings.change_classification_min_confidence
    )


__all__ = [
    "LocalModelPolicyError",
    "build_classification_service",
    "build_local_model",
]
