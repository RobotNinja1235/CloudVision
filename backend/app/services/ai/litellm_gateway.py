"""LiteLLM-compatible HTTP transport.

One client, shared by every LLM consumer. It speaks the OpenAI-shaped
``/chat/completions`` that LiteLLM proxies - and that Ollama, vLLM and
llama.cpp's server also speak - so one small client covers development and the
company deployment without a vendor SDK and without the caller knowing which
is which.

What this module is **not** allowed to decide: whether the endpoint may be
used at all. That was settled during settings validation by
:mod:`app.core.ai_policy`, against the deployment profile, the HTTPS rule and
the internal allowlist. There is no second trust policy here, no DNS lookup
used as authorisation, and no host allowlist of its own. Resolving a hostname
while making a request is ordinary networking; resolving one to *decide
whether the request is allowed* is the thing that was removed.

Errors never carry the URL or the key. An httpx exception message routinely
includes the full request URL, and a gateway URL can hold a deployment key in
its path.
"""

from __future__ import annotations

import time
from typing import Any

import httpx
from pydantic import SecretStr

from app.services.ai.exceptions import (
    LLMGatewayTimeoutError,
    LLMGatewayUnavailableError,
)
from app.services.ai.gateway_types import GatewayCompletion, LLMGatewayConfig

#: The OpenAI-compatible path LiteLLM exposes.
COMPLETIONS_PATH = "/v1/chat/completions"


class LiteLLMGateway:
    """Calls a LiteLLM-compatible chat-completions endpoint.

    ``temperature=0`` is requested: a classification is an operational
    decision that has to be reproducible, and sampling would put the same
    record in different categories on different runs.
    """

    def __init__(
        self,
        config: LLMGatewayConfig,
        model: str,
        *,
        api_key: SecretStr | None = None,
        transport: httpx.BaseTransport | None = None,
    ) -> None:
        self._model = model
        self._api_key = api_key
        self._max_output_tokens = config.max_output_tokens
        self._reasoning_effort = config.reasoning_effort
        self._client = httpx.Client(
            base_url=config.base_url.rstrip("/"),
            timeout=config.timeout_seconds,
            transport=transport,
        )

    @property
    def model_id(self) -> str:
        """The configured alias. Never a credential."""
        return self._model

    def close(self) -> None:
        self._client.close()

    def __enter__(self) -> LiteLLMGateway:
        return self

    def __exit__(self, *exc_info: object) -> None:
        self.close()

    def _headers(self) -> dict[str, str]:
        """Authorization is built here and nowhere else.

        The secret is unwrapped at the last possible moment, into a value that
        goes straight onto the wire and is never stored, logged or returned.
        """
        if self._api_key is None:
            return {}
        return {"Authorization": f"Bearer {self._api_key.get_secret_value()}"}

    def complete(self, prompt: str) -> GatewayCompletion:
        payload: dict[str, Any] = {
            "model": self._model,
            "messages": [{"role": "user", "content": prompt}],
            "temperature": 0,
            "stream": False,
        }
        # A ceiling on the answer, when one is configured. Omitted rather than
        # sent as null so a gateway that does not understand the field is
        # unaffected. See `LLMGatewayConfig.max_output_tokens` for the runaway
        # this bounds.
        if self._max_output_tokens:
            payload["max_tokens"] = self._max_output_tokens
        if self._reasoning_effort:
            payload["reasoning_effort"] = self._reasoning_effort
        started = time.perf_counter()
        try:
            response = self._client.post(COMPLETIONS_PATH, json=payload, headers=self._headers())
        except httpx.TimeoutException:
            # `from None`, not `from exc`. Suppressing the cause looks like
            # losing information, and it is - but an httpx message can contain
            # the full request URL, and `raise ... from exc` puts that message
            # into every rendered traceback. `logger.exception` renders one.
            # The exception type below is the part worth keeping, and it is
            # kept explicitly.
            raise LLMGatewayTimeoutError("the AI gateway did not answer in time") from None
        except httpx.HTTPError as exc:
            raise LLMGatewayUnavailableError(
                f"the AI gateway could not be reached ({type(exc).__name__})"
            ) from None

        latency_ms = (time.perf_counter() - started) * 1000
        if response.status_code >= 500:
            raise LLMGatewayUnavailableError(f"the AI gateway returned HTTP {response.status_code}")
        if response.status_code >= 400:
            # 401/403 land here too. The status is enough to diagnose an
            # authentication problem; echoing the body could return the key.
            raise LLMGatewayUnavailableError(
                f"the AI gateway rejected the request with HTTP {response.status_code}"
            )

        try:
            body = response.json()
            content = body["choices"][0]["message"]["content"]
        except (ValueError, KeyError, IndexError, TypeError):
            # Same reasoning: a JSON decode error quotes the document it
            # failed on, and that document is a provider response.
            raise LLMGatewayUnavailableError(
                "the AI gateway returned an unrecognised envelope"
            ) from None

        return GatewayCompletion(
            content=content if isinstance(content, str) else "",
            model_id=_reported_model(body, self._model),
            latency_ms=latency_ms,
        )


def _reported_model(body: object, configured: str) -> str:
    """What actually answered, when the provider says so.

    An alias resolves to a concrete build, and recording which one answered is
    the difference between "classified by our classifier alias" and provenance
    that survives the alias being repointed. Falls back to the configured
    alias, which is always true even when it is less specific.
    """
    if isinstance(body, dict):
        reported = body.get("model")
        if isinstance(reported, str) and reported.strip():
            return reported.strip()
    return configured


__all__ = ["COMPLETIONS_PATH", "LiteLLMGateway"]
