"""The DCI source contract as settings: what is required, and what is refused."""

from __future__ import annotations

import pytest
from pydantic import ValidationError

from app.core.config import Settings
from app.services.dci.config import DciConfigurationError, DciSourceConfig
from tests.services.dci.builders import TOKEN


def settings(**overrides: object) -> Settings:
    values: dict[str, object] = {
        "grafana_url": "https://grafana.example.test/",
        "grafana_service_account_token": TOKEN,
        "grafana_dci_dashboard_uid": "dci-dash",
        "grafana_dci_panel_ids": "7, 8",
    }
    values.update(overrides)
    return Settings(**values)  # type: ignore[arg-type]


def test_a_complete_contract() -> None:
    config = DciSourceConfig.from_settings(settings())

    assert config.base_url == "https://grafana.example.test"
    assert config.panel_ids == (7, 8)
    assert config.fields["site"] == "dc"
    assert config.family_values == {"data": "DATA", "oob": "OOB"}
    assert config.expected_site_count == 4


def test_the_defaults_are_not_configured_and_say_what_is_missing() -> None:
    with pytest.raises(DciConfigurationError) as caught:
        DciSourceConfig.from_settings(Settings())

    assert set(caught.value.missing) == {
        "GRAFANA_URL",
        "GRAFANA_SERVICE_ACCOUNT_TOKEN",
        "GRAFANA_DCI_DASHBOARD_UID",
        "GRAFANA_DCI_PANEL_IDS",
    }


def test_credentials_alone_are_not_a_configuration() -> None:
    with pytest.raises(DciConfigurationError) as caught:
        DciSourceConfig.from_settings(
            settings(grafana_dci_dashboard_uid=None, grafana_dci_panel_ids="")
        )
    assert set(caught.value.missing) == {"GRAFANA_DCI_DASHBOARD_UID", "GRAFANA_DCI_PANEL_IDS"}


@pytest.mark.parametrize(
    "url",
    ["ftp://grafana.example.test", "https://user:pw@grafana.example.test", "https://g.test/?x=1"],
)
def test_a_url_that_is_not_a_plain_http_base_is_refused(url: str) -> None:
    with pytest.raises(DciConfigurationError) as caught:
        DciSourceConfig.from_settings(settings(grafana_url=url))
    assert "pw" not in str(caught.value)


def test_panel_ids_must_be_numbers() -> None:
    with pytest.raises(ValidationError):
        settings(grafana_dci_panel_ids="7,eight")


def test_a_panel_named_twice_is_refused() -> None:
    with pytest.raises(DciConfigurationError, match="more than once"):
        DciSourceConfig.from_settings(settings(grafana_dci_panel_ids="7, 8, 7"))


@pytest.mark.parametrize(
    ("setting", "value"),
    [
        ("grafana_dci_fields", "site=dc,peer=peer,line=line,type=type"),
        ("grafana_dci_fields", "site=dc,peer=peer,line=line,type=type,status=s,colour=c"),
        ("grafana_dci_family_values", "data=DATA,mgmt=MGMT"),
        ("grafana_dci_status_values", "up=UP,flap=MAYBE"),
        ("grafana_dci_status_values", "up=UP,UP=DOWN"),
        ("grafana_dci_fields", "site"),
    ],
)
def test_a_contract_that_is_incomplete_or_ambiguous_is_refused(setting: str, value: str) -> None:
    with pytest.raises(DciConfigurationError):
        DciSourceConfig.from_settings(settings(**{setting: value}))


def test_the_token_is_not_in_the_repr() -> None:
    assert TOKEN not in repr(DciSourceConfig.from_settings(settings()))
