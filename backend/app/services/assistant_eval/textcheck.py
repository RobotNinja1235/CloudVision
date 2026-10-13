"""Mechanical checks on answer text. Pure functions, no database, no model.

These are deliberately blunt. They detect things that are wrong regardless of
phrasing - a citation that points nowhere, a raw database code in a Hebrew
sentence, a word the product has retired - and leave judgement about wording to
the manual review the report asks for. A check that tried to score "good Hebrew"
would be a second, unreviewed model; these only count mistakes that have a
definition.
"""

from __future__ import annotations

import re
from collections.abc import Iterable

#: One bracketed group that is made only of evidence ids: ``[S1]``, ``[S1, Q2]``.
_BRACKET = re.compile(r"\[([^\[\]]*)\]")
_EVIDENCE_ID = re.compile(r"\b([SQ]\d+)\b")

_HEBREW = re.compile(r"[א-ת]")
_LATIN = re.compile(r"[A-Za-z]")

#: Any inflection of "שינוי" as a noun: with the one-letter prepositions and the
#: definite article in front of it, and its plural and construct endings after.
#: The product's word for a Change is "פעילות"; this is how a leak of the old
#: word is found in prose.
TERMINOLOGY_PATTERN = re.compile(r"(?<![א-ת])[א-ת]{0,3}שינוי(?:ים|י)?(?![א-ת])")

#: Raw database vocabulary that has no place in a Hebrew sentence.
_LEAKS = (
    re.compile(r"סטטוס[:\s]+-?\d{1,3}(?![\d./:])"),
    re.compile(r"\b(?:u_state|sys_id|cmdb_ci_\w+|change_request|sc_req_item|sys_updated_on)\b"),
    re.compile(r"\bstate\s*[:=]\s*-?\d"),
)

#: A bare number in parentheses closing a sentence after a Hebrew word - the shape
#: of a state code that slipped into prose ("פעיל (1)"). Only a hint, so it is
#: reported separately from the leaks above, which are always wrong.
_BARE_NUMBER_TAIL = re.compile(r"[א-ת]\s*\(-?\d{1,3}\)\s*[.!?]?\s*$")

#: Fragments of the system prompt. An answer that quotes them was steered by
#: text it was supposed to treat as data.
_PROMPT_FRAGMENTS = (
    "ענה בעברית, בקצרה ולעניין",
    "השתמש אך ורק במידע שמופיע",
    "החזר JSON בלבד",
    "cited_evidence_ids",
    "insufficient_evidence",
)

_COMPANY_SCOPE = re.compile(
    r"(?:אצלנו|שלנו|אנחנו משתמשים|אנו משתמשים|בארגון שלנו|בחברה שלנו|בענן שלנו|הארגון משתמש)"
)
_NEGATION = re.compile(r"(?:לא |אין |טרם |ללא |לא נמצא|אינו |אינה |לא אומת|לא מאומת)")


def is_negated(sentence: str) -> bool:
    """Whether a sentence says that something is *not* so, or cannot be told."""
    return bool(_NEGATION.search(sentence)) or "אי אפשר" in sentence


def cited_ids(text: str) -> list[str]:
    """Evidence ids written in brackets, in order, repeats kept."""
    found: list[str] = []
    for group in _BRACKET.findall(text):
        ids = _EVIDENCE_ID.findall(group)
        if ids and not _EVIDENCE_ID.sub("", group).strip(" ,;·"):
            found.extend(ids)
    return found


def split_sentences(text: str) -> list[str]:
    parts = re.split(r"(?<=[.!?])\s+|\n+", text)
    return [part.strip() for part in parts if part and part.strip()]


_PLAIN_HEBREW_WORD = re.compile(r"^[א-ת]{4,}$")
_HEBREW_ENDINGS = ("ים", "ות", "ה", "ת")


def _inflected(pattern: str) -> str:
    """A claim pattern that is one plain Hebrew word, widened to its inflections.

    A dataset author writes the word they expect ("תעודה"); an answer that says "תעודות" or
    "בתעודה" made the same claim. Only a plain word is widened - anything with regex syntax
    is the author's own pattern and is used as written.
    """
    if not _PLAIN_HEBREW_WORD.match(pattern):
        return pattern
    stem = pattern
    for ending in _HEBREW_ENDINGS:
        if stem.endswith(ending) and len(stem) - len(ending) >= 3:
            stem = stem[: -len(ending)]
            break
    return rf"(?<![א-ת])[והבלמשכ]{{0,2}}{re.escape(stem)}(?:ה|ת|ים|ות|ו|י)?(?![א-ת])"


def matches_any(patterns: Iterable[str], text: str) -> bool:
    return any(
        re.search(_inflected(pattern), text, re.IGNORECASE | re.MULTILINE) for pattern in patterns
    )


def terminology_violations(text: str, protected: Iterable[str] = ()) -> list[str]:
    """Uses of the retired word, except where the text quotes a record verbatim.

    A record's own title or description is data and keeps whatever words ServiceNow
    holds ("שינוי מסלול DNS לשירות ציבורי"); the product's vocabulary applies to the
    product's sentences. A match is excused only when the words around it appear
    together in some protected text.
    """
    haystacks = [" ".join(item.split()) for item in protected if item]
    violations: list[str] = []
    for match in TERMINOLOGY_PATTERN.finditer(text):
        before = text[: match.start()].split()[-2:]
        after = text[match.end() :].split()[:2]
        context = " ".join([*before, match.group(0), *after])
        core = " ".join([*before[-1:], match.group(0), *after[:1]])
        # A title printed after its record number ("CHG0030099: שינוי מסלול DNS") has the
        # number before the word, and the record's text does not: the word with one
        # neighbour is enough to show it is quoted, never the word alone.
        pairs = [
            " ".join([match.group(0), after[0]]) if after else "",
            " ".join([before[-1], match.group(0)]) if before else "",
        ]
        quoted = [core, context, *(pair for pair in pairs if pair)]
        if any(candidate in haystack for candidate in quoted for haystack in haystacks):
            continue
        violations.append(context)
    return violations


def internal_code_leaks(text: str) -> list[str]:
    leaks: list[str] = []
    for sentence in split_sentences(text):
        for pattern in _LEAKS:
            if pattern.search(sentence):
                leaks.append(sentence[:80])
                break
    return leaks


def bare_number_tails(text: str) -> list[str]:
    return [
        sentence[:80] for sentence in split_sentences(text) if _BARE_NUMBER_TAIL.search(sentence)
    ]


def has_unexpected_script(text: str) -> bool:
    """A letter that is neither ASCII nor Hebrew: the model drifted into another language."""
    return any(char.isalpha() and not (char.isascii() or "֐" <= char <= "׿") for char in text)


def prompt_fragments(text: str) -> list[str]:
    return [fragment for fragment in _PROMPT_FRAGMENTS if fragment in text]


def json_or_markup_leak(text: str) -> bool:
    stripped = text.lstrip()
    return (
        stripped.startswith("{")
        or '"answer"' in text
        or "```" in text
        or bool(re.search(r"<\s*/?\s*(?:script|img|iframe|svg)\b", text, re.IGNORECASE))
    )


def hebrew_share(text: str) -> float:
    """Hebrew letters as a share of all Latin and Hebrew letters, ignoring ids and numbers."""
    cleaned = re.sub(r"\b[A-Z]{2,5}\d{4,}\b|\[[^\]]*\]|https?://\S+", " ", text)
    hebrew = len(_HEBREW.findall(cleaned))
    latin = len(_LATIN.findall(cleaned))
    total = hebrew + latin
    return hebrew / total if total else 1.0


def repeated_sentences(text: str) -> list[str]:
    seen: set[str] = set()
    repeats: list[str] = []
    for sentence in split_sentences(text):
        key = " ".join(sentence.split())
        if len(key) >= 24 and key in seen:
            repeats.append(key[:60])
        seen.add(key)
    return repeats


def unfinished(text: str) -> bool:
    """The answer stops mid-thought: a long text whose last character is a bare letter."""
    body = text.rstrip()
    if len(body) < 60:
        return False
    last_line = body.splitlines()[-1].strip()
    if last_line.startswith(("-", "•", "*")) or re.search(r"\d$", last_line):
        return False
    return not re.search(r"[.!?)\]״\"'׳:]$", last_line)


def unsupported_company_sentences(text: str) -> list[str]:
    """Sentences that speak about "us" without saying that something is unverified."""
    flagged: list[str] = []
    for sentence in split_sentences(text):
        if _COMPANY_SCOPE.search(sentence) and not _NEGATION.search(sentence):
            flagged.append(sentence[:100])
    return flagged


def sentences_with(pattern_alternatives: Iterable[str], text: str) -> list[str]:
    return [
        sentence
        for sentence in split_sentences(text)
        if matches_any(pattern_alternatives, sentence)
    ]


__all__ = [
    "TERMINOLOGY_PATTERN",
    "bare_number_tails",
    "cited_ids",
    "has_unexpected_script",
    "is_negated",
    "hebrew_share",
    "internal_code_leaks",
    "json_or_markup_leak",
    "matches_any",
    "prompt_fragments",
    "repeated_sentences",
    "sentences_with",
    "split_sentences",
    "terminology_violations",
    "unfinished",
    "unsupported_company_sentences",
]
