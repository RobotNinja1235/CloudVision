"""When declared-synthetic development data may reach a local classifier.

The classifier refused to run on a development machine holding invented demo
records, because the deployment declared `synthetic_only` and the content check
could not tell that machine apart from a laptop holding real customer change
descriptions. It was right to refuse: the only thing distinguishing the two was
knowledge nobody had written down.

So the fix is to write it down, and to make the declaration worth something
only in the exact situation it describes. Four conditions, every one required,
and the one that is configuration defaults to false. These tests exist to keep
each of them load-bearing - a rule with a redundant condition is a rule someone
will later simplify.
"""

from __future__ import annotations

from typing import Any

import pytest

from app.core.ai_policy import AIDataPolicy, DeploymentProfile, endpoint_is_loopback
from app.core.config import Settings
from app.services.change_classification.factory import build_classification_service

DSN = "postgresql+psycopg://u:p@127.0.0.1:5432/db"

LOOPBACK = "http://127.0.0.1:11434"
LOOPBACK_NAMED = "http://localhost:11434"
PRIVATE_LAN = "http://10.0.0.5:11434"
EXTERNAL = "https://api.openai.com/v1"
COMPANY_HOST = "https://models.internal.example"


def settings(**overrides: Any) -> Settings:
    return Settings(database_url=DSN, frontend_origin="http://localhost:5173", **overrides)  # type: ignore[arg-type]


def development(**overrides: Any) -> Settings:
    """A development deployment with a loopback classifier, declared synthetic."""
    base: dict[str, Any] = {
        "deployment_profile": "development",
        "ai_data_policy": "synthetic_only",
        "ai_development_data_is_synthetic": True,
        "ai_classifier_base_url": LOOPBACK,
        "ai_classifier_model": "qwen3:8b",
    }
    base.update(overrides)
    return settings(**base)


class TestTheDeclarationIsRequired:
    def test_declared_synthetic_development_on_loopback_is_allowed(self) -> None:
        """The case this exists for, and the only one that gets through."""
        assert build_classification_service(development()) is not None

    def test_without_the_declaration_it_stays_refused(self) -> None:
        """The default, and the state every deployment starts in.

        Nothing infers it. A deployment full of obviously invented record
        numbers is still a deployment nobody has made a statement about.
        """
        configured = development(ai_development_data_is_synthetic=False)

        assert not configured.ai_development_data_is_synthetic
        assert build_classification_service(configured) is None

    def test_the_declaration_defaults_to_false(self) -> None:
        assert settings().ai_development_data_is_synthetic is False

    def test_the_declaration_alone_permits_nothing(self) -> None:
        """It is an assertion about data, not a permission for an endpoint."""
        configured = settings(
            ai_development_data_is_synthetic=True,
            ai_classifier_base_url=LOOPBACK,
            ai_classifier_model="qwen3:8b",
            ai_data_policy="company_internal_allowed",
        )

        # `company_internal_allowed` under a development profile is not the
        # situation this exception describes, so it does not apply - and the
        # company path needs a company profile, which this is not.
        assert build_classification_service(configured) is None


class TestTheContentNeverLeavesTheMachine:
    def test_an_external_classifier_stays_refused(self) -> None:
        """Declared synthetic or not, this content is not leaving."""
        configured = development(
            ai_classifier_base_url=EXTERNAL,
            ai_allow_external_dev=True,
        )

        assert build_classification_service(configured) is None

    def test_a_private_lan_address_is_not_loopback(self) -> None:
        """Not "a private address" - loopback. Another machine is a network.

        A LAN host is somebody else's computer, and RFC1918 membership is a
        routing fact rather than a statement about who can read the traffic.
        """
        configured = development(
            ai_classifier_base_url=PRIVATE_LAN,
            ai_internal_host_allowlist="10.0.0.5",
        )

        assert build_classification_service(configured) is None

    def test_localhost_counts_as_loopback(self) -> None:
        assert build_classification_service(development(ai_classifier_base_url=LOOPBACK_NAMED))

    @pytest.mark.parametrize(
        "candidate",
        [
            "https://127.0.0.1.attacker.example",
            "https://localhost.attacker.example",
            "https://notlocalhost",
            "",
            None,
            "not-a-url-at-all",
        ],
    )
    def test_only_a_parsed_loopback_host_counts(self, candidate: str | None) -> None:
        """Parsed, never pattern-matched.

        A substring test would call `127.0.0.1.attacker.example` loopback, and
        an endpoint that cannot be parsed is not loopback either: the answer to
        "is this safe" is never "we could not tell".
        """
        assert endpoint_is_loopback(candidate) is False

    def test_the_assistants_endpoint_does_not_decide_for_the_classifier(self) -> None:
        """Each role is asked about its own endpoint.

        The assistant being on loopback says nothing about where the
        classifier would send a change description.
        """
        configured = development(
            ai_assistant_base_url=LOOPBACK,
            ai_assistant_model="qwen3:8b",
            ai_classifier_base_url=EXTERNAL,
            ai_allow_external_dev=True,
        )

        assert configured.ai_may_send_content_to(LOOPBACK)
        assert not configured.ai_classifier_may_send_content
        assert build_classification_service(configured) is None


class TestCompanyProfileIsUntouched:
    def test_the_declaration_cannot_reach_a_company_deployment(self) -> None:
        """A company mirror holds company data, whatever a file says.

        The exception is scoped to the development profile precisely so that
        setting a flag can never be the thing that lets real records out.
        """
        configured = settings(
            deployment_profile="company",
            ai_data_policy="synthetic_only",
            ai_development_data_is_synthetic=True,
            ai_classifier_base_url="https://127.0.0.1:11434",
            ai_classifier_model="qwen3:8b",
            ai_internal_host_allowlist="127.0.0.1",
        )

        assert build_classification_service(configured) is None

    def test_a_company_deployment_still_works_the_way_it_did(self) -> None:
        configured = settings(
            deployment_profile="company",
            ai_data_policy="company_internal_allowed",
            ai_llm_base_url=COMPANY_HOST,
            ai_classifier_model="qwen3.6-27B-FP8",
            ai_internal_host_allowlist="models.internal.example",
        )

        assert configured.ai_may_send_company_data
        assert build_classification_service(configured) is not None

    def test_the_company_path_needs_no_declaration(self) -> None:
        """The two routes are independent, and neither weakens the other."""
        configured = settings(
            deployment_profile="company",
            ai_data_policy="company_internal_allowed",
            ai_llm_base_url=COMPANY_HOST,
            ai_classifier_model="qwen3.6-27B-FP8",
            ai_internal_host_allowlist="models.internal.example",
        )

        assert configured.ai_development_data_is_synthetic is False
        assert configured.ai_classifier_may_send_content


class TestFailClosedByConstruction:
    @pytest.mark.parametrize(
        ("profile", "policy", "declared", "url", "expected"),
        [
            (DeploymentProfile.DEVELOPMENT, AIDataPolicy.SYNTHETIC_ONLY, True, LOOPBACK, True),
            (DeploymentProfile.DEVELOPMENT, AIDataPolicy.SYNTHETIC_ONLY, False, LOOPBACK, False),
            (DeploymentProfile.DEVELOPMENT, AIDataPolicy.SYNTHETIC_ONLY, True, EXTERNAL, False),
            (
                DeploymentProfile.DEVELOPMENT,
                AIDataPolicy.COMPANY_INTERNAL_ALLOWED,
                True,
                LOOPBACK,
                False,
            ),
            (DeploymentProfile.COMPANY, AIDataPolicy.SYNTHETIC_ONLY, True, LOOPBACK, False),
        ],
    )
    def test_every_condition_is_load_bearing(
        self,
        profile: DeploymentProfile,
        policy: AIDataPolicy,
        declared: bool,
        url: str,
        expected: bool,
    ) -> None:
        """Each row removes exactly one condition, and each removal denies.

        A rule with a redundant condition is one somebody will later simplify,
        and this is not a rule anybody should be simplifying from memory.
        """
        from app.core.ai_policy import may_send_synthetic_development_content

        assert (
            may_send_synthetic_development_content(
                profile=profile,
                data_policy=policy,
                declared_synthetic=declared,
                base_url=url,
            )
            is expected
        )


class TestNothingLeaks:
    def test_the_refusal_log_carries_no_endpoint_or_key(
        self, caplog: pytest.LogCaptureFixture
    ) -> None:
        import logging

        configured = development(
            ai_development_data_is_synthetic=False,
            ai_classifier_base_url="http://127.0.0.1:11434/deployment-key-in-path",
            ai_classifier_api_key="s3cret-key",
        )

        with caplog.at_level(logging.WARNING):
            build_classification_service(configured)

        rendered = "\n".join(str(record.msg) + str(record.__dict__) for record in caplog.records)
        assert "s3cret-key" not in rendered
        assert "deployment-key-in-path" not in rendered

    def test_the_declaration_appears_in_the_safe_summary(self) -> None:
        """An operator has to be able to see that it is on.

        It is a declaration, not a secret, and the difference between "the
        classifier is off" and "the classifier is running against records
        somebody said were invented" is exactly what a startup summary is for.
        """
        summary = development().safe_summary()

        assert summary["ai_development_data_is_synthetic"] is True
        assert "11434" not in str(summary.get("ai_classifier_endpoint", "")).replace(
            "http://127.0.0.1:11434", ""
        )
