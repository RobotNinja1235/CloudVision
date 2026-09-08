"""Phase 15.1: a data declaration no longer decides whether AI runs.

CloudVision briefly gated the change classifier on what its records were said
to contain: a development deployment declaring `synthetic_only` could not
classify unless it *also* declared its data invented and pointed at loopback.

Two things were wrong with that. It blocked a correctly configured runtime on
this machine, where every record is deliberate demo data - the operator had a
model, an endpoint and a corpus, and the only thing standing between them was a
flag about the corpus. And it applied to exactly one of the three capabilities:
the assistant was already sending the same `short_description` and
`description` to the same service as retrieved evidence, and the embedding
backend was sending the entire corpus, both without any such check. A rule one
path enforces and two ignore is not a boundary; it is an inconsistency that
looks like one.

So the rule is gone, and these tests keep it gone. What decides whether a
capability runs is whether its endpoint and its model are configured - a
deployment decision, made when the endpoint is chosen. What content may go
where is settled there too, by choosing the endpoint, not by re-litigating it
per record at runtime.

The technical guards this phase deliberately kept are pinned here as well:
external endpoints still need an explicit opt-in (a URL is not an intention),
credentials still may not ride in a URL, and empty keys still mean no key.
"""

from __future__ import annotations

from typing import Any

import pytest

from app.core.config import Settings
from app.services.ai.factory import build_assistant_gateway
from app.services.change_classification.factory import build_classification_service
from app.services.search.factory import build_embedding_backend

DSN = "postgresql+psycopg://u:p@127.0.0.1:5432/db"

LOOPBACK = "http://127.0.0.1:11434"
TEI = "http://127.0.0.1:8081"
REMOTE = "https://models.example.test/v1"
COMPANY_HOST = "https://models.internal.example"


def settings(**overrides: Any) -> Settings:
    return Settings(database_url=DSN, frontend_origin="http://localhost:5173", **overrides)  # type: ignore[arg-type]


def local_stack(**overrides: Any) -> Settings:
    """The configuration this machine actually runs."""
    base: dict[str, Any] = {
        "deployment_profile": "development",
        "ai_data_policy": "synthetic_only",
        "ai_assistant_base_url": LOOPBACK,
        "ai_assistant_model": "qwen3:8b",
        "ai_classifier_base_url": LOOPBACK,
        "ai_classifier_model": "qwen3:8b",
        "embedding_backend": "openai-compatible",
        "embedding_base_url": TEI,
        "embedding_model": "intfloat/multilingual-e5-large-instruct",
        "embedding_dimension": 1024,
    }
    base.update(overrides)
    return settings(**base)


def built(configured: Settings) -> dict[str, bool]:
    """Which of the three capabilities this configuration can actually use."""
    return {
        "assistant": build_assistant_gateway(configured) is not None,
        "classifier": build_classification_service(configured) is not None,
        "embedding": build_embedding_backend(configured) is not None,
    }


class TestTheLocalStackRuns:
    def test_all_three_capabilities_are_available(self) -> None:
        """The configuration on this machine, and the point of the phase."""
        assert built(local_stack()) == {"assistant": True, "classifier": True, "embedding": True}

    def test_the_synthetic_declaration_is_not_required(self) -> None:
        """It defaults to false, and nothing waits for it any more.

        This is the exact configuration that used to refuse to classify.
        """
        configured = local_stack(ai_development_data_is_synthetic=False)

        assert configured.ai_development_data_is_synthetic is False
        assert built(configured) == {"assistant": True, "classifier": True, "embedding": True}

    def test_the_declaration_being_true_changes_nothing(self) -> None:
        """It is a declaration. It was never meant to be a switch."""
        assert built(local_stack(ai_development_data_is_synthetic=True)) == built(local_stack())

    @pytest.mark.parametrize("policy", ["synthetic_only", "company_internal_allowed"])
    def test_the_data_policy_does_not_decide(self, policy: str) -> None:
        assert built(local_stack(ai_data_policy=policy)) == {
            "assistant": True,
            "classifier": True,
            "embedding": True,
        }


class TestNonLoopbackIsNotABlocker:
    """A configured model is not refused for living somewhere else.

    The loopback rule was part of the removed content gate, not of endpoint
    validation. An operator who deliberately configures a remote model - with
    the external opt-in below - gets the model they configured.
    """

    def test_a_remote_classifier_runs_when_it_is_configured(self) -> None:
        configured = local_stack(ai_classifier_base_url=REMOTE, ai_allow_external_dev=True)

        assert built(configured)["classifier"] is True

    def test_the_three_roles_are_still_independent(self) -> None:
        """Remote assistant, local classifier: each answers for its own endpoint."""
        configured = local_stack(ai_assistant_base_url=REMOTE, ai_allow_external_dev=True)

        assert configured.assistant_gateway_base_url == REMOTE
        assert configured.classifier_gateway_base_url == LOOPBACK
        assert built(configured) == {"assistant": True, "classifier": True, "embedding": True}


class TestTheTechnicalGuardsSurvive:
    """Removing the content rule did not remove configuration validation."""

    def test_an_external_endpoint_still_needs_the_opt_in(self) -> None:
        """Typing a URL is not the same as intending to leave the machine.

        This is `AI_ALLOW_EXTERNAL_DEV`'s remaining, legitimate purpose: it
        guards against an accidental endpoint, not against content.
        """
        with pytest.raises(ValueError, match="host is external"):
            local_stack(ai_assistant_base_url=REMOTE)

    def test_the_opt_in_alone_is_now_enough(self) -> None:
        """It used to also demand `synthetic_only`, which made a data
        declaration into a startup-time permission for an endpoint."""
        configured = local_stack(
            ai_assistant_base_url=REMOTE,
            ai_allow_external_dev=True,
            ai_data_policy="company_internal_allowed",
        )

        assert configured.assistant_gateway_base_url == REMOTE

    def test_credentials_in_a_url_are_still_refused(self) -> None:
        with pytest.raises(ValueError) as error:
            local_stack(ai_classifier_base_url="http://user:s3cret@127.0.0.1:11434")

        assert "s3cret" not in str(error.value)

    def test_an_empty_key_is_still_no_key(self) -> None:
        assert local_stack(ai_assistant_api_key="").ai_assistant_api_key is None
        assert local_stack(embedding_api_key="   ").embedding_api_key is None

    def test_a_real_key_still_survives(self) -> None:
        key = local_stack(ai_assistant_api_key="a-real-key").ai_assistant_api_key
        assert key is not None
        assert key.get_secret_value() == "a-real-key"


class TestCompanyProfileStillWorks:
    def test_an_approved_internal_endpoint_runs_every_capability(self) -> None:
        configured = settings(
            deployment_profile="company",
            ai_data_policy="company_internal_allowed",
            ai_llm_base_url=COMPANY_HOST,
            ai_assistant_model="assistant-alias",
            ai_classifier_model="classifier-alias",
            ai_internal_host_allowlist="models.internal.example",
        )

        assert built(configured)["assistant"] is True
        assert built(configured)["classifier"] is True

    def test_an_unapproved_company_host_is_still_refused(self) -> None:
        """Company mode approves endpoints by configured identity. Untouched."""
        with pytest.raises(ValueError, match="AI_INTERNAL_HOST_ALLOWLIST"):
            settings(
                deployment_profile="company",
                ai_llm_base_url="https://somewhere.else.example",
                ai_internal_host_allowlist="models.internal.example",
            )

    def test_company_mode_still_requires_https(self) -> None:
        with pytest.raises(ValueError, match="https"):
            settings(
                deployment_profile="company",
                ai_llm_base_url="http://models.internal.example",
                ai_internal_host_allowlist="models.internal.example",
            )

    def test_the_declaration_grants_nothing_in_company_mode(self) -> None:
        """It never granted anything anywhere; here it never could."""
        configured = settings(
            deployment_profile="company",
            ai_data_policy="company_internal_allowed",
            ai_development_data_is_synthetic=True,
            ai_llm_base_url=COMPANY_HOST,
            ai_classifier_model="classifier-alias",
            ai_internal_host_allowlist="models.internal.example",
        )

        # Declarative only: it describes, and the company path did not consult
        # it before this phase either.
        assert configured.ai_declares_company_data is True
        assert built(configured)["classifier"] is True


class TestNothingLeaks:
    def test_the_safe_summary_carries_declarations_but_no_endpoint_path(self) -> None:
        summary = local_stack(
            ai_classifier_base_url="http://127.0.0.1:11434/deployment-key-in-path",
            ai_classifier_api_key="s3cret-key",
        ).safe_summary()

        assert summary["ai_data_policy"] == "synthetic_only"
        assert "deployment-key-in-path" not in str(summary)
        assert "s3cret-key" not in str(summary)
