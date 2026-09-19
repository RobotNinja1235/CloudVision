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

from app.models.servicenow import SERVICE_TABLE, USER_GROUP_TABLE
from app.services.ai.exceptions import LLMGatewayError
from app.services.ai.gateway_types import LLMGateway
from app.services.assistant.authority import compose
from app.services.assistant.domain import CORE_CONTRACT, briefing
from app.services.assistant.evidence import EvidencePackage
from app.services.assistant.plans import QuestionPlan, Route
from app.services.assistant.structured_queries import StructuredFact
from app.services.search.builders import WHATSAPP_PROJECTION_TABLE

#: The rules that govern *every* turn, whatever it is about.
#:
#: Kept short deliberately, and kept separate from the domain knowledge above
#: it. A long instruction list competes with the evidence for the model's
#: attention, and the constraints that matter are enforced in code regardless of
#: whether the model honours them. What this states is how to *behave*; what an
#: incident is, which clock it is read by and what CloudVision can look up come
#: from the domain handbook and are composed per question.
_RULES = """\
ענה בעברית, בקצרה ולעניין.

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
7. ראיה מוואטסאפ היא שיחה בין אנשים, לא רשומה תפעולית.
   היא יכולה להסביר או להעשיר תקלה או בקשה קיימת, אבל היא לעולם אינה
   הוכחה שפעילות התרחשה, ואינה תחליף לשינוי, לתקלה או לבקשה ב-ServiceNow.
   אל תדווח על הודעה כאילו היא אירוע, ואל תסיק ממנה סטטוס.
8. כשעובדה מחושבת כוללת רשימה קצרה מתוך כמות גדולה יותר - אמור את שני
   המספרים. רשימה חלקית שמוצגת כמלאה היא תשובה שגויה.
9. אפס תוצאות אינו חוסר ידיעה. אם השאילתה רצה והחזירה אפס - אמור שלא נמצאו
   רשומות בטווח שנבדק, ואם נמסר לך מה הרשומה העדכנית ביותר במקור - אמור גם אותה.

החזר JSON בלבד במבנה:
{"answer": "...", "cited_evidence_ids": ["S1"], "insufficient_evidence": false}\
"""

#: What every turn starts with: who the assistant is, and the source hierarchy.
#: Composed rather than written twice - the contract lives in the handbook.
_SYSTEM = f"{CORE_CONTRACT}\n\n{_RULES}"

_JSON_BLOCK = re.compile(r"\{.*\}", re.DOTALL)


@dataclass(frozen=True)
class GeneratedAnswer:
    """What the model produced, after validation."""

    answer: str
    cited_evidence_ids: list[str]
    insufficient_evidence: bool
    model_id: str
    latency_ms: float
    #: Why the model's prose was discarded, when it contradicted a computed
    #: fact. Empty when nothing was dropped. Reported so an operator can see
    #: that a narrative was *rejected* rather than never produced.
    rejected_prose: str = ""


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


#: How many buckets of a breakdown reach the prompt.
#:
#: A grouping's value is a dictionary of every distinct value, and nothing
#: bounded it on the way to the model: a dimension with thousands of values -
#: which a larger deployment will have - would have gone into the prompt whole.
#: The rendered answer already stops at fifteen, so this matches it, and the
#: total that matters travels separately as ``contributing_count``.
MAX_PROMPT_GROUPS = 15


def _prompt_value(fact: StructuredFact) -> str:
    """A fact's value, bounded for a prompt.

    Rows are already capped by the executor. Groups were not, and a structure
    with no ceiling is the one thing that must not reach a context window.
    """
    if isinstance(fact.value, dict) and len(fact.value) > MAX_PROMPT_GROUPS:
        ordered = sorted(fact.value.items(), key=lambda item: -int(item[1]))
        shown = dict(ordered[:MAX_PROMPT_GROUPS])
        return f"{shown} (ועוד {len(fact.value) - MAX_PROMPT_GROUPS} ערכים נוספים)"
    return str(fact.value)


def _briefing_for(plan: QuestionPlan, package: EvidencePackage) -> str:
    """The slice of the handbook this turn actually needs.

    Composed per question rather than sent whole, because the handbook is
    several thousand tokens and a service lookup needs one card of it. Sending
    all of it would push the evidence further from the model's attention and pay
    latency for the privilege, on every single turn.

    The states are included only when the question is about a state, and the
    field dictionary only when records are being shown - a count does not need
    to know what ``db_actual_end_date`` means.
    """
    keys: list[str] = list(plan.source_tables)
    if plan.structured_request is not None:
        keys.append(plan.structured_request.table)
    keys.extend(ref.table for ref in plan.exact_records)
    if plan.filters.services:
        keys.append(SERVICE_TABLE)
    if plan.filters.teams:
        keys.append(USER_GROUP_TABLE)
    # A WhatsApp excerpt in the package is the case rule 7 is about, so the
    # boundary arrives as knowledge rather than only as an instruction.
    if any(record.source_kind == "whatsapp" for record in package.records):
        keys.append(WHATSAPP_PROJECTION_TABLE)

    ordered = list(dict.fromkeys(key for key in keys if key))
    if not ordered:
        return ""

    shows_records = bool(package.records) or any(
        isinstance(fact.value, list) for fact in package.facts
    )
    return briefing(
        ordered,
        include_states=bool(plan.filters.states or plan.filters.lifecycle),
        include_fields=shows_records,
    )


def build_prompt(question: str, package: EvidencePackage, plan: QuestionPlan) -> str:
    """The question, the evidence, and the domain knowledge it needs."""
    lines = [_SYSTEM, ""]

    domain_briefing = _briefing_for(plan, package)
    if domain_briefing:
        lines.extend(["# מה שצריך לדעת על המאגרים בשאלה הזו", domain_briefing, ""])

    lines.extend([f"שאלה: {question}", ""])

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
                f"[{fact.evidence_id}] {fact.operation} על {fact.table} = {_prompt_value(fact)} "
                f"(נספרו {fact.contributing_count} רשומות)"
            )
            # A listing's page is shorter than its total whenever the population
            # is large, and the difference is the one thing the model cannot see
            # from the rows themselves. Said outright, because "ten incidents"
            # when there are sixty-five is a wrong answer made of right records.
            shown = len(fact.value) if isinstance(fact.value, list) else 0
            if shown and shown < fact.contributing_count:
                lines.append(
                    f"    (מוצגות {shown} רשומות מתוך {fact.contributing_count} - אמור זאת בתשובה)"
                )
            # An empty result with a date beside it. Without the date a correct
            # zero reads as a broken assistant; with it the answer can say which
            # of the two it is.
            if fact.source_newest is not None:
                stamp = fact.source_newest.date().strftime("%d/%m/%Y")
                lines.append(
                    f"    (השאילתה רצה והחזירה אפס. הרשומה העדכנית ביותר במאגר הזה היא "
                    f"מ-{stamp} - אמור זאת, ואל תאמר שאין מידע)"
                )
        lines.append("")

    if package.records:
        lines.append("רשומות שאוחזרו:")
        for record in package.records:
            # The producer by name, not the table. "conversation_groups" says
            # nothing about what a reader is holding, and telling a WhatsApp
            # excerpt apart from a Change is exactly what rule 7 asks the model
            # to do - it cannot follow a rule about a distinction the prompt
            # does not draw.
            excerpt = " ".join(record.excerpts)[:600]
            lines.append(f"[{record.evidence_id}] {record.display_label}: {excerpt}")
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

    # **The backend owns the facts.** Composed here rather than by the caller so
    # there is exactly one place an answer is produced, and it always enforces
    # the hierarchy the handbook states. Left to the caller this was bypassable,
    # and an independent review bypassed it: with Q1 = 65 in the package, "יש
    # 999 תקלות פתוחות [Q1]" was returned verbatim.
    composed = compose(
        package.facts,
        answer,
        window_label=plan.time_range.label if plan.time_range else "",
    )
    accepted = package.accept(cited)
    # Every fact is cited, because every fact is now *in* the answer. A number
    # shown with no source card beside it is one the reader cannot check.
    for fact in package.facts:
        if fact.evidence_id not in accepted:
            accepted.append(fact.evidence_id)

    return GeneratedAnswer(
        answer=composed.answer,
        # Validated against the package: the backend decides what counts as a
        # source, and the model only gets to point at what it was given.
        cited_evidence_ids=accepted,
        insufficient_evidence=insufficient or package.is_empty,
        model_id=completion.model_id,
        latency_ms=completion.latency_ms,
        rejected_prose=composed.rejected_reason,
    )


__all__ = [
    "AnswerUnavailableError",
    "GeneratedAnswer",
    "InvalidModelResponseError",
    "build_prompt",
    "generate",
]
