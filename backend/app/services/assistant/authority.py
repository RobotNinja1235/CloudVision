"""The backend owns the facts. The model owns the prose, and only the prose.

The handbook has always said ``STRUCTURED > CORRELATED > SEMANTIC > INFERENCE``
and the answer path did not enforce it. An independent review proved the gap in
one step: with ``Q1 = 65`` in the package, a model that replied "יש 999 תקלות
פתוחות [Q1]" was accepted verbatim, because the citation was well formed and
nothing ever compared the sentence to the number it cited.

That is not a prompt problem and no additional instruction fixes it. A prompt is
a request; this module is a rule.

**The composition.** When a turn produced structured facts, the answer is built
here rather than taken from the model:

1. the deterministic rendering of the facts, which PostgreSQL computed;
2. then the model's prose, *if* it survives validation.

So the count, the total, the rows, the ordering and the service identity always
come from SQL. The model contributes explanation, synthesis and readable
framing - genuinely useful, and never load-bearing. A model that goes missing
costs the reader some fluency; a model that hallucinates costs them nothing at
all, because the number beside its sentence is the real one.

**The validation.** Any integer the model writes must be one the authoritative
answer already contains. That is deliberately strict and deliberately blunt: a
sentence carrying a number CloudVision never computed is dropped whole, and the
turn still answers correctly from the deterministic half. Losing a paragraph is
a much smaller harm than publishing a fabricated figure under a real citation.

This is what makes provider independence real. The replacement model in a closed
network can be worse at Hebrew, worse at arithmetic, or actively wrong, and the
operational answer stays true.
"""

from __future__ import annotations

import re
from dataclasses import dataclass

from app.services.assistant.plans import StructuredOperation
from app.services.assistant.rendering import DEFAULT_DISPLAY_TIMEZONE, render_facts
from app.services.assistant.structured_queries import StructuredFact

#: Every digit-run, so "999" and "2026-09-08" are both seen. Compared as strings
#: rather than parsed, because a record number is not an integer and a year is
#: not a count - and all three are things a sentence can get wrong.
_NUMERIC = re.compile(r"\d+")


@dataclass(frozen=True)
class ComposedAnswer:
    """The answer as it will be shown, and what happened to the model's part."""

    answer: str
    #: Whether the model's prose was kept. Reported so an operator can see that
    #: a turn's narrative was discarded rather than never produced.
    kept_prose: bool
    #: Why it was dropped, for the log. Empty when nothing was dropped.
    rejected_reason: str = ""


def authoritative_numbers(facts: list[StructuredFact], rendering: str) -> set[str]:
    """Every number CloudVision stands behind for this turn.

    Taken from the rendered answer *and* from the facts themselves, because the
    rendering abbreviates: a listing shows ten rows out of sixty-five, and the
    fifty-five it did not print are still numbers the model may legitimately
    reason about if it was shown them.
    """
    allowed = set(_NUMERIC.findall(rendering))
    for fact in facts:
        allowed.update(_NUMERIC.findall(str(fact.value)))
        allowed.add(str(fact.contributing_count))
        if fact.time_range is not None:
            allowed.update(_NUMERIC.findall(fact.time_range.label))
            allowed.update(_NUMERIC.findall(fact.time_range.start.isoformat()))
            allowed.update(_NUMERIC.findall(fact.time_range.end.isoformat()))
        for row in fact.representative:
            # Text somebody typed into a record is not a number CloudVision computed: a
            # description that mentions "10,000 writes" does not make 10,000 a figure the
            # answer may state as its own.
            counted = {key: value for key, value in row.items() if key not in _FREE_TEXT_FIELDS}
            allowed.update(_NUMERIC.findall(str(counted)))
    return allowed


#: Fields of a record summary that carry what a person wrote rather than what was computed.
_FREE_TEXT_FIELDS = frozenset({"description", "cause"})


#: The operations whose answer *is* an identity rather than a quantity.
_IDENTITY_OPERATIONS = frozenset(
    {StructuredOperation.SERVICE_LOOKUP, StructuredOperation.RECORD_LOOKUP}
)


def authoritative_identities(facts: list[StructuredFact]) -> set[str]:
    """The names and numbers a lookup established, lowercased for comparison."""
    identities: set[str] = set()
    for fact in facts:
        if fact.operation not in _IDENTITY_OPERATIONS:
            continue
        for row in fact.representative:
            for key in ("name", "number", "sys_id"):
                value = row.get(key)
                if value:
                    identities.add(str(value).lower())
    return identities


def validate_prose(prose: str, facts: list[StructuredFact], rendering: str) -> str:
    """The reason this prose may not be shown, or an empty string.

    Strict by design. A model that writes a number the backend never produced
    has either miscounted or invented, and there is no third possibility worth
    displaying beside an authoritative figure.

    **Numbers are not the only way to be wrong.** "מדובר בשירות Firewall"
    contradicts a MongoDB lookup while containing no digits at all, so a lookup
    additionally requires the prose to *name* what was looked up. Prose that
    never mentions the subject is either about something else or adds nothing,
    and in the first case it is the exact failure this guard exists for.
    """
    if not facts:
        return ""

    allowed = authoritative_numbers(facts, rendering)
    invented = [value for value in _NUMERIC.findall(prose) if value not in allowed]
    if invented:
        return f"the answer contained {invented[0]}, which no structured fact supports"

    identities = authoritative_identities(facts)
    if identities and not any(identity in prose.lower() for identity in identities):
        named = sorted(identities)[0]
        return f"the answer never names {named}, which is the record that was looked up"
    return ""


def compose(
    facts: list[StructuredFact],
    prose: str,
    *,
    window_label: str = "",
    timezone: str = DEFAULT_DISPLAY_TIMEZONE,
    question: str = "",
) -> ComposedAnswer:
    """The final answer: computed facts first, model prose second and optional.

    With no facts there is nothing to protect and nothing to compose - a purely
    semantic turn is the model's to answer, and its evidence is the retrieved
    records the response already shows.
    """
    if not facts:
        return ComposedAnswer(answer=prose, kept_prose=True)

    rendering = render_facts(facts, window_label=window_label, timezone=timezone, question=question)
    reason = validate_prose(prose, facts, rendering)
    if reason or not prose.strip():
        return ComposedAnswer(answer=rendering, kept_prose=False, rejected_reason=reason)
    return ComposedAnswer(answer=f"{rendering}\n\n{prose.strip()}", kept_prose=True)


__all__ = [
    "ComposedAnswer",
    "authoritative_identities",
    "authoritative_numbers",
    "compose",
    "validate_prose",
]
