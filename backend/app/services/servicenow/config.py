"""Validated connection configuration for the ServiceNow adapter.

Credentials never leave this module as plain values: they are unwrapped only
when the HTTP client's auth object is built.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field

from app.core.config import Settings
from app.services.servicenow.exceptions import ServiceNowConfigurationError
from app.services.servicenow.sanitizer import instance_host

#: ServiceNow internal table identifiers. Deliberately conservative: this is
#: the only thing ever interpolated into a request path.
TABLE_NAME_RE = re.compile(r"^[A-Za-z][A-Za-z0-9_]{0,79}$")

TABLE_API_PREFIX = "/api/now/table"


def validate_table_name(table: str) -> str:
    """Return ``table`` if it is a plausible internal name, else raise.

    Rejects path traversal, absolute URLs and query injection before the value
    can reach URL construction.
    """
    if not isinstance(table, str) or not TABLE_NAME_RE.match(table):
        raise ServiceNowConfigurationError(
            f"Invalid ServiceNow table identifier: {table!r}. "
            "Expected letters, digits and underscores only."
        )
    return table


@dataclass(frozen=True)
class ServiceNowConfig:
    """Everything the client needs, with credentials already validated."""

    base_url: str
    username: str = field(repr=False)
    password: str = field(repr=False)
    connect_timeout_seconds: float = 10.0
    read_timeout_seconds: float = 30.0
    max_retries: int = 2
    retry_backoff_seconds: float = 0.5
    page_size: int = 100
    discovery_limit: int = 1
    verify_tls: bool = True
    #: How many bytes of an answer are kept as its table's last one (0: none). See
    #: :mod:`app.services.servicenow.answers`.
    last_answer_bytes: int = 200_000

    @property
    def host(self) -> str:
        """Bare host name, safe to log and to embed in a report."""
        return instance_host(self.base_url)

    def __repr__(self) -> str:  # pragma: no cover - trivial
        return f"ServiceNowConfig(host={self.host!r})"

    @classmethod
    def from_settings(cls, settings: Settings) -> ServiceNowConfig:
        """Build a config from application settings.

        Raises :class:`ServiceNowConfigurationError` when the instance is not
        configured, so callers fail before any network attempt.
        """
        missing = [
            name
            for name, value in (
                ("SERVICENOW_URL", settings.servicenow_url),
                ("SERVICENOW_USERNAME", settings.servicenow_username),
                ("SERVICENOW_PASSWORD", settings.servicenow_password),
            )
            if not value or (hasattr(value, "get_secret_value") and not value.get_secret_value())
        ]
        if missing:
            raise ServiceNowConfigurationError(
                "ServiceNow is not configured. Missing environment "
                f"variable(s): {', '.join(missing)}."
            )

        base_url = str(settings.servicenow_url).rstrip("/")
        if not base_url.startswith(("http://", "https://")):
            raise ServiceNowConfigurationError(
                "SERVICENOW_URL must start with http:// or https://."
            )
        if "@" in base_url.split("//", 1)[1].split("/", 1)[0]:
            raise ServiceNowConfigurationError(
                "SERVICENOW_URL must not embed credentials. "
                "Use SERVICENOW_USERNAME and SERVICENOW_PASSWORD."
            )

        assert settings.servicenow_username is not None
        assert settings.servicenow_password is not None
        return cls(
            base_url=base_url,
            username=settings.servicenow_username.get_secret_value(),
            password=settings.servicenow_password.get_secret_value(),
            connect_timeout_seconds=settings.servicenow_connect_timeout_seconds,
            read_timeout_seconds=settings.servicenow_read_timeout_seconds,
            max_retries=settings.servicenow_max_retries,
            retry_backoff_seconds=settings.servicenow_retry_backoff_seconds,
            page_size=settings.servicenow_page_size,
            discovery_limit=settings.servicenow_discovery_limit,
            verify_tls=settings.servicenow_verify_tls,
            last_answer_bytes=settings.servicenow_last_answer_bytes,
        )


def configured_instance(settings: Settings) -> str:
    """The bare host of the configured instance, or ``""`` when none is configured.

    The same value :attr:`ServiceNowConfig.host` gives the synchronisation, so a file the
    synchronisation stored under an instance is found by the HTTP layer under the same name -
    and a file stored under *another* instance (a clone, a different company) is not found
    at all, whatever its ``sys_id`` or its filename.
    """
    if not settings.servicenow_url:
        return ""
    return instance_host(str(settings.servicenow_url).rstrip("/"))


__all__ = [
    "TABLE_API_PREFIX",
    "configured_instance",
    "TABLE_NAME_RE",
    "ServiceNowConfig",
    "validate_table_name",
]
