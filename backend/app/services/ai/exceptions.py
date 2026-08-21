"""Errors raised by the shared LLM gateway.

None of these carries the endpoint URL or the API key. An httpx exception
message routinely contains the full request URL, and a gateway URL can hold a
deployment key in its path, so the transport reports the *shape* of a failure
and never the value that caused it.
"""

from __future__ import annotations


class LLMGatewayError(RuntimeError):
    """Base class for every gateway transport failure."""


class LLMGatewayUnavailableError(LLMGatewayError):
    """The gateway refused, errored, or answered in an unusable envelope.

    Transport-shaped, deliberately. Whether the *content* is usable is the
    caller's parser's job, and merging the two would hide a broken endpoint
    behind a "bad response" count.
    """


class LLMGatewayTimeoutError(LLMGatewayError):
    """The gateway accepted the request but did not answer in time."""


class LLMGatewayNotConfiguredError(LLMGatewayError):
    """No gateway is configured, or the configured one is unusable.

    Not an error state for CloudVision as a whole: ingestion, synchronisation
    and every dashboard work with no AI configured at all.
    """


__all__ = [
    "LLMGatewayError",
    "LLMGatewayNotConfiguredError",
    "LLMGatewayTimeoutError",
    "LLMGatewayUnavailableError",
]
