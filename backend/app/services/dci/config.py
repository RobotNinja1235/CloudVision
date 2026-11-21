"""The Grafana DCI source contract, read from settings and validated once.

Everything that names a Grafana-side thing - the dashboard, the panels, the
field names, the spelling of a status - is configuration. Nothing in this
package knows a site name, a line name, a panel id or a dashboard uid.
"""

from __future__ import annotations

from dataclasses import dataclass
from urllib.parse import urlsplit

from app.core.config import Settings
from app.services.dci import contract

#: Roles a returned field can play. `time` is optional: a source without a
#: sample timestamp is observed at the moment it was queried.
REQUIRED_ROLES = ("site", "peer", "line", "type", "status")
OPTIONAL_ROLES = ("time",)


class DciConfigurationError(ValueError):
    """The DCI source is not configured well enough to be read.

    The message names settings, never their values.
    """

    def __init__(self, message: str, missing: tuple[str, ...] = ()) -> None:
        super().__init__(message)
        self.missing = missing


def validated_base_url(raw: str | None) -> str:
    """The Grafana address, as the client may use it: http(s), a host, no credential, no query.

    Raises :class:`DciConfigurationError` (naming the setting, never the value). The one rule for
    the source's configuration and for the access that inspection runs on.
    """
    base_url = (raw or "").strip().rstrip("/")
    parts = urlsplit(base_url)
    if parts.scheme not in {"http", "https"} or not parts.hostname:
        raise DciConfigurationError("GRAFANA_URL must be an http(s) URL")
    if parts.username or parts.password or parts.query:
        # Credentials belong in the token setting, and a query string on a
        # base URL would be silently appended to every call.
        raise DciConfigurationError("GRAFANA_URL must not carry credentials or a query")
    return base_url


@dataclass(frozen=True)
class GrafanaAccess:
    """Where Grafana is and as whom to ask - and nothing else.

    Enough to read what Grafana holds (``python -m app.jobs.grafana_inspect``): an address and a
    token. It names no dashboard and no panel, so it is how an operator who does not yet know them
    finds them. The DCI source needs more (:class:`DciSourceConfig`).
    """

    base_url: str
    token: str
    timeout_seconds: float

    def __repr__(self) -> str:  # never the token
        return f"GrafanaAccess(host={self.host!r})"

    @property
    def host(self) -> str:
        return urlsplit(self.base_url).hostname or "unknown"

    @classmethod
    def from_settings(cls, settings: Settings) -> GrafanaAccess:
        missing: list[str] = []
        raw = (settings.grafana_url or "").strip()
        token = (
            settings.grafana_service_account_token.get_secret_value().strip()
            if settings.grafana_service_account_token
            else ""
        )
        if not raw:
            missing.append("GRAFANA_URL")
        if not token:
            missing.append("GRAFANA_SERVICE_ACCOUNT_TOKEN")
        if missing:
            raise DciConfigurationError(
                "Grafana is not configured: " + ", ".join(missing), missing=tuple(missing)
            )
        return cls(
            base_url=validated_base_url(raw),
            token=token,
            timeout_seconds=settings.grafana_request_timeout_seconds,
        )


@dataclass(frozen=True)
class DciSourceConfig:
    base_url: str
    token: str
    dashboard_uid: str
    panel_ids: tuple[int, ...]
    fields: dict[str, str]
    family_values: dict[str, str]
    status_values: dict[str, str]
    site_variable: str | None
    expected_site_count: int
    freshness_seconds: int
    absence_grace_runs: int
    timeout_seconds: float

    def __repr__(self) -> str:  # never the token
        return f"DciSourceConfig(host={self.host!r}, dashboard_uid={self.dashboard_uid!r})"

    @property
    def host(self) -> str:
        return urlsplit(self.base_url).hostname or "unknown"

    @classmethod
    def from_settings(cls, settings: Settings) -> DciSourceConfig:
        missing: list[str] = []
        base_url = (settings.grafana_url or "").strip().rstrip("/")
        token = (
            settings.grafana_service_account_token.get_secret_value().strip()
            if settings.grafana_service_account_token
            else ""
        )
        dashboard_uid = (settings.grafana_dci_dashboard_uid or "").strip()
        panel_ids = tuple(
            int(part.strip()) for part in settings.grafana_dci_panel_ids.split(",") if part.strip()
        )
        if not base_url:
            missing.append("GRAFANA_URL")
        if not token:
            missing.append("GRAFANA_SERVICE_ACCOUNT_TOKEN")
        if not dashboard_uid:
            missing.append("GRAFANA_DCI_DASHBOARD_UID")
        if not panel_ids:
            missing.append("GRAFANA_DCI_PANEL_IDS")
        if missing:
            raise DciConfigurationError(
                "Grafana DCI source is not configured: " + ", ".join(missing),
                missing=tuple(missing),
            )

        if len(set(panel_ids)) != len(panel_ids):
            # Reading one panel twice would double every row and hide nothing -
            # but it is a configuration that does not say what was meant.
            raise DciConfigurationError("GRAFANA_DCI_PANEL_IDS names a panel more than once")

        base_url = validated_base_url(base_url)

        fields = parse_pairs(settings.grafana_dci_fields, setting="GRAFANA_DCI_FIELDS")
        unknown_roles = set(fields) - set(REQUIRED_ROLES) - set(OPTIONAL_ROLES)
        if unknown_roles:
            raise DciConfigurationError(
                "GRAFANA_DCI_FIELDS names unknown roles: " + ", ".join(sorted(unknown_roles))
            )
        absent_roles = [role for role in REQUIRED_ROLES if role not in fields]
        if absent_roles:
            raise DciConfigurationError(
                "GRAFANA_DCI_FIELDS is missing roles: " + ", ".join(absent_roles)
            )

        family_values = {
            key.casefold(): value.upper()
            for key, value in parse_pairs(
                settings.grafana_dci_family_values, setting="GRAFANA_DCI_FAMILY_VALUES"
            ).items()
        }
        if not set(family_values.values()) <= set(contract.FAMILIES):
            raise DciConfigurationError("GRAFANA_DCI_FAMILY_VALUES may only map to DATA or OOB")
        status_values = {
            key.casefold(): value.upper()
            for key, value in parse_pairs(
                settings.grafana_dci_status_values, setting="GRAFANA_DCI_STATUS_VALUES"
            ).items()
        }
        if not set(status_values.values()) <= set(contract.STATUSES):
            raise DciConfigurationError(
                "GRAFANA_DCI_STATUS_VALUES may only map to UP, DOWN or UNKNOWN"
            )

        return cls(
            base_url=base_url,
            token=token,
            dashboard_uid=dashboard_uid,
            panel_ids=panel_ids,
            fields=fields,
            family_values=family_values,
            status_values=status_values,
            site_variable=(settings.grafana_dci_site_variable or "").strip() or None,
            expected_site_count=settings.dci_expected_site_count,
            freshness_seconds=settings.dci_freshness_seconds,
            absence_grace_runs=settings.dci_link_absence_grace_runs,
            timeout_seconds=settings.grafana_request_timeout_seconds,
        )


def parse_pairs(raw: str, *, setting: str) -> dict[str, str]:
    """``a=b,c=d`` -> ``{"a": "b", "c": "d"}``, strictly.

    A key given twice is an error rather than last-one-wins: two meanings for
    one source value is exactly the ambiguity this contract exists to refuse.
    """
    pairs: dict[str, str] = {}
    for part in raw.split(","):
        if not part.strip():
            continue
        key, separator, value = part.partition("=")
        key, value = key.strip(), value.strip()
        if not separator or not key or not value:
            raise DciConfigurationError(f"{setting} must be comma-separated key=value pairs")
        if key.casefold() in {existing.casefold() for existing in pairs}:
            raise DciConfigurationError(f"{setting} names {key!r} more than once")
        pairs[key] = value
    return pairs


__all__ = [
    "OPTIONAL_ROLES",
    "REQUIRED_ROLES",
    "DciConfigurationError",
    "DciSourceConfig",
    "GrafanaAccess",
    "parse_pairs",
    "validated_base_url",
]
