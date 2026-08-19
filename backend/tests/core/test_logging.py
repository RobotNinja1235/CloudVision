"""Structured logging: shape, context propagation and redaction."""

from __future__ import annotations

import json
import logging

from app.core.config import Settings
from app.core.logging import (
    REDACTED,
    ContextFilter,
    HumanFormatter,
    JsonFormatter,
    build_formatter,
    is_sensitive_field,
    request_id_ctx,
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


def test_explicit_request_id_is_not_overwritten_by_the_context() -> None:
    token = request_id_ctx.set("context-id")
    try:
        record = make_record(request_id="explicit-id")
        ContextFilter(environment="test", service="cloudvision-api").filter(record)
    finally:
        request_id_ctx.reset(token)

    assert json.loads(JsonFormatter().format(record))["request_id"] == "explicit-id"
