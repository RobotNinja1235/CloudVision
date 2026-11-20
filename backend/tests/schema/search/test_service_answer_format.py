"""An answer about a service opens with who answers for it (the owner, 2026-11-09).

The first sentence is "הצוות <team> אחראי על שירות ה<service>", the second is one short sentence of
what the service is; a question that asks for an explanation (or how the service is used) gets more
lines after the same opening. The team is the one the knowledge category says (see
``test_service_names.py``); where none is known the opening says so instead of inventing one.
"""

from __future__ import annotations

from sqlalchemy.orm import Session

from app.models.knowledge import CloudServiceKnowledge
from app.models.servicenow import CmdbCiService
from app.services.assistant import technical_questions
from tests.schema.search.conftest import NOW

REDIS = "a" * 32


def add_redis(db: Session, *, team: str | None = "Data", blurb: str | None = None) -> None:
    db.add(
        CmdbCiService(
            sys_id=REDIS,
            name="Redis",
            number="BSN0001057",
            assignment_group=team,
            short_description=blurb,
            sys_updated_on=NOW,
        )
    )
    db.flush()


def answer(db: Session, question: str) -> technical_questions.CompanyEvidence:
    return technical_questions.company_evidence(db, "Redis", question=question)


def test_the_answer_opens_with_the_team_that_answers_for_the_service(db: Session) -> None:
    add_redis(db, blurb="מאגר נתונים בזיכרון")

    text = answer(db, "מי הצוות האחראי על Redis?").text

    assert text.startswith("הצוות Data אחראי על שירות הRedis [S")
    assert "מאגר נתונים בזיכרון" in text


def test_the_second_sentence_is_one_short_description_and_nothing_else_follows(
    db: Session,
) -> None:
    add_redis(db, blurb="מאגר נתונים בזיכרון")

    evidence = answer(db, "מי הצוות האחראי על Redis?")

    assert evidence.text.count(".") == 2  # the opening and the one sentence about the service
    assert evidence.facts == ()  # no footprint figures: the owner asked for short


def test_an_ordinary_question_gets_the_same_short_answer(db: Session) -> None:
    add_redis(db, blurb="מאגר נתונים בזיכרון")

    evidence = answer(db, "ספר לי על Redis")

    assert evidence.text.startswith("הצוות Data אחראי על שירות הRedis")
    assert evidence.facts == ()


def test_where_no_team_is_known_the_opening_says_so(db: Session) -> None:
    add_redis(db, team=None)

    text = answer(db, "מי הצוות האחראי על Redis?").text

    assert text.startswith("לא נמצא צוות אחראי מאומת לשירות הRedis")
    assert "הצוות" not in text.split("[")[0]


def test_a_question_that_asks_for_an_explanation_adds_lines_after_the_same_opening(
    db: Session,
) -> None:
    add_redis(db, blurb="מאגר נתונים בזיכרון")
    db.add(CloudServiceKnowledge(service_id=REDIS, customer_usage="לקוחות מפעילים מטמון זמני."))
    db.flush()

    evidence = answer(db, "מה זה Redis?")

    assert evidence.text.startswith("הצוות Data אחראי על שירות הRedis [S")
    assert "מספר השירות בקטלוג: BSN0001057" in evidence.text
    assert "לקוחות מפעילים מטמון זמני" in evidence.text
    assert evidence.facts  # the explanation may carry the footprint figures


def test_a_question_about_how_it_is_used_is_not_cut_to_two_sentences(db: Session) -> None:
    add_redis(db)
    db.add(CloudServiceKnowledge(service_id=REDIS, customer_usage="לקוחות מפעילים מטמון זמני."))
    db.flush()

    text = answer(db, "איך אנחנו משתמשים ב-Redis?").text

    assert text.startswith("הצוות Data אחראי על שירות הRedis")
    assert "לקוחות מפעילים מטמון זמני" in text
