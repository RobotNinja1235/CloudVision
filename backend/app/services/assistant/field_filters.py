"""Conditions on a ticket's other fields, read out of the question: "רק Urgent", "בפרודקשן".

A question that names a kind of record and then a level, an environment or a category is asking
about a subset of them. Until it was read, the word was ignored and the answer counted *every*
record - "כמה טיקטים Urgent יש?" returned the number of tickets - which is a confident wrong answer
and the exact failure this layer exists to prevent. Here the words become conditions in the closed
query language (:mod:`app.services.assistant.query_ir`), and the question without them is handed
back, so a later parser does not read "Production" as the name of a service.

**Words, not values.** A condition carries the word the registry knows (``urgent``, ``production``,
the category's own label) and never a stored number. What ``urgent`` is - ``4`` in the company's
instance - is the registry's to say for the live profile, at the moment the query is built; in an
instance that has no such level the question cannot be asked, and says why instead of counting
everything.

**Only for tickets.** Impact, environment and category are fields of an incident. A question that
names another kind of record and asks about one of them explicitly ("בקשות בהשפעה Urgent") is told
it has no such field. A bare English "Urgent" beside another kind of record is just a word in the
text and is left where it was.

**A word that is not a value is not dropped.** "בהשפעה Medium" in an instance whose levels are Low,
Normal, High and Urgent says so, and lists them; ignoring the word would count every ticket.
"""

from __future__ import annotations

import re
from dataclasses import dataclass

from app.models.servicenow import INCIDENT_TABLE
from app.services.assistant.query_compiler import query_fields
from app.services.assistant.query_ir import Node, Operator, Predicate
from app.services.servicenow.registry import get_registry

_HEBREW = "א-ת"
_BEFORE = rf"(?<![\w{_HEBREW}])"
_AFTER = rf"(?![\w{_HEBREW}])"

#: The impact levels in the words a question uses, mapped to the registry key of the level.
_LEVEL_WORDS: dict[str, str] = {
    "urgent": "urgent",
    "אורגנט": "urgent",
    "דחוף": "urgent",
    "דחופה": "urgent",
    "דחופים": "urgent",
    "דחופות": "urgent",
    "high": "high",
    "גבוהה": "high",
    "גבוה": "high",
    "normal": "normal",
    "רגילה": "normal",
    "רגיל": "normal",
    "low": "low",
    "נמוכה": "low",
    "נמוך": "low",
}
_LEVELS = "|".join(sorted(_LEVEL_WORDS, key=len, reverse=True))
_IMPACT = r"(?:השפעה|impact)"
_NO_IMPACT = "לסוג הרשומות הזה אין שדה השפעה (Impact). אפשר לשאול על טיקטים."

#: "בהשפעה Urgent", "השפעה דחופה", "עם impact high".
_IMPACT_AFTER = re.compile(
    rf"{_BEFORE}(?:רק\s+)?(?:ב|ל|עם\s+)?ה?{_IMPACT}\s+(?:של\s+|מסוג\s+|ברמת\s+)?ה?"
    rf"(?P<level>{_LEVELS}){_AFTER}",
    re.IGNORECASE,
)
#: "Urgent impact", "high impact".
_IMPACT_BEFORE = re.compile(
    rf"{_BEFORE}(?:רק\s+)?(?P<level>urgent|high|normal|low)\s+{_IMPACT}{_AFTER}", re.IGNORECASE
)
#: The product's own word, bare: "טיקטים Urgent", "רק Urgent", "ב-Urgent". Hebrew "דחוף" is an
#: ordinary word, so it needs the "only": "רק דחופים".
_URGENT = re.compile(
    rf"{_BEFORE}(?:רק\s+)?(?:ב-?|עם\s+|ל-?)?(?P<level>urgent|אורגנט){_AFTER}"
    rf"|{_BEFORE}רק\s+ה?(?P<hebrew>דחופים|דחופות|דחוף|דחופה){_AFTER}",
    re.IGNORECASE,
)
#: The field asked about with a value that is not one of its levels: "בהשפעה Medium".
_IMPACT_OTHER = re.compile(
    rf"{_BEFORE}(?:ב|ל|עם\s+)?ה?{_IMPACT}\s+(?:של\s+|מסוג\s+|ברמת\s+)?ה?(?P<word>[A-Za-z]\w*)",
    re.IGNORECASE,
)
_IMPACT_ASKED = re.compile(rf"{_BEFORE}(?:ב|ל|עם\s+)?ה?{_IMPACT}{_AFTER}", re.IGNORECASE)

_ENV = r"(?:פרודקשן|פרודקשיין|production|prod)"
_PREFIX = r"(?:[בהלמ]-?)?"
_NOT_PRODUCTION = re.compile(
    rf"{_BEFORE}(?:שאינ[םןה]\s+|שלא\s+|לא\s+){_PREFIX}{_ENV}{_AFTER}", re.IGNORECASE
)
_PRE_PRODUCTION = re.compile(
    rf"{_BEFORE}{_PREFIX}(?:פרה[-\s]?{_ENV}|pre[-\s]?prod(?:uction)?){_AFTER}", re.IGNORECASE
)
_NON_PRODUCTION = re.compile(rf"{_BEFORE}non[-\s]?prod(?:uction)?{_AFTER}", re.IGNORECASE)
_PRODUCTION = re.compile(
    rf"{_BEFORE}{_PREFIX}{_ENV}{_AFTER}|{_BEFORE}(?:בסביבת\s+ייצור|סביבת\s+ייצור|בייצור){_AFTER}",
    re.IGNORECASE,
)
_ENV_ASKED = re.compile(rf"{_BEFORE}(?:ב|ל|עם\s+)?ה?(?:סביבה|environment){_AFTER}", re.IGNORECASE)
#: Every listed environment but production, the instance's own "I don't know / Not relevant" among
#: them: a ticket with no environment at all is unknown to CloudVision, not "not production".
_NOT_PRODUCTION_KEYS = ("non_production", "pre_production", "unknown")

_CATEGORY = re.compile(
    rf"{_BEFORE}(?:ב|ל)?ה?(?:קטגוריה|category)\s+(?:של\s+|מסוג\s+)?", re.IGNORECASE
)
#: A bare Latin word that is not a record's number ("INC0012345"): a value somebody typed.
_LATIN_VALUE = re.compile(r"^[\"']?(?P<word>[A-Za-z][A-Za-z/_-]*)[\"']?(?![\w])")


@dataclass(frozen=True)
class Found:
    """The conditions the question stated, the question without them, and why one cannot be."""

    where: tuple[Node, ...] = ()
    remaining: str = ""
    #: A reason (for the person asking) that a stated condition cannot be answered here.
    problem: str = ""


def _cut(text: str, found: re.Match[str]) -> str:
    return f"{text[: found.start()]} {text[found.end() :]}"


def _levels_said() -> str:
    field = query_fields(INCIDENT_TABLE).get("impact")
    if field is None or field.choices is None:
        return ""
    labels = get_registry().choice_set(field.choices).values.values()
    return ", ".join(item.label for item in sorted(labels, key=lambda i: i.rank or 99))


def _categories() -> list[tuple[str, str]]:
    """Every way the registry names a category -> its stored value, longest first."""
    field = query_fields(INCIDENT_TABLE).get("category")
    if field is None or field.choices is None:
        return []
    words = [
        (word.strip(), item.value)
        for item in get_registry().choice_set(field.choices).values.values()
        for word in {item.value, item.label, item.label_he or "", item.key or ""}
        if word.strip()
    ]
    return sorted(words, key=lambda pair: len(pair[0]), reverse=True)


def _impact(text: str, *, incident: bool) -> tuple[list[Node], str, str]:
    """``(conditions, text without them, problem)`` for the impact level the question named."""
    for pattern in (_IMPACT_AFTER, _IMPACT_BEFORE, _URGENT):
        found = pattern.search(text)
        if found is None:
            continue
        bare = (
            pattern is _URGENT and not found.group("hebrew") and not found.group(0).startswith("רק")
        )
        if not incident:
            if bare:
                continue  # a bare word beside another kind of record is text, and stays
            return [], text, _NO_IMPACT
        word = (found.groupdict().get("hebrew") or found.group("level")).casefold()
        return [Predicate("impact", Operator.EQUALS, _LEVEL_WORDS[word])], _cut(text, found), ""
    if not incident:
        return ([], text, _NO_IMPACT) if _IMPACT_ASKED.search(text) else ([], text, "")
    other = _IMPACT_OTHER.search(text)
    if other is not None and other.group("word").casefold() not in _LEVEL_WORDS:
        levels = _levels_said()
        return (
            [],
            text,
            (
                f"רמת ההשפעה '{other.group('word')}' אינה אחת מהרמות: {levels}."
                if levels
                else "לא הוגדרו רמות השפעה בסביבה הזו."
            ),
        )
    return [], text, ""


def _environment(text: str, *, incident: bool) -> tuple[list[Node], str, str]:
    if not incident:
        return (
            ([], text, "לסוג הרשומות הזה אין שדה סביבה. אפשר לשאול על טיקטים.")
            if (_ENV_ASKED.search(text))
            else ([], text, "")
        )
    keys: list[str] = []
    for pattern, said in (
        (_NOT_PRODUCTION, _NOT_PRODUCTION_KEYS),
        (_PRE_PRODUCTION, ("pre_production",)),
        (_NON_PRODUCTION, ("non_production",)),
        (_PRODUCTION, ("production",)),
    ):
        found = pattern.search(text)
        if found is not None:
            text = _cut(text, found)
            keys.extend(key for key in said if key not in keys)
    if not keys:
        return [], text, ""
    if len(keys) == 1:
        return [Predicate("environment", Operator.EQUALS, keys[0])], text, ""
    return [Predicate("environment", Operator.IN, tuple(keys))], text, ""


def _category(text: str, *, incident: bool) -> tuple[list[Node], str, str]:
    cue = _CATEGORY.search(text)
    if cue is None:
        return [], text, ""
    if not incident:
        return [], text, "לסוג הרשומות הזה אין קטגוריה. אפשר לשאול על טיקטים."
    tail = text[cue.end() :]
    opener = tail[:1] if tail[:1] in ("'", '"') else ""
    body = tail[1:] if opener else tail
    for word, value in _categories():
        if not body.casefold().startswith(word.casefold()):
            continue
        after = body[len(word) :]
        if after[:1].isalnum():
            continue  # a longer word that merely begins with this one
        if opener and after[:1] == opener:
            after = after[1:]
        return [Predicate("category", Operator.EQUALS, value)], f"{text[: cue.start()]} {after}", ""
    asked = _LATIN_VALUE.match(tail)
    if asked is None or re.fullmatch(r"[A-Za-z]{2,5}\d+", asked.group("word")):
        return [], text, ""  # not a value somebody typed: "מה הקטגוריה של INC0012345"
    known = ", ".join(get_registry().choice_set("incident_category").labels(hebrew=True).values())
    return [], text, f"'{asked.group('word')}' אינה אחת מהקטגוריות של הטיקטים. הקטגוריות: {known}."


def extract(question: str, table: str | None) -> Found:
    """The conditions on impact, environment and category the question stated.

    ``table`` is the one kind of record the question is about, or ``None`` when it names none or
    several: nothing is read then, and the words stay in the text where they were.
    """
    if table is None:
        return Found(remaining=question)
    incident = table == INCIDENT_TABLE
    text = question
    where: list[Node] = []
    for read in (_impact, _environment, _category):
        nodes, text, problem = read(text, incident=incident)
        if problem:
            return Found(remaining=question, problem=problem)
        where.extend(nodes)
    return Found(where=tuple(where), remaining=" ".join(text.split()))


__all__ = ["Found", "extract"]
