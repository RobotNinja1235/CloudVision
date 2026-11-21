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
    """Sync cadence and freshness configuration."""

    def test_the_default_cadence_is_one_hour(self) -> None:
        """30 -> 20 under ChangeForge, 20 -> 10, now one hour. Globally.

        Globally by construction, not by choice: there is one scheduler, one
        `run_cycle()` and one interval setting, so all four datasets move
        together. A Change-only cadence would have meant a second scheduler.

        Asserted against ``Settings()`` - the code default - because that is
        what actually runs when no environment variable overrides it, which is
        the development case. A default and an example file that disagree is
        how a cadence change gets applied in one place and not the other.
        """
        assert Settings().servicenow_sync_interval_minutes == 60

    def test_the_shipped_example_agrees_with_the_default(self) -> None:
        """`.env.example` documented 30 while the code ran 20.

        Nothing failed, because the example is not loaded - which is exactly
        why it drifted, and why a developer copying it would have got a third
        cadence. The check is cheap and the drift is silent.
        """
        from pathlib import Path

        example = Path(__file__).resolve().parents[3] / ".env.example"
        line = next(
            row.removeprefix("# ")
            for row in example.read_text(encoding="utf-8").splitlines()
            if row.removeprefix("# ").startswith("SERVICENOW_SYNC_INTERVAL_MINUTES=")
        )

        assert line.split("=", 1)[1].strip() == "60"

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


class TestApplicationTimezone:
    """`APP_TIMEZONE` is validated where it is configured, not where it breaks.

    Left unchecked, a typo has no local symptom. It is accepted at start-up,
    served by `/api/ui-config`, handed to `Intl.DateTimeFormat` in the browser,
    and throws a `RangeError` that takes the shared shell down - so a bad
    environment variable presents as a broken web application, several layers
    from its cause.
    """

    def test_the_default_is_accepted(self, isolated_env: pytest.MonkeyPatch) -> None:
        assert make_settings().app_timezone == "Asia/Jerusalem"

    @pytest.mark.parametrize("zone", ["Pacific/Honolulu", "Europe/London", "UTC", "Asia/Kolkata"])
    def test_any_real_iana_zone_is_accepted(self, zone: str) -> None:
        """Checked against the platform's database, not a list kept here.

        A hard-coded set would reject valid configuration the first time a zone
        was added or renamed.
        """
        assert make_settings(app_timezone=zone).app_timezone == zone

    @pytest.mark.parametrize("zone", ["Mars/Olympus", "Not/AZone", "../../etc/passwd"])
    def test_an_unknown_zone_is_rejected(self, zone: str) -> None:
        with pytest.raises(ValidationError):
            make_settings(app_timezone=zone)

    @pytest.mark.parametrize("zone", ["", "   "])
    def test_an_empty_value_is_rejected_rather_than_defaulted(self, zone: str) -> None:
        """Blank configuration is a mistake, not a request for the default.

        Silently substituting one would hide a broken deployment and make the
        product's dates quietly depend on something nobody set.
        """
        with pytest.raises(ValidationError):
            make_settings(app_timezone=zone)

    def test_surrounding_whitespace_is_tolerated(self) -> None:
        """A trailing space in a `.env` file is a typo, not a different zone."""
        assert make_settings(app_timezone=" Europe/London ").app_timezone == "Europe/London"

    def test_it_is_rejected_from_the_environment_too(self, monkeypatch: pytest.MonkeyPatch) -> None:
        """The real path a bad value arrives by."""
        monkeypatch.setenv("APP_TIMEZONE", "Mars/Olympus")
        with pytest.raises(ValidationError):
            Settings(database_url=VALID_DSN, _env_file=None)  # type: ignore[arg-type]

    def test_a_rejected_zone_is_not_echoed_in_the_error(self) -> None:
        """Phase 01's rule applies here too: errors do not repeat their input.

        A timezone is not a credential, but the habit is the point - the
        setting after it might be.
        """
        marker = "Totally/MadeUpZoneName"
        with pytest.raises(ValidationError) as caught:
            make_settings(app_timezone=marker)
        assert marker not in str(caught.value)

    def test_an_invalid_zone_cannot_reach_a_running_application(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """The property that matters: no served request can carry a bad zone.

        Construction fails, so there is no `Settings` instance for the app to
        be built from and nothing for `/api/ui-config` to return.
        """
        from app.main import create_app

        monkeypatch.setenv("APP_TIMEZONE", "Mars/Olympus")
        reset_settings_cache()
        try:
            with pytest.raises(ValidationError):
                create_app(get_settings())
        finally:
            reset_settings_cache()

    def test_the_validated_zone_is_usable_by_zoneinfo(self) -> None:
        """What passes validation is what the rest of the backend can use."""
        from zoneinfo import ZoneInfo

        ZoneInfo(make_settings(app_timezone="Pacific/Honolulu").app_timezone)


class TestAssistantModelSettings:
    """What the assistant model may think, and how long its prompt may be."""

    def test_thinking_is_not_constrained_unless_asked(self) -> None:
        assert make_settings().ai_assistant_reasoning_effort is None
        assert (
            make_settings(ai_assistant_reasoning_effort="  ").ai_assistant_reasoning_effort is None
        )

    @pytest.mark.parametrize(
        "effort", ["none", "minimal", "low", "medium", "high", "NONE", " Low "]
    )
    def test_a_known_effort_is_accepted_in_any_case(self, effort: str) -> None:
        settings = make_settings(ai_assistant_reasoning_effort=effort)
        assert settings.ai_assistant_reasoning_effort == effort.strip().lower()

    def test_an_unknown_effort_is_refused_at_startup(self) -> None:
        with pytest.raises(ValidationError):
            make_settings(ai_assistant_reasoning_effort="a-lot")

    def test_the_prompt_budget_fits_the_development_window_by_default(self) -> None:
        assert make_settings().ai_assistant_prompt_budget_tokens == 2600

    @pytest.mark.parametrize("budget", [0, 100, 799])
    def test_a_budget_too_small_to_hold_the_instructions_is_refused(self, budget: int) -> None:
        with pytest.raises(ValidationError):
            make_settings(ai_assistant_prompt_budget_tokens=budget)
