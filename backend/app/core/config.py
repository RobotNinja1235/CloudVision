"""Central application configuration.

Every environment variable used by the backend flows through :class:`Settings`.
Modules must not read ``os.environ`` directly.
"""

from __future__ import annotations

from functools import lru_cache
from pathlib import Path
from typing import Literal

from pydantic import SecretStr, field_validator, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

BACKEND_DIR = Path(__file__).resolve().parents[2]
REPO_ROOT = BACKEND_DIR.parent

AppEnv = Literal["development", "test", "production"]

#: Environment variable names whose values must never be logged or serialised.
SECRET_ENV_KEYS: frozenset[str] = frozenset(
    {
        "DATABASE_URL",
        "TEST_DATABASE_URL",
        "SERVICENOW_PASSWORD",
        "SERVICENOW_USERNAME",
        "GRAFANA_SERVICE_ACCOUNT_TOKEN",
    }
)


class Settings(BaseSettings):
    """Typed view over the CloudVision environment configuration."""

    model_config = SettingsConfigDict(
        # Repo-root `.env` first, backend-local `.env` may override it.
        # Real OS environment variables always win over both.
        env_file=(REPO_ROOT / ".env", BACKEND_DIR / ".env"),
        env_file_encoding="utf-8",
        case_sensitive=False,
        extra="ignore",
    )

    # --- Application -------------------------------------------------------
    app_name: str = "CloudVision"
    app_env: AppEnv = "development"
    app_host: str = "0.0.0.0"
    app_port: int = 8000
    app_log_level: str = "INFO"
    app_timezone: str = "Asia/Jerusalem"
    app_version: str = "0.1.0"
    service_name: str = "cloudvision-api"

    # --- Database ----------------------------------------------------------
    # Required for normal backend operation. Held as a secret because the DSN
    # embeds credentials and must never reach logs or API responses.
    database_url: SecretStr
    database_echo: bool = False
    # How long a single TCP/startup handshake may take. Bounded so an
    # unreachable or hung database degrades `/api/health` to 503 rather than
    # blocking the request until the OS TCP timeout.
    #
    # This is per resolved address: a host name that resolves to both IPv6 and
    # IPv4 is tried twice, so the worst case is a multiple of this value. The
    # shipped DSN uses an IPv4 literal to keep it to a single attempt.
    database_connect_timeout_seconds: int = 3
    # How long a request may wait for a free connection from the pool. Kept
    # separate from - and larger than - the connect timeout: pool exhaustion
    # under load is a queueing delay, not a sign that the database is down.
    database_pool_timeout_seconds: int = 10
    test_database_url: SecretStr | None = None

    # --- Frontend / CORS ---------------------------------------------------
    frontend_origin: str = "http://localhost:5173"

    # --- ServiceNow (read-only source; discovery lands in Phase 02) --------
    servicenow_url: str | None = None
    servicenow_username: SecretStr | None = None
    servicenow_password: SecretStr | None = None
    # HTTPX still needs a write timeout to transmit GET request bytes.
    servicenow_connect_timeout_seconds: float = 10.0
    servicenow_read_timeout_seconds: float = 30.0
    # Total additional attempts after the first for retryable GET failures.
    servicenow_max_retries: int = 2
    servicenow_retry_backoff_seconds: float = 0.5
    # Page size used by the pagination helper. Later import phases tune this;
    # discovery itself never fetches a full page.
    servicenow_page_size: int = 100
    # Records pulled per table during discovery. Keep tiny: discovery inspects
    # structure, it does not ingest data.
    servicenow_discovery_limit: int = 1
    servicenow_verify_tls: bool = True
    # Page size for the historical import. Large enough to be efficient,
    # small enough that one page stays comfortably in memory.
    servicenow_import_page_size: int = 500
    # How far back the one-time historical import reaches.
    servicenow_import_years: int = 1
    # Applied by the incremental sync when it READS, never baked into the
    # stored watermark - applying it in both places would compound. It covers
    # boundary precision and query-timing tolerance, not missed records.
    servicenow_sync_overlap_seconds: int = 300
    #: Production cadence. Tests and development may override it.
    servicenow_sync_interval_minutes: int = 30
    #: Run one catch-up sync when the scheduler starts, so downtime is not
    #: carried for a whole interval.
    servicenow_sync_run_on_start: bool = True
    #: A table whose watermark is older than this is reported as stale.
    servicenow_sync_stale_after_minutes: int = 90
    #: Below this a table is fresh; between the two it is delayed.
    servicenow_sync_delayed_after_minutes: int = 45

    @field_validator(
        "servicenow_sync_interval_minutes",
        "servicenow_sync_stale_after_minutes",
        "servicenow_sync_delayed_after_minutes",
    )
    @classmethod
    def _must_be_positive(cls, value: int) -> int:
        if value < 1:
            raise ValueError("must be at least 1 minute")
        return value

    @field_validator("servicenow_sync_overlap_seconds")
    @classmethod
    def _must_not_be_negative(cls, value: int) -> int:
        if value < 0:
            raise ValueError("must not be negative")
        return value

    @model_validator(mode="after")
    def _freshness_thresholds_are_ordered(self) -> Settings:
        """Reject the inversion at start-up, not on the first status request.

        A stale threshold earlier than the delayed one describes no coherent
        classification, and discovering that from a 500 on a monitoring
        endpoint is the worst possible moment.
        """
        if self.servicenow_sync_stale_after_minutes < self.servicenow_sync_delayed_after_minutes:
            raise ValueError(
                "SERVICENOW_SYNC_STALE_AFTER_MINUTES must not be earlier than "
                "SERVICENOW_SYNC_DELAYED_AFTER_MINUTES"
            )
        return self

    grafana_url: str | None = None
    grafana_service_account_token: SecretStr | None = None

    # --- Future local AI (inactive in Phase 01) ----------------------------
    local_llm_base_url: str | None = None
    local_llm_model: str | None = None
    local_embedding_model: str | None = None

    @field_validator("app_log_level", mode="before")
    @classmethod
    def _normalise_log_level(cls, value: object) -> object:
        if isinstance(value, str):
            return value.strip().upper()
        return value

    @property
    def is_production(self) -> bool:
        return self.app_env == "production"

    @property
    def allowed_origins(self) -> list[str]:
        """Explicit CORS origin allow-list.

        A wildcard origin is never produced. Production must configure at least
        one concrete origin.
        """
        origins = [origin.strip() for origin in self.frontend_origin.split(",")]
        return [origin for origin in origins if origin and origin != "*"]

    @property
    def servicenow_is_configured(self) -> bool:
        """True when every value required to reach ServiceNow is present."""
        return bool(
            self.servicenow_url
            and self.servicenow_username
            and self.servicenow_username.get_secret_value()
            and self.servicenow_password
            and self.servicenow_password.get_secret_value()
        )

    def safe_summary(self) -> dict[str, str | int | bool]:
        """Non-secret configuration snapshot that is safe to log.

        The full settings object is deliberately never serialised: it carries
        database and source-system credentials.
        """
        return {
            "app_name": self.app_name,
            "app_env": self.app_env,
            "app_version": self.app_version,
            "app_log_level": self.app_log_level,
            "app_timezone": self.app_timezone,
            "service_name": self.service_name,
            "database_configured": bool(self.database_url.get_secret_value()),
            "allowed_origin_count": len(self.allowed_origins),
            "servicenow_configured": self.servicenow_is_configured,
        }


@lru_cache
def get_settings() -> Settings:
    """Return the cached application settings instance."""
    return Settings()  # type: ignore[call-arg]  # values come from the environment


def reset_settings_cache() -> None:
    """Clear the cached settings. Intended for tests only."""
    get_settings.cache_clear()


__all__ = [
    "BACKEND_DIR",
    "REPO_ROOT",
    "SECRET_ENV_KEYS",
    "AppEnv",
    "Settings",
    "get_settings",
    "reset_settings_cache",
]
