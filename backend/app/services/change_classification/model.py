"""The classifier's model boundary.

A thin domain adapter, and deliberately nothing more. It turns the shared
:class:`~app.services.ai.gateway_types.LLMGateway` into the shape the
classification service expects, so the service knows nothing about LiteLLM,
OpenAI, HTTP status codes, or which deployment profile it is running under.

**What used to live here and no longer does.** Phase 07 shipped its own
endpoint trust policy: it resolved hostnames and accepted an endpoint because
the answer happened to be an RFC1918 address. That is a DNS-rebinding hole,
and it made authorisation depend on where the process was running rather than
on what had been approved. It was also a second deployment policy competing
with the first.

The one policy now lives in :mod:`app.core.ai_policy` and runs during settings
validation - profile, HTTPS requirement, internal allowlist,
external-development opt-in and data policy, all decided at start-up before
any record exists to send. By the time a gateway reaches this module the
question has been answered.

Resolving a hostname while making a request is ordinary networking. Resolving
one to decide whether the request is *allowed* is what was removed.
"""

from __future__ import annotations

from typing import Protocol

from app.services.ai.exceptions import (
    LLMGatewayTimeoutError,
    LLMGatewayUnavailableError,
)
from app.services.ai.gateway_types import LLMGateway
from app.services.change_classification.exceptions import (
    ClassificationModelTimeoutError,
    ClassificationModelUnavailableError,
)
from app.services.change_classification.types import RawClassificationResponse


class ClassificationModel(Protocol):
    """Anything that can turn a prompt into a raw response."""

    def classify(self, prompt: str) -> RawClassificationResponse:
        """Return the model's raw text.

        Raises :class:`ClassificationModelUnavailableError` or
        :class:`ClassificationModelTimeoutError` for transport failures. Must
        not raise for a merely unusable answer - validating the content is the
        parser's job, and conflating the two would hide a broken endpoint
        behind a "bad response" count.
        """
        ...


class GatewayBackedClassificationModel:
    """Adapts the shared LLM gateway to the classifier's model protocol.

    The adapter exists so the classification service keeps one narrow
    dependency it can be tested against with a fake, while the transport stays
    shared with every other LLM consumer. It translates gateway failures into
    classification-domain failures and does nothing else - no retry, no
    fallback, no prompt shaping. Those belong to the layers that own them.
    """

    def __init__(self, gateway: LLMGateway) -> None:
        self._gateway = gateway

    @property
    def model_id(self) -> str:
        """Identifier recorded as provenance. Never a credential."""
        return self._gateway.model_id

    def classify(self, prompt: str) -> RawClassificationResponse:
        try:
            completion = self._gateway.complete(prompt)
        except LLMGatewayTimeoutError as exc:
            raise ClassificationModelTimeoutError(str(exc)) from exc
        except LLMGatewayUnavailableError as exc:
            # The gateway's message is already shape-only: it never contains
            # the URL, the key, or a provider response body.
            raise ClassificationModelUnavailableError(str(exc)) from exc

        return RawClassificationResponse(
            content=completion.content,
            # The provider's reported model when it gives one, so provenance
            # records what actually answered rather than the alias that was
            # asked for.
            model_id=completion.model_id,
            latency_ms=completion.latency_ms,
        )


__all__ = [
    "ClassificationModel",
    "GatewayBackedClassificationModel",
]
