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

    def test_a_development_external_endpoint_needs_synthetic_only(self) -> None:
        with pytest.raises(ValidationError, match="synthetic_only"):
            settings(
                ai_llm_base_url=EXTERNAL_URL,
                ai_classifier_model=MODEL,
                ai_allow_external_dev=True,
                ai_data_policy="company_internal_allowed",
            )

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


class TestCompanyDataPermissionIsCentralised:
    """Phase 07 consults the shared property; it does not recompute it."""

    def test_the_three_way_permission_lives_in_settings(self) -> None:
        loaded = company()

        assert loaded.ai_may_send_company_data is True

    def test_a_synthetic_only_company_deployment_withholds_permission(self) -> None:
        loaded = company(ai_data_policy="synthetic_only")

        # Still a perfectly valid deployment - a smoke test inside the company
        # network - but not one that may be handed real operational content.
        assert loaded.ai_may_send_company_data is False
        assert build_classifier_gateway(loaded) is not None

    def test_a_development_deployment_never_gets_the_permission(self) -> None:
        loaded = settings(
            ai_llm_base_url=EXTERNAL_URL,
            ai_classifier_model="dev-model-alias",
            ai_allow_external_dev=True,
        )

        assert loaded.ai_may_send_company_data is False

    def test_the_sync_path_is_disabled_without_the_permission(self) -> None:
        """The hole the first Codex review found.

        An approved endpoint is not permission to send *this content* to it.
        A development gateway declared `synthetic_only` is correctly
        configured and must never receive a real change description - but
        nothing stopped the synchronisation path handing it one, because the
        permission was computed and never consulted.
        """
        loaded = settings(
            ai_llm_base_url=EXTERNAL_URL,
            ai_classifier_model="dev-model-alias",
            ai_allow_external_dev=True,
            ai_data_policy="synthetic_only",
        )

        # The gateway is buildable - the endpoint is approved.
        assert build_classifier_gateway(loaded) is not None
        # The service the sync path uses is not.
        assert build_classification_service(loaded) is None

    def test_a_synthetic_only_company_deployment_is_also_refused(self) -> None:
        # Same rule, other profile: the declaration is what decides.
        loaded = company(ai_data_policy="synthetic_only")

        assert build_classifier_gateway(loaded) is not None
        assert build_classification_service(loaded) is None

    def test_a_permitted_company_deployment_builds_the_service(self) -> None:
        assert build_classification_service(company()) is not None

    def test_a_caller_may_declare_it_sends_only_synthetic_data(self) -> None:
        """The deliberate escape hatch, and its default.

        A smoke test against a development gateway states what it will send.
        Nothing in the runtime passes this - the sync path and the backfill
        both handle real records, which is why the default is the strict one.
        """
        loaded = settings(
            ai_llm_base_url=EXTERNAL_URL,
            ai_classifier_model="dev-model-alias",
            ai_allow_external_dev=True,
            ai_data_policy="synthetic_only",
        )

        assert build_classification_service(loaded, synthetic_data_only=True) is not None
        assert build_classification_service(loaded) is None

    def test_every_runtime_caller_uses_the_strict_default(self) -> None:
        """No production path may opt out of the permission check.

        Only the factory that defines the parameter may mention it. A job or a
        service passing it would be choosing to send real records to an
        endpoint approved only for invented ones.
        """
        from pathlib import Path as _Path

        from app.core.config import BACKEND_DIR

        definition = BACKEND_DIR / "app/services/change_classification/factory.py"
        offenders = [
            f"{path.relative_to(BACKEND_DIR)}:{number}"
            for path in _Path(BACKEND_DIR / "app").rglob("*.py")
            if path != definition
            for number, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1)
            if "synthetic_data_only" in line
        ]

        assert offenders == [], f"a runtime caller bypasses the data policy: {offenders}"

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

    def test_the_classifier_consults_the_centralized_permission(self) -> None:
        """The other half: forbidding duplication is not the same as using it."""
        from app.core.config import BACKEND_DIR

        source = (BACKEND_DIR / "app/services/change_classification/factory.py").read_text(
            encoding="utf-8"
        )

        assert "ai_may_send_company_data" in source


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
