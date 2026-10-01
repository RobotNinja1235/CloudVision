"""Structured logging: shape, context propagation and redaction."""

from __future__ import annotations

import json
import logging
import sys

import pytest

from app.core.config import Settings
from app.core.logging import (
    REDACTED,
    ContextFilter,
    HumanFormatter,
    JsonFormatter,
    build_formatter,
    configure_logging,
    is_sensitive_field,
    redact_text,
    register_secret,
    request_id_ctx,
    settings_secrets,
)

VALID_DSN = "postgresql+psycopg://fake-user:not-a-real-password@db.invalid:5432/cloudvision"


def make_record(**extra: object) -> logging.LogRecord:
    record = logging.LogRecord(
        name="app.test",
        level=logging.INFO,
        pathname=__file__,
        lineno=1,
        msg="something_happened",
        args=None,
        exc_info=None,
    )
    for key, value in extra.items():
        setattr(record, key, value)
    return record


def test_json_formatter_emits_the_expected_fields() -> None:
    record = make_record()
    ContextFilter(environment="test", service="cloudvision-api").filter(record)

    payload = json.loads(JsonFormatter().format(record))

    assert payload["level"] == "INFO"
    assert payload["logger"] == "app.test"
    assert payload["message"] == "something_happened"
    assert payload["environment"] == "test"
    assert payload["service"] == "cloudvision-api"
    assert "timestamp" in payload
    assert "request_id" in payload


def test_request_id_from_context_is_attached() -> None:
    token = request_id_ctx.set("req-42")
    try:
        record = make_record()
        ContextFilter(environment="test", service="cloudvision-api").filter(record)
    finally:
        request_id_ctx.reset(token)

    assert json.loads(JsonFormatter().format(record))["request_id"] == "req-42"


def test_sensitive_extra_fields_are_redacted_in_both_formatters() -> None:
    secrets = {
        "database_url": VALID_DSN,
        "servicenow_password": "not-a-real-servicenow-password",
        "grafana_service_account_token": "not-a-real-grafana-token",
        "authorization": "Bearer not-a-real-bearer-token",
    }

    json_line = JsonFormatter().format(make_record(**secrets))
    human_line = HumanFormatter().format(make_record(**secrets))

    for line in (json_line, human_line):
        assert "not-a-real-password" not in line
        assert "not-a-real-servicenow-password" not in line
        assert "not-a-real-grafana-token" not in line
        assert REDACTED in line


def test_non_sensitive_extras_survive() -> None:
    payload = json.loads(JsonFormatter().format(make_record(http_status=200, duration_ms=1.5)))

    assert payload["http_status"] == 200
    assert payload["duration_ms"] == 1.5


def test_is_sensitive_field_matches_credential_like_names() -> None:
    assert is_sensitive_field("SERVICENOW_PASSWORD")
    assert is_sensitive_field("grafana_service_account_token")
    assert is_sensitive_field("Cookie")
    assert not is_sensitive_field("http_status")


def test_formatter_choice_follows_environment() -> None:
    development = Settings(database_url=VALID_DSN, app_env="development")  # type: ignore[arg-type]
    production = Settings(database_url=VALID_DSN, app_env="production")  # type: ignore[arg-type]

    assert isinstance(build_formatter(development), HumanFormatter)
    assert isinstance(build_formatter(production), JsonFormatter)


def raised(message: str) -> logging.LogRecord:
    """A record carrying a real traceback, as `logger.exception` would produce."""
    try:
        try:
            raise ValueError(f"inner cause: {message}")
        except ValueError as inner:
            raise RuntimeError(f"outer failure: {message}") from inner
    except RuntimeError:
        return logging.LogRecord(
            name="app.test",
            level=logging.ERROR,
            pathname=__file__,
            lineno=1,
            msg="job crashed while handling %s",
            args=(message,),
            exc_info=sys.exc_info(),
        )


class TestSecretValuesNeverReachALine:
    """CV-19-009: redaction must cover the message, every value and the traceback.

    A name-based rule cannot see inside an exception, and an unanticipated
    exception can quote anything it was handed.
    """

    SECRET = "cv-fake-secret-value-7c1e9a"

    def lines(self, record: logging.LogRecord) -> list[str]:
        return [JsonFormatter().format(record), HumanFormatter().format(record)]

    def test_a_registered_secret_is_scrubbed_everywhere_in_both_formatters(self) -> None:
        register_secret(self.SECRET)
        record = raised(self.SECRET)
        record.detail = {"nested": [f"x {self.SECRET} y"]}
        record.error = f"quoted {self.SECRET}"

        for line in self.lines(record):
            assert self.SECRET not in line
            assert "Traceback" in line  # the diagnosis survives, the secret does not
            assert REDACTED in line
        json.loads(self.lines(record)[0])  # still one valid JSON object

    def test_configured_settings_secrets_are_registered(self) -> None:
        token = "cv-fake-grafana-token-from-settings"
        password = "cv-fake-db-password-from-settings"
        settings = Settings(  # type: ignore[call-arg]
            database_url=f"postgresql+psycopg://user:{password}@db.invalid:5432/x",
            grafana_service_account_token=token,
        )
        assert token in settings_secrets(settings)

        configure_logging(settings)
        record = raised(f"token {token}; connecting with password {password}")

        for line in self.lines(record):
            assert token not in line
            assert password not in line

    @pytest.mark.parametrize(
        ("leak", "secret"),
        [
            ("https://someone:hunter2hunter2@grafana.example.test/api", "hunter2hunter2"),
            (
                "Authorization: Bearer abcdefghijklmnopqrstuvwxyz0123456789",
                "abcdefghijklmnopqrstuvwxyz0123456789",
            ),
            (
                "Authorization: Basic dXNlcm5hbWU6cGFzc3dvcmQxMjM0NTY=",
                "dXNlcm5hbWU6cGFzc3dvcmQxMjM0NTY=",
            ),
            # Assembled at runtime so no token-shaped literal sits in the repository.
            ("token " + "glsa" + "_AbCdEf0123456789_xyz", "glsa" + "_AbCdEf0123456789_xyz"),
        ],
    )
    def test_credential_shaped_text_is_scrubbed_even_when_unregistered(
        self, leak: str, secret: str
    ) -> None:
        for line in self.lines(raised(leak)):
            assert secret not in line

    def test_ordinary_prose_is_left_alone(self) -> None:
        text = "basic information about bearer bonds"
        assert redact_text(text) == text

    def test_a_short_value_is_not_treated_as_a_secret(self) -> None:
        register_secret("abc")
        assert redact_text("abc is a word") == "abc is a word"


def test_explicit_request_id_is_not_overwritten_by_the_context() -> None:
    token = request_id_ctx.set("context-id")
    try:
        record = make_record(request_id="explicit-id")
        ContextFilter(environment="test", service="cloudvision-api").filter(record)
    finally:
        request_id_ctx.reset(token)

    assert json.loads(JsonFormatter().format(record))["request_id"] == "explicit-id"


class TestTheHumanLineIsReadable:
    """Phase 15.1: the same records, arranged for a person.

    The line was alphabetically ordered and carried every field, so a
    synchronisation record spent seventy characters repeating `environment`,
    `service` and a second copy of the request id before reaching the three
    facts an operator was looking for. Nothing is dropped from the JSON, which
    is what a log processor reads.
    """

    def line(self, **extra: object) -> str:
        record = make_record(**extra)
        ContextFilter(environment="development", service="cloudvision-api").filter(record)
        return HumanFormatter().format(record)

    def test_the_constants_are_left_out(self) -> None:
        """Same on every line of a process, so they say nothing."""
        rendered = self.line(component="servicenow_sync", status="succeeded")

        assert "environment=" not in rendered
        assert "service=cloudvision-api" not in rendered
        assert "status=succeeded" in rendered

    def test_the_json_still_carries_them(self) -> None:
        """A log processor wants exactly what a reader does not."""
        record = make_record(component="servicenow_sync")
        ContextFilter(environment="development", service="cloudvision-api").filter(record)

        payload = json.loads(JsonFormatter().format(record))

        assert payload["environment"] == "development"
        assert payload["service"] == "cloudvision-api"

    def test_the_request_id_appears_once_and_short(self) -> None:
        """It was in the prefix *and* in the fields, at full length."""
        rendered = self.line(request_id="c2c53ed550584849a04383bd98ff0c68")

        assert "[c2c53ed5]" in rendered
        assert "request_id=" not in rendered
        assert "c2c53ed550584849a04383bd98ff0c68" not in rendered

    def test_the_component_replaces_the_module_path(self) -> None:
        """`servicenow_sync_scheduler` says more than `app.services.sync....`."""
        rendered = self.line(component="servicenow_sync_scheduler")

        assert "servicenow_sync_scheduler" in rendered
        assert "app.test" not in rendered

    def test_the_module_path_is_kept_when_there_is_no_component(self) -> None:
        assert "app.test" in self.line()

    def test_operational_fields_read_in_a_fixed_order(self) -> None:
        """Alphabetical put `elapsed_ms` in a different place on every line.

        A reader scanning a cycle wants the same fact in the same position:
        who, doing what, to which table, with what outcome, taking how long.
        """
        rendered = self.line(
            component="servicenow_sync",
            total_elapsed_ms=1843.2,
            records_seen_total=91,
            status="succeeded",
            trigger="interval",
            cycle_id=42,
        )

        order = [
            rendered.index("trigger="),
            rendered.index("cycle_id="),
            rendered.index("status="),
            rendered.index("records_seen_total="),
            rendered.index("total_elapsed_ms="),
        ]
        assert order == sorted(order)

    def test_unknown_fields_still_appear_after_the_known_ones(self) -> None:
        rendered = self.line(component="sync", status="ok", zzz_custom="present")

        assert "zzz_custom=present" in rendered
        assert rendered.index("status=") < rendered.index("zzz_custom=")

    def test_a_secret_field_is_still_redacted(self) -> None:
        """Reordering must not have opened a hole in the redaction."""
        rendered = self.line(component="sync", api_key="s3cret-key", authorization="Bearer x")

        assert "s3cret-key" not in rendered
        assert "Bearer x" not in rendered
        assert REDACTED in rendered
