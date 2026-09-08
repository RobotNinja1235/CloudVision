"""`AI_DATA_POLICY` describes a deployment. It does not permit anything.

Phase 15.1 removed two rules that read a data declaration as a permission: a
runtime gate on the classifier, and a startup rule refusing an external
development endpoint unless the declaration said `synthetic_only`. Both blocked
a correctly configured runtime over what its records were said to contain.

Both were also documented, in a runbook an operator reads and in the module's
own docstrings, and that documentation outlived the code. So these tests hold
two things at once: that the behaviour is gone, and that the prose describing
it is gone too. A stale sentence in a runbook is not cosmetic - it is the
version of the rule a person will actually follow.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest

from app.core.config import BACKEND_DIR, Settings
from app.services.ai.factory import build_assistant_gateway, build_classifier_gateway
from app.services.change_classification.factory import build_classification_service
from app.services.search.factory import build_embedding_backend

DSN = "postgresql+psycopg://u:p@127.0.0.1:5432/db"
REPO_ROOT = BACKEND_DIR.parent

LOOPBACK = "http://127.0.0.1:11434"
TEI = "http://127.0.0.1:8081"
REMOTE = "https://models.example.test/v1"

POLICIES = ("synthetic_only", "company_internal_allowed")


def settings(**overrides: Any) -> Settings:
    return Settings(database_url=DSN, frontend_origin="http://localhost:5173", **overrides)  # type: ignore[arg-type]


def configured(**overrides: Any) -> Settings:
    base: dict[str, Any] = {
        "deployment_profile": "development",
        "ai_assistant_base_url": LOOPBACK,
        "ai_assistant_model": "qwen3:8b",
        "ai_classifier_base_url": LOOPBACK,
        "ai_classifier_model": "qwen3:8b",
        "embedding_backend": "openai-compatible",
        "embedding_base_url": TEI,
        "embedding_model": "intfloat/multilingual-e5-large-instruct",
    }
    base.update(overrides)
    return settings(**base)


def capabilities(loaded: Settings) -> dict[str, bool]:
    return {
        "assistant": build_assistant_gateway(loaded) is not None,
        "classifier": build_classification_service(loaded) is not None,
        "embedding": build_embedding_backend(loaded) is not None,
    }


class TestTheDeclarationsGovernNothing:
    @pytest.mark.parametrize("policy", POLICIES)
    def test_every_capability_runs_under_either_policy(self, policy: str) -> None:
        assert capabilities(configured(ai_data_policy=policy)) == {
            "assistant": True,
            "classifier": True,
            "embedding": True,
        }

    @pytest.mark.parametrize("declared", [True, False])
    def test_the_synthetic_declaration_changes_nothing(self, declared: bool) -> None:
        assert capabilities(configured(ai_development_data_is_synthetic=declared)) == {
            "assistant": True,
            "classifier": True,
            "embedding": True,
        }

    def test_the_classifier_gateway_is_built_regardless(self) -> None:
        """The capability that used to be the one refusing."""
        for policy in POLICIES:
            assert build_classifier_gateway(configured(ai_data_policy=policy)) is not None


class TestTheExternalOptInStandsAlone:
    @pytest.mark.parametrize("policy", POLICIES)
    def test_the_opt_in_is_sufficient_whatever_the_policy(self, policy: str) -> None:
        """It used to also require `synthetic_only`.

        That coupling is the finding: a data declaration deciding whether a URL
        could be configured at all.
        """
        loaded = configured(
            ai_assistant_base_url=REMOTE,
            ai_allow_external_dev=True,
            ai_data_policy=policy,
        )

        assert loaded.assistant_gateway_base_url == REMOTE

    @pytest.mark.parametrize("policy", POLICIES)
    def test_the_opt_in_is_still_necessary(self, policy: str) -> None:
        """Its own purpose survives: a URL is not an intention."""
        with pytest.raises(ValueError, match="host is external"):
            configured(ai_assistant_base_url=REMOTE, ai_data_policy=policy)

    def test_the_refusal_names_the_opt_in_and_not_the_data_policy(self) -> None:
        """An operator must be sent to the variable that actually decides."""
        with pytest.raises(ValueError) as error:
            configured(ai_classifier_base_url=REMOTE)

        message = str(error.value)
        assert "AI_ALLOW_EXTERNAL_DEV" in message
        assert "AI_DATA_POLICY" not in message
        assert "synthetic_only" not in message


class TestCompanyModeIsUnchanged:
    def test_https_is_still_required(self) -> None:
        with pytest.raises(ValueError, match="https"):
            settings(
                deployment_profile="company",
                ai_llm_base_url="http://models.internal.example",
                ai_internal_host_allowlist="models.internal.example",
            )

    def test_the_allowlist_is_still_required(self) -> None:
        with pytest.raises(ValueError, match="AI_INTERNAL_HOST_ALLOWLIST"):
            settings(
                deployment_profile="company",
                ai_llm_base_url="https://somewhere.else.example",
                ai_internal_host_allowlist="models.internal.example",
            )

    @pytest.mark.parametrize("policy", POLICIES)
    def test_an_approved_company_endpoint_works_under_either_policy(self, policy: str) -> None:
        loaded = settings(
            deployment_profile="company",
            ai_data_policy=policy,
            ai_llm_base_url="https://models.internal.example",
            ai_assistant_model="assistant-alias",
            ai_classifier_model="classifier-alias",
            ai_internal_host_allowlist="models.internal.example",
        )

        assert capabilities(loaded)["assistant"] is True
        assert capabilities(loaded)["classifier"] is True


class TestTheProseMatchesTheCode:
    """The stale sentence is the version a person actually follows."""

    def runbook(self) -> str:
        return (REPO_ROOT / "docs/operations/AI_ASSISTANT.md").read_text(encoding="utf-8")

    def policy_module(self) -> str:
        return Path(BACKEND_DIR / "app/core/ai_policy.py").read_text(encoding="utf-8")

    def profiles(self) -> str:
        return (REPO_ROOT / "docs/architecture/AI_DEPLOYMENT_PROFILES.md").read_text(
            encoding="utf-8"
        )

    def spec(self) -> str:
        return (REPO_ROOT / "docs/PROJECT_SPEC.md").read_text(encoding="utf-8")

    def test_the_runbook_no_longer_pairs_the_opt_in_with_the_data_policy(self) -> None:
        text = self.runbook()

        assert "`AI_ALLOW_EXTERNAL_DEV=true` **and**" not in text
        assert "`AI_DATA_POLICY=synthetic_only` — setting a URL" not in text

    def test_the_runbook_still_documents_the_opt_in(self) -> None:
        assert "AI_ALLOW_EXTERNAL_DEV=true" in self.runbook()

    def test_the_runbook_says_the_declarations_gate_nothing(self) -> None:
        text = self.runbook()

        assert "gate nothing" in text or "govern nothing" in text

    def test_the_policy_module_describes_endpoint_validation(self) -> None:
        """Its docstring used to open by describing content permission."""
        header = self.policy_module().split('"""')[1]

        assert "endpoint" in header.lower()
        assert "Nothing here reasons about content." in header

    def test_the_policy_module_claims_no_content_authority(self) -> None:
        text = self.policy_module()

        assert "may receive company operational content" not in text
        assert "sends operational content only to approved" not in text

    def test_the_architecture_note_no_longer_refuses_on_the_data_policy(self) -> None:
        """Its development table listed the removed refusal as a row."""
        text = self.profiles()

        assert "`AI_DATA_POLICY≠synthetic_only` | **refused**" not in text
        assert "AI_ALLOW_EXTERNAL_DEV=true` | allowed" in text

    def test_the_architecture_note_names_the_property_that_exists(self) -> None:
        """`ai_may_send_company_data` was renamed when it stopped deciding."""
        text = self.profiles()

        assert "ai_may_send_company_data" not in text
        assert "ai_declares_company_data" in text

    def test_the_spec_does_not_call_the_data_policy_an_authorization_axis(self) -> None:
        """The top-level contract is the version an auditor reads first."""
        text = self.spec()

        assert "requires explicit opt-in and `AI_DATA_POLICY=synthetic_only`" not in text
        assert "the centralized company-data permission is enabled" not in text

    def test_the_renamed_property_is_the_one_the_code_has(self) -> None:
        """Guards the docs above against being right about a wrong name."""
        config = Path(BACKEND_DIR / "app/core/config.py").read_text(encoding="utf-8")

        assert "def ai_declares_company_data" in config
        assert "def ai_may_send_company_data" not in config
