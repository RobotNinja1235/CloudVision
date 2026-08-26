"""Building a gateway from validated configuration.

The endpoint reached this point only by passing
:mod:`app.core.ai_policy` during settings validation - profile, HTTPS rule,
internal allowlist, external-development opt-in and data policy all decided
there, at start-up, before any record existed to send. Nothing here
re-litigates that. If a `Settings` exists and names a gateway, that gateway is
approved.

So this module answers a much smaller question: *is one configured, and which
model does this caller want?*
"""

from __future__ import annotations

import httpx

from app.core.config import Settings
from app.core.logging import get_logger
from app.services.ai.gateway_types import LLMGatewayConfig
from app.services.ai.litellm_gateway import LiteLLMGateway

logger = get_logger(__name__)


def gateway_config(settings: Settings) -> LLMGatewayConfig | None:
    """The validated gateway description, or None when none is configured.

    ``None`` is an ordinary state, not a failure: CloudVision's ingestion,
    synchronisation and dashboards never need a model.
    """
    if not settings.ai_llm_base_url:
        return None
    return LLMGatewayConfig(
        gateway_type=settings.ai_llm_gateway_type,
        base_url=settings.ai_llm_base_url,
        classifier_model=settings.ai_classifier_model,
        assistant_model=settings.ai_assistant_model,
        timeout_seconds=settings.ai_llm_timeout_seconds,
    )


def build_classifier_gateway(
    settings: Settings, *, transport: httpx.BaseTransport | None = None
) -> LiteLLMGateway | None:
    """The gateway the change classifier should use, or None if unavailable.

    Returns ``None`` rather than raising when nothing is configured, so the
    caller has nothing to call instead of a client that fails on every record.
    """
    config = gateway_config(settings)
    if config is None or not config.classifier_model:
        return None
    return LiteLLMGateway(
        config,
        config.classifier_model,
        api_key=settings.ai_llm_api_key,
        transport=transport,
    )


def build_assistant_gateway(
    settings: Settings, *, transport: httpx.BaseTransport | None = None
) -> LiteLLMGateway | None:
    """The gateway the Hebrew assistant should use, or None if unavailable.

    Symmetric with the classifier's, and separate for the same reason the
    config carries two aliases: the two roles are different models in the
    intended company deployment, and one being configured says nothing about
    the other.
    """
    config = gateway_config(settings)
    if config is None or not config.assistant_model:
        return None
    return LiteLLMGateway(
        config,
        config.assistant_model,
        api_key=settings.ai_llm_api_key,
        transport=transport,
    )


__all__ = ["build_assistant_gateway", "build_classifier_gateway", "gateway_config"]
