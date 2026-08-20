"""Where CloudVision may send text for inference.

Every test here is a policy question answered at settings-validation time,
with no network involved. That is the whole design: an endpoint nobody
approved must fail before the first record is sent, not on the first request.
"""

from __future__ import annotations

from typing import Any

import pytest
from pydantic import ValidationError

from app.core.ai_policy import (
    AIDataPolicy,
    AIPolicyError,
    DeploymentProfile,
    host_matches,
    normalise_host,
    sanitise_endpoint,
    validate_llm_endpoint,
)
from app.core.config import Settings

DSN = "postgresql+psycopg://user:not-a-real-password@127.0.0.1:5432/cloudvision"

COMPANY_HOST = "models.ai-services.company-name"
COMPANY_URL = f"https://{COMPANY_HOST}/v1"
EXTERNAL_URL = "https://api.external-llm.example/v1"
LOCAL_URL = "http://127.0.0.1:11434"

SECRET = "sk-not-a-real-key-0123456789"


def settings(**overrides: Any) -> Settings:
    return Settings(database_url=DSN, **overrides)


def company(**overrides: Any) -> Settings:
    base: dict[str, Any] = {
        "deployment_profile": "company",
        "ai_internal_host_allowlist": COMPANY_HOST,
        "ai_data_policy": "company_internal_allowed",
    }
    base.update(overrides)
    return settings(**base)


def rejects(**overrides: Any) -> str:
    with pytest.raises(ValidationError) as caught:
        settings(**overrides)
    return str(caught.value)


class TestProfile:
    def test_development_is_the_default(self) -> None:
        assert settings().deployment_profile is DeploymentProfile.DEVELOPMENT

    def test_an_unknown_profile_is_refused(self) -> None:
        # Not coerced, not defaulted. A typo must not silently downgrade the
        # boundary to whichever profile happens to be laxer.
        assert "development" in rejects(deployment_profile="staging")

    def test_the_profile_is_never_inferred(self) -> None:
        """It comes from configuration and nothing else.

        Inferring it from a hostname, from internet reachability, or from
        whether a key happens to be set would make the security boundary
        depend on the environment it is meant to constrain.
        """
        assert company().deployment_profile is DeploymentProfile.COMPANY
        assert settings(deployment_profile="development").deployment_profile is (
            DeploymentProfile.DEVELOPMENT
        )


class TestNoGatewayConfigured:
    def test_the_default_configures_no_ai_at_all(self) -> None:
        # Not an error. Deterministic ingestion and the dashboards never need
        # a model, so "no gateway" has to be an ordinary, working state.
        loaded = settings()

        assert loaded.ai_llm_base_url is None
        assert loaded.ai_llm_is_configured is False
        assert loaded.embedding_backend == "disabled"

    def test_an_unconfigured_gateway_skips_policy_entirely(self) -> None:
        assert company(ai_llm_base_url=None).ai_llm_is_configured is False


class TestDevelopmentPolicy:
    def test_a_local_endpoint_needs_no_opt_in(self) -> None:
        # Nothing leaves the machine, so there is nothing to consent to.
        assert settings(ai_llm_base_url=LOCAL_URL).ai_llm_is_configured is True

    def test_an_external_endpoint_without_opt_in_is_refused(self) -> None:
        """Setting the URL is not consent."""
        message = rejects(ai_llm_base_url=EXTERNAL_URL)

        assert "AI_ALLOW_EXTERNAL_DEV" in message

    def test_an_external_endpoint_with_opt_in_but_wrong_data_policy_is_refused(
        self,
    ) -> None:
        message = rejects(
            ai_llm_base_url=EXTERNAL_URL,
            ai_allow_external_dev=True,
            ai_data_policy="company_internal_allowed",
        )

        assert "synthetic_only" in message

    def test_an_external_endpoint_with_opt_in_and_synthetic_policy_is_accepted(
        self,
    ) -> None:
        loaded = settings(
            ai_llm_base_url=EXTERNAL_URL,
            ai_allow_external_dev=True,
            ai_data_policy="synthetic_only",
        )

        assert loaded.ai_data_policy is AIDataPolicy.SYNTHETIC_ONLY

    def test_the_data_policy_is_never_silently_downgraded(self) -> None:
        # The default is the strict one, so forgetting to set it cannot
        # widen what may be sent.
        assert settings().ai_data_policy is AIDataPolicy.SYNTHETIC_ONLY

    def test_an_explicitly_allowlisted_host_needs_no_opt_in(self) -> None:
        # An approved internal endpoint reachable from a developer machine.
        loaded = settings(ai_llm_base_url=COMPANY_URL, ai_internal_host_allowlist=COMPANY_HOST)

        assert loaded.ai_llm_is_configured is True


class TestCompanyPolicy:
    def test_an_allowlisted_internal_endpoint_is_accepted(self) -> None:
        assert company(ai_llm_base_url=COMPANY_URL).ai_llm_is_configured is True

    def test_a_public_endpoint_is_refused(self) -> None:
        message = company_rejects(ai_llm_base_url="https://api.openai.com/v1")

        assert "AI_INTERNAL_HOST_ALLOWLIST" in message

    def test_a_host_outside_the_allowlist_is_refused(self) -> None:
        message = company_rejects(ai_llm_base_url="https://other.internal.example/v1")

        assert "not in AI_INTERNAL_HOST_ALLOWLIST" in message

    def test_a_lookalike_suffix_is_refused(self) -> None:
        """The reason host comparison is not a substring test.

        `"company-name" in hostname` accepts an attacker-controlled domain
        that merely contains the string.
        """
        message = company_rejects(ai_llm_base_url=f"https://{COMPANY_HOST}.attacker.example/v1")

        assert "not in AI_INTERNAL_HOST_ALLOWLIST" in message

    def test_an_empty_allowlist_is_refused_rather_than_allowing_everything(self) -> None:
        # There is no allow-all fallback. An empty allowlist means nobody has
        # said which endpoint is approved.
        message = rejects(
            deployment_profile="company",
            ai_data_policy="company_internal_allowed",
            ai_llm_base_url=COMPANY_URL,
        )

        assert "no allow-all fallback" in message

    def test_plain_http_to_an_internal_host_is_refused(self) -> None:
        message = company_rejects(ai_llm_base_url=f"http://{COMPANY_HOST}/v1")

        assert "https" in message

    def test_a_synthetic_only_data_policy_is_accepted(self) -> None:
        """Running a smoke test inside the company network is ordinary.

        The data policy answers *what* may be sent; the profile answers
        *where* CloudVision runs. Refusing the strict policy here would block
        a legitimate synthetic integration test, and would be using a data
        declaration to guess which `.env` file somebody copied - which is the
        endpoint policy's job, not this field's.
        """
        loaded = company(ai_llm_base_url=COMPANY_URL, ai_data_policy="synthetic_only")

        assert loaded.ai_data_policy is AIDataPolicy.SYNTHETIC_ONLY
        assert loaded.ai_llm_is_configured is True

    def test_the_opt_in_flag_does_not_unlock_a_public_endpoint(self) -> None:
        # Company mode is not development with a switch. The external opt-in
        # has no meaning here at all.
        message = company_rejects(
            ai_llm_base_url="https://api.openai.com/v1", ai_allow_external_dev=True
        )

        assert "AI_INTERNAL_HOST_ALLOWLIST" in message


def company_rejects(**overrides: Any) -> str:
    with pytest.raises(ValidationError) as caught:
        company(**overrides)
    return str(caught.value)


class TestHostMatching:
    @pytest.mark.parametrize(
        ("host", "allowed"),
        [
            ("models.ai.example", True),
            ("MODELS.AI.EXAMPLE", True),
            ("models.ai.example.", True),
            ("models.ai.example.attacker.test", False),
            ("notmodels.ai.example", False),
            ("ai.example", False),
            ("", False),
        ],
    )
    def test_exact_entries_match_only_the_exact_host(self, host: str, allowed: bool) -> None:
        assert host_matches(host, ("models.ai.example",)) is allowed

    @pytest.mark.parametrize(
        ("host", "allowed"),
        [
            ("models.ai-services.example", True),
            ("a.b.ai-services.example", True),
            ("ai-services.example", False),
            ("notai-services.example", False),
        ],
    )
    def test_a_suffix_entry_matches_only_at_a_label_boundary(
        self, host: str, allowed: bool
    ) -> None:
        # The leading dot is what makes the rule safe.
        assert host_matches(host, (".ai-services.example",)) is allowed

    def test_an_empty_allowlist_matches_nothing(self) -> None:
        assert host_matches("anything.example", ()) is False

    def test_blank_entries_are_ignored_rather_than_matching_everything(self) -> None:
        assert host_matches("anything.example", ("", "  ")) is False

    def test_normalisation_is_case_and_root_dot_insensitive(self) -> None:
        assert normalise_host("  Models.Example.  ") == "models.example"
        assert normalise_host("[::1]") == "::1"


class TestNoDnsTrust:
    def test_validation_makes_no_dns_call(self, monkeypatch: Any) -> None:
        """An endpoint is not approved because a name resolves privately today.

        That is a rebinding hole, and it makes validation depend on where the
        process happens to be running rather than on what was approved.
        """
        import socket

        def explode(*_args: Any, **_kwargs: Any) -> None:
            raise AssertionError("AI policy validation must not resolve a hostname")

        monkeypatch.setattr(socket, "getaddrinfo", explode)
        monkeypatch.setattr(socket.socket, "connect", explode)

        company(ai_llm_base_url=COMPANY_URL)
        settings(ai_llm_base_url=LOCAL_URL)
        with pytest.raises(ValidationError):
            settings(ai_llm_base_url=EXTERNAL_URL)

    def test_a_private_looking_name_is_still_not_allowlisted(self) -> None:
        # Even a name that would resolve to RFC1918 must be named explicitly.
        message = company_rejects(ai_llm_base_url="https://ollama.internal/v1")

        assert "not in AI_INTERNAL_HOST_ALLOWLIST" in message


class TestCredentialSafety:
    def test_a_url_with_userinfo_is_refused(self) -> None:
        message = rejects(ai_llm_base_url=f"https://user:{SECRET}@{COMPANY_HOST}/v1")

        assert "must not embed credentials" in message

    def test_the_refusal_does_not_echo_the_credential(self) -> None:
        message = rejects(ai_llm_base_url=f"https://user:{SECRET}@{COMPANY_HOST}/v1")

        assert SECRET not in message

    def test_the_api_key_is_absent_from_repr(self) -> None:
        loaded = settings(ai_llm_base_url=LOCAL_URL, ai_llm_api_key=SECRET)

        assert SECRET not in repr(loaded)
        assert SECRET not in str(loaded)

    def test_the_api_key_is_absent_from_sanitized_diagnostics(self) -> None:
        loaded = settings(ai_llm_base_url=LOCAL_URL, ai_llm_api_key=SECRET)
        summary = loaded.safe_summary()

        assert SECRET not in str(summary)
        assert not any("key" in key for key in summary)

    def test_the_api_key_is_registered_as_a_secret_environment_variable(self) -> None:
        from app.core.config import SECRET_ENV_KEYS

        assert "AI_LLM_API_KEY" in SECRET_ENV_KEYS

    def test_diagnostics_report_the_host_without_the_path(self) -> None:
        # A gateway URL can carry a deployment key in its path.
        loaded = settings(
            ai_llm_base_url=f"https://{COMPANY_HOST}/v1/{SECRET}",
            ai_internal_host_allowlist=COMPANY_HOST,
        )
        summary = loaded.safe_summary()

        assert summary["ai_llm_endpoint"] == f"https://{COMPANY_HOST}"
        assert SECRET not in str(summary)

    def test_sanitising_keeps_the_port_and_drops_userinfo(self) -> None:
        assert sanitise_endpoint("http://127.0.0.1:11434/v1") == "http://127.0.0.1:11434"
        assert sanitise_endpoint(f"https://u:{SECRET}@h.example/x") == "https://h.example"
        assert sanitise_endpoint(None) is None


class TestDiagnostics:
    def test_the_summary_reports_profile_and_capability(self) -> None:
        summary = company(ai_llm_base_url=COMPANY_URL).safe_summary()

        assert summary["deployment_profile"] == "company"
        assert summary["ai_llm_gateway_type"] == "litellm"
        assert summary["ai_llm_configured"] is True
        assert summary["ai_data_policy"] == "company_internal_allowed"
        assert summary["embedding_backend"] == "disabled"

    def test_an_unconfigured_gateway_reports_an_empty_endpoint(self) -> None:
        summary = settings().safe_summary()

        assert summary["ai_llm_configured"] is False
        assert summary["ai_llm_endpoint"] == ""


class TestEmbeddingSeparation:
    def test_the_embedding_backend_is_configured_independently(self) -> None:
        """A local embedding model is not forced through LiteLLM.

        They are different capabilities with different transports, and
        coupling them would make the company deployment's local embedding
        model depend on the LLM gateway being up.
        """
        loaded = settings(
            ai_llm_base_url=LOCAL_URL,
            embedding_backend="local",
            embedding_model="Multilingual-e5-Large-Instruct",
        )

        assert loaded.embedding_backend == "local"
        assert loaded.ai_llm_base_url == LOCAL_URL

    def test_an_embedding_backend_needs_no_llm_gateway(self) -> None:
        loaded = settings(embedding_backend="local")

        assert loaded.ai_llm_is_configured is False
        assert loaded.embedding_backend == "local"


class TestPolicyFunctionDirectly:
    def test_a_non_http_scheme_is_refused(self) -> None:
        with pytest.raises(AIPolicyError, match="http or https"):
            validate_llm_endpoint(
                "ftp://models.example/v1",
                profile=DeploymentProfile.DEVELOPMENT,
                allow_external_dev=True,
                data_policy=AIDataPolicy.SYNTHETIC_ONLY,
                internal_allowlist=(),
            )

    def test_a_url_without_a_host_is_refused(self) -> None:
        with pytest.raises(AIPolicyError, match="no host"):
            validate_llm_endpoint(
                "https:///v1",
                profile=DeploymentProfile.DEVELOPMENT,
                allow_external_dev=True,
                data_policy=AIDataPolicy.SYNTHETIC_ONLY,
                internal_allowlist=(),
            )


class TestNoInferenceHappens:
    def test_loading_settings_opens_no_socket(self, monkeypatch: Any) -> None:
        """Configuration must never be a network operation.

        No model listing, no reachability probe, no /chat/completions.
        """
        import socket

        def explode(*_args: Any, **_kwargs: Any) -> None:
            raise AssertionError("settings loading must not open a socket")

        monkeypatch.setattr(socket.socket, "connect", explode)
        monkeypatch.setattr(socket, "create_connection", explode)

        company(ai_llm_base_url=COMPANY_URL, ai_llm_api_key=SECRET)

    def test_the_contracts_package_imports_without_a_client(self) -> None:
        import app.services.ai as ai

        # Protocols only: nothing here can be called into a request.
        assert not hasattr(ai.LLMGateway, "chat")
        assert not hasattr(ai.EmbeddingBackend, "embed")

    def test_the_gateway_config_carries_no_secret(self) -> None:
        from app.services.ai import LLMGatewayConfig

        config = LLMGatewayConfig(gateway_type="litellm", base_url=COMPANY_URL)

        assert not any("key" in field for field in vars(config))
        assert SECRET not in repr(config)


class TestServiceNowIsolation:
    def test_configuring_a_post_based_gateway_grants_servicenow_nothing(self) -> None:
        """LiteLLM uses POST. ServiceNow must remain GET-only regardless.

        Network-method policy is adapter-scoped, so "POST is allowed" can
        never become a global statement.
        """
        from app.services.servicenow.client import ServiceNowClient

        company(ai_llm_base_url=COMPANY_URL, ai_llm_api_key=SECRET)

        for method in ("post", "patch", "put", "delete"):
            assert not hasattr(ServiceNowClient, method)

    def test_the_read_only_guard_is_untouched_by_ai_configuration(self) -> None:
        from app.services.servicenow.client import ReadOnlyTransport

        assert ReadOnlyTransport is not None


class TestRepositoryExposure:
    """Guards that live in files rather than in code."""

    def test_the_frontend_env_example_exposes_no_ai_configuration(self) -> None:
        """Vite inlines every VITE_* variable into the browser bundle.

        An AI key reaching that file would be published to every visitor.
        """
        from app.core.config import REPO_ROOT

        content = (REPO_ROOT / "frontend" / ".env.example").read_text(encoding="utf-8")
        exposed = {
            line.split("=", 1)[0].strip()
            for line in content.splitlines()
            if line.strip() and not line.strip().startswith("#") and "=" in line
        }

        assert exposed == {"VITE_API_BASE_URL"}
        for forbidden in ("AI_LLM_API_KEY", "AI_LLM_BASE_URL", "DEPLOYMENT_PROFILE"):
            assert forbidden not in content

    def test_the_backend_env_example_holds_placeholders_only(self) -> None:
        from app.core.config import REPO_ROOT

        lines = (REPO_ROOT / ".env.example").read_text(encoding="utf-8").splitlines()
        values = {
            line.split("=", 1)[0].strip(): line.split("=", 1)[1].strip()
            for line in lines
            if line.strip() and not line.strip().startswith("#") and "=" in line
        }

        assert values["AI_LLM_API_KEY"] == ""
        assert values["AI_LLM_BASE_URL"] == ""
        assert values["AI_INTERNAL_HOST_ALLOWLIST"] == ""
        # The safe defaults are the strict ones.
        assert values["DEPLOYMENT_PROFILE"] == "development"
        assert values["AI_ALLOW_EXTERNAL_DEV"] == "false"
        assert values["AI_DATA_POLICY"] == "synthetic_only"
        assert values["EMBEDDING_BACKEND"] == "disabled"

    def test_every_new_ai_variable_is_documented_in_the_env_example(self) -> None:
        from app.core.config import REPO_ROOT

        content = (REPO_ROOT / ".env.example").read_text(encoding="utf-8")
        for name in (
            "DEPLOYMENT_PROFILE",
            "AI_LLM_GATEWAY_TYPE",
            "AI_LLM_BASE_URL",
            "AI_LLM_API_KEY",
            "AI_CLASSIFIER_MODEL",
            "AI_ASSISTANT_MODEL",
            "AI_ALLOW_EXTERNAL_DEV",
            "AI_DATA_POLICY",
            "AI_INTERNAL_HOST_ALLOWLIST",
            "EMBEDDING_BACKEND",
            "EMBEDDING_MODEL",
            "EMBEDDING_BASE_URL",
        ):
            assert f"\n{name}=" in content, f"{name} missing from .env.example"


class TestPolicyAndProfileAreOrthogonal:
    """`AI_DATA_POLICY` and `DEPLOYMENT_PROFILE` answer different questions.

    *What* may be sent, and *where* it may go. Each of the five cases below
    fixes one combination so neither field can quietly start standing in for
    the other.
    """

    def test_company_internal_endpoint_with_synthetic_only_is_accepted(self) -> None:
        # 1. A smoke test inside the company network.
        loaded = company(ai_llm_base_url=COMPANY_URL, ai_data_policy="synthetic_only")

        assert loaded.ai_data_policy is AIDataPolicy.SYNTHETIC_ONLY

    def test_company_internal_endpoint_with_company_data_allowed_is_accepted(self) -> None:
        # 2. The real company deployment.
        loaded = company(ai_llm_base_url=COMPANY_URL, ai_data_policy="company_internal_allowed")

        assert loaded.ai_data_policy is AIDataPolicy.COMPANY_INTERNAL_ALLOWED

    def test_development_external_endpoint_with_company_data_allowed_is_refused(
        self,
    ) -> None:
        # 3. The combination that would send real operational content to a
        # public gateway. Opt-in does not buy it.
        message = rejects(
            ai_llm_base_url=EXTERNAL_URL,
            ai_allow_external_dev=True,
            ai_data_policy="company_internal_allowed",
        )

        assert "synthetic_only" in message

    def test_development_external_endpoint_with_opt_in_and_synthetic_only_is_accepted(
        self,
    ) -> None:
        # 4. The only way an external gateway is ever usable.
        loaded = settings(
            ai_llm_base_url=EXTERNAL_URL,
            ai_allow_external_dev=True,
            ai_data_policy="synthetic_only",
        )

        assert loaded.ai_llm_is_configured is True

    @pytest.mark.parametrize("data_policy", ["synthetic_only", "company_internal_allowed"])
    def test_company_external_endpoint_is_refused_whatever_the_data_policy(
        self, data_policy: str
    ) -> None:
        # 5. The endpoint policy is what catches a misplaced configuration,
        # and no data declaration softens it.
        message = rejects(
            deployment_profile="company",
            ai_internal_host_allowlist=COMPANY_HOST,
            ai_llm_base_url=EXTERNAL_URL,
            ai_data_policy=data_policy,
        )

        assert "not in AI_INTERNAL_HOST_ALLOWLIST" in message

    def test_the_opt_in_flag_is_meaningless_in_company_mode(self) -> None:
        message = rejects(
            deployment_profile="company",
            ai_internal_host_allowlist=COMPANY_HOST,
            ai_llm_base_url=EXTERNAL_URL,
            ai_data_policy="company_internal_allowed",
            ai_allow_external_dev=True,
        )

        assert "not in AI_INTERNAL_HOST_ALLOWLIST" in message


class TestCompanyDataPermission:
    """The conjunction that actually authorises real operational content."""

    def test_all_three_conditions_together_permit_it(self) -> None:
        loaded = company(ai_llm_base_url=COMPANY_URL, ai_data_policy="company_internal_allowed")

        assert loaded.ai_may_send_company_data is True

    def test_a_synthetic_only_policy_withholds_it(self) -> None:
        assert (
            company(
                ai_llm_base_url=COMPANY_URL, ai_data_policy="synthetic_only"
            ).ai_may_send_company_data
            is False
        )

    def test_the_development_profile_withholds_it(self) -> None:
        # Even against a local model, and even with the permissive policy:
        # real operational content is a company-profile decision.
        loaded = settings(ai_llm_base_url=LOCAL_URL, ai_data_policy="company_internal_allowed")

        assert loaded.ai_may_send_company_data is False

    def test_no_configured_gateway_withholds_it(self) -> None:
        loaded = settings(
            deployment_profile="company",
            ai_internal_host_allowlist=COMPANY_HOST,
            ai_data_policy="company_internal_allowed",
        )

        assert loaded.ai_may_send_company_data is False
