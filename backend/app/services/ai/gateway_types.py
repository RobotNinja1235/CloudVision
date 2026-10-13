"""The LLM gateway contract.

One boundary shared by every phase that talks to a model, so each does not
grow its own client. Phase 07's amendment classifies through it; Phase 11 will
generate assistant answers through it.

The transport is LiteLLM-compatible, meaning an OpenAI-shaped
``/chat/completions``. That is a **wire format, not a vendor commitment**: no
business logic may branch on a provider, a model alias, or a URL. A caller
sends text and receives text, and everything about *where* that happened was
settled by configuration and the deployment policy before the gateway was
constructed.
"""

from __future__ import annotations

from dataclasses import dataclass, field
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
    #: `repr=False` for the same reason `Settings` hides it: the path can
    #: carry a deployment key. A dataclass renders every field by default, so
    #: copying the URL in here would have undone the protection one layer up
    #: the moment anything logged or raised with this object in it.
    base_url: str = field(repr=False)
    #: Role-specific aliases. Optional until their owning phase needs them,
    #: and validated against the real gateway only in Phase 25.
    classifier_model: str | None = None
    assistant_model: str | None = None
    timeout_seconds: float = 60.0
    #: Upper bound on tokens the model may generate for one answer.
    #:
    #: **This exists because an unbounded request can never fail fast.** A
    #: request with no cap ran for the whole 120-second timeout and returned a
    #: degraded answer: the server's context was 4096 tokens, generation crossed
    #: it, and llama.cpp's context shift then discarded everything but the first
    #: four tokens - the instructions and the question among them - so the model
    #: had nothing left telling it to stop and produced 15,675 tokens before the
    #: client gave up. Measured, in `server.log`, with the prompt at 1,325
    #: tokens: the runaway was not a large prompt or a slow GPU (134 tok/s), it
    #: was the absence of a ceiling.
    #:
    #: A cap does not change what the model is or what it knows. It changes the
    #: failure mode from "two minutes, then no grounded answer at all" to "an
    #: answer, truncated at worst".
    max_output_tokens: int | None = None
    #: How much a reasoning model may think before it answers ("none" to switch thinking off).
    #:
    #: **This exists because thinking is paid for out of the same output budget as the
    #: answer.** A reasoning model asked to choose three numbers spent 700 tokens thinking
    #: about it on the development server - and on a harder question it spends the whole
    #: ceiling thinking and returns an empty answer. For the assistant's tasks (choosing
    #: sentences, phrasing a record) thinking buys nothing a prompt does not. ``None`` sends
    #: no such field, which is what a gateway that does not know it needs.
    reasoning_effort: str | None = None

    def sanitised_endpoint(self) -> str:
        """Scheme and host only - the supported way to show where this points."""
        from app.core.ai_policy import sanitise_endpoint

        return sanitise_endpoint(self.base_url) or ""


@dataclass(frozen=True)
class GatewayCompletion:
    """One answer, plus the provenance worth recording about it."""

    #: The model's raw text. Untrusted: validating it is the caller's job.
    content: str
    #: What actually answered. The provider's reported model when it gives
    #: one - an alias can resolve to several concrete builds, and provenance
    #: should record which - and the configured alias otherwise. Never a
    #: credential.
    model_id: str
    latency_ms: float


@runtime_checkable
class LLMGateway(Protocol):
    """What every phase may assume a gateway can do."""

    @property
    def model_id(self) -> str:
        """Identifier recorded as provenance. Never a credential."""
        ...

    def complete(self, prompt: str) -> GatewayCompletion:
        """Send one prompt, return one answer.

        Raises :class:`~app.services.ai.exceptions.LLMGatewayTimeoutError` or
        :class:`~app.services.ai.exceptions.LLMGatewayUnavailableError` for
        transport failures. It must **not** raise for a merely unusable
        answer - that is the caller's parser's decision, and conflating the
        two hides a broken endpoint behind a "bad response" count.
        """
        ...


__all__ = ["GatewayCompletion", "LLMGateway", "LLMGatewayConfig"]
