"""The LLM gateway contract.

Declared here so later phases share one boundary instead of each growing
their own model client. Phase 07's amendment adapts the classifier onto it;
Phase 11 uses it for the Hebrew assistant.

**Nothing here performs inference.** There is no HTTP client, no request, no
retry and no model listing - only the shape of the call and the configuration
that describes where it would go. A protocol with no implementation is the
point: it lets configuration and policy be finished, tested and reviewed
before a single change description is sent anywhere.

The transport is LiteLLM-compatible, meaning an OpenAI-shaped
``/chat/completions``. That is a wire format, not a vendor commitment: no
business logic may branch on a provider, a model alias, or a URL.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Protocol, runtime_checkable


@dataclass(frozen=True)
class LLMGatewayConfig:
    """Validated description of a gateway. Carries no secret.

    The API key stays in :class:`~app.core.config.Settings` as a
    ``SecretStr`` and is read at call time by whoever builds the client, so a
    config object cannot leak one by being logged, repr'd or serialised into
    an error.
    """

    gateway_type: str
    base_url: str
    #: Role-specific aliases. Optional until their owning phase needs them,
    #: and validated against the real gateway only in Phase 25.
    classifier_model: str | None = None
    assistant_model: str | None = None
    timeout_seconds: float = 60.0


@runtime_checkable
class LLMGateway(Protocol):
    """What every later phase may assume a gateway can do.

    Deliberately minimal, and deliberately uninvoked in this amendment.
    """

    @property
    def model_id(self) -> str:
        """Identifier recorded as provenance. Never a credential."""
        ...


__all__ = ["LLMGateway", "LLMGatewayConfig"]
