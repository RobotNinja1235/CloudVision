"""Rollback-only 8,000-row SQL/representation probe, never a quality score.

This checks the population and long-tail content path; it does not run the
planner, embeddings, model, source sync or browser. Those are separate gates.
"""

from __future__ import annotations

from datetime import UTC, datetime

import pytest
from sqlalchemy import func, insert, select
from sqlalchemy.orm import Session, sessionmaker

from app.models.servicenow import ChangeRequest, Incident, Problem, RequestItem
from app.services.assistant.planner import PlanningContext, plan
from app.services.assistant.plans import (
    ConversationContext,
    PlanFilters,
    StructuredOperation,
    StructuredRequest,
)
from app.services.assistant.structured_queries import execute
from app.services.search.builders import build_incident_document

pytestmark = pytest.mark.integration

TERM = "ScaleRedisToken2026"
NOW = datetime(2026, 10, 1, 12, tzinfo=UTC)
MODELS = (
    (ChangeRequest, "CHG", "start_date"),
    (Incident, "INC", "opened_at"),
    (Problem, "PRB", "opened_at"),
    (RequestItem, "RITM", "opened_at"),
)


def _rows(prefix: str, time_field: str) -> list[dict[str, object]]:
    rows: list[dict[str, object]] = []
    for index in range(2_000):
        text = (
            "irrelevant paragraph " * 300 + TERM
            if index == 1_999
            else TERM
            if index % 20 == 0
            else "other operational content"
        )
        rows.append(
            {
                "sys_id": f"f{ord(prefix[0]):03x}{index:028x}",
                "sys_updated_on": NOW,
                "sys_created_on": NOW,
                "number": f"{prefix}{8_000_000 + index:07d}",
                "short_description": f"Synthetic row {index}",
                "description": text,
                time_field: NOW,
                # A visible status: an activity with none, or cancelled, is not listed.
                **({"u_state": 1} if prefix == "CHG" else {}),
            }
        )
    return rows


def test_8000_rows_have_exact_counts_bounded_pages_and_long_tail_chunks(
    session_factory: sessionmaker[Session],
) -> None:
    with session_factory() as session:
        transaction = session.begin()
        try:
            for model, prefix, time_field in MODELS:
                rows = _rows(prefix, time_field)
                session.execute(insert(model), rows)
                direct_count = session.scalar(
                    select(func.count())
                    .select_from(model)
                    .where(model.description.ilike(f"%{TERM}%"))
                )
                assert direct_count == 101
                fact = execute(
                    session,
                    StructuredRequest(
                        StructuredOperation.LIST_RECORDS, model.__tablename__, limit=10
                    ),
                    filters=PlanFilters(text_terms=(TERM,)),
                    time_range=None,
                )
                assert fact.contributing_count == direct_count
                assert len(fact.representative) == 10
                assert {item["number"] for item in fact.representative} <= {
                    row["number"] for row in rows if TERM in str(row["description"])
                }
                if model is Incident:
                    article = build_incident_document(model(**rows[-1]))
                    chunks = article.chunks()
                    assert len(chunks) > 1
                    assert TERM in chunks[-1]
                if model is RequestItem:
                    planned = plan(
                        session,
                        f"אילו בקשות קשורות ל-{TERM}?",
                        PlanningContext(
                            timezone="Asia/Jerusalem",
                            now=NOW,
                            inherited=ConversationContext(),
                        ),
                    )
                    assert planned.structured_request is not None
                    assert planned.structured_request.table == model.__tablename__
                    assert planned.filters.text_terms == (TERM,)
                    topical_fact = execute(
                        session,
                        planned.structured_request,
                        filters=planned.filters,
                        time_range=planned.time_range,
                    )
                    assert topical_fact.contributing_count == direct_count
                    assert len(topical_fact.representative) == 10
        finally:
            transaction.rollback()
    with session_factory() as session:
        for model, _, _ in MODELS:
            assert (
                session.scalar(
                    select(func.count())
                    .select_from(model)
                    .where(model.description.ilike(f"%{TERM}%"))
                )
                == 0
            )
