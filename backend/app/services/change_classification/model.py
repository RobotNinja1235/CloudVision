"""The local inference boundary.

Business code depends on :class:`LocalClassificationModel`, a protocol with
one method. It does not know whether inference comes from a local process, an
approved on-prem HTTP server, or a deterministic test fake - which is what
lets the whole test suite run with zero network calls and no model download.

**No public inference service.** CloudVision must keep working in a closed
network, and a change description is customer data that may not leave the
premises. :func:`validate_endpoint_policy` refuses anything that is not
loopback, a private RFC1918/unique-local address, or an explicitly allowed
internal hostname - and it runs at construction time, so a misconfiguration
fails at start-up rather than after the first record has been sent somewhere
it should not have gone.
"""

from __future__ import annotations

import ipaddress
import socket
import time
from typing import Any, Protocol
from urllib.parse import urlparse

import httpx

from app.services.change_classification.exceptions import (
    LocalModelPolicyError,
    LocalModelTimeoutError,
    LocalModelUnavailableError,
)
from app.services.change_classification.types import RawClassificationResponse

#: Hostnames always treated as local.
LOOPBACK_HOSTS: frozenset[str] = frozenset({"localhost", "127.0.0.1", "::1", "[::1]"})

#: Suffixes for internal name spaces. A deployment with a different internal
#: domain adds it through LOCAL_AI_ALLOWED_HOSTS rather than by loosening this.
INTERNAL_SUFFIXES: tuple[str, ...] = (".local", ".internal", ".lan", ".intranet")


class LocalClassificationModel(Protocol):
    """Anything that can turn a prompt into a raw response."""

    def classify(self, prompt: str) -> RawClassificationResponse:
        """Return the model's raw text.

        Raises :class:`LocalModelUnavailableError` or
        :class:`LocalModelTimeoutError` for transport failures. Must not raise
        for a merely unusable answer - validating the content is the parser's
        job, and conflating the two would hide a broken endpoint behind a
        "bad response" count.
        """
        ...

    @property
    def model_id(self) -> str:
        """Identifier recorded as provenance. Never a credential."""
        ...


def _is_private_host(host: str) -> bool:
    try:
        address = ipaddress.ip_address(host.strip("[]"))
    except ValueError:
        return False
    return address.is_loopback or address.is_private or address.is_link_local


def validate_endpoint_policy(base_url: str, *, allowed_hosts: tuple[str, ...] = ()) -> None:
    """Refuse an endpoint that is not local or private.

    Resolution is attempted for names that are not obviously internal, so a
    hostname pointing at a public address is caught too. If the name does not
    resolve the endpoint is rejected: an unresolvable host cannot be shown to
    be private, and defaulting to "probably fine" is exactly the wrong call
    for a rule about where customer data goes.
    """
    parsed = urlparse(base_url)
    if parsed.scheme not in {"http", "https"}:
        raise LocalModelPolicyError(
            f"Local AI endpoint must be http or https, got {parsed.scheme or 'nothing'!r}."
        )
    host = (parsed.hostname or "").lower()
    if not host:
        raise LocalModelPolicyError("Local AI endpoint has no host.")

    if host in LOOPBACK_HOSTS or host in {h.lower() for h in allowed_hosts}:
        return
    if _is_private_host(host):
        return
    if host.endswith(INTERNAL_SUFFIXES):
        return

    try:
        resolved = {info[4][0] for info in socket.getaddrinfo(host, None)}
    except OSError:
        raise LocalModelPolicyError(
            f"Local AI endpoint host {host!r} could not be resolved, so it cannot be "
            "shown to be private. Add it to LOCAL_AI_ALLOWED_HOSTS if it is an "
            "approved internal endpoint."
        ) from None

    if resolved and all(_is_private_host(address) for address in resolved):
        return

    raise LocalModelPolicyError(
        f"Local AI endpoint host {host!r} resolves outside the private network. "
        "CloudVision runs in a closed network and never sends change content to a "
        "public inference service."
    )


class HttpLocalModel:
    """Calls an OpenAI-compatible ``/chat/completions`` on a local server.

    That shape is what Ollama, llama.cpp's server and vLLM all speak, so one
    small client covers the realistic local options without a vendor SDK.

    ``temperature=0`` is requested: classification is an operational decision
    that must be reproducible, and sampling would make the same record land in
    different categories on different runs.
    """

    def __init__(
        self,
        base_url: str,
        model: str,
        *,
        timeout_seconds: float = 60.0,
        allowed_hosts: tuple[str, ...] = (),
        transport: httpx.BaseTransport | None = None,
    ) -> None:
        validate_endpoint_policy(base_url, allowed_hosts=allowed_hosts)
        self._model = model
        self._client = httpx.Client(
            base_url=base_url.rstrip("/"),
            timeout=timeout_seconds,
            transport=transport,
        )

    @property
    def model_id(self) -> str:
        return self._model

    def close(self) -> None:
        self._client.close()

    def __enter__(self) -> HttpLocalModel:
        return self

    def __exit__(self, *exc_info: object) -> None:
        self.close()

    def classify(self, prompt: str) -> RawClassificationResponse:
        payload: dict[str, Any] = {
            "model": self._model,
            "messages": [{"role": "user", "content": prompt}],
            "temperature": 0,
            "stream": False,
        }
        started = time.perf_counter()
        try:
            response = self._client.post("/v1/chat/completions", json=payload)
        except httpx.TimeoutException as exc:
            raise LocalModelTimeoutError("the local model did not answer in time") from exc
        except httpx.HTTPError as exc:
            # Deliberately not interpolating the exception: an httpx message
            # can carry the full URL, and a future internal endpoint may embed
            # a token in it.
            raise LocalModelUnavailableError(
                f"the local model could not be reached ({type(exc).__name__})"
            ) from exc

        latency_ms = (time.perf_counter() - started) * 1000
        if response.status_code >= 500:
            raise LocalModelUnavailableError(
                f"the local model returned HTTP {response.status_code}"
            )
        if response.status_code >= 400:
            raise LocalModelUnavailableError(
                f"the local model rejected the request with HTTP {response.status_code}"
            )

        try:
            body = response.json()
            content = body["choices"][0]["message"]["content"]
        except (ValueError, KeyError, IndexError, TypeError) as exc:
            raise LocalModelUnavailableError(
                "the local model returned an unrecognised envelope"
            ) from exc

        return RawClassificationResponse(
            content=content if isinstance(content, str) else "",
            model_id=self._model,
            latency_ms=latency_ms,
        )


__all__ = [
    "INTERNAL_SUFFIXES",
    "LOOPBACK_HOSTS",
    "HttpLocalModel",
    "LocalClassificationModel",
    "validate_endpoint_policy",
]
