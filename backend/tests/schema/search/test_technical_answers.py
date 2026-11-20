"""The Redis screenshot's route, reference identity and company boundary.

These use production planning, generation-building, retrieval and assistant
service code with PostgreSQL. Only the LLM and embedding arithmetic are fake.
"""

from __future__ import annotations

from collections.abc import Iterator
from dataclasses import dataclass, field

import pytest
from sqlalchemy import Engine, text
from sqlalchemy.orm import Session, sessionmaker

from app.models.knowledge import CloudServiceKnowledge
from app.models.offline_knowledge import KnowledgeDocument
from app.models.servicenow import CmdbCiService
from app.services.ai.exceptions import LLMGatewayUnavailableError
from app.services.ai.gateway_types import GatewayCompletion
from app.services.assistant.planner import PlanningContext, plan
from app.services.assistant.plans import ConversationContext
from app.services.assistant.service import AssistantService
from app.services.search.embedding import DeterministicFakeEmbeddingBackend
from tests.database_safety import assert_dedicated_test_database
from tests.schema.search.conftest import NOW, add_change, builder

pytestmark = pytest.mark.integration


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


def _reference(
    db: Session, key: str, name: str, body: str, *, source_reference: str = ""
) -> KnowledgeDocument:
    import_id = db.execute(
        text(
            "INSERT INTO knowledge_imports (pack_id, pack_version, manifest_hash, status) "
            "VALUES ('test-pack', '1', :hash, 'succeeded') RETURNING id"
        ),
        {"hash": key.ljust(64, "0")[:64]},
    ).scalar_one()
    document = KnowledgeDocument(
        canonical_key=key,
        version=1,
        title=name,
        technology=name,
        body=body,
        source_title="Curated technical reference",
        source_reference=source_reference or None,
        content_hash=key.ljust(64, "f")[:64],
        import_id=import_id,
        is_current=True,
    )
    db.add(document)
    db.commit()
    return document


#: The reference article the tests below share. One sentence: the model's whole job is to
#: say it is the one that answers.
REDIS_BODY = "Redis הוא מאגר נתונים בזיכרון המשמש למטמון ולמונים."


@dataclass
class Gateway:
    """A model that chooses the first sentence it is offered, and remembers the prompt."""

    reply: str = '{"selected":[1],"insufficient_evidence":false}'
    prompts: list[str] = field(default_factory=list)

    def complete(self, prompt: str) -> GatewayCompletion:
        self.prompts.append(prompt)
        return GatewayCompletion(content=self.reply, model_id="test", latency_ms=1)


def _service(
    factory: sessionmaker[Session], backend: DeterministicFakeEmbeddingBackend, gateway: Gateway
) -> AssistantService:
    return AssistantService(factory, gateway, backend, timezone="Asia/Jerusalem")


def test_screenshot_redis_definition_uses_only_the_current_reference(
    db: Session,
    session_factory: sessionmaker[Session],
    backend: DeterministicFakeEmbeddingBackend,
) -> None:
    _reference(db, "redis/overview", "Redis", REDIS_BODY)
    _reference(db, "kafka/overview", "Kafka", "Kafka היא פלטפורמה לזרימת אירועים.")
    db.add(CmdbCiService(sys_id="a" * 32, name="Redis", number="BSN0001057", sys_updated_on=NOW))
    db.commit()
    assert builder(session_factory, backend).build().activated

    gateway = Gateway()
    result = _service(session_factory, backend, gateway).ask("מהו שירות redis")

    assert result.route == "semantic"
    assert result.status == "answered"
    # "What is the Redis service?" has two halves, and they never mix: the definition
    # comes from the current reference alone, the company's own entry is said afterwards,
    # under its own heading, from the catalogue.
    general, _, company = result.answer.partition("\n\nלגבי הארגון: ")
    assert "Redis הוא מאגר" in general
    assert "BSN0001057" not in general
    assert "BSN0001057" in company
    assert "לא נמצא שירות" not in result.answer
    assert "בפעילות התפעולית" not in result.answer
    assert not any(source["evidence_type"] == "structured" for source in result.sources)
    knowledge = [source for source in result.sources if source.get("source_kind")]
    assert [(source["source_kind"], source["source_identity"]) for source in knowledge[:1]] == [
        ("general_knowledge", "redis/overview")
    ]
    assert [source["source_kind"] for source in knowledge[1:]] == ["servicenow"]
    # The model saw the reference and nothing else.
    assert "Kafka" not in gateway.prompts[0].split("משפטים:")[1]
    assert "BSN0001057" not in gateway.prompts[0]


def test_editor_approved_short_answer_bypasses_unreliable_generation_but_keeps_citation(
    db: Session,
    session_factory: sessionmaker[Session],
    backend: DeterministicFakeEmbeddingBackend,
) -> None:
    _reference(
        db,
        "redis/overview",
        "Redis",
        "# Redis\n\n## תשובה קצרה בעברית\n\n"
        "Redis הוא מאגר בזיכרון למטמון [source]. תוקף מפתח ופינוי זיכרון נפרדים.\n\n"
        "English introduction outside the approved answer.\n\n"
        "## פרטים\n\nFurther source details.",
        source_reference="https://redis.io/docs/latest/develop/data-types/",
    )
    _reference(db, "kafka/overview", "Kafka", "Kafka is an event platform.")
    assert builder(session_factory, backend).build().activated
    gateway = Gateway(reply="invalid model output")
    result = _service(session_factory, backend, gateway).ask("מהו שירות Redis?")
    assert result.status == "answered"
    assert "תוקף מפתח ופינוי זיכרון נפרדים" in result.answer
    assert "English introduction" not in result.answer
    assert "Further source details" not in result.answer
    assert [(source["source_kind"], source["source_identity"]) for source in result.sources] == [
        ("general_knowledge", "redis/overview")
    ]
    assert result.sources[0]["metadata"]["reference_url"] == (
        "https://redis.io/docs/latest/develop/data-types/"
    )
    assert not gateway.prompts


@pytest.mark.parametrize(
    ("question", "expected_key"),
    [
        ("מה זה Redis?", "redis/overview"),
        ("מהו שירות redis", "redis/overview"),
        ("תסביר לי על Kafka", "kafka/overview"),
        ("What is PostgreSQL?", "postgresql/overview"),
        ("למה משתמשים ב-Redis?", "redis/overview"),
    ],
)
def test_definition_vocabulary_resolves_the_named_reference_not_a_nearby_product(
    db: Session, question: str, expected_key: str
) -> None:
    _reference(db, "redis/overview", "Redis", "Redis is an in-memory store.")
    _reference(db, "kafka/overview", "Kafka", "Kafka is an event-streaming platform.")
    _reference(db, "postgresql/overview", "PostgreSQL", "PostgreSQL is a database.")
    result = plan(
        db,
        question,
        PlanningContext(timezone="Asia/Jerusalem", inherited=ConversationContext()),
    )
    assert result.route == "semantic"
    assert result.knowledge_keys == (expected_key,)
    assert result.structured_request is None


def test_combined_question_never_uses_general_text_as_company_proof(
    db: Session,
    session_factory: sessionmaker[Session],
    backend: DeterministicFakeEmbeddingBackend,
) -> None:
    _reference(db, "redis/overview", "Redis", REDIS_BODY)
    assert builder(session_factory, backend).build().activated
    gateway = Gateway()
    result = _service(session_factory, backend, gateway).ask("מה זה Redis ואיך אנחנו משתמשים בו?")
    assert result.status == "answered"
    assert result.answer.startswith("Redis הוא")
    # The reference says what Redis is. It is not evidence that this company runs it, and
    # the catalogue is silent, so the answer says exactly that.
    assert "לגבי הארגון: בקטלוג השירותים של CloudVision לא נמצא שירות בשם Redis" in result.answer
    assert "אין בידי עובדה ארגונית מאומתת" in result.answer
    assert all(source["source_kind"] == "general_knowledge" for source in result.sources)
    assert "איך אנחנו משתמשים בו" not in gateway.prompts[0]


def test_combined_question_attributes_a_real_company_profile_separately(
    db: Session,
    session_factory: sessionmaker[Session],
    backend: DeterministicFakeEmbeddingBackend,
) -> None:
    _reference(db, "redis/overview", "Redis", REDIS_BODY)
    db.add(CmdbCiService(sys_id="a" * 32, name="Redis", number="BSN0001057", sys_updated_on=NOW))
    db.flush()
    db.add(
        CloudServiceKnowledge(
            service_id="a" * 32,
            customer_usage="לקוחות מפעילים מטמון זמני ביישומי תשלום.",
            source_note="פרופיל חברה מאושר",
        )
    )
    db.commit()
    assert builder(session_factory, backend).build().activated
    gateway = Gateway()
    result = _service(session_factory, backend, gateway).ask("מה זה Redis ואיך אנחנו משתמשים בו?")
    assert result.status == "answered"
    assert "לגבי הארגון:" in result.answer
    assert "לקוחות מפעילים מטמון זמני" in result.answer
    assert "תשלום [S3]" in result.answer, "a citation must follow the profile text directly"
    # Documents first (the reference, the catalogue entry, the profile), then the
    # computed footprint: one count per dataset, each its own source.
    assert [source["source_kind"] for source in result.sources if "source_kind" in source] == [
        "general_knowledge",
        "servicenow",
        "company_knowledge",
    ]
    footprint = [source for source in result.sources if source["evidence_type"] == "structured"]
    assert [source["source_table"] for source in footprint] == [
        "change_request",
        "problem",
        "incident",
        "sc_req_item",
    ]
    assert "לקוחות מפעילים מטמון זמני" not in gateway.prompts[0]
    assert "איך אנחנו משתמשים בו" not in gateway.prompts[0]


def test_company_team_followup_keeps_subject_and_uses_only_catalogue(
    db: Session,
    session_factory: sessionmaker[Session],
    backend: DeterministicFakeEmbeddingBackend,
) -> None:
    _reference(db, "redis/overview", "Redis", "Redis is an in-memory data store.")
    db.add(
        CmdbCiService(
            sys_id="a" * 32,
            name="Redis",
            number="BSN0001057",
            assignment_group="Cloud Data",
            sys_updated_on=NOW,
        )
    )
    db.commit()
    assert builder(session_factory, backend).build().activated
    gateway = Gateway()
    service = _service(session_factory, backend, gateway)
    first = service.ask("מהו שירות Redis?")
    followup = service.ask("מי הצוות שלו?", conversation_id=first.conversation_id)
    assert followup.status == "answered"
    assert "Cloud Data" in followup.answer
    assert [(source["source_kind"], source["source_identity"]) for source in followup.sources] == [
        ("servicenow", "a" * 32)
    ]
    assert len(gateway.prompts) == 1  # company ownership was never sent to the model


@pytest.mark.parametrize(
    "claim",
    [
        "Redis פועל אצלנו כבסיס הנתונים הראשי [S1].",
        "אנחנו משתמשים ב-Redis כדי להפעיל מערכות תשלום [S1].",
    ],
)
def test_a_model_cannot_put_a_claim_about_the_company_into_a_general_answer(
    db: Session,
    session_factory: sessionmaker[Session],
    backend: DeterministicFakeEmbeddingBackend,
    claim: str,
) -> None:
    """The model used to write the answer, and wrote this. It now only names sentence numbers.

    A reply in the old shape - free text with a citation - is not a choice, so it is not
    used at all: what the reader gets is the library's closest sentence, as written, and the
    status says the model did not do the choosing.
    """
    _reference(db, "redis/overview", "Redis", REDIS_BODY)
    assert builder(session_factory, backend).build().activated
    gateway = Gateway(
        reply='{"answer":"' + claim + '","cited_evidence_ids":["S1"],"insufficient_evidence":false}'
    )
    result = _service(session_factory, backend, gateway).ask("מהו שירות Redis?")
    assert result.status == "partial"
    assert claim not in result.answer
    assert "אצלנו" not in result.answer
    assert "Redis הוא מאגר נתונים בזיכרון" in result.answer
    assert "[S1]" in result.answer


def test_numbers_the_model_makes_up_are_ignored(
    db: Session,
    session_factory: sessionmaker[Session],
    backend: DeterministicFakeEmbeddingBackend,
) -> None:
    _reference(db, "redis/overview", "Redis", REDIS_BODY)
    assert builder(session_factory, backend).build().activated
    gateway = Gateway(reply='{"selected":[1, 7, 99],"insufficient_evidence":false}')
    result = _service(session_factory, backend, gateway).ask("מהו שירות Redis?")
    assert result.status == "answered"
    general, _, company = result.answer.partition("\n\nלגבי הארגון: ")
    assert general == "Redis הוא מאגר נתונים בזיכרון המשמש למטמון ולמונים [S1]."
    assert "לא נמצא שירות בשם Redis" in company


def test_the_answer_is_made_only_of_the_articles_own_sentences(
    db: Session,
    session_factory: sessionmaker[Session],
    backend: DeterministicFakeEmbeddingBackend,
) -> None:
    body = (
        "Redis הוא מאגר נתונים בזיכרון המשמש למטמון ולמונים.\n\n"
        "פינוי מתרחש רק כשהזיכרון מגיע לתקרת maxmemory.\n\n"
        "ברירת המחדל noeviction אינה מוחקת מפתחות ודוחה כתיבות חדשות."
    )
    _reference(db, "redis/overview", "Redis", body)
    assert builder(session_factory, backend).build().activated
    gateway = Gateway(reply='{"selected":[3, 2],"insufficient_evidence":false}')
    result = _service(session_factory, backend, gateway).ask("איך Redis מחליט אילו מפתחות למחוק?")
    assert result.status == "answered"
    # In the article's order, not the model's, each sentence exactly as written.
    assert result.answer.index("פינוי מתרחש") < result.answer.index("noeviction")
    for sentence in ("פינוי מתרחש רק כשהזיכרון מגיע לתקרת maxmemory", "noeviction אינה מוחקת"):
        assert sentence in result.answer
    # The sentence that names the product the question is about is added to what the model
    # chose (see `ensure_relevant`), so the answer may be longer than the model's choice -
    # and every sentence of it is the article's, with its marker.
    sentences = [part.strip() for part in result.answer.split("[S1]") if part.strip(" .")]
    assert len(sentences) == result.answer.count("[S1]") >= 2
    assert all(sentence.strip(" .") in body for sentence in sentences)


def test_a_model_that_finds_no_answering_sentence_says_so_instead_of_inventing_one(
    db: Session,
    session_factory: sessionmaker[Session],
    backend: DeterministicFakeEmbeddingBackend,
) -> None:
    _reference(db, "redis/overview", "Redis", REDIS_BODY)
    assert builder(session_factory, backend).build().activated
    gateway = Gateway(reply='{"selected":[],"insufficient_evidence":true}')
    result = _service(session_factory, backend, gateway).ask("איך Redis מבצע הצפנה בין צמתים?")
    assert result.status == "no_evidence"
    assert "במאמרי הידע המיובאים אין משפט שעונה על השאלה" in result.answer
    assert result.sources == []


def test_with_the_model_down_the_closest_sentences_are_quoted(
    db: Session,
    session_factory: sessionmaker[Session],
    backend: DeterministicFakeEmbeddingBackend,
) -> None:
    _reference(db, "redis/overview", "Redis", REDIS_BODY)
    assert builder(session_factory, backend).build().activated

    class Down(Gateway):
        def complete(self, prompt: str) -> GatewayCompletion:
            raise LLMGatewayUnavailableError("down")

    result = _service(session_factory, backend, Down()).ask("מהו שירות Redis?")
    assert result.status == "partial"
    assert not result.gateway_available
    assert result.answer.startswith("המודל אינו זמין כרגע")
    assert "Redis הוא מאגר נתונים בזיכרון" in result.answer


def test_imported_but_unindexed_reference_is_not_silently_used(
    db: Session,
    session_factory: sessionmaker[Session],
    backend: DeterministicFakeEmbeddingBackend,
) -> None:
    document = _reference(db, "redis/overview", "Redis", "Redis version one.")
    assert builder(session_factory, backend).build().activated
    document.body = "Redis version two."
    db.commit()
    gateway = Gateway()
    result = _service(session_factory, backend, gateway).ask("What is Redis?")
    assert result.status == "retrieval_unavailable"
    assert "עדכני באינדקס" in result.answer
    assert not gateway.prompts


def test_unimported_reference_and_unresolved_operational_filter_do_not_broaden(
    db: Session,
    session_factory: sessionmaker[Session],
    backend: DeterministicFakeEmbeddingBackend,
) -> None:
    gateway = Gateway()
    service = _service(session_factory, backend, gateway)
    general = service.ask("מהו שירות Redis?")
    assert general.status == "no_evidence"
    assert "לא נמצא מסמך ידע טכני" in general.answer
    assert not gateway.prompts
    with session_factory() as session:
        operational = plan(
            session,
            "כמה טיקטים היו בשירות Redis השבוע?",
            PlanningContext(timezone="Asia/Jerusalem", inherited=ConversationContext()),
        )
    assert operational.route == "clarification"
    assert (
        "Redis" in operational.clarification_question
        or "קטלוג" in operational.clarification_question
    )


def test_explicit_company_owner_question_does_not_resolve_a_team_named_after_the_whole_phrase(
    db: Session,
    session_factory: sessionmaker[Session],
    backend: DeterministicFakeEmbeddingBackend,
) -> None:
    db.add(
        CmdbCiService(
            sys_id="a" * 32,
            name="Redis",
            number="BSN0001057",
            assignment_group="Data",
            sys_updated_on=NOW,
        )
    )
    db.commit()
    result = _service(session_factory, backend, Gateway()).ask("מי הצוות שאחראי על Redis?")
    assert result.status == "answered"
    assert "Data" in result.answer
    assert "לא נמצא צוות בשם" not in result.answer
    # The catalogue row is a computed fact, not a retrieved document.
    assert [(source["evidence_type"], source["source_table"]) for source in result.sources] == [
        ("structured", "cmdb_ci_service")
    ]


def test_an_owner_question_says_when_the_catalogue_names_no_owner(
    db: Session,
    session_factory: sessionmaker[Session],
    backend: DeterministicFakeEmbeddingBackend,
) -> None:
    db.add(CmdbCiService(sys_id="a" * 32, name="Redis", number="BSN0001057", sys_updated_on=NOW))
    db.commit()
    result = _service(session_factory, backend, Gateway()).ask("מי הצוות שאחראי על Redis?")
    assert result.status == "answered"
    assert "צוות אחראי: לא מוגדר בקטלוג" in result.answer


def test_combined_question_without_general_article_keeps_supported_company_part(
    db: Session,
    session_factory: sessionmaker[Session],
    backend: DeterministicFakeEmbeddingBackend,
) -> None:
    db.add(CmdbCiService(sys_id="a" * 32, name="Redis", number="BSN0001057", sys_updated_on=NOW))
    db.commit()
    result = _service(session_factory, backend, Gateway()).ask("מה זה Redis ואיך אנחנו משתמשים בו?")
    assert result.status == "partial"
    assert "לא נמצא מסמך ידע טכני" in result.answer
    # The company part opens with who answers for the service (no team is known here).
    assert "לגבי הארגון: לא נמצא צוות אחראי מאומת לשירות הRedis" in result.answer
    assert "מספר השירות בקטלוג: BSN0001057" in result.answer
    assert [source["source_kind"] for source in result.sources] == ["servicenow"]


# -- a conceptual question that names no technology the library holds ---------------------------

RELATIONAL_BODY = (
    "## חיבורים\n\n"
    "כל חיבור צורך משאבים בשרת. יותר מדי חיבורים מאטים את המסד. "
    "הגדלת max_connections בלבד לרוב מחמירה את הבעיה."
)
OPEN_QUESTION = "למה הגדלת max_connections במסד נתונים לא תמיד פותרת את הבעיה?"


def test_an_open_conceptual_question_is_answered_from_the_library_and_only_from_it(
    db: Session,
    session_factory: sessionmaker[Session],
    backend: DeterministicFakeEmbeddingBackend,
) -> None:
    """No product is named, so no article is: the library is searched by meaning, alone.

    A change record whose title reads exactly like the question is in the index. It is a record
    of this company, and a conceptual question is never answered with one.
    """
    _reference(db, "data/relational-databases", "מסדי נתונים יחסיים", RELATIONAL_BODY)
    add_change(
        db,
        "c" * 32,
        number="CHG0070001",
        title="הגדלת max_connections במסד נתונים לא תמיד פותרת את הבעיה",
        description="שינוי שהוגדל בו max_connections.",
    )
    db.commit()
    assert builder(session_factory, backend).build().activated
    gateway = Gateway(reply='{"selected":[3],"insufficient_evidence":false}')

    result = _service(session_factory, backend, gateway).ask(OPEN_QUESTION)

    assert result.status == "answered"
    # "Why" is answered with the reasoning: the sentence chosen brings its paragraph.
    for sentence in (
        "כל חיבור צורך משאבים בשרת",
        "יותר מדי חיבורים מאטים את המסד",
        "הגדלת max_connections בלבד לרוב מחמירה את הבעיה",
    ):
        assert sentence in result.answer
    assert result.answer.count("[S1]") == 3
    assert [(source["source_kind"], source["source_identity"]) for source in result.sources] == [
        ("general_knowledge", "data/relational-databases")
    ]
    assert "CHG0070001" not in gateway.prompts[0]
    assert "לגבי הארגון" not in result.answer


def test_an_open_question_the_library_does_not_touch_is_not_answered_with_the_nearest_article(
    db: Session,
    session_factory: sessionmaker[Session],
    backend: DeterministicFakeEmbeddingBackend,
) -> None:
    _reference(db, "data/relational-databases", "מסדי נתונים יחסיים", RELATIONAL_BODY)
    assert builder(session_factory, backend).build().activated
    gateway = Gateway()

    result = _service(session_factory, backend, gateway).ask("איך אופים עוגת שוקולד?")

    assert result.status == "no_evidence"
    assert "במאמרי הידע המיובאים אין משפט שעונה על השאלה" in result.answer
    assert result.sources == []
    assert not gateway.prompts, "nothing in the library is about it, so the model is not asked"


def test_an_open_question_is_not_answered_from_an_article_the_index_holds_in_an_older_form(
    db: Session,
    session_factory: sessionmaker[Session],
    backend: DeterministicFakeEmbeddingBackend,
) -> None:
    document = _reference(db, "data/relational-databases", "מסדי נתונים יחסיים", RELATIONAL_BODY)
    assert builder(session_factory, backend).build().activated
    document.body = RELATIONAL_BODY.replace("מחמירה", "מקלה")
    db.commit()
    gateway = Gateway()

    result = _service(session_factory, backend, gateway).ask(OPEN_QUESTION)

    assert result.status == "retrieval_unavailable"
    assert "עדכני באינדקס" in result.answer
    assert "מקלה" not in result.answer and "מחמירה" not in result.answer
    assert not gateway.prompts


def test_a_name_the_library_has_never_heard_of_is_not_an_open_question(
    db: Session,
    session_factory: sessionmaker[Session],
    backend: DeterministicFakeEmbeddingBackend,
) -> None:
    _reference(db, "data/relational-databases", "מסדי נתונים יחסיים", RELATIONAL_BODY)
    assert builder(session_factory, backend).build().activated
    gateway = Gateway()

    result = _service(session_factory, backend, gateway).ask("למה Zorblax איטי?")

    assert result.status == "no_evidence"
    assert "לא נמצא מסמך ידע טכני מאומת על Zorblax" in result.answer
    assert not gateway.prompts
