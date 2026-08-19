"""Settings behaviour: defaults, environment overrides and secret handling."""

from __future__ import annotations

import pytest
from pydantic import ValidationError

from app.core.config import Settings, get_settings, reset_settings_cache

VALID_DSN = "postgresql+psycopg://fake-user:not-a-real-password@db.invalid:5432/cloudvision"

#: Variables the test session itself exports; cleared when defaults are asserted.
CONFIG_ENV_VARS = (
    "APP_NAME",
    "APP_ENV",
    "APP_HOST",
    "APP_PORT",
    "APP_LOG_LEVEL",
    "APP_TIMEZONE",
    "DATABASE_ECHO",
    "FRONTEND_ORIGIN",
)


def make_settings(**overrides: object) -> Settings:
    """Build settings from explicit values only, ignoring any `.env` file."""
    values: dict[str, object] = {"database_url": VALID_DSN, "_env_file": None}
    values.update(overrides)
    return Settings(**values)  # type: ignore[arg-type]


@pytest.fixture
def isolated_env(monkeypatch: pytest.MonkeyPatch) -> pytest.MonkeyPatch:
    """Remove CloudVision variables so declared defaults can be asserted."""
    for name in CONFIG_ENV_VARS:
        monkeypatch.delenv(name, raising=False)
    return monkeypatch


def test_defaults_are_development_oriented(isolated_env: pytest.MonkeyPatch) -> None:
    settings = make_settings()

    assert settings.app_name == "CloudVision"
    assert settings.app_env == "development"
    assert settings.app_port == 8000
    assert settings.service_name == "cloudvision-api"
    assert settings.is_production is False
    assert settings.allowed_origins == ["http://localhost:5173"]


def test_environment_overrides_are_applied(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("APP_ENV", "production")
    monkeypatch.setenv("APP_PORT", "9001")
    monkeypatch.setenv("APP_LOG_LEVEL", "warning")
    monkeypatch.setenv("DATABASE_URL", VALID_DSN)
    reset_settings_cache()

    settings = get_settings()

    assert settings.app_env == "production"
    assert settings.app_port == 9001
    assert settings.app_log_level == "WARNING"
    assert settings.is_production is True


def test_database_url_is_required(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("DATABASE_URL", raising=False)

    with pytest.raises(ValidationError):
        Settings(_env_file=None)  # type: ignore[call-arg]


def test_get_settings_is_cached() -> None:
    assert get_settings() is get_settings()


def test_secrets_are_not_rendered_in_string_representations() -> None:
    settings = make_settings(
        servicenow_password="not-a-real-servicenow-password",
        grafana_service_account_token="not-a-real-grafana-token",
    )

    rendered = f"{settings!r} {settings!s} {settings.model_dump()}"

    assert "not-a-real-password" not in rendered
    assert "not-a-real-servicenow-password" not in rendered
    assert "not-a-real-grafana-token" not in rendered
    # The real values remain retrievable through the explicit accessor.
    assert settings.servicenow_password is not None
    assert settings.servicenow_password.get_secret_value() == "not-a-real-servicenow-password"


def test_safe_summary_excludes_credentials() -> None:
    settings = make_settings(servicenow_password="not-a-real-servicenow-password")

    summary = settings.safe_summary()

    assert summary["database_configured"] is True
    assert "not-a-real-password" not in str(summary)
    assert "not-a-real-servicenow-password" not in str(summary)
    assert not any("password" in key or "token" in key for key in summary)


def test_allowed_origins_parses_a_list_and_drops_wildcards() -> None:
    settings = make_settings(
        frontend_origin="http://localhost:5173, https://cloudvision.internal , * ,"
    )

    assert settings.allowed_origins == [
        "http://localhost:5173",
        "https://cloudvision.internal",
    ]


def test_source_system_credentials_are_optional_in_phase_01() -> None:
    settings = make_settings()

    assert settings.servicenow_url is None
    assert settings.servicenow_password is None
    assert settings.grafana_service_account_token is None
    assert settings.local_llm_base_url is None


class TestSynchronisationSettings:
    """Phase 05 cadence and freshness configuration."""

    def test_the_production_cadence_is_thirty_minutes(self) -> None:
        assert Settings().servicenow_sync_interval_minutes == 30

    def test_the_overlap_is_five_minutes(self) -> None:
        assert Settings().servicenow_sync_overlap_seconds == 300

    def test_a_catch_up_cycle_runs_at_scheduler_start_by_default(self) -> None:
        # Otherwise the downtime gap is carried for a whole interval.
        assert Settings().servicenow_sync_run_on_start is True

    def test_a_zero_interval_is_rejected(self) -> None:
        with pytest.raises(ValidationError, match="at least 1 minute"):
            Settings(servicenow_sync_interval_minutes=0)

    def test_a_negative_overlap_is_rejected(self) -> None:
        # It would move the window forwards, skipping records.
        with pytest.raises(ValidationError, match="must not be negative"):
            Settings(servicenow_sync_overlap_seconds=-1)

    def test_a_zero_overlap_is_allowed(self) -> None:
        assert Settings(servicenow_sync_overlap_seconds=0).servicenow_sync_overlap_seconds == 0

    def test_inverted_freshness_thresholds_are_rejected_at_startup(self) -> None:
        """Not on the first request to the monitoring endpoint."""
        with pytest.raises(ValidationError, match="must not be earlier than"):
            Settings(
                servicenow_sync_delayed_after_minutes=90,
                servicenow_sync_stale_after_minutes=45,
            )

    def test_equal_thresholds_are_allowed(self) -> None:
        settings = Settings(
            servicenow_sync_delayed_after_minutes=60,
            servicenow_sync_stale_after_minutes=60,
        )
        assert settings.servicenow_sync_stale_after_minutes == 60
