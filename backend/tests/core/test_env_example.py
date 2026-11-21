"""`.env.example` has two parts, and the second can never drift from the code.

The first part is what the company writes (the owner, 2026-11-21: "everything I really have to fill
in the closed network at the top, every default at the bottom"). The second is every other setting,
switched off, each line showing the value the code uses when the setting is absent - so that copying
the file gives a `.env` with only the first part in it, and so that a default changed in the code
and not in the example is a failing test and not a silent disagreement (the
SERVICENOW_SYNC_INTERVAL example once said 30 while the code ran 20).
"""

from __future__ import annotations

import re

import pytest

from app.core.config import Settings
from app.core.paths import REPO_ROOT

TEXT = (REPO_ROOT / ".env.example").read_text(encoding="utf-8")
PART_TWO_MARKER = "# PART 2 - DEFAULTS."

#: Read by docker-compose or by the test runner, not by the application.
NOT_SETTINGS = {
    "POSTGRES_DB",
    "POSTGRES_USER",
    "POSTGRES_PASSWORD",
    "POSTGRES_HOST_PORT",
    "EMBEDDING_HOST_PORT",
    "EMBEDDING_CACHE_DIR",
    "TEST_DATABASE_URL",
}

#: What the company writes - the lines of the first part, and nothing else.
THE_COMPANYS_LINES = [
    # 1. where it runs
    "APP_ENV",
    "DEPLOYMENT_PROFILE",
    "FRONTEND_ORIGIN",
    # 2. the database
    "POSTGRES_PASSWORD",
    "DATABASE_URL",
    # 3. ServiceNow
    "SERVICENOW_URL",
    "SERVICENOW_USERNAME",
    "SERVICENOW_PASSWORD",
    "FIRST_RESPONSE_SLA_SYS_IDS",
    # 4. Grafana
    "GRAFANA_URL",
    "GRAFANA_SERVICE_ACCOUNT_TOKEN",
    "GRAFANA_DCI_DASHBOARD_UID",
    "GRAFANA_DCI_PANEL_IDS",
    "GRAFANA_DCI_SITE_VARIABLE",
    "GRAFANA_DCI_FIELDS",
    "GRAFANA_DCI_FAMILY_VALUES",
    "GRAFANA_DCI_STATUS_VALUES",
    "DCI_EXPECTED_SITE_COUNT",
    # 5. AI
    "AI_LLM_BASE_URL",
    "AI_LLM_API_KEY",
    "AI_CLASSIFIER_MODEL",
    "AI_ASSISTANT_MODEL",
    "AI_INTERNAL_HOST_ALLOWLIST",
    "AI_DATA_POLICY",
    "EMBEDDING_BACKEND",
    "EMBEDDING_BASE_URL",
    "EMBEDDING_MODEL",
    "EMBEDDING_DIMENSION",
]

part_one, _, part_two = TEXT.partition(PART_TWO_MARKER)


def written(part: str) -> list[tuple[str, str]]:
    return re.findall(r"^([A-Z][A-Z0-9_]+)=(.*)$", part, re.MULTILINE)


def switched_off(part: str) -> list[tuple[str, str]]:
    """`# NAME=value` lines; the last of a name wins (a comment may show an example above it)."""
    found: dict[str, str] = {}
    for name, value in re.findall(r"^# ([A-Z][A-Z0-9_]+)=(.*)$", part, re.MULTILINE):
        found[name] = value
    return list(found.items())


class TestTheTwoParts:
    def test_the_file_has_both_parts_in_that_order(self) -> None:
        assert part_two, "the second part is gone"
        assert "# PART 1 - WRITE THESE" in part_one

    def test_the_first_part_is_exactly_what_the_company_writes(self) -> None:
        assert [name for name, _ in written(part_one)] == THE_COMPANYS_LINES

    def test_the_second_part_writes_nothing(self) -> None:
        # Every line of it is switched off: a copy of the file starts with the first part alone.
        assert written(part_two) == []

    def test_the_company_must_fill_these_and_they_start_empty(self) -> None:
        # A credential, an address or an identifier of the company is never written in the template.
        values = dict(written(part_one))
        for name in (
            "SERVICENOW_URL",
            "SERVICENOW_USERNAME",
            "SERVICENOW_PASSWORD",
            "FIRST_RESPONSE_SLA_SYS_IDS",
            "GRAFANA_URL",
            "GRAFANA_SERVICE_ACCOUNT_TOKEN",
            "GRAFANA_DCI_DASHBOARD_UID",
            "GRAFANA_DCI_PANEL_IDS",
            "GRAFANA_DCI_SITE_VARIABLE",
            "AI_LLM_BASE_URL",
            "AI_LLM_API_KEY",
            "AI_CLASSIFIER_MODEL",
            "AI_ASSISTANT_MODEL",
            "AI_INTERNAL_HOST_ALLOWLIST",
            "EMBEDDING_BASE_URL",
            "EMBEDDING_MODEL",
            "EMBEDDING_DIMENSION",
        ):
            assert values[name] == "", f"{name} is written in the template"

    def test_every_line_of_the_first_part_names_a_setting_the_application_reads(self) -> None:
        known = {name.upper() for name in Settings.model_fields}
        unknown = {name for name, _ in written(part_one)} - known - NOT_SETTINGS

        assert unknown == set()


class TestTheDefaultsAreTheCodesDefaults:
    SWITCHED_OFF = switched_off(part_two)

    def test_there_are_defaults_to_check(self) -> None:
        assert len(self.SWITCHED_OFF) > 80

    def test_every_switched_off_line_names_a_setting_the_application_reads(self) -> None:
        known = {name.upper() for name in Settings.model_fields}
        unknown = {name for name, _ in self.SWITCHED_OFF} - known - NOT_SETTINGS

        assert unknown == set()

    @pytest.mark.parametrize(
        ("name", "value"),
        [pair for pair in SWITCHED_OFF if pair[0] not in NOT_SETTINGS and pair[1].strip() != ""],
    )
    def test_the_value_it_shows_is_the_value_the_code_uses(
        self, name: str, value: str, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setenv("DATABASE_URL", "postgresql+psycopg://u:p@127.0.0.1:5433/example")
        # The test run pins a few settings in its environment (a zone, a browser requirement): the
        # baseline is the code without this one, so what it is compared with is the code's default.
        monkeypatch.delenv(name, raising=False)
        baseline = Settings(_env_file=None)  # type: ignore[call-arg]
        monkeypatch.setenv(name, value.strip())

        shown = Settings(_env_file=None)  # type: ignore[call-arg]

        field = name.lower()
        assert getattr(shown, field) == getattr(baseline, field), (
            f"{name}={value} in .env.example is not what the code does when it is absent"
        )

    def test_a_blank_default_is_a_default_that_holds_nothing(self) -> None:
        # `# NAME=` shows an empty setting: the code's own default must be empty too, or the line
        # would claim "nothing" where the code holds a value. (The field's declared default, not an
        # instance: the test run pins a few settings in its environment.)
        for name, value in self.SWITCHED_OFF:
            if name in NOT_SETTINGS or value.strip() != "":
                continue
            field = Settings.model_fields[name.lower()]
            held = field.get_default(call_default_factory=True)
            assert held in (None, "", (), [], {}), (
                f"{name} is shown empty but the code holds {held!r}"
            )
