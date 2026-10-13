"""Which evidence a sentence of the answer stands on - and whether it stands on any.

A model asked to cite will cite generously: the right source for the whole answer, none at
the end of the sentence that needs one. A reader checking a claim wants the marker beside
the claim. And a sentence that shares nothing with any retrieved passage did not come from
them, whatever the model says: it is the model's own knowledge, offered as the library's.

This module settles both with the same measurement - how much of a sentence's meaning-bearing
vocabulary is found in each piece of evidence:

* a sentence with no marker gets the marker of the evidence it overlaps most;
* a sentence that overlaps none is removed, unless it is a statement about what the evidence
  does *not* say (those are supposed to be unsupported by it).

The measurement is lexical, on purpose and with its limits stated: it cannot tell a faithful
paraphrase from a plausible falsehood that reuses the same words. It catches what a lexical
check can catch - an invented section, a sentence about a different product - and leaves the
claim-level rules in :mod:`claims` (outcomes, record numbers, "we use") to catch the rest.
No model is involved, so the same answer is judged the same way every time.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field

from app.services.assistant.evidence import EvidencePackage, RecordEvidence, split_chunk
from app.services.textnorm import normalize_question, strip_hebrew_prefix

_TOKEN = re.compile(r"[0-9A-Za-zא-ת][0-9A-Za-zא-ת_.\-]*")
_EVIDENCE_MARKER = re.compile(r"\[\s*[SQ]\d+(?:\s*,\s*[SQ]\d+)*\s*\]")
_SENTENCE_BREAK = re.compile(r"(?<=[.!?])\s+")
_TRAILING = re.compile(r"([.!?]+)\s*$")

#: Words that carry grammar and not meaning, in the two languages the answers mix.
_STOPWORDS = frozenset(
    {
        "של", "על", "עם", "את", "אל", "מן", "גם", "או", "אם", "כי", "זה", "זו", "זאת", "הוא", "היא",
        "הם", "הן", "אני", "אתה", "אנחנו", "יש", "אין", "היה", "היתה", "יהיה", "להיות", "כל", "כך",
        "לא", "כן", "רק", "אבל", "אך", "כמו", "בין", "אחרי", "לפני", "עד", "מאוד", "יותר", "פחות",
        "אשר", "שבו", "שבה", "שהם", "אפשר", "ניתן", "צריך", "כדי", "לכן", "ולכן", "בכך", "זהו",
        "the", "of", "in", "on", "to", "is", "are", "and", "or", "for", "with", "by", "as", "it",
        "that", "this", "be", "an", "at", "from",
    }
)  # fmt: skip

#: A sentence about what the evidence does not say is meant to be unsupported by it.
_ABSTAINS = re.compile(
    r"(?:לא\s+(?:נמצא|נמצאו|מופיע|מופיעה|מופיעים|ידוע|ידועה|תועד|תועדה|תועדו|מכוסה|מכוסים|"
    r"ניתן|אפשר|קיים|קיימת)|אין\s+(?:ראיה|ראיות|מידע|תיעוד|נתונים|במסמך|בראיה|בספרייה)|"
    r"הראיות?\s+(?:אינן|אינו|אינה|לא)|אינו?\s+מופיע|אינה?\s+מופיעה|מעבר\s+למה\s+שכתוב|"
    r"לא\s+מצאתי|חסר\s+(?:מידע|בראיות))"
)

#: Plural and feminine endings stripped so "מפתחות" and "מפתח" meet.
_ENDINGS = ("ים", "ות", "ה", "ת")

#: How much of a sentence has to be found in a piece of evidence for it to stand on it.
MIN_MATCHED = 2
MIN_RATIO = 0.3


def _stem(token: str) -> str:
    if re.fullmatch(r"[a-z]{4,}", token) and token.endswith("s") and not token.endswith("ss"):
        return token[:-1]  # "metrics" meets "metric"
    token = strip_hebrew_prefix(token)
    if re.fullmatch(r"[א-ת]+", token):
        for ending in _ENDINGS:
            if token.endswith(ending) and len(token) - len(ending) >= 3:
                return token[: -len(ending)]
    return token


def content_words(text: str) -> set[str]:
    """The meaning-bearing words of ``text``, folded so inflections of one word meet."""
    cleaned = _EVIDENCE_MARKER.sub(" ", normalize_question(text)).casefold()
    words: set[str] = set()
    for match in _TOKEN.finditer(cleaned):
        raw = match.group(0).strip("._-")
        if not raw or raw in _STOPWORDS:
            continue
        if re.fullmatch(r"[א-ת]+", raw):
            if len(raw) < 3:
                continue
        elif len(raw) < 2 and not raw.isdigit():
            continue
        stem = _stem(raw)
        if stem and stem not in _STOPWORDS:
            words.add(stem)
        # A dotted or hyphenated identifier is also its parts: "maxmemory-policy" meets "maxmemory".
        for part in re.split(r"[._\-]", raw):
            if len(part) >= 3 and part not in _STOPWORDS:
                words.add(_stem(part))
    return words


def _evidence_text(record: RecordEvidence) -> str:
    texts: list[str] = [record.title or "", record.source_reference or ""]
    for chunk in record.excerpts:
        _, body = split_chunk(chunk) if record.source_kind == "general_knowledge" else ("", chunk)
        texts.append(body)
    return " ".join(texts)


_HEBREW_LETTER = re.compile(r"[א-ת]")
_LATIN_LETTER = re.compile(r"[A-Za-z]")


def hebrew_share(text: str) -> float:
    """The share of Hebrew among the Hebrew and Latin letters of ``text``."""
    hebrew = len(_HEBREW_LETTER.findall(text))
    latin = len(_LATIN_LETTER.findall(text))
    return hebrew / (hebrew + latin) if hebrew + latin else 0.0


@dataclass
class Attribution:
    """The answer after attribution, and the sentences that stood on nothing."""

    answer: str
    dropped: list[tuple[str, str]] = field(default_factory=list)
    marked: int = 0


def _score(sentence_words: set[str], evidence_words: set[str]) -> tuple[int, float]:
    if not sentence_words:
        return 0, 0.0
    matched = len(sentence_words & evidence_words)
    return matched, matched / len(sentence_words)


def supported(sentence_words: set[str], evidence_words: set[str]) -> bool:
    matched, ratio = _score(sentence_words, evidence_words)
    if len(sentence_words) <= 3:
        return matched >= 1 and ratio >= 0.5
    return matched >= MIN_MATCHED and ratio >= MIN_RATIO


def _with_marker(sentence: str, evidence_id: str) -> str:
    """``sentence`` with ``[S1]`` before its closing punctuation."""
    match = _TRAILING.search(sentence)
    if match is None:
        return f"{sentence} [{evidence_id}]"
    return f"{sentence[: match.start()].rstrip()} [{evidence_id}]{match.group(1)}"


def attribute(
    answer: str,
    package: EvidencePackage,
    *,
    cited: list[str] | None = None,
    fact_texts: dict[str, str] | None = None,
    drop_unsupported: bool = True,
) -> Attribution:
    """Mark each sentence with the evidence it stands on; remove the ones that stand on none.

    ``cited`` limits the retrieved records to what the model pointed at when it did point at
    something; with no citations at all every retrieved record is a candidate. Computed facts
    are candidates too, through the sentence the application prints for them
    (``fact_texts``): a count restated in prose stands on the fact that counted it.
    """
    records = [
        record
        for record in package.records
        if record.excerpts and (not cited or record.evidence_id in set(cited))
    ] or [record for record in package.records if record.excerpts]
    texts = {record.evidence_id: _evidence_text(record) for record in records}
    for evidence_id, rendered in (fact_texts or {}).items():
        texts[evidence_id] = rendered
    if not texts:
        return Attribution(answer=answer)
    words = {evidence_id: content_words(text) for evidence_id, text in texts.items()}
    # A Hebrew answer cannot be checked word by word against evidence written in English: the
    # vocabulary does not meet. That is "cannot verify", not "unsupported", and it must not
    # empty every answer built from an English-language pack. The sentence stays, and gets a
    # marker only when the choice of evidence is not in doubt.
    cross_language = all(hebrew_share(text) < 0.2 for text in texts.values())

    kept_lines: list[str] = []
    dropped: list[tuple[str, str]] = []
    marked = 0
    for line in answer.splitlines():
        stripped = line.strip()
        if not stripped:
            kept_lines.append("")
            continue
        bullet = re.match(r"^(\s*(?:[-*•]|\d+[.)])\s+)", line)
        prefix = bullet.group(1) if bullet else ""
        body = stripped[len(prefix.strip()) :].strip() if prefix else stripped
        survivors: list[str] = []
        for sentence in _SENTENCE_BREAK.split(body):
            sentence_words = content_words(sentence)
            has_marker = bool(_EVIDENCE_MARKER.search(sentence))
            best_id, best_matched, best_ratio = "", 0, 0.0
            for evidence_id, evidence in words.items():
                matched, ratio = _score(sentence_words, evidence)
                if (matched, ratio) > (best_matched, best_ratio):
                    best_id, best_matched, best_ratio = evidence_id, matched, ratio
            stands = bool(best_id) and supported(sentence_words, words[best_id])
            if cross_language and hebrew_share(sentence) >= 0.5:
                if not has_marker and len(texts) == 1:
                    sentence = _with_marker(sentence, next(iter(texts)))
                    marked += 1
                survivors.append(sentence)
                continue
            if (
                not stands
                and not _ABSTAINS.search(sentence)
                and drop_unsupported
                and sentence_words
            ):
                dropped.append((sentence, "unsupported_by_evidence"))
                continue
            if not has_marker and stands:
                sentence = _with_marker(sentence, best_id)
                marked += 1
            survivors.append(sentence)
        joined = " ".join(survivors)
        if joined:
            kept_lines.append(f"{prefix}{joined}" if prefix else joined)
    text = re.sub(r"\n{3,}", "\n\n", "\n".join(kept_lines)).strip()
    return Attribution(answer=text, dropped=dropped, marked=marked)


__all__ = ["Attribution", "attribute", "content_words", "hebrew_share", "supported"]
