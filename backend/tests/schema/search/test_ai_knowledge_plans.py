"""The teaching package's questions produce the plans it says they do.

``knowledge-packs/ai_knowledge/evaluation/expected_plans.jsonl`` is documentation that can be
wrong, so it is executed: every question is given to the real planner, under the company's registry
and a frozen clock, and the plan that comes back is compared with the one written there. A follow-up
is given the context of the plan it follows. When behaviour is changed on purpose, the file is
edited with it - and the diff says what the assistant now does.
"""

from __future__ import annotations

import json
from collections.abc import Iterator
from datetime import datetime
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

import pytest
from sqlalchemy import Engine, text
from sqlalchemy.orm import Session

from app.services.assistant.planner import PlanningContext, plan
from app.services.assistant.plans import ConversationContext, QuestionPlan
from app.services.servicenow import registry
from tests.database_safety import assert_dedicated_test_database

pytestmark = pytest.mark.integration

PACKAGE = Path(__file__).resolve().parents[4] / "knowledge-packs" / "ai_knowledge"
PLANS = [
    json.loads(line)
    for line in (PACKAGE / "evaluation" / "expected_plans.jsonl")
    .read_text(encoding="utf-8")
    .splitlines()
    if line.strip()
]
#: The clock the examples in the package are written against (a Friday).
NOW = datetime(2026, 10, 16, 6, 18, 12, tzinfo=ZoneInfo("Asia/Jerusalem"))
COMPANY = registry.load_registry(profile=registry.PROFILE_COMPANY)


@pytest.fixture(autouse=True)
def _company_profile() -> Iterator[None]:
    with registry.use_registry(COMPANY):
        yield


@pytest.fixture(autouse=True)
def _clean_catalogues(schema_engine: Engine) -> Iterator[None]:
    def empty() -> None:
        with schema_engine.begin() as connection:
            assert_dedicated_test_database(connection.engine.url)
            connection.execute(
                text("TRUNCATE teams, cmdb_ci_service, sys_user_group RESTART IDENTITY CASCADE")
            )

    empty()
    yield
    empty()


def ask(db: Session, question: str, inherited: ConversationContext | None) -> QuestionPlan:
    context = PlanningContext(
        timezone="Asia/Jerusalem", now=NOW, inherited=inherited or ConversationContext()
    )
    return plan(db, question, context)


def observed(answer: QuestionPlan) -> dict[str, Any]:
    request = answer.structured_request
    return {
        "route": str(answer.route),
        "table": request.table if request else None,
        "operation": str(request.operation) if request else None,
        "names": [
            [str(m.mode), m.term, m.negate, m.or_previous, m.field] for m in answer.filters.names
        ],
        "where": [node.as_dict() for node in answer.filters.where],
        "states": list(answer.filters.states),
        "lifecycle": str(answer.filters.lifecycle) if answer.filters.lifecycle else None,
        "axis": str(answer.time_range.axis) if answer.time_range else None,
        "label": answer.time_range.label if answer.time_range else None,
    }


def test_every_plan_in_the_package_is_what_the_planner_does(db: Session) -> None:
    plans: dict[str, QuestionPlan] = {}
    mismatches: list[str] = []
    for case in PLANS:
        follows = plans[case["after"]] if "after" in case else None
        answer = ask(db, case["question"], follows.context if follows else None)
        plans[case["id"]] = answer
        saw = observed(answer)
        for key, wanted in case["expect"].items():
            if key == "clarification_contains":
                if wanted not in answer.clarification_question:
                    mismatches.append(f"{case['id']}: clarification lacks {wanted!r}")
            elif saw[key] != wanted:
                mismatches.append(f"{case['id']}: {key} was {saw[key]!r}, expected {wanted!r}")

    assert not mismatches, "\n".join(mismatches)


def test_the_package_has_a_plan_for_every_kind_of_filter_it_teaches() -> None:
    kinds = {key for case in PLANS for key in case["expect"]}

    assert {"names", "where", "states", "lifecycle", "axis", "label"} <= kinds
    assert len(PLANS) >= 20
