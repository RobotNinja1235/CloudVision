"""Where CloudVision may send text for inference.

Every test here is a policy question answered at settings-validation time,
with no network involved. That is the whole design: an endpoint nobody
approved must fail before the first record is sent, not on the first request.
"""

from __future__ import annotations

import re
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
    """Settings built from code defaults plus the overrides under test.

    ``_env_file=None`` because these are assertions about what CloudVision
    decides, not about how this machine happens to be configured. Without it
    pydantic-settings layers the developer's ``.env`` underneath, and a test
    that asserts an unset default silently becomes a test of somebody's local
    file - which is how enabling the documented ``EMBEDDING_BACKEND`` option
    for local search came to fail a policy test that has nothing to do with it.
    """
    return Settings(database_url=DSN, _env_file=None, **overrides)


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

    def test_the_opt_in_alone_accepts_an_external_endpoint(self) -> None:
        """The data policy stopped gating this in Phase 15.1.

        It used to also demand `synthetic_only`, which turned a statement
        about the *data* into a startup-time permission for an *endpoint* -
        and refused a correctly configured runtime over what its records
        contained. The opt-in keeps its own purpose: a URL is not an
        intention, so an external host still has to be chosen deliberately.
        """
        loaded = settings(
            ai_llm_base_url=EXTERNAL_URL,
            ai_allow_external_dev=True,
            ai_data_policy="company_internal_allowed",
        )

        assert loaded.ai_llm_base_url == EXTERNAL_URL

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
        # The rule is named; the rejected host is not. See
        # TestErrorsNeverQuoteTheUrl.
        assert "other.internal.example" not in message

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
        """The contracts package is shapes, not clients.

        Phase 10 gave ``EmbeddingBackend`` an ``embed`` member, so the old
        form of this guard - assert the method does not exist - stopped
        describing anything. What actually matters is unchanged and is what is
        asserted now: these are Protocols, so importing them constructs no
        transport and nothing here can be instantiated into something that
        makes a request.
        """
        import app.services.ai as ai

        for contract in (ai.LLMGateway, ai.EmbeddingBackend):
            assert getattr(contract, "_is_protocol", False)
            with pytest.raises(TypeError):
                contract()  # type: ignore[misc]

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
        # A setting the company does not write is in the second part of the file, switched off
        # ("# NAME=default"): what it says is the default, and it is a placeholder like the rest.
        for line in lines:
            switched_off = re.match(r"^# ([A-Z][A-Z0-9_]+)=(.*)$", line)
            if switched_off:
                values.setdefault(switched_off.group(1), switched_off.group(2).strip())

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
            # The real embedding backend's own transport settings. Separate
            # from the gateway's because they are a separate deployment: a
            # local embedding model beside a company gateway is the expected
            # shape, and one shared key setting would force them together.
            "EMBEDDING_API_KEY",
            "EMBEDDING_DIMENSION",
            "EMBEDDING_BATCH_SIZE",
            "EMBEDDING_TIMEOUT_SECONDS",
            # Per-capability gateway endpoints, each with its own credential.
            "AI_ASSISTANT_BASE_URL",
            "AI_ASSISTANT_API_KEY",
            "AI_CLASSIFIER_BASE_URL",
            "AI_CLASSIFIER_API_KEY",
            # The synthetic-data declaration. Documented because an operator
            # who cannot find it will reach for the data policy instead, and
            # that is the change this exists to make unnecessary.
            "AI_DEVELOPMENT_DATA_IS_SYNTHETIC",
        ):
            # Written (the company's lines) or switched off (the defaults): documented either way.
            assert f"\n{name}=" in content or f"\n# {name}=" in content, (
                f"{name} missing from .env.example"
            )

    def test_the_embedding_key_is_a_placeholder(self) -> None:
        """A committed template must never carry a credential."""
        from app.core.config import REPO_ROOT

        lines = (REPO_ROOT / ".env.example").read_text(encoding="utf-8").splitlines()
        assert "# EMBEDDING_API_KEY=" in lines or "EMBEDDING_API_KEY=" in lines
        for line in lines:
            written = re.match(r"^#? ?EMBEDDING_API_KEY=.+", line)
            assert not written, "a key is written in the template"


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

    def test_development_external_endpoint_is_decided_by_the_opt_in_alone(
        self,
    ) -> None:
        # 3. Orthogonality, in its Phase 15.1 form. The profile and the data
        # policy no longer combine to accept or refuse an endpoint: the
        # profile decides which hosts are permitted, and the data policy
        # describes the deployment without gating it.
        loaded = settings(
            ai_llm_base_url=EXTERNAL_URL,
            ai_allow_external_dev=True,
            ai_data_policy="company_internal_allowed",
        )

        assert loaded.ai_llm_base_url == EXTERNAL_URL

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


class TestCompanyDataDeclaration:
    """What a deployment says it holds. Since Phase 15.1 it governs nothing.

    The property survives as a readable declaration - a company deployment
    that has declared real content permitted is worth seeing in a startup
    summary - and no runtime path consults it. Whether a capability runs is
    decided by whether its endpoint and model are configured.
    """

    def test_a_company_deployment_can_declare_it(self) -> None:
        loaded = company(ai_llm_base_url=COMPANY_URL, ai_data_policy="company_internal_allowed")

        assert loaded.ai_declares_company_data is True

    def test_a_synthetic_only_policy_declares_otherwise(self) -> None:
        assert (
            company(
                ai_llm_base_url=COMPANY_URL, ai_data_policy="synthetic_only"
            ).ai_declares_company_data
            is False
        )

    def test_the_development_profile_declares_otherwise(self) -> None:
        loaded = settings(ai_llm_base_url=LOCAL_URL, ai_data_policy="company_internal_allowed")

        assert loaded.ai_declares_company_data is False

    def test_it_is_a_declaration_rather_than_a_gate(self) -> None:
        """It no longer depends on a gateway being configured.

        It used to, because it authorised sending to one. It describes the
        deployment now, and a deployment describes itself whether or not a
        model happens to be wired up.
        """
        loaded = settings(
            deployment_profile="company",
            ai_internal_host_allowlist=COMPANY_HOST,
            ai_data_policy="company_internal_allowed",
        )

        assert loaded.ai_declares_company_data is True


class TestCompanyRequiresHttps:
    """Being allowlisted is necessary, not sufficient.

    An allowlisted host says *which* endpoint is approved. It says nothing
    about whether the traffic to it is encrypted, and a loopback address is
    not an exception: operational content and a bearer token in clear text
    are just as readable to anything sharing the host as they would be on the
    wire. The first Codex review caught this as a live bypass.
    """

    @pytest.mark.parametrize("host", ["localhost", "127.0.0.1", "[::1]"])
    def test_an_allowlisted_loopback_over_http_is_refused(self, host: str) -> None:
        message = rejects(
            deployment_profile="company",
            ai_data_policy="company_internal_allowed",
            ai_internal_host_allowlist=host.strip("[]"),
            ai_llm_base_url=f"http://{host}/v1",
        )

        assert "https" in message
        assert "not an implicit exception" in message

    def test_an_allowlisted_internal_host_over_http_is_refused(self) -> None:
        message = company_rejects(ai_llm_base_url=f"http://{COMPANY_HOST}/v1")

        assert "https" in message

    def test_an_allowlisted_internal_host_over_https_is_accepted(self) -> None:
        assert company(ai_llm_base_url=COMPANY_URL).ai_llm_is_configured is True

    def test_an_allowlisted_loopback_over_https_is_accepted(self) -> None:
        # The scheme is the rule; loopback is neither privileged nor punished.
        loaded = settings(
            deployment_profile="company",
            ai_data_policy="company_internal_allowed",
            ai_internal_host_allowlist="localhost",
            ai_llm_base_url="https://localhost:8443/v1",
        )

        assert loaded.ai_llm_is_configured is True

    def test_development_loopback_over_http_is_still_accepted(self) -> None:
        """The accepted Phase 01 development behaviour, unchanged.

        A model on the developer's own machine never leaves it, so the
        company scheme rule does not apply there.
        """
        assert settings(ai_llm_base_url=LOCAL_URL).ai_llm_is_configured is True
        assert settings(ai_llm_base_url="http://localhost:11434").ai_llm_is_configured is True


class TestPortValidation:
    """A configuration that validates must be safe to describe.

    ``urlparse`` defers the port parse, so a malformed port used to survive
    validation and then raise inside ``safe_summary()`` - discovering a
    configuration error from a diagnostics call, which is the worst place for
    it. The second Codex finding.
    """

    def test_a_non_numeric_port_is_refused(self) -> None:
        message = company_rejects(ai_llm_base_url=f"https://{COMPANY_HOST}:not-a-port/v1")

        assert "invalid port" in message

    def test_an_out_of_range_port_is_refused(self) -> None:
        message = company_rejects(ai_llm_base_url=f"https://{COMPANY_HOST}:99999/v1")

        assert "invalid port" in message

    def test_a_valid_explicit_port_is_accepted(self) -> None:
        loaded = company(ai_llm_base_url=f"https://{COMPANY_HOST}:8443/v1")

        assert loaded.ai_llm_is_configured is True
        assert loaded.safe_summary()["ai_llm_endpoint"] == f"https://{COMPANY_HOST}:8443"

    def test_the_port_is_checked_in_development_too(self) -> None:
        message = rejects(ai_llm_base_url="http://localhost:0/v1")

        assert "invalid port" in message

    def test_diagnostics_never_raise_for_a_validated_configuration(self) -> None:
        # The property the fix exists to guarantee.
        for url in (
            LOCAL_URL,
            "http://localhost:11434",
            f"https://{COMPANY_HOST}:8443/v1",
        ):
            loaded = settings(ai_llm_base_url=url, ai_internal_host_allowlist=COMPANY_HOST)
            summary = loaded.safe_summary()
            assert isinstance(summary["ai_llm_endpoint"], str)

    def test_sanitising_a_malformed_port_degrades_instead_of_raising(self) -> None:
        """Belt and braces: validation should stop it ever reaching here.

        A diagnostics helper that can raise is one that hides the problem it
        was called to describe.
        """
        assert sanitise_endpoint("https://h.example:not-a-port/x") == "https://h.example"

    def test_userinfo_rejection_still_precedes_port_parsing(self) -> None:
        # Order matters: a credential-bearing URL must be refused for the
        # credential, and the message must not echo it.
        message = rejects(ai_llm_base_url=f"https://user:{SECRET}@{COMPANY_HOST}:99999/v1")

        assert "must not embed credentials" in message
        assert SECRET not in message


class TestParserCannotLeakCredentials:
    """The one path the userinfo guard could not reach.

    ``urlparse`` runs before every check in this module, and it raises
    ``ValueError`` quoting the whole offending netloc - which can contain
    ``user:token@``. Pydantic then folds that text into a ``ValidationError``
    that lands in start-up logs. Found by the adversarial Codex review;
    verified by reproducing the leak before the fix.
    """

    #: NFKC-invalid: the fullwidth number sign changes meaning under
    #: normalisation, so the parser refuses the netloc and quotes it.
    NFKC_INVALID = "ex＃ample.com"

    def test_an_unparseable_url_is_refused(self) -> None:
        message = rejects(ai_llm_base_url=f"https://{self.NFKC_INVALID}/v1")

        assert "could not be parsed" in message

    def test_a_parse_failure_never_echoes_a_credential(self) -> None:
        message = rejects(ai_llm_base_url=f"https://user:{SECRET}@{self.NFKC_INVALID}/v1")

        assert SECRET not in message
        assert "could not be parsed" in message

    def test_the_policy_error_itself_never_echoes_the_netloc(self) -> None:
        """What this module guarantees, tested at its own boundary.

        Not through `Settings`: pydantic appends its own echo of the input to
        every `ValidationError`, which is outside this module's control. What
        `ai_policy` promises is that *its* message is a constant.
        """
        with pytest.raises(AIPolicyError) as caught:
            validate_llm_endpoint(
                f"https://user:{SECRET}@{self.NFKC_INVALID}/v1",
                profile=DeploymentProfile.COMPANY,
                allow_external_dev=False,
                data_policy=AIDataPolicy.COMPANY_INTERNAL_ALLOWED,
                internal_allowlist=(COMPANY_HOST,),
            )

        message = str(caught.value)
        assert SECRET not in message
        assert self.NFKC_INVALID not in message
        assert "netloc" not in message
        assert "could not be parsed" in message

    def test_a_credential_bearing_url_is_refused_by_the_userinfo_guard_first(
        self,
    ) -> None:
        message = rejects(ai_llm_base_url=f"https://user:{SECRET}@{COMPANY_HOST}/v1")

        assert "must not embed credentials" in message
        assert SECRET not in message

    def test_a_malformed_ipv6_authority_is_refused(self) -> None:
        message = rejects(ai_llm_base_url=f"https://user:{SECRET}@[::1/v1")

        assert SECRET not in message

    def test_diagnostics_return_none_rather_than_raising(self) -> None:
        """A diagnostics helper that raises hides what it was called to show."""
        assert sanitise_endpoint(f"https://user:{SECRET}@{self.NFKC_INVALID}/v1") is None
        assert sanitise_endpoint("https://[::1/v1") is None

    def test_a_bracketed_ipv6_endpoint_still_works(self) -> None:
        # The guard must not reject legitimate IPv6 literals.
        loaded = settings(ai_llm_base_url="http://[::1]:11434/v1")

        assert loaded.ai_llm_is_configured is True
        assert loaded.safe_summary()["ai_llm_endpoint"] == "http://::1:11434"


class TestSettingsErrorsNeverEchoInput:
    """The residual the adversarial review closed.

    Pydantic appends a length-truncated copy of the rejected input to every
    `ValidationError`. A credential inside a URL could therefore leave a
    fragment in start-up output, and whether it did depended on how long the
    URL happened to be - luck rather than a property. `hide_input_in_errors`
    removes the echo entirely.
    """

    #: Short enough to survive truncation, long enough to be realistic. The
    #: original leak showed only a tail fragment, so both ends are checked.
    SHORT = "sk-abc123"
    LONG = "sk-" + "z" * 200

    @pytest.mark.parametrize("credential", [SHORT, LONG])
    def test_no_credential_fragment_reaches_a_validation_error(self, credential: str) -> None:
        message = rejects(ai_llm_base_url=f"https://user:{credential}@ex＃ample.com/v1")

        assert credential not in message
        assert credential[:8] not in message
        assert credential[-8:] not in message

    @pytest.mark.parametrize("credential", [SHORT, LONG])
    def test_no_credential_fragment_survives_a_parseable_rejection(self, credential: str) -> None:
        message = rejects(ai_llm_base_url=f"https://user:{credential}@{COMPANY_HOST}/v1")

        assert credential not in message
        assert credential[-8:] not in message

    def test_the_error_still_says_which_field_and_why(self) -> None:
        # Hiding the input must not hide the diagnosis.
        message = rejects(ai_llm_base_url=f"https://{COMPANY_HOST}:not-a-port/v1")

        assert "invalid port" in message

    def test_a_database_url_is_still_masked_by_secret_str(self) -> None:
        # The pre-existing protection for fields that are secrets by type.
        assert "not-a-real-password" not in repr(settings())


class TestErrorsNeverQuoteTheUrl:
    """No part of the URL is ever interpolated into an error.

    `hide_input_in_errors` stops pydantic echoing the input, and wrapping
    `urlparse` stops the parser quoting the netloc - but this module was still
    building its own messages out of the scheme and the host. A credential can
    be pasted into any component, not only userinfo, and a validation error is
    printed at start-up straight into a log.

    Found by the adversarial Codex review after the first two leak paths were
    already closed, and reproduced before fixing:
    `sk-live-SENTINEL://gateway.example/v1` put the token in the message.
    """

    SENTINEL = "sk-live-SENTINEL-987"

    def test_a_credential_in_the_scheme_is_not_echoed(self) -> None:
        message = rejects(ai_llm_base_url=f"{self.SENTINEL}://gateway.example/v1")

        assert self.SENTINEL.lower() not in message.lower()
        assert "http or https" in message

    def test_a_credential_in_the_host_is_not_echoed(self) -> None:
        message = rejects(
            deployment_profile="company",
            ai_data_policy="company_internal_allowed",
            ai_internal_host_allowlist="approved.example",
            ai_llm_base_url=f"https://{self.SENTINEL}.example/v1",
        )

        assert self.SENTINEL.lower() not in message.lower()
        assert "AI_INTERNAL_HOST_ALLOWLIST" in message

    def test_a_credential_in_an_external_dev_host_is_not_echoed(self) -> None:
        message = rejects(ai_llm_base_url=f"https://{self.SENTINEL}.example/v1")

        assert self.SENTINEL.lower() not in message.lower()
        assert "AI_ALLOW_EXTERNAL_DEV" in message

    def test_a_credential_in_the_userinfo_is_not_echoed(self) -> None:
        message = rejects(ai_llm_base_url=f"https://u:{self.SENTINEL}@approved.example/v1")

        assert self.SENTINEL.lower() not in message.lower()

    def test_a_credential_in_a_company_http_url_is_not_echoed(self) -> None:
        message = rejects(
            deployment_profile="company",
            ai_data_policy="company_internal_allowed",
            ai_internal_host_allowlist=f"{self.SENTINEL}.example",
            ai_llm_base_url=f"http://{self.SENTINEL}.example/v1",
        )

        assert self.SENTINEL.lower() not in message.lower()
        assert "https" in message

    def test_a_credential_in_the_path_is_not_echoed(self) -> None:
        message = rejects(ai_llm_base_url=f"https://external.example/v1/{self.SENTINEL}")

        assert self.SENTINEL.lower() not in message.lower()

    def test_the_messages_still_say_what_to_change(self) -> None:
        """Constant does not mean useless.

        Each message names the setting and the rule, which is what the
        operator acts on - they already have the value in front of them.
        """
        assert "http or https" in rejects(ai_llm_base_url="ftp://h.example/v1")
        assert "AI_ALLOW_EXTERNAL_DEV" in rejects(ai_llm_base_url="https://ext.example/v1")
        assert "invalid port" in rejects(ai_llm_base_url="https://h.example:99999/v1")
        assert "could not be parsed" in rejects(ai_llm_base_url="https://ex＃ample.com/v1")


class TestAcceptedUrlsStayOutOfRepr:
    """An accepted URL can still carry a credential.

    The policy rejects `user:token@` because userinfo leaks into every log
    line - but a gateway that puts its key in the path is a real deployment
    shape, and that URL passes validation. `sanitise_endpoint()` already drops
    the path for this reason; the raw field had to stop appearing in `repr`
    for the same one. The fourth finding of the adversarial review.
    """

    SENTINEL = "sk-path-SENTINEL-555"

    def accepted(self) -> Settings:
        return settings(ai_llm_base_url=f"http://127.0.0.1:11434/v1/{self.SENTINEL}/chat")

    def test_a_path_credential_is_absent_from_repr(self) -> None:
        assert self.SENTINEL not in repr(self.accepted())

    def test_a_path_credential_is_absent_from_str(self) -> None:
        assert self.SENTINEL not in str(self.accepted())

    def test_a_query_credential_is_absent_from_repr(self) -> None:
        loaded = settings(ai_llm_base_url=f"http://127.0.0.1:11434/v1?key={self.SENTINEL}")

        assert self.SENTINEL not in repr(loaded)

    def test_sanitized_diagnostics_still_describe_the_endpoint(self) -> None:
        # Hiding it from repr must not blind the diagnostics that exist to
        # answer "which gateway is this pointed at".
        summary = self.accepted().safe_summary()

        assert summary["ai_llm_endpoint"] == "http://127.0.0.1:11434"
        assert self.SENTINEL not in str(summary)

    def test_the_url_is_still_readable_by_the_code_that_needs_it(self) -> None:
        # `repr=False` hides it from rendering, not from the program.
        assert self.accepted().ai_llm_base_url is not None


class TestTheRawEndpointStaysOutOfRenderedOutput:
    """Every path that renders or serialises `Settings` through its own API.

    The gateway URL is not a secret by type - the policy refuses userinfo
    outright - but its *path* can carry a deployment key, which is why
    `sanitise_endpoint()` drops the path. Leaving the raw value in `repr`,
    `str` or `model_dump` would have undone that in a traceback, a debugger or
    a serialised config snapshot.

    `exclude=True` was safe to add: a repository search found no consumer
    reading the field out of a generic dump, and the one test that renders
    `model_dump()` asserts secrets are *absent* from it.

    What this does **not** cover is raw instance state - `vars()` and
    `pickle`. See `TestRawInstanceStateIsNotProtected` for why that boundary
    is where it is rather than one step further out.
    """

    SENTINEL = "sk-dump-SENTINEL-321"

    def accepted(self) -> Settings:
        return settings(ai_llm_base_url=f"http://127.0.0.1:11434/v1/{self.SENTINEL}")

    def test_model_dump_omits_the_raw_endpoint(self) -> None:
        dumped = self.accepted().model_dump()

        assert "ai_llm_base_url" not in dumped
        assert self.SENTINEL not in str(dumped)

    def test_model_dump_json_omits_the_raw_endpoint(self) -> None:
        assert self.SENTINEL not in self.accepted().model_dump_json()

    def test_repr_and_str_omit_it_too(self) -> None:
        loaded = self.accepted()

        assert self.SENTINEL not in repr(loaded)
        assert self.SENTINEL not in str(loaded)

    def test_the_sanitized_summary_remains_the_supported_export(self) -> None:
        summary = self.accepted().safe_summary()

        assert summary["ai_llm_endpoint"] == "http://127.0.0.1:11434"
        assert summary["ai_llm_configured"] is True
        assert self.SENTINEL not in str(summary)

    def test_the_value_is_still_readable_by_the_code_that_connects(self) -> None:
        # Excluded from rendering, not from the program.
        assert self.SENTINEL in (self.accepted().ai_llm_base_url or "")

    def test_the_api_key_is_still_a_secret_str(self) -> None:
        # The narrow fix must not have loosened the field that *is* a secret.
        loaded = settings(ai_llm_base_url=LOCAL_URL, ai_llm_api_key=SECRET)

        assert SECRET not in repr(loaded)
        assert SECRET not in loaded.model_dump_json()
        assert loaded.ai_llm_api_key is not None
        assert loaded.ai_llm_api_key.get_secret_value() == SECRET


class TestRawInstanceStateIsNotProtected:
    """Where the guarantee stops, stated instead of implied.

    `pickle` and `vars()` read instance state directly, underneath every
    rendering hook pydantic offers. An adversarial review proposed modelling
    the endpoint as a secret type to close them; measuring first showed that
    would not have worked:

    ``pickle.dumps(settings)`` contains the **`SecretStr` database password in
    cleartext**. A secret type masks `repr` and serialisation; it does not
    encrypt the object. So pickling a `Settings` is unsafe for credentials
    that are already secrets, and the answer is "do not pickle Settings",
    not "add one more secret type".

    `vars()` is the one real asymmetry - `SecretStr` masks there because the
    wrapper's `repr` masks, and a plain `str` does not. It is introspection
    rather than a supported output path, and closing it would mean
    `.get_secret_value()` at every use site for a field that is a URL and not
    a secret. Recorded here so the trade-off is visible if it ever changes.
    """

    SENTINEL = "sk-state-SENTINEL-777"
    DB_PASSWORD = "not-a-real-password"

    def loaded(self) -> Settings:
        return settings(ai_llm_base_url=f"http://127.0.0.1:11434/v1/{self.SENTINEL}")

    def test_pickle_exposes_secretstr_fields_too_so_it_is_not_a_supported_path(
        self,
    ) -> None:
        import pickle

        blob = pickle.dumps(self.loaded())

        # The evidence for the decision: a secret type would not have helped.
        assert self.DB_PASSWORD.encode() in blob
        assert self.SENTINEL.encode() in blob

    def test_vars_exposes_the_endpoint_while_secretstr_fields_stay_masked(
        self,
    ) -> None:
        state = str(vars(self.loaded()))

        assert self.SENTINEL in state
        assert self.DB_PASSWORD not in state

    def test_no_module_pickles_or_vars_the_settings_object(self) -> None:
        """The guard that matters: nothing in the tree does either."""
        from pathlib import Path as _Path

        from app.core.config import BACKEND_DIR

        offenders = [
            f"{path.relative_to(BACKEND_DIR)}:{number}"
            for path in _Path(BACKEND_DIR / "app").rglob("*.py")
            for number, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1)
            if ("pickle" in line and "settings" in line.lower())
            or ("vars(settings" in line)
            or ("settings.__dict__" in line)
        ]

        assert offenders == [], (
            "Settings is now being pickled or introspected. Raw instance "
            "state contains the gateway URL and every SecretStr value in "
            "cleartext - use safe_summary() instead."
        )


class TestARejectedUrlIsNotRenderedAnywhere:
    """The failure path, which is the easy one to forget.

    A gateway URL is refused precisely when something is wrong with it - and
    that is the moment a start-up log, a traceback or a crash report gets
    written. Every rendering of the resulting `ValidationError` has to be as
    clean as the success path.
    """

    SENTINEL = "sk-path-SENTINEL-77"

    REJECTIONS = {
        "external without opt-in": {"ai_llm_base_url": f"https://ext.example/v1/{SENTINEL}"},
        "company outside allowlist": {
            "deployment_profile": "company",
            "ai_data_policy": "company_internal_allowed",
            "ai_internal_host_allowlist": "ok.example",
            "ai_llm_base_url": f"https://bad.example/v1/{SENTINEL}",
        },
        "malformed port": {"ai_llm_base_url": f"https://h.example:not-a-port/v1/{SENTINEL}"},
        "credential in userinfo": {"ai_llm_base_url": f"https://u:{SENTINEL}@ok.example/v1"},
    }

    @pytest.mark.parametrize("case", sorted(REJECTIONS))
    def test_no_rendering_of_the_error_contains_the_path_credential(self, case: str) -> None:
        import traceback

        with pytest.raises(ValidationError) as caught:
            settings(**self.REJECTIONS[case])

        error = caught.value
        rendered = "".join(traceback.format_exception(type(error), error, error.__traceback__))

        assert self.SENTINEL not in str(error)
        assert self.SENTINEL not in repr(error)
        assert self.SENTINEL not in rendered

    def test_the_programmatic_errors_api_still_carries_the_input(self) -> None:
        """Stated rather than implied, and guarded below.

        `hide_input_in_errors` governs how pydantic *renders* an error. It does
        not change what `ValidationError.errors()` returns, because that is a
        structured API whose whole purpose is to hand back what was rejected.
        Nothing in CloudVision calls it - the guard below is what keeps that
        true - and `errors(include_input=False)` is the safe form if anything
        ever needs to.
        """
        with pytest.raises(ValidationError) as caught:
            settings(**self.REJECTIONS["malformed port"])

        assert self.SENTINEL in repr(caught.value.errors())
        assert self.SENTINEL not in repr(caught.value.errors(include_input=False))

    def test_no_module_serialises_validation_errors(self) -> None:
        from pathlib import Path as _Path

        from app.core.config import BACKEND_DIR

        offenders = [
            f"{path.relative_to(BACKEND_DIR)}:{number}"
            for path in _Path(BACKEND_DIR / "app").rglob("*.py")
            for number, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1)
            if ".errors()" in line
        ]

        assert offenders == [], (
            "ValidationError.errors() is being serialised. It carries the "
            "rejected input verbatim, including a gateway URL and any path "
            "credential in it - pass include_input=False."
        )
