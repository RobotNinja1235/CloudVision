"""ServiceNow integration errors.

Every message that reaches a log or a report passes through
:mod:`app.services.servicenow.sanitizer` first, so no exception here may carry
a URL with embedded credentials or an ``Authorization`` header.
"""

from __future__ import annotations


class ServiceNowError(RuntimeError):
    """Base class for every ServiceNow integration failure."""


class ServiceNowConfigurationError(ServiceNowError):
    """Required ServiceNow settings are missing or malformed."""


class ServiceNowConnectionError(ServiceNowError):
    """The instance could not be reached (DNS, TLS, connect timeout)."""


class ServiceNowTimeoutError(ServiceNowConnectionError):
    """The instance accepted the connection but did not answer in time."""


class ServiceNowAuthenticationError(ServiceNowError):
    """HTTP 401 - the credentials were rejected."""


class ServiceNowAuthorizationError(ServiceNowError):
    """HTTP 403 - authenticated, but not permitted to read this resource."""


class ServiceNowNotFoundError(ServiceNowError):
    """HTTP 404 - the table or record does not exist."""


class ServiceNowRateLimitError(ServiceNowError):
    """HTTP 429 - the instance is throttling CloudVision."""


class ServiceNowUnavailableError(ServiceNowError):
    """HTTP 5xx - the instance is temporarily unavailable."""


class ServiceNowResponseError(ServiceNowError):
    """The response body was not a well-formed Table API payload."""


class ServiceNowResponseTooLargeError(ServiceNowResponseError):
    """A file's body is larger than the caller allowed; the download was abandoned.

    Raised while the bytes are still arriving - the limit is enforced on what is
    actually received, not on what the metadata or the ``Content-Length`` header
    claimed - so an oversized file is never held in memory in full.
    """


class ServiceNowTruncatedResponseError(ServiceNowResponseError):
    """A file's body ended before the length the response declared (or was cut off).

    Raised, never returned: a truncated file is not a smaller file, and it must not be
    stored as if it were the whole one.
    """


class ServiceNowPolicyViolation(RuntimeError):
    """ServiceNow was asked for something while a user's request was being served.

    Deliberately **not** a :class:`ServiceNowError`: the application's handlers turn
    those into "ServiceNow is unavailable" answers, which would hide a bug as an
    outage. This one is a programming error, and it surfaces as one.
    """


class ServiceNowSchemaMismatchError(ServiceNowError):
    """The instance no longer returns the shape discovery recorded.

    Lives here rather than with the importer because both the one-time import
    and the recurring sync have to react to it, and each treats it as a
    source-side failure of one table rather than a bug in its own logic.
    """


class ServiceNowReadOnlyViolation(ServiceNowError):
    """A non-GET request was attempted.

    CloudVision is read-only toward ServiceNow. This is raised *before* any
    network I/O, so a write can never leave the process.
    """


__all__ = [
    "ServiceNowAuthenticationError",
    "ServiceNowAuthorizationError",
    "ServiceNowConfigurationError",
    "ServiceNowConnectionError",
    "ServiceNowError",
    "ServiceNowNotFoundError",
    "ServiceNowPolicyViolation",
    "ServiceNowRateLimitError",
    "ServiceNowReadOnlyViolation",
    "ServiceNowResponseError",
    "ServiceNowResponseTooLargeError",
    "ServiceNowSchemaMismatchError",
    "ServiceNowTimeoutError",
    "ServiceNowTruncatedResponseError",
    "ServiceNowUnavailableError",
]
