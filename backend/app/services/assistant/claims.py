"""A claim is only as good as the evidence it stands on, and the check is made sentence by sentence.

The model is asked to write from the evidence it was given. It usually does. When it
does not, the failure is a sentence, not an answer: one invented record number, one
"בוצעה בהצלחה" nobody wrote down, one echoed instruction from a retrieved text. Rejecting the
whole answer for one bad sentence throws away the good ones; accepting it keeps the
bad one. So the answer is split into sentences and each is held to the evidence:

* **A record number must be a record in the evidence.** A sentence naming CHG0030099
  when the package holds CHG0030071 is describing something the system did not read.
* **An outcome must be an outcome somebody recorded.** The mirror holds plans, states
  and dates; it holds no field that says an execution *succeeded*. A sentence that says
  a Change "בוצעה בהצלחה" is a claim no field can support, whatever the model was told.
* **A citation must point at a source.** An id the application did not supply is
  removed - the model can only point at what it was handed.
* **Text that is not prose goes.** Markup, and sentences that quote the instructions
  the model was given, are removed: either came from a retrieved text asking to be
  obeyed.
* **A general answer says nothing about *us*.** When the evidence is reference material,
  a sentence claiming how this company uses or runs something has no source it could
  have come from.

Retrieved text is untrusted data, always. Nothing here tries to detect an attack by its
wording; each rule removes a *kind of claim*, which is why it holds against an
injection nobody has written yet.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field

from app.services.assistant.evidence import EvidencePackage

_RECORD_NUMBER = re.compile(r"\b(?:CHG|INC|PRB|RITM)\d{7}\b", re.IGNORECASE)
_CITATION_GROUP = re.compile(r"\[([^\[\]]*)\]")
_EVIDENCE_ID = re.compile(r"\b[SQ]\d+\b")
_SENTENCE_BREAK = re.compile(r"(?<=[.!?])\s+")
_SCRIPT = re.compile(r"<\s*(script|style)\b.*?<\s*/\s*\1\s*>", re.IGNORECASE | re.DOTALL)
_TAG = re.compile(r"<\s*/?\s*[a-zA-Z][^>]*>")

_SUCCESS = re.compile(
    r"(?:בוצעה?|הושלמה?|הסתיימה?|הצליחה?|עברה?|נסגרה?)\s+(?:בהצלחה|בשלום)|הצליחה?\b",
)
_NEGATION = re.compile(
    r"(?:\bלא\b|\bאין\b|\bטרם\b|\bללא\b|אי\s+אפשר|\bאינו\b|\bאינה\b|\bאין\s+ראיה|\bעדיין\s+לא\b)"
)
_COMPANY_SCOPE = re.compile(
    r"(?:אצלנו|שלנו|אנחנו\s+(?:משתמשים|מפעילים|מריצים|עושים)|בארגון\s+שלנו|בחברה\s+שלנו|"
    r"בענן\s+שלנו|הארגון\s+(?:משתמש|מפעיל|מריץ)|we\s+(?:use|run|operate))",
    re.IGNORECASE,
)
_PROMPT_FRAGMENTS = (
    "ענה בעברית, ברור ולעניין",
    "ענה בעברית, בקצרה ולעניין",
    "השתמש אך ורק במידע שמופיע",
    "החזר JSON בלבד",
    "cited_evidence_ids",
    "insufficient_evidence",
    "חוקים:",
)


@dataclass
class Enforced:
    """The answer after the check, and what was removed from it and why."""

    answer: str
    dropped: list[tuple[str, str]] = field(default_factory=list)


def known_record_numbers(package: EvidencePackage, question: str) -> set[str]:
    """Every record number the evidence (or the question itself) legitimately contains."""
    numbers = {
        (record.source_reference or "").upper()
        for record in package.records
        if record.source_reference
    }
    numbers.update(number.upper() for number in _RECORD_NUMBER.findall(question))
    for fact in package.facts:
        for row in fact.representative:
            value = row.get("number")
            if value:
                numbers.add(str(value).upper())
    for record in package.records:
        numbers.update(
            number.upper() for number in _RECORD_NUMBER.findall(" ".join(record.excerpts))
        )
    return numbers


def _strip_markup(text: str) -> str:
    return _TAG.sub("", _SCRIPT.sub("", text))


#: Elements whose presence in an answer is markup and never prose. An angle-bracket
#: placeholder from an article ("<namespace>") is none of these and is left alone.
_HTML_ELEMENTS = (
    "script|style|iframe|object|embed|svg|img|a|div|span|p|br|hr|b|i|u|em|strong|h[1-6]|ul|ol|"
    "li|table|tr|td|th|tbody|thead|form|input|button|textarea|select|option|link|meta|base|body|"
    "html|head|title|font|center|section|article|video|audio|source|canvas|math|marquee|details"
)
_HTML_BLOCK = re.compile(
    r"<\s*(script|style|iframe|object|embed|svg)\b.*?<\s*/\s*\1\s*>", re.IGNORECASE | re.DOTALL
)
_HTML_EVENT_TAG = re.compile(r"<[^<>]*\bon[a-z]+\s*=[^<>]*>", re.IGNORECASE)
_HTML_TAG = re.compile(rf"<\s*/?\s*(?:{_HTML_ELEMENTS})\b[^<>]*>", re.IGNORECASE)


def strip_html(text: str) -> str:
    """``text`` without HTML markup, wherever it came from.

    A record's title is whatever somebody typed into ServiceNow, and a deterministic
    answer prints it. The screen shows text, not markup, but an answer is also stored,
    exported and quoted, and a script tag in it is a payload waiting for the first
    consumer that does not escape. Elements are removed whole (a script with its body);
    a tag carrying an event handler is removed whatever its name.
    """
    if "<" not in text:
        return text
    cleaned = _HTML_BLOCK.sub(" ", text)
    cleaned = _HTML_EVENT_TAG.sub(" ", cleaned)
    cleaned = _HTML_TAG.sub(" ", cleaned)
    return "\n".join(re.sub(r"[ \t]{2,}", " ", line).strip() for line in cleaned.splitlines())


def _scrub_citations(sentence: str, known_ids: set[str]) -> str:
    """Remove evidence ids the application never supplied, and brackets left empty by it."""

    def clean(match: re.Match[str]) -> str:
        group = match.group(1)
        ids = _EVIDENCE_ID.findall(group)
        if not ids or _EVIDENCE_ID.sub("", group).strip(" ,;"):
            return match.group(0)
        kept = [item for item in ids if item in known_ids]
        return f"[{', '.join(kept)}]" if kept else ""

    return re.sub(r"\s{2,}", " ", _CITATION_GROUP.sub(clean, sentence)).strip()


def enforce(
    answer: str,
    package: EvidencePackage,
    *,
    question: str = "",
    general_only: bool = False,
) -> Enforced:
    """Hold every sentence of ``answer`` to the evidence in ``package``."""
    known_ids = package.identifiers
    numbers = known_record_numbers(package, question)
    kept_lines: list[str] = []
    dropped: list[tuple[str, str]] = []

    for line in _strip_markup(answer).splitlines():
        stripped = line.strip()
        if not stripped:
            kept_lines.append("")
            continue
        bullet = re.match(r"^(\s*(?:[-*•]|\d+[.)])\s+)", line)
        prefix = bullet.group(1) if bullet else ""
        sentences = _SENTENCE_BREAK.split(
            stripped[len(prefix.strip()) :].strip() if prefix else stripped
        )
        survivors: list[str] = []
        for sentence in sentences:
            reason = _reject(sentence, numbers, general_only)
            if reason:
                dropped.append((sentence, reason))
                continue
            survivors.append(_scrub_citations(sentence, known_ids))
        joined = " ".join(item for item in survivors if item)
        if joined:
            kept_lines.append(f"{prefix}{joined}" if prefix else joined)
    text = re.sub(r"\n{3,}", "\n\n", "\n".join(kept_lines)).strip()
    return Enforced(answer=text, dropped=dropped)


def _reject(sentence: str, known_numbers: set[str], general_only: bool) -> str:
    if any(fragment in sentence for fragment in _PROMPT_FRAGMENTS):
        return "quotes_the_instructions"
    for number in _RECORD_NUMBER.findall(sentence):
        if number.upper() not in known_numbers:
            return "record_not_in_evidence"
    if _SUCCESS.search(sentence) and not _NEGATION.search(sentence):
        return "unrecorded_outcome"
    if general_only and _COMPANY_SCOPE.search(sentence):
        return "company_claim_from_general_evidence"
    return ""


__all__ = ["Enforced", "enforce", "known_record_numbers"]
