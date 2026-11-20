"""Finding records by their name: "שמתחילות ב...", "שנגמרות ב...", "שמכילות ...".

A question that names a kind of record and then says something about how its *name* begins, ends
or reads - "אני רוצה שתמצא לי את הפעילות שמתחילה בהחלפת צומת" - is a search over the short
description. This module reads the phrase out of the question and hands back what it said, and the
question without it. The second half matters as much as the first: "הפעילויות שמכילות Redis" is
not a question about the service Redis, "שמתחילות ב-Software" is not about the team, and
"שנגמרות ב-שבוע" is not about last week. Left in, each of those words would be read by the entity
and time parsers as a constraint nobody stated.

Hebrew inflects the verb for gender and number (מתחיל, מתחילה, מתחילים, מתחילות), takes the
relative "ש", and glues the preposition ב onto the first word of what follows ("בהחלפת צומת").
All of that is handled here, and so is the negation ("שלא מכילות", "שאינן מתחילות ב").

**And and or.** Two phrases are both required ("שמתחילות ב-X ונגמרות ב-Y"); "או" between them
makes either enough ("שמתחילות ב-X או שנגמרות ב-Y"). A quotation followed by "או" and another
quotation is one phrase with two alternatives ("שמתחילות ב'X' או 'Y'"); under a negation they are
both excluded ("שלא מתחילות ב'X' או 'Y'" is neither). Matches joined by "או" are one group and the
groups are required together: "(A או B) וגם C".

**Where the words end.** A quoted phrase ends where the quote does. An unquoted one runs to the
end of the question, until the question moves on to a team, a service, a period or an open/closed
word ("... בצוות Software", "... בשבוע האחרון", "... הפתוחות"), or to the next such phrase
("שמתחילות ב-X ונגמרות ב-Y"). A name that itself contains one of those words is written in quotes.

Only when the question names a kind of record (or continues one that was named): "מה מכיל קובץ
ה-YAML?" is not a search, and a verb alone must never turn a question about technology into one.
"""

from __future__ import annotations

import re
from dataclasses import dataclass

from app.services.assistant.plans import NAME_FIELD, NUMBER_FIELD, NameMatch, NameMode

_HEBREW = "א-ת"

#: The words of the phrase that says *how* the name relates to the words that follow. Each
#: alternative is one mode. The relative "ש" may precede; "כולל" is only ever read with it, because
#: on its own it also means "including" ("הצג את הפעילויות כולל התיאור") and that is not a search.
_TRIGGER = re.compile(
    rf"""
    (?<![{_HEBREW}])
    ו?
    (?P<negation>(?:ש?לא|ש?אינ[וןםה])\s+)?
    (?:
        ש?(?P<starts>מתחיל(?:ה|ים|ות)?)
      | ש?(?P<ends>נגמר(?:ת|ים|ות)?|מסתיים|מסתיימת|מסתיימים|מסתיימות)
      | ש?(?P<contains>מכיל(?:ה|ים|ות)?)
      | ש(?P<contains_relative>כולל(?:ת|ים|ות)?)
      | ש(?:יש\s+)?(?P<in_name>בשמ[הוןם])(?:\s+(?:יש|מופיע(?:ה|ים|ות)?|כתוב(?:ה|ים|ות)?))?
      | [שה]?(?P<called>נקרא(?:ת|ים|ות)?)
      | (?P<named>ששמ[הוןם])(?:\s+(?:הוא|היא|הם|הן))?
    )
    (?![{_HEBREW}])
    """,
    re.VERBOSE,
)

#: "פעילות בשם X": a record noun, then "בשם". Only after a record noun: "צוות בשם Data" names a
#: team.
_NAMED_AFTER_NOUN = re.compile(rf"(?<![{_HEBREW}])בשם(?![{_HEBREW}])")

#: English, for the questions asked in English: "activities that start with Node replacement".
_ENGLISH = re.compile(
    r"""
    \b
    (?P<negation>(?:do\s*n['o]?t|does\s*n['o]?t|not)\s+)?
    (?:(?P<starts>start(?:s|ed|ing)?|begin(?:s|ning)?)|(?P<ends>end(?:s|ed|ing)?))
    \s+with\s+
    """,
    re.IGNORECASE | re.VERBOSE,
)

#: Words that say *what kind of thing the words are*, between the verb and the words themselves:
#: "שמתחילות במילה בדיקה", "שמכילות את הביטוי החלפת צומת".
_LEAD_WORDS = re.compile(r"^(?:את\s+)?ה?(?:מילה|מילים|ביטוי|צירוף|טקסט|אותיות|אות)\s+")

#: Where the question stops talking about the name and moves on: a team, a service, a customer, a
#: period, open or closed. Cuts the unquoted words short, so a trailing clause is not read as part
#: of the name. A name with one of these in it is written in quotes.
#:
#: A team, a service or a customer starts a clause only when something *introduces* it - "של
#: צוות", "בשירות", "ללקוח". The bare word does not: "שירות" is in the name of half the activities
#: there are ("העברת שירות תורים"), and cutting the name at it turned "ששמה העברת שירות חיפוש"
#: into a name search for "העברת" and a question about a service called "חיפוש".
_CLAUSE_START = re.compile(
    rf"""
    \s+(?:
        (?:של\s+ה?|[לבמ]ה?)(?:צוות|שירות|לקוח)(?![{_HEBREW}])
      | (?:team|service|customer)\b
      | (?:היום|אתמול|השבוע|החודש|השנה|לאחרונה|כרגע|עכשיו)(?![{_HEBREW}])
      | [בלמ]?(?:שבוע|שבועיים|חודש|חודשיים|שנה|ימים)\s+
        (?:ה?אחר(?:ון|ונים|ונה|ונות)|ה?קודם|ה?קרוב|שעבר)
      | [בלמ]?חודש\s+
        (?:ינואר|פברואר|מרץ|אפריל|מאי|יוני|יולי|אוגוסט|ספטמבר|אוקטובר|נובמבר|דצמבר)
      | (?:בין|מ-?|ב-?)\d
      | [בלמ]-?
        (?:ינואר|פברואר|מרץ|אפריל|מאי|יוני|יולי|אוגוסט|ספטמבר|אוקטובר|נובמבר|דצמבר)
        (?![{_HEBREW}])
      | ש?ה?(?:פתוח|סגור)(?:ה|ים|ות)(?![{_HEBREW}])
      | (?:בסטטוס|במצב|בעדיפות)\s
    )
    """,
    re.VERBOSE,
)

#: Joins left dangling when the words are cut at the next phrase: "ונגמרות" leaves "ו" behind.
_TRAILING_JOIN = re.compile(r"(?:\s+(?:וגם|או|ו|גם))+$")

#: A second quotation after the first: ``'X' או 'Y'`` - the words of the same phrase, another way.
_ALTERNATIVE = re.compile(r"""^\s+(?P<join>או|וגם|ו)\s*(?P<quote>["'])(?P<words>.+?)(?P=quote)""")
_TRAILING_PUNCTUATION = re.compile(r"[\s,;:?!.]+$")

#: "שמספרן", "מספרם", "whose number": the words that make the phrase after them about the number.
_NUMBER_MARKER = re.compile(
    rf"(?<![{_HEBREW}])ש?מספר(?:ן|ם|ה|ו|ים|ות)?(?![{_HEBREW}])|\b(?:whose\s+)?number\b",
    re.IGNORECASE,
)

#: Where an unquoted phrase has a second alternative of its own: "מתחילות ב-X או ב-Y".
_OR_PREPOSITION = re.compile(r"\s+או\s+(?=ב)")

_QUOTES = ('"', "'")


@dataclass(frozen=True)
class Found:
    """What a question said about names, and the question without those phrases."""

    matches: tuple[NameMatch, ...]
    remaining: str


def _quoted(tail: str) -> tuple[str, int] | None:
    """The words inside a leading quotation, and where the quotation ends in ``tail``."""
    if not tail or tail[0] not in _QUOTES:
        return None
    closing = tail.find(tail[0], 1)
    if closing < 2:
        return None
    return tail[1:closing].strip(), closing + 1


def _peel_quotes(words: str) -> str:
    """The words without one pair of quotation marks around them ("ב-"Y"" names Y, not "Y")."""
    words = words.strip()
    if len(words) > 1 and words[0] in _QUOTES and words[-1] == words[0]:
        return words[1:-1].strip()
    return words


def _strip_preposition(tail: str) -> str:
    """ "בהחלפת צומת" -> "החלפת צומת", "ב-Kafka" -> "Kafka": the ב of "מתחילה ב".

    One letter, and only when something follows it. A name that begins with ב itself is "בבדיקה":
    the first ב is the preposition and the second is the name's.
    """
    if tail.startswith("ב-"):
        return tail[2:]
    if len(tail) > 1 and tail[0] == "ב" and tail[1] != " ":
        return tail[1:]
    return tail


@dataclass(frozen=True)
class _Words:
    """The words a phrase named, how much of the question they took, and how they were joined."""

    words: str
    consumed: int
    #: The "או" that ended the words, when one did: the next phrase is an alternative to this one.
    ends_with_or: bool = False
    #: A quotation followed by more quotations: the others, each with whether it is an alternative.
    others: tuple[tuple[str, bool], ...] = ()


def _words_after(tail: str, *, preposition: bool, limit: int) -> _Words:
    """The words after a verb, and how much of ``tail`` they took (with what introduced them).

    ``limit`` is where the next phrase of the same kind begins. The preposition ב and the words
    that say what the words are ("במילה", "את הביטוי") are taken off the front first; then a
    quotation, if there is one, is the words; otherwise they run to the end, the next phrase, or
    the next clause about a team, a service or a period.
    """
    window = tail[:limit]
    offset = 0
    if preposition:
        stripped = _strip_preposition(window)
        offset += len(window) - len(stripped)
        window = stripped
    lead = _LEAD_WORDS.match(window)
    if lead is not None:
        offset += lead.end()
        window = window[lead.end() :]
    elif window.startswith("את "):
        offset += 3
        window = window[3:]
    quoted = _quoted(window)
    if quoted is not None:
        end = quoted[1]
        others: list[tuple[str, bool]] = []
        while (more := _ALTERNATIVE.match(window[end:])) is not None:
            others.append((more.group("words").strip(), more.group("join") == "או"))
            end += more.end()
        return _Words(quoted[0], offset + end, others=tuple(others))
    cut = _CLAUSE_START.search(window)
    if cut is not None:
        window = window[: cut.start()]
    words = _TRAILING_PUNCTUATION.sub("", window)
    joined = _TRAILING_JOIN.search(words)
    words = _TRAILING_JOIN.sub("", words)
    words = _TRAILING_PUNCTUATION.sub("", words)
    ends_with_or = joined is not None and joined.group().split()[-1] == "או"
    others: tuple[tuple[str, bool], ...] = ()
    if preposition:
        # "מתחילות ב-X או ב-Y": the second "ב" says it is another place to begin, not part of X.
        first, *rest = _OR_PREPOSITION.split(words)
        words = first
        others = tuple(
            (_peel_quotes(_strip_preposition(part)), True) for part in rest if part.strip()
        )
    return _Words(words.strip(), offset + len(window), ends_with_or=ends_with_or, others=others)


def _mode(group: str) -> NameMode:
    if group == "starts":
        return NameMode.STARTS
    if group == "ends":
        return NameMode.ENDS
    if group in ("contains", "contains_relative", "in_name"):
        return NameMode.CONTAINS
    return NameMode.EQUALS


def extract(question: str, *, record_nouns: tuple[str, ...] = ()) -> Found:
    """The name searches a question asks for, and the question without them.

    ``record_nouns`` are the words that name a kind of record (פעילות, טיקט, ...): "בשם" only
    introduces a name directly after one of them.
    """
    triggers: list[tuple[int, int, NameMode, bool, bool]] = []
    for found in _TRIGGER.finditer(question):
        group = next(
            name
            for name in (
                "starts",
                "ends",
                "contains",
                "contains_relative",
                "in_name",
                "called",
                "named",
            )
            if found.group(name)
        )
        triggers.append(
            (
                found.start(),
                found.end(),
                _mode(group),
                bool(found.group("negation")),
                group in ("starts", "ends"),
            )
        )
    for found in _ENGLISH.finditer(question):
        triggers.append(
            (
                found.start(),
                found.end(),
                NameMode.STARTS if found.group("starts") else NameMode.ENDS,
                bool(found.group("negation")),
                False,
            )
        )
    for found in _NAMED_AFTER_NOUN.finditer(question):
        before = question[: found.start()].split()
        previous = before[-1].lstrip("הוכלמש") if before else ""
        if previous and any(
            noun.startswith(previous) or previous.startswith(noun) for noun in record_nouns
        ):
            triggers.append((found.start(), found.end(), NameMode.EQUALS, False, False))
    triggers.sort()
    markers = [(found.start(), found.end()) for found in _NUMBER_MARKER.finditer(question)]

    matches: list[NameMatch] = []
    spans: list[tuple[int, int]] = []
    previous_ended_with_or = False
    for index, (start, end, mode, negate, preposition) in enumerate(triggers):
        if spans and start < spans[-1][1]:
            continue  # inside the words of the phrase before it
        tail = question[end:].lstrip()
        gap = len(question[end:]) - len(tail)
        following = next(
            (later[0] - (end + gap) for later in triggers[index + 1 :] if later[0] > end + gap),
            len(tail),
        )
        named = _words_after(tail, preposition=preposition, limit=following)
        if not named.words:
            continue
        # "שמספרן מתחיל ב-RITM": the number, not the name. The marker is a word or two before the
        # verb, and goes with the phrase out of the question.
        marker = next((m for m in markers if m[1] <= start and start - m[1] <= 2), None)
        column = NUMBER_FIELD if marker is not None else NAME_FIELD
        matches.append(
            NameMatch(
                mode=mode,
                term=named.words,
                negate=negate,
                or_previous=bool(matches) and previous_ended_with_or,
                field=column,
            )
        )
        for term, is_or in named.others:
            # "שלא מתחילות ב'X' או 'Y'" is neither: under a negation the alternatives are all
            # excluded, so they are required together rather than either.
            matches.append(
                NameMatch(
                    mode=mode,
                    term=term,
                    negate=negate,
                    or_previous=is_or and not negate,
                    field=column,
                )
            )
        previous_ended_with_or = named.ends_with_or
        spans.append((marker[0] if marker else start, end + gap + named.consumed))

    remaining = question
    for start, finish in reversed(spans):
        remaining = f"{remaining[:start]} {remaining[finish:]}"
    return Found(matches=tuple(matches), remaining=" ".join(remaining.split()))


__all__ = ["Found", "extract"]
