"""Where the classifier's gateway comes from, and what decides it may exist.

The point of this file is a boundary, not a feature: by the time a gateway is
built, whether it is *allowed* has already been decided once, at settings
validation, by `app.core.ai_policy`. Nothing here re-decides it, and these
tests fail if anything starts to.
"""

from __future__ import annotations

from typing import Any

import pytest
from pydantic import ValidationError

from app.core.ai_policy import AIDataPolicy, DeploymentProfile
from app.core.config import Settings
from app.services.ai.factory import build_classifier_gateway, gateway_config
from app.services.ai.litellm_gateway import LiteLLMGateway
from app.services.change_classification.factory import (
    build_classification_model,
    build_classification_service,
)

DSN = "postgresql+psycopg://user:not-a-real-password@127.0.0.1:5432/cloudvision"
COMPANY_HOST = "models.ai-services.company-name"
COMPANY_URL = f"https://{COMPANY_HOST}/v1"
EXTERNAL_URL = "https://api.external-llm.example/v1"
LOCAL_URL = "http://127.0.0.1:11434"
SECRET = "sk-not-a-real-key-0123456789"
MODEL = "qwen3.6-27B-FP8"


def settings(**overrides: Any) -> Settings:
    return Settings(database_url=DSN, **overrides)


def company(**overrides: Any) -> Settings:
    base: dict[str, Any] = {
        "deployment_profile": "company",
        "ai_internal_host_allowlist": COMPANY_HOST,
        "ai_data_policy": "company_internal_allowed",
        "ai_llm_base_url": COMPANY_URL,
        "ai_classifier_model": MODEL,
        "ai_llm_api_key": SECRET,
    }
    base.update(overrides)
    return settings(**base)


class TestPolicyDecidesBeforeConstruction:
    """A gateway that exists is a gateway the policy already approved."""

    def test_a_company_approved_internal_endpoint_builds(self) -> None:
        gateway = build_classifier_gateway(company())

        assert isinstance(gateway, LiteLLMGateway)
        assert gateway.model_id == MODEL

    def test_a_company_public_endpoint_never_reaches_construction(self) -> None:
        # It fails at settings validation, so there is no Settings object to
        # hand to the factory at all.
        with pytest.raises(ValidationError, match="AI_INTERNAL_HOST_ALLOWLIST"):
            company(ai_llm_base_url="https://api.openai.com/v1")

    def test_a_development_external_endpoint_needs_the_opt_in(self) -> None:
        with pytest.raises(ValidationError, match="AI_ALLOW_EXTERNAL_DEV"):
            settings(ai_llm_base_url=EXTERNAL_URL, ai_classifier_model=MODEL)

    def test_a_development_external_endpoint_needs_only_the_opt_in(self) -> None:
        """The data policy stopped gating the endpoint in Phase 15.1.

        Requiring `synthetic_only` here made a statement about the data into a
        startup-time permission for a URL, and refused a correctly configured
        runtime over what its records held.
        """
        loaded = settings(
            ai_llm_base_url=EXTERNAL_URL,
            ai_classifier_model=MODEL,
            ai_allow_external_dev=True,
            ai_data_policy="company_internal_allowed",
        )

        assert loaded.ai_llm_base_url == EXTERNAL_URL

    def test_a_development_external_endpoint_builds_when_policy_allows(self) -> None:
        loaded = settings(
            ai_llm_base_url=EXTERNAL_URL,
            ai_classifier_model="dev-model-alias",
            ai_allow_external_dev=True,
            ai_data_policy="synthetic_only",
        )

        gateway = build_classifier_gateway(loaded)

        assert gateway is not None
        assert gateway.model_id == "dev-model-alias"

    def test_malformed_configuration_fails_at_validation_not_at_classification(
        self,
    ) -> None:
        """The whole reason the policy runs at start-up.

        Discovering a bad endpoint on the first classification means
        discovering it after the first record was already handed over.
        """
        with pytest.raises(ValidationError, match="invalid port"):
            company(ai_llm_base_url=f"https://{COMPANY_HOST}:not-a-port/v1")

        with pytest.raises(ValidationError, match="could not be parsed"):
            company(ai_llm_base_url="https://ex＃ample.com/v1")


class TestNoGatewayIsAnOrdinaryState:
    """CloudVision must be fully operable with no model at all."""

    def test_no_endpoint_configured_yields_no_gateway(self) -> None:
        assert gateway_config(settings()) is None
        assert build_classifier_gateway(settings()) is None

    def test_no_classifier_alias_yields_no_gateway(self) -> None:
        # An endpoint without a classifier model is configured for some other
        # consumer; the classifier has nothing to call.
        loaded = settings(ai_llm_base_url=LOCAL_URL)

        assert gateway_config(loaded) is not None
        assert build_classifier_gateway(loaded) is None

    def test_the_service_is_none_rather_than_a_failing_stub(self) -> None:
        assert build_classification_service(settings()) is None
        assert build_classification_model(settings()) is None

    def test_a_configured_service_is_built(self) -> None:
        service = build_classification_service(company())

        assert service is not None


class TestConfigurationDecidesWhetherTheClassifierRuns:
    """Phase 15.1: an endpoint and a model, and nothing else.

    This block used to hold the content-permission rule - a development
    gateway declared `synthetic_only` could be built but not *used*, because
    the service refused to hand it a real change description. That rule is
    gone. It blocked a correctly configured runtime over what its records
    contained, and it bound only the classifier: the assistant sent the same
    two fields to the same service as retrieved evidence, and the embedding
    backend sent the whole corpus, neither of them checked.

    What survives is the part that was always about configuration.
    """

    def test_an_endpoint_and_a_model_are_enough(self) -> None:
        loaded = settings(
            ai_llm_base_url=EXTERNAL_URL,
            ai_classifier_model="dev-model-alias",
            ai_allow_external_dev=True,
            ai_data_policy="synthetic_only",
        )

        assert build_classifier_gateway(loaded) is not None
        assert build_classification_service(loaded) is not None

    def test_a_company_deployment_builds_the_service(self) -> None:
        assert build_classification_service(company()) is not None

    def test_a_synthetic_only_company_deployment_also_builds_it(self) -> None:
        """The declaration describes the data; it does not withhold a model."""
        loaded = company(ai_data_policy="synthetic_only")

        assert build_classifier_gateway(loaded) is not None
        assert build_classification_service(loaded) is not None

    def test_no_model_alias_means_no_service(self) -> None:
        """One of the two remaining reasons to return None."""
        loaded = settings(ai_llm_base_url=LOCAL_URL)

        assert build_classification_service(loaded) is None

    def test_no_endpoint_means_no_service(self) -> None:
        """And the other. Both are ordinary states, not failures."""
        assert build_classification_service(settings(ai_classifier_model="alias")) is None

    def test_the_removed_permission_is_not_reimplemented_anywhere(self) -> None:
        """A rule deleted in one place and re-derived in another is not deleted.

        `synthetic_data_only` was the parameter the content check hung from,
        and nothing may reintroduce it - a caller passing it would be
        reasoning about content permission that the runtime no longer has.
        """
        from pathlib import Path as _Path

        from app.core.config import BACKEND_DIR

        offenders = [
            f"{path.relative_to(BACKEND_DIR)}:{number}"
            for path in _Path(BACKEND_DIR / "app").rglob("*.py")
            for number, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1)
            if "synthetic_data_only" in line or "ai_classifier_may_send_content" in line
        ]

        assert offenders == [], f"the removed content rule is back: {offenders}"

    def test_the_classifier_package_does_not_reimplement_the_rule(self) -> None:
        """Three conditions in one place, not three places.

        Reading `ai_data_policy` to *report* which policy refused is fine and
        useful. Comparing it against a profile or an enum member to re-derive
        the permission is the duplication this forbids - that is the shape
        that drifts out of step with the original.
        """
        import pkgutil
        from pathlib import Path as _Path

        import app.services.change_classification as package

        root = _Path(package.__file__).parent
        offenders = [
            module.name
            for module in pkgutil.iter_modules([str(root)])
            for text in [(root / f"{module.name}.py").read_text(encoding="utf-8")]
            if "COMPANY_INTERNAL_ALLOWED" in text
            or "DeploymentProfile." in text
            or "AIDataPolicy." in text
        ]

        assert offenders == [], f"deployment policy duplicated in {offenders}"

    def test_the_classifier_holds_no_content_rule_of_its_own(self) -> None:
        """The other half: nothing re-derives what was centrally removed."""
        from app.core.config import BACKEND_DIR

        source = (BACKEND_DIR / "app/services/change_classification/factory.py").read_text(
            encoding="utf-8"
        )

        assert "ai_may_send_company_data" not in source
        assert "COMPANY_INTERNAL_ALLOWED" not in source


class TestSecretsStayOut:
    def test_the_key_is_absent_from_the_gateway_config(self) -> None:
        config = gateway_config(company())

        assert config is not None
        assert SECRET not in repr(config)
        assert not any("key" in field for field in vars(config))

    def test_the_key_is_absent_from_sanitized_diagnostics(self) -> None:
        summary = company().safe_summary()

        assert SECRET not in str(summary)
        assert summary["ai_llm_endpoint"] == f"https://{COMPANY_HOST}"

    def test_the_raw_url_is_absent_from_generic_rendering(self) -> None:
        loaded = company(ai_llm_base_url=f"{COMPANY_URL}/{SECRET}")

        assert SECRET not in repr(loaded)
        assert SECRET not in loaded.model_dump_json()


class TestNoStartupNetwork:
    def test_building_the_service_opens_no_socket(self, monkeypatch: Any) -> None:
        """Configuration is never a network operation.

        No model listing, no reachability probe, no completion.
        """
        import socket

        def explode(*_args: Any, **_kwargs: Any) -> None:
            raise AssertionError("building the classifier must not open a socket")

        monkeypatch.setattr(socket.socket, "connect", explode)
        monkeypatch.setattr(socket, "create_connection", explode)
        monkeypatch.setattr(socket, "getaddrinfo", explode)

        assert build_classification_service(company()) is not None

    def test_the_enums_are_the_shared_ones(self) -> None:
        # Guards against a parallel copy drifting out of step.
        assert company().deployment_profile is DeploymentProfile.COMPANY
        assert company().ai_data_policy is AIDataPolicy.COMPANY_INTERNAL_ALLOWED
