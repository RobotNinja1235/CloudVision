"""Turning an evidence package into a Hebrew answer.

The prompt's job is to make the model's task small. It is given the numbered
evidence and told to write about that and nothing else; it is not given the
database, the schema, or any latitude to reason about what CloudVision "must"
contain. A model that knows what a change request generally looks like will
happily describe one that does not exist.

Three rules the prompt states and the code enforces afterwards:

**Numbers are quoted, not computed.** A structured fact arrives already
calculated. The model may say what it means; if it restates it differently the
number in the response still comes from the fact.

**Citations must be from the package.** ``S1``, ``Q1`` and so on are handed
over. Anything else the model writes is dropped by
:meth:`EvidencePackage.accept` - a citation the backend did not supply is not a
weaker source, it is not a source.

**No evidence is an answer.** When the package is empty the model is not asked
to be resourceful; it is told to say so. Filling the gap from general knowledge
is the failure this whole design exists to prevent, and it is the one that
looks most like success.

The gateway call happens with no database transaction open. That is enforced by
the caller's structure - see :mod:`app.services.assistant.service` - not by
hope.
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass

from app.services.ai.exceptions import LLMGatewayError
from app.services.ai.gateway_types import LLMGateway
from app.services.assistant.evidence import EvidencePackage
from app.services.assistant.plans import QuestionPlan, Route

#: Kept short deliberately. A long instruction list competes with the evidence
#: for the model's attention, and the constraints that matter are enforced in
#: code regardless of whether the model honours them.
_SYSTEM = """\
אתה עוזר תפעולי של CloudVision. ענה בעברית, בקצרה ולעניין.

חוקים:
1. השתמש אך ורק במידע שמופיע בראיות שסופקו לך. אל תשתמש בידע כללי משלך.
2. אם הראיות אינן מספיקות - אמור זאת במפורש. אל תמציא עובדה, סטטוס, צוות או תאריך.
3. מספרים שסופקו כעובדה מחושבת - צטט אותם בדיוק. אל תחשב מחדש ואל תעגל.
4. הפנה לראיות לפי המזהה שלהן, למשל S1 או Q1.
5. שמור שמות טכניים באנגלית כפי שהם.
6. ראיה המסומנת "ידע כללי" מסבירה טכנולוגיה ואינה מתארת את הענן של החברה.
   על עובדות של החברה - מי אחראי על שירות, אילו מערכות לקוח תלויות בו,
   ואיך הוא מוגדר כאן - הסתמך רק על ראיות של החברה.
   אם ידע כללי סותר ראיה של החברה, הראיה של החברה גוברת.

החזר JSON בלבד במבנה:
{"answer": "...", "cited_evidence_ids": ["S1"], "insufficient_evidence": false}\
"""

_JSON_BLOCK = re.compile(r"\{.*\}", re.DOTALL)


@dataclass(frozen=True)
class GeneratedAnswer:
    """What the model produced, after validation."""

    answer: str
    cited_evidence_ids: list[str]
    insufficient_evidence: bool
    model_id: str
    latency_ms: float


class AnswerUnavailableError(RuntimeError):
    """The gateway could not answer.

    Distinct from an unusable answer on purpose. A transport failure is an
    outage the operator should see; a badly formatted reply is a parsing
    problem. Reporting the second as the first hides a broken endpoint behind a
    counter nobody reads.
    """


class InvalidModelResponseError(RuntimeError):
    """The gateway answered with something that is not an answer.

    The endpoint is up and the request succeeded; what came back cannot be
    validated. That is a different operational fact from an outage, it is
    diagnosed differently, and neither of them may be shown to a user as a
    grounded answer.
    """


def build_prompt(question: str, package: EvidencePackage, plan: QuestionPlan) -> str:
    """The question, the evidence, and nothing else."""
    lines = [_SYSTEM, "", f"שאלה: {question}", ""]

    if plan.time_range is not None:
        lines.append(
            f"טווח זמן שהוחל: {plan.time_range.label} "
            f"({plan.time_range.start.date()} עד {plan.time_range.end.date()})"
        )
        lines.append("")

    if package.facts:
        lines.append("עובדות מחושבות מהמסד (מדויקות, אל תשנה):")
        for fact in package.facts:
            lines.append(
                f"[{fact.evidence_id}] {fact.operation} על {fact.table} = {fact.value} "
                f"(נספרו {fact.contributing_count} רשומות)"
            )
        lines.append("")

    if package.records:
        lines.append("רשומות שאוחזרו:")
        for record in package.records:
            reference = record.source_reference or record.source_identity
            excerpt = " ".join(record.excerpts)[:600]
            lines.append(f"[{record.evidence_id}] {record.source_table} {reference}: {excerpt}")
        lines.append("")

    if package.is_empty:
        lines.append("אין ראיות זמינות. אמור שאין ל-CloudVision מידע שעונה על השאלה.")

    return "\n".join(lines)


def _parse(content: str) -> tuple[str, list[str], bool]:
    """Read the model's reply, or refuse it.

    Tolerant about *wrapping* and strict about *content*. Models fence their
    JSON in prose, and failing a good answer over a code fence would be
    pedantry - so the first JSON object is extracted from whatever surrounds
    it.

    Everything past that is validated, and anything that does not validate
    raises. The alternative, which this replaces, was to fall back to the raw
    text with no citations and ``insufficient_evidence`` false - and that is
    the worst available outcome: unvalidated model output presented to a user
    as a normal, grounded company answer, indistinguishable in the UI from one
    the backend actually stands behind. A malformed reply is a failure to
    report, not prose to display.
    """
    if not content or not content.strip():
        raise InvalidModelResponseError("the gateway returned an empty response")

    match = _JSON_BLOCK.search(content)
    if match is None:
        raise InvalidModelResponseError("the response contained no JSON object")
    try:
        payload = json.loads(match.group(0))
    except json.JSONDecodeError as exc:
        raise InvalidModelResponseError(f"the response was not valid JSON: {exc}") from exc

    if not isinstance(payload, dict):
        raise InvalidModelResponseError("the response was not a JSON object")

    answer = payload.get("answer")
    if not isinstance(answer, str) or not answer.strip():
        raise InvalidModelResponseError("the response carried no answer text")

    cited_raw = payload.get("cited_evidence_ids", [])
    if not isinstance(cited_raw, list) or not all(isinstance(item, str) for item in cited_raw):
        raise InvalidModelResponseError("cited_evidence_ids was not a list of strings")

    insufficient = payload.get("insufficient_evidence", False)
    if not isinstance(insufficient, bool):
        raise InvalidModelResponseError("insufficient_evidence was not a boolean")

    return answer.strip(), [item for item in cited_raw if item], insufficient


def generate(
    gateway: LLMGateway, question: str, package: EvidencePackage, plan: QuestionPlan
) -> GeneratedAnswer:
    """Ask the gateway, then keep only what the evidence supports."""
    if plan.route is Route.CLARIFICATION:
        # Nothing to generate: the clarification is the answer, and it was
        # written by code that knows exactly why it could not proceed.
        return GeneratedAnswer(
            answer=plan.clarification_question,
            cited_evidence_ids=[],
            insufficient_evidence=False,
            model_id="",
            latency_ms=0.0,
        )

    try:
        completion = gateway.complete(build_prompt(question, package, plan))
    except LLMGatewayError as exc:
        raise AnswerUnavailableError(str(exc)) from exc

    answer, cited, insufficient = _parse(completion.content)
    return GeneratedAnswer(
        answer=answer,
        # Validated against the package: the backend decides what counts as a
        # source, and the model only gets to point at what it was given.
        cited_evidence_ids=package.accept(cited),
        insufficient_evidence=insufficient or package.is_empty,
        model_id=completion.model_id,
        latency_ms=completion.latency_ms,
    )


__all__ = [
    "AnswerUnavailableError",
    "GeneratedAnswer",
    "InvalidModelResponseError",
    "build_prompt",
    "generate",
]
