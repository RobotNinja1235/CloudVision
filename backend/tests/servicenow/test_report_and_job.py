"""Report rendering, atomic writes, sanitisation and the discovery command."""

from __future__ import annotations

import json
from datetime import UTC, datetime
from pathlib import Path

import pytest

from app.jobs import servicenow_discover
from app.services.servicenow.config import ServiceNowConfig, validate_table_name
from app.services.servicenow.exceptions import (
    ServiceNowAuthenticationError,
    ServiceNowConfigurationError,
    ServiceNowUnavailableError,
)
from app.services.servicenow.models import (
    DiscoveredField,
    DiscoveredTable,
    LogicalDataset,
    ServiceNowDiscoveryResult,
    StateChoice,
)
from app.services.servicenow.report import (
    render_json,
    render_markdown,
    write_atomic,
    write_reports,
)
from app.services.servicenow.sanitizer import (
    describe_request,
    instance_host,
    sanitize_headers,
    sanitize_message,
    sanitize_url,
)

TEST_ONLY_SECRET = "TEST_ONLY_SECRET_123"


def sample_result() -> ServiceNowDiscoveryResult:
    return ServiceNowDiscoveryResult(
        generated_at=datetime(2026, 8, 19, 12, 0, tzinfo=UTC),
        instance_host="cloudvision-demo.invalid",
        connection_ok=True,
        tables={
            LogicalDataset.CHANGES: DiscoveredTable(
                logical_dataset=LogicalDataset.CHANGES,
                internal_name="change_request",
                status="verified",
                candidates=["change_request", "request_change"],
                rejected_candidates={"request_change": "ServiceNowNotFoundError"},
                state_field="state",
                fields={
                    "sys_id": DiscoveredField(
                        logical_name="sys_id",
                        internal_name="sys_id",
                        required=True,
                        status="verified",
                    ),
                    "sys_updated_on": DiscoveredField(
                        logical_name="sys_updated_on",
                        internal_name="sys_updated_on",
                        required=True,
                        status="verified",
                    ),
                },
                state_choices=[
                    StateChoice(raw_value="3", display_value="Closed", source="choice_metadata")
                ],
                evidence=["table_api_accessible"],
            )
        },
        warnings=["changes: state values could not be enumerated"],
    )


class TestSanitizer:
    def test_userinfo_is_stripped_from_a_url(self) -> None:
        dirty = f"https://admin:{TEST_ONLY_SECRET}@demo.invalid/api/now/table/incident"

        clean = sanitize_url(dirty)

        assert TEST_ONLY_SECRET not in clean
        assert "admin" not in clean
        assert clean == "https://demo.invalid/api/now/table/incident"

    def test_query_string_is_dropped(self) -> None:
        clean = sanitize_url("https://demo.invalid/api/now/table/incident?sysparm_query=caller=BOB")

        assert "BOB" not in clean
        assert "sysparm_query" not in clean

    def test_basic_and_bearer_tokens_are_redacted(self) -> None:
        message = f"Authorization: Basic {TEST_ONLY_SECRET} and Bearer {TEST_ONLY_SECRET}"

        clean = sanitize_message(message)

        assert TEST_ONLY_SECRET not in clean
        assert "[redacted]" in clean

    def test_credential_headers_are_redacted(self) -> None:
        clean = sanitize_headers(
            {"Authorization": f"Basic {TEST_ONLY_SECRET}", "Cookie": "s=1", "Accept": "json"}
        )

        assert clean["Authorization"] == "[redacted]"
        assert clean["Cookie"] == "[redacted]"
        assert clean["Accept"] == "json"

    def test_instance_host_drops_credentials(self) -> None:
        assert instance_host(f"https://admin:{TEST_ONLY_SECRET}@demo.invalid") == "demo.invalid"

    def test_describe_request_is_the_allowed_diagnostic_shape(self) -> None:
        assert (
            describe_request("GET", "/api/now/table/problem", 401)
            == "GET /api/now/table/problem -> 401"
        )


class TestConfigValidation:
    def test_missing_settings_raise_a_clear_error(self) -> None:
        from app.core.config import Settings

        settings = Settings(  # type: ignore[call-arg]
            database_url="postgresql+psycopg://fake-user:not-a-real-password@db.invalid/cv",
            _env_file=None,
        )

        with pytest.raises(ServiceNowConfigurationError) as excinfo:
            ServiceNowConfig.from_settings(settings)

        message = str(excinfo.value)
        assert "SERVICENOW_URL" in message
        assert "SERVICENOW_PASSWORD" in message

    def test_a_url_with_embedded_credentials_is_refused(self) -> None:
        from app.core.config import Settings

        settings = Settings(  # type: ignore[call-arg]
            database_url="postgresql+psycopg://fake-user:not-a-real-password@db.invalid/cv",
            servicenow_url=f"https://admin:{TEST_ONLY_SECRET}@demo.invalid",
            servicenow_username="fake-user",
            servicenow_password="not-a-real-servicenow-password",
            _env_file=None,
        )

        with pytest.raises(ServiceNowConfigurationError) as excinfo:
            ServiceNowConfig.from_settings(settings)

        assert TEST_ONLY_SECRET not in str(excinfo.value)
        assert "must not embed credentials" in str(excinfo.value)

    def test_config_repr_hides_credentials(self) -> None:
        config = ServiceNowConfig(
            base_url="https://demo.invalid",
            username="fake-user",
            password=TEST_ONLY_SECRET,
        )

        assert TEST_ONLY_SECRET not in repr(config)
        assert "demo.invalid" in repr(config)

    @pytest.mark.parametrize("table", ["incident", "sc_req_item", "u_custom_table"])
    def test_valid_table_names_pass(self, table: str) -> None:
        assert validate_table_name(table) == table


class TestReportRendering:
    def test_json_is_versioned_and_parseable(self) -> None:
        payload = json.loads(render_json(sample_result()))

        assert payload["discovery_schema_version"] == 1
        assert payload["source_mapping_version"] == 1
        assert payload["tables"]["changes"]["internal_name"] == "change_request"

    def test_markdown_contains_the_required_sections(self) -> None:
        markdown = render_markdown(sample_result())

        for heading in (
            "# ServiceNow Schema Discovery",
            "## Summary",
            "### Field mapping",
            "### State mapping",
            "## Naming inconsistencies resolved",
            "## Needs review",
        ):
            assert heading in markdown

    def test_markdown_records_the_naming_resolution(self) -> None:
        markdown = render_markdown(sample_result())

        assert "`request_change`" in markdown
        assert "`change_request`" in markdown
        assert "`on_updated_sys`" in markdown

    def test_markdown_marks_an_unresolved_table_explicitly(self) -> None:
        result = sample_result()
        result.tables[LogicalDataset.CHANGES].internal_name = None

        assert "UNRESOLVED" in render_markdown(result)

    def test_reports_contain_no_credentials(self) -> None:
        result = sample_result()

        rendered = render_markdown(result) + render_json(result)

        for leaked in (TEST_ONLY_SECRET, "password", "Authorization", "Basic "):
            assert leaked not in rendered


class TestAtomicWrites:
    def test_content_replaces_the_previous_file(self, tmp_path: Path) -> None:
        target = tmp_path / "discovery.json"
        target.write_text("old", encoding="utf-8")

        write_atomic(target, "new")

        assert target.read_text(encoding="utf-8") == "new"

    def test_a_failed_write_leaves_no_temporary_file(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """A crash mid-write must not leave a partial artifact behind."""
        target = tmp_path / "sub" / "discovery.json"

        def exploding_replace(*_args: object, **_kwargs: object) -> None:
            raise RuntimeError("boom")

        monkeypatch.setattr("app.services.servicenow.report.os.replace", exploding_replace)

        with pytest.raises(RuntimeError):
            write_atomic(target, "partial content")

        assert not target.exists()
        assert list(target.parent.iterdir()) == [], "temporary file must be cleaned up"

    def test_write_reports_creates_both_artifacts(self, tmp_path: Path) -> None:
        json_path, markdown_path = write_reports(sample_result(), tmp_path)

        assert json_path.exists() and markdown_path.exists()
        assert json.loads(json_path.read_text(encoding="utf-8"))["connection_ok"] is True


class TestDiscoveryCommand:
    def test_exits_with_a_configuration_code_when_not_configured(
        self, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
    ) -> None:
        from app.core.config import Settings

        monkeypatch.setattr(
            servicenow_discover,
            "get_settings",
            lambda: Settings(  # type: ignore[call-arg]
                database_url="postgresql+psycopg://fake-user:not-a-real-password@db.invalid/cv",
                _env_file=None,
            ),
        )

        exit_code = servicenow_discover.main([])

        assert exit_code == servicenow_discover.EXIT_NOT_CONFIGURED
        assert "SERVICENOW_URL" in capsys.readouterr().err

    def test_authentication_failure_writes_no_artifact(
        self, monkeypatch: pytest.MonkeyPatch, tmp_path: Path, capsys: pytest.CaptureFixture[str]
    ) -> None:
        self._patch_configured_settings(monkeypatch)

        def exploding_run(self: object) -> None:
            raise ServiceNowAuthenticationError("ServiceNow authentication failed: GET /x -> 401")

        monkeypatch.setattr(servicenow_discover.DiscoveryEngine, "run", exploding_run)

        exit_code = servicenow_discover.main(["--output-dir", str(tmp_path)])

        assert exit_code == servicenow_discover.EXIT_CONNECTION_FAILED
        assert list(tmp_path.iterdir()) == [], "a failed run must not overwrite the report"
        assert "authentication failed" in capsys.readouterr().err

    def test_connection_failure_writes_no_artifact(
        self, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
    ) -> None:
        self._patch_configured_settings(monkeypatch)

        def exploding_run(self: object) -> None:
            raise ServiceNowUnavailableError("ServiceNow is unavailable: GET /x -> 503")

        monkeypatch.setattr(servicenow_discover.DiscoveryEngine, "run", exploding_run)

        exit_code = servicenow_discover.main(["--output-dir", str(tmp_path)])

        assert exit_code == servicenow_discover.EXIT_CONNECTION_FAILED
        assert list(tmp_path.iterdir()) == []

    def test_successful_run_writes_artifacts_and_prints_no_secret(
        self, monkeypatch: pytest.MonkeyPatch, tmp_path: Path, capsys: pytest.CaptureFixture[str]
    ) -> None:
        self._patch_configured_settings(monkeypatch)
        monkeypatch.setattr(
            servicenow_discover.DiscoveryEngine, "run", lambda self: sample_result()
        )

        exit_code = servicenow_discover.main(["--output-dir", str(tmp_path)])

        assert exit_code == servicenow_discover.EXIT_OK
        assert (tmp_path / "discovery.json").exists()
        assert (tmp_path / "SCHEMA_DISCOVERY.md").exists()

        out = capsys.readouterr().out
        assert "Connection: OK" in out
        assert "change_request" in out
        assert TEST_ONLY_SECRET not in out
        assert "not-a-real-servicenow-password" not in out

    @staticmethod
    def _patch_configured_settings(monkeypatch: pytest.MonkeyPatch) -> None:
        from app.core.config import Settings

        monkeypatch.setattr(
            servicenow_discover,
            "get_settings",
            lambda: Settings(  # type: ignore[call-arg]
                database_url="postgresql+psycopg://fake-user:not-a-real-password@db.invalid/cv",
                servicenow_url="https://cloudvision-demo.invalid",
                servicenow_username="fake-user",
                servicenow_password=TEST_ONLY_SECRET,
                _env_file=None,
            ),
        )
