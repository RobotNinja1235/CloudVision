"""`AI_DATA_POLICY` describes a deployment. It does not permit anything.

Phase 15.1 removed two rules that read a data declaration as a permission: a
runtime gate on the classifier, and a startup rule refusing an external
development endpoint unless the declaration said `synthetic_only`. Both blocked
a correctly configured runtime over what its records were said to contain.

Both were also documented - in a runbook an operator reads, in the `.env`
comments they copy, in the README, and in the module's own docstrings - and
that documentation outlived the code. So these tests hold two things at once:
that the behaviour is gone, and that the prose describing it is gone too. A
stale sentence in a runbook is not cosmetic; it is the version of the rule a
person will actually follow.

The prose half is a *claim guard*, not a list of forbidden sentences. It reads
every active operator-facing file, breaks it into statements, and looks for the
shape the removed rules take: a declaration standing next to a permission verb
and a runtime thing for it to decide. Statements that deny the rule, or report
its history, are allowed - that is how a document explains what changed. The
guard is itself tested, on samples that must be caught and samples that must
not, so it can be trusted to be neither brittle nor decorative.
"""

from __future__ import annotations

import re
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

    @pytest.mark.parametrize("declared", [True, False])
    def test_the_opt_in_is_sufficient_whatever_the_synthetic_declaration(
        self, declared: bool
    ) -> None:
        """The second declaration, held to the same standard as the first."""
        loaded = configured(
            ai_assistant_base_url=REMOTE,
            ai_allow_external_dev=True,
            ai_development_data_is_synthetic=declared,
        )

        assert loaded.assistant_gateway_base_url == REMOTE

    @pytest.mark.parametrize("policy", POLICIES)
    def test_the_opt_in_is_still_necessary(self, policy: str) -> None:
        """Its own purpose survives: a URL is not an intention."""
        with pytest.raises(ValueError, match="host is external"):
            configured(ai_assistant_base_url=REMOTE, ai_data_policy=policy)

    @pytest.mark.parametrize("declared", [True, False])
    def test_no_declaration_can_stand_in_for_the_opt_in(self, declared: bool) -> None:
        """Declaring synthetic data does not open the endpoint either."""
        with pytest.raises(ValueError, match="host is external"):
            configured(ai_assistant_base_url=REMOTE, ai_development_data_is_synthetic=declared)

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


# ---------------------------------------------------------------------------
# The claim guard
# ---------------------------------------------------------------------------

#: Every active file that states this contract to an operator. Historical
#: records under `docs/phases/` are deliberately absent: they describe what a
#: phase did at the time it did it, and rewriting them to match today would
#: destroy the record rather than correct it.
ACTIVE_SOURCES: tuple[str, ...] = (
    ".env.example",
    "README.md",
    "docs/PHASES.md",
    "docs/PROJECT_SPEC.md",
    "docs/architecture/AI_DEPLOYMENT_PROFILES.md",
    "docs/operations/AI_ASSISTANT.md",
    "docs/operations/CHANGE_TYPE_CLASSIFICATION.md",
    "backend/app/core/ai_policy.py",
)

#: Naming a declaration - the variable, one of its values, or the English for
#: either.
DECLARATION = re.compile(
    r"AI_DATA_POLICY|AI_DEVELOPMENT_DATA_IS_SYNTHETIC|synthetic_only"
    r"|company_internal_allowed|data policy|data declaration"
    r"|synthetic declaration|content policy|content permission"
    # The same rule, written out. `.env.example` and the classifier runbook
    # both stated it in English, and a guard that only knew the settings
    # spelling would have passed the sentence the review actually found.
    r"|\breal operational content\b"
    # ...and the same declaration named in prose rather than by its value.
    # "synthetic/test-only policy" is the settings value written out, and a
    # guard that knew only the underscored spelling read straight past it in
    # a list of testing requirements. The noun matters: "this dataset is
    # synthetic" is a fact about records, not a name for the setting.
    r"|\bsynthetic[\s/-]*(?:test[\s/-]*)?only\b"
    r"|\bsynthetic\b[\w/-]*[\s-]*(?:policy|data|records?|content|classification)\b",
    re.IGNORECASE,
)

#: Saying something is needed before something else may happen.
REQUIREMENT = re.compile(
    r"\b(?:requires?|required|requirement|prerequisite|mandatory|needs?|needed"
    r"|must (?:say|be|have|also)|(?:has|have|had) to (?:say|be)"
    # A bare "only" is a requirement when it lands beside a declaration and
    # an endpoint: "may be used for synthetic/test data only" restricts just as
    # firmly as "requires", and reads as a description while doing it.
    r"|only (?:under|with|when|if|on|once|after|for)|\bonly\b)",
    re.IGNORECASE,
)

#: Saying something decides an outcome.
DECISION = re.compile(
    r"\b(?:permit\w*|permission\w*|authoris\w+|authoriz\w+|grants?|granted"
    r"|allows?|allowed|refus\w+|reject\w+|block\w+|forbid\w+|gates?|gated"
    r"|governs?|governed|decides?|decided|controls?|enables?|disables?"
    r"|combines?|combined|substitutes?)\b",
    re.IGNORECASE,
)

#: What the decision would be *about*. A declaration sitting beside a
#: permission verb is only a claim about the runtime if a runtime thing is
#: named; "answers a different question" is prose, not a rule.
SUBJECT = re.compile(
    r"\b(?:external|public|endpoint|gateway|url|model|inference|runtime"
    r"|request|assistant|classifier|embedding|capability|capabilities"
    r"|profile)\b",
    re.IGNORECASE,
)

#: A statement carrying one of these is denying the rule rather than stating
#: it. "gates nothing", "neither grants nor refuses", "allowed, whatever the
#: data policy says" - all describe the contract correctly.
DISCLAIMER = re.compile(
    r"\bnot\b|n't\b|\bnever\b|\bneither\b|\bnor\b|\bnothing\b|\bno\b"
    r"|\bcannot\b|\bwithout\b|\bwhatever\b|\bwhichever\b|\bregardless\b"
    r"|\beither value\b|\bboth values\b|declarat\w+|\bdescriptive\b",
    re.IGNORECASE,
)

#: The same, for a table row. A row is a condition and its outcome, so a bare
#: "not" or "no" belongs to the condition - `AI_DATA_POLICY not synthetic_only
#: | refused` is the rule, written out - and only the emphatic denials can be
#: read as disowning it.
TERSE_DISCLAIMER = re.compile(
    r"\bnever\b|\bneither\b|\bnor\b|\bnothing\b|\bcannot\b|\bwhatever\b"
    r"|\bwhichever\b|\bregardless\b|declarat\w+|\bdescriptive\b",
    re.IGNORECASE,
)

#: A statement carrying one of these - or immediately following one that does
#: - is reporting what the rule used to be. Documents have to be able to say
#: what changed, or an operator reading an old `.env` cannot tell why.
HISTORY = re.compile(
    r"\bused to\b|\bno longer\b|\bremoved\b|\bretired\b|\bpreviously\b"
    r"|\bformerly\b|\bearlier version\b|\bhistoric\w*|\bonce\b"
    r"|\buntil Phase\b|\bbefore Phase\b|Phase 15\.1 removed|\bstopped\b"
    r"|\bbriefly\b|\bused to say\b|\bsupersed\w*|\bnon-binding\b",
    re.IGNORECASE,
)

#: Refusing an external or public endpoint outright.
CATEGORICAL_REFUSAL = re.compile(
    r"\b(?:public|external)\b[^.;:]{0,40}?"
    r"\b(?:inference|endpoint|gateway|model|service|AI)\b"
    r"[^.;:]{0,80}?\b(?:refus\w+|reject\w+|forbid\w+|never|not permitted"
    r"|not allowed|impossible)\b"
    r"|\b(?:refus\w+|reject\w+|forbid\w+|never)\b[^.;:]{0,60}?"
    r"\b(?:public|external)\b[^.;:]{0,40}?"
    r"\b(?:inference|endpoint|gateway|model|service|AI)\b",
    re.IGNORECASE,
)

#: What makes such a refusal true rather than stale: it is scoped to company
#: mode, or it names the opt-in that lifts it.
REFUSAL_SCOPE = re.compile(r"AI_ALLOW_EXTERNAL_DEV|\bcompany\b|\bopt-in\b", re.IGNORECASE)


#: How far back a claim's own subject may sit. A value list writes the
#: declaration on one line and the rule on the next - "synthetic_only:
#: invented records only. Required for any external development gateway." -
#: and reading each sentence alone would miss exactly that shape.
CONTEXT = 2

#: How far forward to look for a disclaimer. A record of a retired rule states
#: the rule and *then* marks it - "...synthetic/test-only policy. *(Superseded
#: by Phase 15.1: ...)*" - which is the only honest way to keep a history
#: readable. One statement, because the marker always follows immediately.
AHEAD = 1


def blocks(text: str) -> list[list[str]]:
    """Break a document into paragraphs, and those into statements.

    Prose is unwrapped first, because these files wrap at eighty columns and a
    rule split across two lines is still one rule. Table rows, list items and
    headings stay whole - they are already one statement each - and `.env`
    comment markers are stripped so a commented paragraph reads as a paragraph.
    Paragraph boundaries are kept because a claim's halves may share a
    paragraph but never share a document.

    Fenced blocks and diagram lines are the exception: their lines are not a
    paragraph, and joining them produces sentences nobody wrote. A profile
    diagram reading "gateway: explicit opt-in only" then "data policy:
    declared" would otherwise unwrap into a claim about the two together.
    """
    units: list[str] = []
    buffer: list[str] = []
    fenced = False

    def flush() -> None:
        if buffer:
            units.append(" ".join(buffer))
            buffer.clear()

    for raw in text.splitlines():
        line = re.sub(r"^\s*#\s?", "", raw) if raw.lstrip().startswith("#") else raw
        stripped = line.strip()
        if stripped.startswith("```"):
            flush()
            fenced = not fenced
            units.append("")
            continue
        if not stripped:
            flush()
            units.append("")
            continue
        if fenced or stripped[0] in "\u251c\u2514\u2502\u2500\u250c\u2510\u2518":
            # One line, one statement, still in this block's group.
            flush()
            units.append(stripped)
            continue
        if stripped.startswith("|"):
            # A run of table rows is one group. A row says "refused" and the
            # header says what is being refused, so reading a row alone would
            # miss the claim the table is making.
            flush()
            units.append(stripped)
            continue
        if stripped[0] in "-*=":
            flush()
            units.append(stripped)
            units.append("")
            continue
        buffer.append(stripped)
    flush()

    grouped: list[list[str]] = []
    current: list[str] = []
    for unit in units:
        if not unit:
            if current:
                grouped.append(current)
                current = []
            continue
        current.extend(part for part in re.split(r"(?<=[.;:?!])\s+", unit) if part.strip())
    if current:
        grouped.append(current)
    return grouped


def statements(text: str) -> list[str]:
    """Every statement, paragraph boundaries discarded."""
    return [statement for group in blocks(text) for statement in group]


def _disclaims(statement: str) -> bool:
    """Does this statement disown the rule it is standing next to?"""
    terse = statement.lstrip().startswith("|")
    return bool((TERSE_DISCLAIMER if terse else DISCLAIMER).search(statement))


def _excused(context: list[str]) -> bool:
    """Is this claim denied by its own wording, or marked as history?"""
    return any(_disclaims(part) or HISTORY.search(part) for part in context)


def stale_claims(text: str) -> list[str]:
    """Statements asserting that a declaration decides a runtime outcome.

    The permission verb has to be in the statement itself; what it is about -
    the declaration, and the endpoint or capability being decided - may have
    been named a sentence or two earlier in the same paragraph, or in the
    header row above a table.
    """
    found: list[str] = []
    for group in blocks(text):
        for index, statement in enumerate(group):
            if not (REQUIREMENT.search(statement) or DECISION.search(statement)):
                continue
            context = group[max(0, index - CONTEXT) : index + 1]
            if not any(DECLARATION.search(part) for part in context):
                continue
            if not any(SUBJECT.search(part) for part in context):
                continue
            if _excused(group[max(0, index - CONTEXT) : index + 1 + AHEAD]):
                continue
            found.append(statement)
    return found


def categorical_refusals(text: str) -> list[str]:
    """Statements refusing external inference without saying under what.

    History is excused here too, and only history: "never permitted" is a
    refusal, not a denial of one, so the disclaimer words must not apply.
    """
    found: list[str] = []
    for group in blocks(text):
        for index, statement in enumerate(group):
            if not CATEGORICAL_REFUSAL.search(statement):
                continue
            if REFUSAL_SCOPE.search(statement):
                continue
            window = group[max(0, index - CONTEXT) : index + 1 + AHEAD]
            if any(HISTORY.search(part) for part in window):
                continue
            found.append(statement)
    return found


def read(relative: str) -> str:
    return (REPO_ROOT / relative).read_text(encoding="utf-8")


class TestNoActiveDocumentClaimsADataGate:
    """The finding, generalised: no operator-facing file may state the rule."""

    @pytest.mark.parametrize("source", ACTIVE_SOURCES)
    def test_no_declaration_is_documented_as_deciding_anything(self, source: str) -> None:
        claims = stale_claims(read(source))

        assert claims == [], f"{source} states a removed rule:\n  " + "\n  ".join(claims)

    @pytest.mark.parametrize("source", ACTIVE_SOURCES)
    def test_no_external_endpoint_is_refused_out_of_hand(self, source: str) -> None:
        """True only in company mode, or without the opt-in. Never flatly."""
        refusals = categorical_refusals(read(source))

        assert refusals == [], f"{source} refuses too broadly:\n  " + "\n  ".join(refusals)


class TestTheGuardCatchesTheRealThing:
    """A guard nobody has seen fail is a guard nobody should trust.

    These are the claims the review found, in the words it found them in and in
    a few it did not, so the guard is known to be load-bearing rather than
    merely green.
    """

    CAUGHT = [
        "An external one needs `AI_ALLOW_EXTERNAL_DEV=true` **and** "
        "`AI_DATA_POLICY=synthetic_only`.",
        "synthetic_only: invented records only. Required for any external development gateway.",
        "`development` + an external LLM gateway requires explicit opt-in and "
        "`AI_DATA_POLICY=synthetic_only`.",
        "The data policy and the deployment profile combine to decide whether the "
        "classifier may send a request.",
        "AI_DEVELOPMENT_DATA_IS_SYNTHETIC must be true before the assistant will answer.",
        "company_internal_allowed permits real operational content to reach the configured model.",
        "Development uses the external test gateway, and synthetic_only is mandatory "
        "for that endpoint.",
        # The same claim written out, which is how two of the files said it.
        "Development uses the external test gateway, and synthetic data only is "
        "required for that endpoint.",
        # The exact line the acceptance review found, in a list of testing
        # requirements - where a rule is at its most terse and its least
        # obviously a rule.
        "Development external LiteLLM requires explicit opt-in and synthetic/test-only policy.",
        # ...and the ways the same requirement could come back worded.
        "An external development gateway requires a synthetic-only policy.",
        "Development external AI needs a synthetic/test policy.",
        "A synthetic data policy is required for external development.",
        "External development requires synthetic/test-only data.",
        "AI_DATA_POLICY is required together with the external opt-in.",
        "An external compatibility gateway may be used for synthetic/test data only.",
        "An external test gateway may be used, but only with synthetic/test data.",
        # A diagram states rules too, one edge at a time.
        "\u2514\u2500 only with synthetic/test data MAY reach an external gateway.",
        "development: an external gateway MAY be used \u2502 only on explicit "
        "opt-in \u2502 only with synthetic/test data",
        "external gateway: explicit opt-in only. data policy: synthetic/test "
        "only when that gateway is used",
    ]

    @pytest.mark.parametrize("claim", CAUGHT)
    def test_a_reintroduced_rule_is_caught(self, claim: str) -> None:
        assert stale_claims(claim) != []

    REFUSALS = [
        "Endpoint policy refusing any public inference service.",
        "A public inference service is refused when the client is built.",
        "An external AI endpoint is never permitted.",
    ]

    @pytest.mark.parametrize("refusal", REFUSALS)
    def test_a_categorical_refusal_is_caught(self, refusal: str) -> None:
        assert categorical_refusals(refusal) != []


class TestTheGuardIsLoadBearingInEveryFile:
    """The samples above are strings. These are the files themselves.

    A guard can pass its own unit tests and still miss the shape a particular
    document writes the rule in - a value list in `.env.example`, a table row
    in the architecture note, an enum comment in the module. So each file gets
    its own regression put back, in that file's own idiom, and has to notice.
    """

    #: What the review actually found, restored to the file it was found in.
    REGRESSIONS: dict[str, str] = {
        ".env.example": (
            "# synthetic_only            invented/test records only. Required for any\n"
            "#                           external development gateway."
        ),
        "README.md": (
            "The endpoint must be loopback, RFC1918, or an approved internal host; "
            "a public inference service is refused when the client is built."
        ),
        "docs/PROJECT_SPEC.md": (
            "- `development` + an external gateway requires explicit opt-in and "
            "`AI_DATA_POLICY=synthetic_only`."
        ),
        "docs/architecture/AI_DEPLOYMENT_PROFILES.md": (
            "| Endpoint | Result |\n|---|---|\n"
            "| anything else, opt-in, `AI_DATA_POLICY` not `synthetic_only` | **refused** |"
        ),
        "docs/operations/AI_ASSISTANT.md": (
            "An external one needs `AI_ALLOW_EXTERNAL_DEV=true` and "
            "`AI_DATA_POLICY=synthetic_only`."
        ),
        "docs/operations/CHANGE_TYPE_CLASSIFICATION.md": (
            "**Development** - the external test gateway, synthetic data only, "
            "which that endpoint requires:"
        ),
        "backend/app/core/ai_policy.py": (
            "    May an external gateway be used? Only under a synthetic_only data policy."
        ),
        "docs/PHASES.md": (
            "- Development external AI requires explicit opt-in and a synthetic/test-only policy."
        ),
    }

    @pytest.mark.parametrize("source", ACTIVE_SOURCES)
    def test_the_file_would_notice_its_own_rule_coming_back(self, source: str) -> None:
        clean = read(source)
        assert stale_claims(clean) == []
        assert categorical_refusals(clean) == []

        restored = f"{clean}\n\n{self.REGRESSIONS[source]}\n"

        assert stale_claims(restored) or categorical_refusals(restored), (
            f"{source} could have the rule put back without the guard noticing"
        )


class TestTheGuardLeavesTrueStatementsAlone:
    """The other half. A guard that bans accurate prose is worse than none.

    Everything here is language the contract *wants* a document to be able to
    use: the declarations exist, they are named, their values are explained,
    company mode still restricts endpoints, and the opt-in is still required.
    """

    ALLOWED = [
        "`AI_DATA_POLICY` is declarative metadata and grants no runtime permission.",
        "`AI_DEVELOPMENT_DATA_IS_SYNTHETIC` records what this deployment believes it "
        "holds, and gates nothing.",
        "The development data is synthetic.",
        "An external development endpoint requires `AI_ALLOW_EXTERNAL_DEV=true`.",
        "Setting a URL is not consent: the external opt-in must be switched on deliberately.",
        "Under `company` the endpoint must be https and its host must appear in "
        "`AI_INTERNAL_HOST_ALLOWLIST`.",
        "There is no allow-all fallback in company mode.",
        "`AI_DATA_POLICY` used to be required to say `synthetic_only` before an "
        "external endpoint could be configured, and Phase 15.1 removed that.",
        "synthetic_only: this deployment says it holds invented records. Valid in either profile.",
        "The company profile rejects an accidental public AI endpoint.",
        "`DEPLOYMENT_PROFILE` and `AI_DATA_POLICY` answer different questions, and "
        "only one of them is answered by refusing something.",
        "Anything else is allowed, whatever the data policy says.",
        # Descriptive language about the records themselves, which a document
        # must stay free to use.
        "This dataset is synthetic.",
        "Synthetic/test data is used in development.",
        "AI_DATA_POLICY documents the intended data classification.",
        "The development database holds synthetic records, and says so.",
        "Development external AI endpoints require explicit AI_ALLOW_EXTERNAL_DEV "
        "opt-in; AI_DATA_POLICY and AI_DEVELOPMENT_DATA_IS_SYNTHETIC are "
        "declarations only and are not runtime permission conditions.",
    ]

    @pytest.mark.parametrize("statement", ALLOWED)
    def test_accurate_language_is_not_flagged(self, statement: str) -> None:
        assert stale_claims(statement) == []
        assert categorical_refusals(statement) == []


class TestTheDocumentsStillExplainTheContract:
    """Silence would also pass the guard above. It should not pass this one."""

    NAMING_THE_POLICY = (
        ".env.example",
        "docs/PROJECT_SPEC.md",
        "docs/architecture/AI_DEPLOYMENT_PROFILES.md",
        "docs/operations/AI_ASSISTANT.md",
        "docs/operations/CHANGE_TYPE_CLASSIFICATION.md",
    )

    STATING_THE_RULE = (*NAMING_THE_POLICY, "README.md")

    @pytest.mark.parametrize("source", NAMING_THE_POLICY)
    def test_a_file_naming_the_data_policy_says_it_is_a_declaration(self, source: str) -> None:
        text = read(source)
        assert "AI_DATA_POLICY" in text, "the sample no longer names it"

        lowered = text.lower()
        assert any(
            phrase in lowered
            for phrase in ("declarat", "descriptive", "gates nothing", "governs nothing")
        ), f"{source} names AI_DATA_POLICY without saying it decides nothing"

    @pytest.mark.parametrize("source", STATING_THE_RULE)
    def test_the_external_opt_in_is_named_where_the_rule_is_stated(self, source: str) -> None:
        """The variable that does decide has to be the one an operator sees."""
        assert "AI_ALLOW_EXTERNAL_DEV" in read(source)


class TestTheProseMatchesTheCode:
    """A few claims worth naming exactly, because they are exactly wrong."""

    def policy_module(self) -> str:
        return Path(BACKEND_DIR / "app/core/ai_policy.py").read_text(encoding="utf-8")

    def test_the_policy_module_describes_endpoint_validation(self) -> None:
        """Its docstring used to open by describing content permission."""
        header = self.policy_module().split('"""')[1]

        assert "endpoint" in header.lower()
        assert "Nothing here reasons about content." in header

    def test_the_policy_module_claims_no_content_authority(self) -> None:
        text = self.policy_module()

        assert "may receive company operational content" not in text
        assert "sends operational content only to approved" not in text

    def test_no_active_document_names_the_property_that_was_renamed(self) -> None:
        """`ai_may_send_company_data` was renamed when it stopped deciding.

        A document naming it is describing a gate that no longer has a name,
        which the claim guard above cannot see.
        """
        naming = [source for source in ACTIVE_SOURCES if "ai_may_send_company_data" in read(source)]

        assert naming == []

    def test_the_renamed_property_is_the_one_the_code_has(self) -> None:
        """Guards the documents against being right about a wrong name."""
        config = Path(BACKEND_DIR / "app/core/config.py").read_text(encoding="utf-8")

        assert "def ai_declares_company_data" in config
        assert "def ai_may_send_company_data" not in config

    def test_the_readme_no_longer_invents_a_private_address_rule(self) -> None:
        """It claimed an RFC1918 allowance the endpoint policy never had.

        `ai_policy` refuses to resolve a hostname at all, deliberately, so a
        private address is not a category it is able to recognise.
        """
        assert "RFC1918" not in read("README.md")
        assert "rfc1918" not in self.policy_module().lower()
