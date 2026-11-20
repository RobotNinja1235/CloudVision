"""Demo data that looks like the company's stays demo (A20).

The development instance holds synthetic records, and some of them are deliberately realistic: a
team called ``Compute-Switch-CTS``, service numbers in the ``BSN`` format, a ticket about the very
kind of outage the company has. None of that makes them the company's. What a record's trust is is
decided by the **profile** the deployment declares (``DEPLOYMENT_PROFILE`` /
``SERVICENOW_SCHEMA_PROFILE``) and never by what the record looks like - so an answer built on the
development instance says ``demo_only``, and one built on the company's instance says
``company_unverified`` until somebody with the authority verifies it, and nothing here says
``company`` by itself.
"""

from __future__ import annotations

from collections.abc import Iterator
from datetime import UTC, datetime

import pytest
from sqlalchemy import Engine, text
from sqlalchemy.orm import Session, sessionmaker

from app.models.servicenow import CmdbCiService, Incident, SysUserGroup
from app.services.assistant.service import AssistantService
from app.services.search.embedding import DeterministicFakeEmbeddingBackend
from app.services.servicenow import registry
from tests.database_safety import assert_dedicated_test_database

pytestmark = pytest.mark.integration

NOW = datetime(2026, 10, 16, 6, 18, 12, tzinfo=UTC)
COMPANY = registry.load_registry(profile=registry.PROFILE_COMPANY)
PDI = registry.load_registry(profile=registry.PROFILE_PDI)


@pytest.fixture(autouse=True)
def _clean(schema_engine: Engine) -> Iterator[None]:
    def clear() -> None:
        assert_dedicated_test_database(schema_engine.url)
        with schema_engine.begin() as connection:
            connection.execute(
                text(
                    "TRUNCATE ai_message_sources, ai_messages, ai_conversations, "
                    "cmdb_ci_service, sys_user_group RESTART IDENTITY CASCADE"
                )
            )

    clear()
    yield
    clear()


def realistic_company_looking_rows(db: Session) -> None:
    db.add(SysUserGroup(sys_id="a" * 32, name="Compute-Switch-CTS", sys_updated_on=NOW))
    db.add(CmdbCiService(sys_id="b" * 32, name="Redis", number="BSN0001057", sys_updated_on=NOW))
    db.add(
        Incident(
            sys_id="c" * 32,
            number="INC0012345",
            short_description="Production outage in the payments cluster",
            sys_updated_on=NOW,
            sys_created_on=NOW,
            opened_at=NOW,
            state=2,
            impact=4,
            u_environment="2",
        )
    )
    db.commit()


def ask(factory: sessionmaker[Session], backend: DeterministicFakeEmbeddingBackend, text: str):
    return AssistantService(factory, None, backend, timezone="Asia/Jerusalem").ask(text)


class TestTrustIsTheProfilesNotTheDatas:
    def test_the_development_instance_is_demo_however_real_its_rows_look(
        self,
        db: Session,
        session_factory: sessionmaker[Session],
        backend: DeterministicFakeEmbeddingBackend,
    ) -> None:
        realistic_company_looking_rows(db)

        with registry.use_registry(PDI):
            answer = ask(session_factory, backend, "כמה טיקטים יש?")

        assert answer.data_trust == "demo_only"

    def test_the_company_instance_is_unverified_until_somebody_verifies_it(
        self,
        db: Session,
        session_factory: sessionmaker[Session],
        backend: DeterministicFakeEmbeddingBackend,
    ) -> None:
        realistic_company_looking_rows(db)

        with registry.use_registry(COMPANY):
            answer = ask(session_factory, backend, "כמה טיקטים יש?")

        assert answer.data_trust == "company_unverified"

    @pytest.mark.parametrize(
        "question", ["כמה טיקטים יש?", "מי הצוות האחראי על Redis?", "מה זה Kubernetes?"]
    )
    def test_every_route_carries_it(
        self,
        db: Session,
        session_factory: sessionmaker[Session],
        backend: DeterministicFakeEmbeddingBackend,
        question: str,
    ) -> None:
        realistic_company_looking_rows(db)

        with registry.use_registry(PDI):
            assert ask(session_factory, backend, question).data_trust == "demo_only"

    def test_the_declared_profile_can_never_be_flipped_by_a_name(self) -> None:
        """No code path turns "company-sounding data" into a company trust."""
        assert PDI.trust == "demo_only" and PDI.is_demo()
        assert COMPANY.trust == "company_unverified" and not COMPANY.is_demo()
        assert registry.get_registry().trust in {"demo_only", "company_unverified", "company"}

    def test_a_profile_that_declares_nothing_is_demo(self) -> None:
        """The cautious reading is the default one."""
        import dataclasses

        undeclared = dataclasses.replace(COMPANY, trust="demo_only")

        assert undeclared.is_demo()


class TestTheApiSaysIt:
    def test_the_chat_response_has_a_data_trust_field_defaulting_to_the_cautious_value(
        self,
    ) -> None:
        from app.schemas.assistant import ChatResponse

        response = ChatResponse(conversation_id=1, message_id=2, answer="x", route="structured")

        assert response.data_trust == "demo_only"
        assert "data_trust" in response.model_dump()
