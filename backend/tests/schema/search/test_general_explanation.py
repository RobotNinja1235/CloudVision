"""A technology the library does not hold: a labelled explanation, or the refusal that stood.

The route is on by default since 2026-11-03 (``AI_ASSISTANT_GENERAL_EXPLANATIONS_ENABLED``). These
pin what it does when it is on, against production planning and the assistant service on PostgreSQL; only the
model and the embedding arithmetic are fakes:

* the answer starts with the label the code writes, and carries nothing the model was not asked for;
* the model's prompt holds the question and no company data;
* the company's half of a question stays the company's: separate, from its own records;
* a reply that may not be shown - another script, a link, an evidence marker, a sentence about the
  organisation, no Hebrew - is never shown: the refusal that stood before is what the reader gets;
* a model that is unsure, down, or absent leaves the refusal;
* a technology the library does hold is answered from the library, as before.
"""

from __future__ import annotations

import json
from collections.abc import Iterator
from dataclasses import dataclass, field

import pytest
from sqlalchemy import Engine, text
from sqlalchemy.orm import Session, sessionmaker

from app.services.ai.exceptions import LLMGatewayUnavailableError
from app.services.ai.gateway_types import GatewayCompletion
from app.services.assistant.general_explanation import GENERAL_LABEL
from app.services.assistant.service import AssistantService
from app.services.search.embedding import DeterministicFakeEmbeddingBackend
from tests.database_safety import assert_dedicated_test_database

pytestmark = pytest.mark.integration

EXPLANATION = (
    "Kubernetes היא מערכת שמריצה ומנהלת קונטיינרים על הרבה שרתים. "
    "היא מפעילה אותם מחדש כשהם נופלים ומפזרת ביניהם את העומס."
)
REFUSAL = "לא נמצא מסמך ידע טכני מאומת על"


@pytest.fixture(autouse=True)
def _clean_local(schema_engine: Engine) -> Iterator[None]:
    def clear() -> None:
        assert_dedicated_test_database(schema_engine.url)
        with schema_engine.begin() as connection:
            connection.execute(
                text(
                    "TRUNCATE ai_message_sources, ai_messages, ai_conversations, "
                    "knowledge_documents, knowledge_imports, cloud_service_knowledge, "
                    "cmdb_ci_service RESTART IDENTITY CASCADE"
                )
            )

    clear()
    yield
    clear()


@dataclass
class Gateway:
    reply: str = json.dumps({"answer": EXPLANATION, "unsure": False}, ensure_ascii=False)
    prompts: list[str] = field(default_factory=list)
    fail: bool = False

    @property
    def model_id(self) -> str:
        return "general-test"

    def complete(self, prompt: str) -> GatewayCompletion:
        self.prompts.append(prompt)
        if self.fail:
            raise LLMGatewayUnavailableError("down")
        return GatewayCompletion(content=self.reply, model_id="general-test", latency_ms=1)


def service(
    session_factory: sessionmaker[Session],
    gateway: Gateway | None,
    *,
    enabled: bool = True,
) -> AssistantService:
    return AssistantService(
        session_factory,
        gateway,
        DeterministicFakeEmbeddingBackend(),
        timezone="Asia/Jerusalem",
        general_explanations=enabled,
    )


def reply_of(answer: str, *, unsure: bool = False) -> str:
    return json.dumps({"answer": answer, "unsure": unsure}, ensure_ascii=False)


class TestWhenItIsOn:
    def test_a_general_question_is_explained_under_its_label(
        self, session_factory: sessionmaker[Session]
    ) -> None:
        gateway = Gateway()

        result = service(session_factory, gateway).ask("מה זה Kubernetes?")

        assert result.answer.startswith(GENERAL_LABEL)
        assert EXPLANATION in result.answer
        assert result.status == "answered"
        assert result.sources == []  # nothing was cited: the label says whose knowledge it is
        assert result.model_name == "general-test"
        assert len(gateway.prompts) == 1

    def test_the_prompt_carries_the_question_and_no_company_data(
        self, session_factory: sessionmaker[Session]
    ) -> None:
        gateway = Gateway()

        service(session_factory, gateway).ask("מה זה Kubernetes?")

        prompt = gateway.prompts[0]
        assert "Kubernetes" in prompt and "הידע הכללי שלך" in prompt
        for company_word in ("CHG0", "INC0", "ServiceNow", "cmdb_ci_service"):
            assert company_word not in prompt

    def test_the_model_is_asked_the_general_part_only(
        self, session_factory: sessionmaker[Session]
    ) -> None:
        gateway = Gateway()

        service(session_factory, gateway).ask("מה זה Kubernetes ואיך הוא משמש אצלנו?")

        assert "מה זה Kubernetes" in gateway.prompts[0]
        assert "אצלנו" not in gateway.prompts[0].split("השאלה:")[-1]

    def test_a_company_question_beside_it_is_answered_from_the_companys_records(
        self, session_factory: sessionmaker[Session]
    ) -> None:
        result = service(session_factory, Gateway()).ask("מה זה Kubernetes ואיך הוא משמש אצלנו?")

        general, _, company = result.answer.partition("לגבי הארגון:")
        assert GENERAL_LABEL in general and EXPLANATION in general
        assert company.strip()  # the company half is its own paragraph, from its own records


class TestAQuestionAboutTheCompany:
    def test_a_question_only_about_how_we_use_it_is_not_asked_of_the_model(
        self, session_factory: sessionmaker[Session]
    ) -> None:
        gateway = Gateway()

        result = service(session_factory, gateway).ask("איך אנחנו מפעילים Kubernetes אצלנו?")

        assert GENERAL_LABEL not in result.answer
        assert gateway.prompts == []


class TestWhenTheReplyMayNotBeShown:
    @pytest.mark.parametrize(
        "bad",
        [
            "Kubernetes is a container orchestrator.",  # not Hebrew
            "Kubernetes היא מערכת. 這是一個容器 orchestrator.",  # another script
            "Kubernetes היא מערכת, ראו https://kubernetes.io לפרטים.",  # a link
            "Kubernetes מנהלת קונטיינרים [S1] על הרבה שרתים.",  # an evidence marker
            "Kubernetes מנהלת קונטיינרים, ואצלנו היא רצה על שלושה שרתים.",  # about the organisation
            "",
        ],
    )
    def test_the_refusal_that_stood_is_what_the_reader_gets(
        self, session_factory: sessionmaker[Session], bad: str
    ) -> None:
        result = service(session_factory, Gateway(reply=reply_of(bad))).ask("מה זה Kubernetes?")

        assert GENERAL_LABEL not in result.answer
        assert REFUSAL in result.answer and "Kubernetes" in result.answer

    def test_a_reply_that_is_not_json_is_not_shown(
        self, session_factory: sessionmaker[Session]
    ) -> None:
        result = service(session_factory, Gateway(reply="Kubernetes היא מערכת.")).ask(
            "מה זה Kubernetes?"
        )

        assert GENERAL_LABEL not in result.answer and REFUSAL in result.answer

    def test_a_model_that_says_it_is_unsure_leaves_the_refusal(
        self, session_factory: sessionmaker[Session]
    ) -> None:
        result = service(session_factory, Gateway(reply=reply_of("לא בטוח", unsure=True))).ask(
            "מה זה Kubernetes?"
        )

        assert GENERAL_LABEL not in result.answer and REFUSAL in result.answer

    def test_a_model_that_is_down_leaves_the_refusal(
        self, session_factory: sessionmaker[Session]
    ) -> None:
        result = service(session_factory, Gateway(fail=True)).ask("מה זה Kubernetes?")

        assert GENERAL_LABEL not in result.answer and REFUSAL in result.answer

    def test_no_model_at_all_leaves_the_refusal(
        self, session_factory: sessionmaker[Session]
    ) -> None:
        result = service(session_factory, None).ask("מה זה Kubernetes?")

        assert GENERAL_LABEL not in result.answer and REFUSAL in result.answer


class TestWhenItIsOff:
    def test_the_refusal_stands_and_the_model_is_not_asked(
        self, session_factory: sessionmaker[Session]
    ) -> None:
        gateway = Gateway()

        result = service(session_factory, gateway, enabled=False).ask("מה זה Kubernetes?")

        assert REFUSAL in result.answer and GENERAL_LABEL not in result.answer
        assert gateway.prompts == []
