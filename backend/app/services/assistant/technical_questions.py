"""Recognise a request for *general* technical knowledge, and say exactly what it is about.

The subject is matched to the names, titles and aliases of the *current* imported
reference documents (see :mod:`app.services.assistant.knowledge_registry`) before any
vector ranking. No fuzzy nearest-neighbour result is allowed to decide which product
the user named. A missing reference remains a missing reference even when a similarly
worded ServiceNow record exists, and a product the library has never heard of is
reported as such, with the closest known names offered as a question and never
substituted.

Two kinds of technical question, answered differently:

``DEFINITION``
    "מה זה Redis?" - nothing but a name. The editor's short answer is exactly right
    and a model adds only the chance to get it wrong.
``EXPLANATION``
    Anything else that is about a known technology or term: "איך Redis מחליט אילו
    מפתחות למחוק?", "מה ההבדל בין RDB ל־AOF?". The question is answered from the
    passages of the matching articles, in the words of the question - the short answer
    is not a universal answer to a deep question.

A question may also ask about *this* company in the same breath ("ואיך אנחנו משתמשים
בו?"). That half is never answered from reference text; ``company_part`` says so and
the service answers it from the catalogue and the operational records.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from enum import StrEnum

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models.knowledge import (
    CloudServiceKnowledge,
    Customer,
    CustomerSystem,
    CustomerSystemService,
)
from app.models.offline_knowledge import KnowledgeDocument
from app.models.servicenow import (
    CHANGE_TABLE,
    INCIDENT_TABLE,
    PROBLEM_TABLE,
    REQUEST_ITEM_TABLE,
    CmdbCiService,
)
from app.services.assistant import entities, rendering
from app.services.assistant.domain import ENTITY_SINGULARS
from app.services.assistant.evidence import EXACT_RECORD, RecordEvidence
from app.services.assistant.knowledge_registry import (
    GENERIC_TERMS,
    KnowledgeRegistry,
    Mention,
    unknown_names,
)
from app.services.assistant.plans import (
    PlanFilters,
    StructuredOperation,
    StructuredRequest,
    TimeRange,
)
from app.services.assistant.structured_queries import StructuredFact, default_axis, execute
from app.services.search.knowledge_builders import OPERATIONAL_STATUS_LABELS
from app.services.textnorm import name_key, normalize_question, without_leading_conjunction


class Kind(StrEnum):
    DEFINITION = "definition"
    EXPLANATION = "explanation"


_DEFINITION = re.compile(
    r"^\s*(?:מה\s+(?:זה|זאת|הם|הן|הוא|היא)|מהו|מהי|מהם|מהן|"
    r"הסבר(?:\s+לי)?(?:\s+(?:על|את))?|תסביר(?:ו)?(?:\s+לי)?(?:\s+(?:על|את))?|"
    r"ספר(?:\s+לי)?\s+על|תן\s+לי\s+(?:הסבר|סקירה)\s+(?:על|של)|"
    r"מה\s+אפשר\s+לדעת\s+על|"
    r"what\s+(?:is|are)|what's|explain(?:\s+to\s+me)?|tell\s+me\s+about|define)\s+"
    r"(?P<rest>.+?)\s*[?.!]*\s*$",
    re.IGNORECASE,
)
_TRAILING_DEFINITION = re.compile(r"^\s*(?P<rest>.+?)\s*[-:]?\s*מה\s+זה\s*\?*\s*$")
_WHAT_DOES = re.compile(
    r"^\s*מה\s+(?P<rest>.+?)\s+(?:עושה|עושים|עושות|מבצע|מבצעת|מתפקד)\b", re.IGNORECASE
)
_SUBJECT_PREFIX = re.compile(r"^(?:(?:ה)?שירות|service|technology|טכנולוגיית?)\s+", re.IGNORECASE)
_SERVICE_MARKER = re.compile(r"^(?:(?:ה)?שירות|service)\s+", re.IGNORECASE)
_COMBINED = re.compile(
    r"\s*(?:,\s*)?(?:ו(?:איך|מי|מה|אילו|איזה|איזו|כמה|מתי|למה|כיצד|האם|באילו|באיזה)|"
    r"and\s+(?:how|whether|who|which|what))\b",
    re.IGNORECASE,
)
_COMPANY = re.compile(
    r"(?:אצלנו|שלנו|בארגון|בחברה|בענן\s+שלנו|בקטלוג|אנחנו|"
    r"מי\s+(?:הצוות\s+)?ה?אחראי|מי\s+הצוות\s+ש?(?:מנהל|מנהלת|מתפעל|מתפעלת|מחזיק|מחזיקה)|"
    r"אחראי\s+על|מערכות\s+שלנו|our\s+company|our\s+cloud|"
    r"our\s+service|in\s+our\s+catalog|do\s+we\s+use)",
    re.IGNORECASE,
)
_PRONOUNS = frozenset({"בו", "בה", "אותו", "אותה", "it", "עליו", "עליה"})
_COMPANY_FOLLOWUP = re.compile(
    r"(?:\b(?:שלו|שלה|בו|בה|עליו|עליה|אותו|אותה|its|it)\b)"
    r".*(?:צוות|אחראי|אצלנו|שלנו|בארגון|משתמשים|team|owner|our|use)"
    r"|(?:צוות|אחראי|אצלנו|שלנו|בארגון|משתמשים|team|owner|our|use)"
    r".*(?:\b(?:שלו|שלה|בו|בה|עליו|עליה|אותו|אותה|its|it)\b)",
    re.IGNORECASE,
)

#: Questions about who is responsible for, or how this company uses, one named thing.
#: Answered from the catalogue, never from a reference article.
_OWNER = r"(?:ה?אחראי|ה?אחראית|מטפל|מטפלת|מנהל|מנהלת|מתפעל|מתפעלת|בבעלות|הבעלים\s+של)"
_DIRECT_COMPANY = (
    re.compile(
        rf"^\s*(?:מי|מה|איזה|איזו)\s+(?:ה?צוות\s+)?{_OWNER}\s+(?:על|ב|של)\s*-?\s*(?:ה?שירות\s+)?(.+?)\s*[?.!]*$",
        re.IGNORECASE,
    ),
    re.compile(r"^\s*של\s+איזה\s+צוות\s+(?:ה?שירות\s+)?(.+?)\s*[?.!]*$", re.IGNORECASE),
    re.compile(
        rf"^\s*(?:איזה|איזו)\s+צוות\s+{_OWNER}\s+(?:על\s+)?(?:ה?שירות\s+)?(.+?)\s*[?.!]*$",
        re.IGNORECASE,
    ),
    re.compile(r"^\s*מי\s+הבעלים\s+של\s+(?:ה?שירות\s+)?(.+?)\s*[?.!]*$", re.IGNORECASE),
    re.compile(r"^\s*האם\s+יש\s+(?:לנו|אצלנו)\s+(?:ה?שירות\s+)?(.+?)\s*[?.!]*$", re.IGNORECASE),
    re.compile(r"^\s*איך\s+(.+?)\s+מוגדר\s+בענן\s+שלנו\s*[?.!]*$", re.IGNORECASE),
    re.compile(
        r"^\s*איך\s+אנחנו\s+(?:משתמשים|עושים\s+שימוש)\s+ב\s*-?\s*(.+?)\s*[?.!]*$", re.IGNORECASE
    ),
    re.compile(r"^\s*אילו\s+מערכות\s+שלנו\s+משתמשות\s+ב\s*-?\s*(.+?)\s*[?.!]*$", re.IGNORECASE),
)

#: Words that mark a question as asking for understanding rather than for records, even
#: when it mentions a dataset ("אילו שלבים צריכה לכלול פעילות מתוכננת טובה?").
_CONCEPT_CUES = re.compile(
    r"(?:הבדל|שונה|שונים|מושג|משמעות|הסבר|תסביר|עקרונות|שלבים|צריכה?\s+לכלול|מומלץ|כדאי|"
    r"best\s+practice|difference|איך\s+(?:עובד|פועל|בנוי|מבצעים|מבצע|מחליט|עושים|בודקים|מטפלים)|"
    r"למה\s+(?:צריך|חשוב|משתמשים)|מתי\s+כדאי|מה\s+(?:תפקיד|הסיכון|היתרון|החסרון)|"
    r"איך\s+(?:עובדת|פועלת|מבצעת|מחליטה)|מה\s+המשמעות|what\s+is\s+the\s+difference)",
    re.IGNORECASE,
)


@dataclass(frozen=True)
class TechnicalQuestion:
    """What a technical question is about, decided from names and not from similarity."""

    subject: str
    keys: tuple[str, ...]
    kind: Kind = Kind.EXPLANATION
    company_part: bool = False
    #: Every technology the question named, in the order it named them.
    technologies: tuple[str, ...] = ()
    #: Product-looking names the library knows nothing about.
    unknown: tuple[str, ...] = ()
    #: The known names closest to an unknown one, to be offered as a question.
    suggestions: tuple[str, ...] = ()
    #: Names that more than one technology claims.
    ambiguous: tuple[str, ...] = ()
    #: The question with the company clause cut off: what the reference text is asked.
    focus: str = ""
    #: The clause that asks about this company, when the question carried one.
    company_clause: str = ""
    #: A clause that asks for operational records ("ואילו פעילויות היו עבורו...").
    operational_clause: str = ""
    #: The document a bare definition is answered from.
    primary_key: str = ""
    #: The question named the company's *service* ("מהו שירות Redis?").
    service_framed: bool = False
    #: A conceptual question that names no technology the library knows. It is answered by
    #: meaning, from the general-knowledge articles only, and by nothing the library lacks.
    open_concept: bool = False


@dataclass(frozen=True)
class CompanyEvidence:
    text: str
    sources: tuple[RecordEvidence, ...] = ()
    facts: tuple = field(default_factory=tuple)


def is_company_followup(question: str) -> bool:
    """A pronoun-bound company question, never an operational population query."""
    return bool(_COMPANY_FOLLOWUP.search(question))


#: What the patterns above cut out of a pronoun: "מי אחראי עליה?" has no subject, but the pattern
#: read "על" and took the rest ("יה") for one. A pronoun refers to what the conversation was about
#: (a record, a service); it names nothing of its own.
_PRONOUNS = frozenset(
    {
        "יה", "יו", "יהם", "יהן", "ו", "ה", "הם", "הן", "עליה", "עליו", "עליהם", "עליהן",
        "שלה", "שלו", "שלהם", "שלהן", "בה", "בו", "בהם", "בהן", "אותה", "אותו", "אותם", "אותן",
        "היא", "הוא", "זה", "זו", "זאת",
    }
)  # fmt: skip


def direct_company_subject(question: str) -> str:
    """Recognise explicit identity/deployment questions, never an event count."""
    cleaned = normalize_question(question)
    for pattern in _DIRECT_COMPANY:
        match = pattern.match(cleaned)
        if match is not None:
            # "מי הצוות האחראי על שירות Redis ומה הבעיות בו?" asks two things; the first
            # one's subject is "Redis", not everything up to the question mark.
            subject, _ = _cut(match.group(1), _COMBINED)
            subject = subject.strip(" \t\"'׳״-,")
            return "" if subject in _PRONOUNS else subject
    return ""


def operational_clause_of(question: str) -> str:
    """The second question of a company question, when it asks for records.

    "מי הצוות האחראי על Kafka ומה הבעיות בו?" asks two things. The owner comes from the
    catalogue; the problems are records, answered by PostgreSQL - and left out, they were
    dropped without a word. "מה ה<records>" is a request to list them, and is rewritten as
    one for the planner (working text only; the reader never sees it).
    """
    _, tail = _cut(normalize_question(question), _COMBINED)
    if not tail or not _asks_for_dataset(tail):
        return ""
    return re.sub(r"^\s*(ו?)מה\s+ה", r"\1אילו ", tail.strip(" ,"))


def has_concept_cue(question: str) -> bool:
    return bool(_CONCEPT_CUES.search(question))


def curated_short_answer(session: Session, canonical_key: str) -> str:
    """Optional editor-approved answer inside a *current imported* article.

    Its caller has already proven that the article's representation is current
    in the active search generation. A short source-authored answer avoids
    improvisation by a weak model for a simple definition, while leaving the
    evidence and citation path unchanged.
    """
    body = session.scalar(
        select(KnowledgeDocument.body).where(
            KnowledgeDocument.canonical_key == canonical_key,
            KnowledgeDocument.is_current.is_(True),
        )
    )
    if not body:
        return ""
    match = re.search(r"(?ms)^## תשובה קצרה בעברית[ \t]*\n(.*?)(?=^## |\Z)", body)
    if match is None:
        return ""
    # The editor-approved answer is exactly its first paragraph. The rest of
    # the article may go deep before the next heading.
    paragraph = match.group(1).strip().split("\n\n", maxsplit=1)[0]
    return " ".join(paragraph.split())[:1200]


def _cut(text: str, pattern: re.Pattern[str]) -> tuple[str, str]:
    """``(before, from the match on)``: the question split at its first match."""
    match = pattern.search(text)
    if match is None:
        return text, ""
    return text[: match.start()], text[match.start() :]


def _subject_slot(question: str) -> tuple[str, str]:
    """``(rest, frame)``: the words after a definition frame, and which frame it was."""
    for pattern, frame in (
        (_DEFINITION, "definition"),
        (_TRAILING_DEFINITION, "definition"),
        (_WHAT_DOES, "definition"),
    ):
        match = pattern.match(question)
        if match is not None:
            return match.group("rest").strip(), frame
    return "", ""


_CONNECTORS = frozenset(
    {"ב", "ל", "מ", "של", "את", "על", "עם", "ו", "או", "ה", "בתוך", "מול", "לעומת", "לבין", "בין"}
)


def _opens_with_a_known_name(registry: KnowledgeRegistry, text: str) -> bool:
    """Whether the first words of ``text`` are, together, a name the library holds."""
    return any(mention.start == 0 for mention in registry.mentions(text))


def _residual(text: str, mentions: list[Mention]) -> list[str]:
    """Words of ``text`` that no mention and no connector accounts for."""
    covered = [(m.start, m.end) for m in mentions]
    left = []
    for match in re.finditer(r"[0-9A-Za-zא-ת]+", text):
        if any(start <= match.start() and match.end() <= end for start, end in covered):
            continue
        word = match.group(0)
        if word in _CONNECTORS or word.casefold() in {"the", "of", "in", "a", "an"}:
            continue
        left.append(word)
    return left


def classify(
    session: Session,
    question: str,
    *,
    inherited_subject: str = "",
    operational: bool = False,
    registry: KnowledgeRegistry | None = None,
    allow_open: bool = False,
) -> TechnicalQuestion | None:
    """Identify an explanation and its exact current reference documents.

    ``operational`` is the planner's verdict that the question asks for records
    (counts, lists, a time window, a named record). Such a question is not a technical
    one unless it opens with a definition frame ("מה זה SSO ואילו פעילויות...").

    ``allow_open`` lets a question that opens like an explanation but names nothing the
    library holds be answered from the library by meaning (see ``open_concept``). The caller
    withholds it for a follow-up, whose subject is not in its own words.

    No document is a valid result: the caller can distinguish an unsupported subject
    from an unavailable index instead of searching another product.
    """
    text = without_leading_conjunction(normalize_question(question))
    registry = registry or KnowledgeRegistry.load(session)

    general, company_tail = _cut(text, _COMBINED)
    if company_tail and not (_COMPANY.search(company_tail) or _asks_for_dataset(company_tail)):
        # "כמה hash slots יש ב-Redis Cluster ולמה זה חשוב?" - the second clause is another
        # question about the technology, not a question about this company.
        general, company_tail = text, ""
    general, company_inline = _cut(general, _COMPANY)
    company_clause = (company_inline + company_tail).strip()
    company_part = bool(company_clause)

    rest, frame = _subject_slot(general)
    inherited = inherited_subject.strip()

    # A pronoun follow-up to an established technology: "למה משתמשים בו?".
    if re.match(r"^\s*למה\s+משתמשים\s+בו\b", text) and inherited:
        entry = registry.resolve(inherited)
        if entry is not None:
            return TechnicalQuestion(
                subject=entry.technology,
                keys=entry.keys,
                kind=Kind.EXPLANATION,
                technologies=(entry.technology,),
                focus=f"למה משתמשים ב-{entry.technology}?",
                primary_key=_primary_key(registry, entry),
            )

    if operational and not frame:
        return None

    if frame and rest:
        asked = _cut(rest, _COMBINED)[0]
        service_framed = bool(_SERVICE_MARKER.match(rest))
        if service_framed and _opens_with_a_known_name(registry, asked):
            # "מה זה Service ב-Kubernetes?" and "מה זה Service Mesh?": the word that usually says
            # "the company's service" is the first word of a name the library knows - the object
            # of one technology, or a technology of its own - and nothing about the catalogue.
            service_framed = False
            subject_text = asked.strip(" \t\r\n?!.,:;\"'׳״-–")
        else:
            subject_text = _SUBJECT_PREFIX.sub("", asked).strip(" \t\r\n?!.,:;\"'׳״-–")
        if name_key(subject_text) in {name_key(word) for word in _PRONOUNS} and inherited:
            subject_text = inherited
        if not subject_text or len(subject_text) > 128:
            return None
        mentions = registry.mentions(subject_text)
        residual = _residual(subject_text, mentions)
        glossary = None if mentions else registry.definition_entry(subject_text)
        if glossary is not None:
            # "מה זה פעילות?": a word of the product's own vocabulary, defined by the
            # glossary and by nothing else. It is a name only here, as the whole subject.
            return TechnicalQuestion(
                subject=glossary.technology,
                keys=(glossary.key,),
                kind=Kind.DEFINITION,
                technologies=(glossary.technology,),
                focus=general.strip(" ?!.") + "?",
                primary_key=glossary.key,
            )
        if mentions and operational and residual:
            # "ספר לי על טיקטים בשירות Redis" opens like a definition and names a product,
            # but what it asks for is the company's records about it.
            return None
        if mentions:
            return _from_mentions(
                registry,
                mentions,
                focus=general.strip(" ?!.") + "?",
                kind=Kind.DEFINITION if not residual else Kind.EXPLANATION,
                company_part=company_part or service_framed,
                company_clause=company_clause,
                service_framed=service_framed,
            )
        if operational:
            # "what is the average duration?" opens with a definition frame, but what
            # follows is a measure of the company's records and not a product the library
            # could hold or lack. It is a question for PostgreSQL, not an unknown name.
            return None
        if (
            _only_generic_terms(subject_text)
            or _is_a_parameter(subject_text)
            or _is_a_hebrew_concept(subject_text)
            # A plain lower-case word ("jitter") is a term; a product is written as a name. A
            # typo of a known name still gets its suggestion.
            or (
                not unknown_names(subject_text, registry) and not registry.near_misses(subject_text)
            )
        ):
            # "מה זה snapshot?" names an everyday technical word, "מה זה max_connections?" a
            # setting and "מה זה אידמפוטנטיות?" a concept; none is a product. Saying the library
            # has no verified document about a *product* called snapshot would be a claim about
            # something nobody named. What the library says about the word is still worth
            # finding, by meaning - and said to be that, or said not to exist.
            if allow_open and not company_part:
                return _open_question(general)
            return None
        # Nothing in the library has this name. Offer the near ones; substitute none.
        return TechnicalQuestion(
            subject=subject_text,
            keys=(),
            kind=Kind.DEFINITION,
            company_part=company_part or service_framed,
            unknown=(subject_text,),
            suggestions=tuple(registry.near_misses(subject_text)),
            company_clause=company_clause,
            service_framed=service_framed,
        )

    # No definition frame: the question is technical when it names something the
    # library holds and is not asking for records.
    mentions = registry.mentions(general)
    if mentions and not operational:
        unknown = tuple(unknown_names(general, registry))
        return _from_mentions(
            registry,
            mentions,
            focus=general.strip(),
            kind=Kind.EXPLANATION,
            company_part=company_part,
            company_clause=company_clause,
            unknown=unknown,
        )
    if mentions and operational and has_concept_cue(general) and not _asks_for_records(general):
        return _from_mentions(
            registry,
            mentions,
            focus=general.strip(),
            kind=Kind.EXPLANATION,
            company_part=company_part,
            company_clause=company_clause,
        )
    if not mentions and not operational and has_concept_cue(general):
        unknown = unknown_names(general, registry)
        if unknown:
            return TechnicalQuestion(
                subject=unknown[0],
                keys=(),
                kind=Kind.EXPLANATION,
                company_part=company_part,
                unknown=tuple(unknown),
                suggestions=tuple(registry.near_misses(unknown[0])),
                company_clause=company_clause,
            )
    if (
        allow_open
        and not mentions
        and not operational
        and not company_part
        and _EXPLANATORY_FRAME.match(general)
        and not _RECORD_NOUNS.search(general)
        and not _asks_for_records(general)
    ):
        # A product-looking name the library has never heard of is the unknown-subject answer
        # above, whatever the question around it: "למה Zorblax איטי?" is not answered with
        # the nearest article about something that is fast.
        unknown = unknown_names(general, registry)
        if unknown:
            return TechnicalQuestion(
                subject=unknown[0],
                keys=(),
                kind=Kind.EXPLANATION,
                unknown=tuple(unknown),
                suggestions=tuple(registry.near_misses(unknown[0])),
            )
        return _open_question(general)
    return None


#: The nouns that mean one of the company's record types. "הבעיה" and "בקשה" are left out on
#: purpose: in running technical Hebrew they are the problem and the HTTP request far more often
#: than a ServiceNow record, and a question that really asks about records has a count, a
#: listing, a period or a name in it, which the planner has already seen.
_RECORD_NOUNS = re.compile(r"(?:פעילות|פעילויות|טיקט|טיקטים|תקלה|תקלות|incidents?)", re.IGNORECASE)

#: How a question opens when it asks for understanding: why, how, what is the difference,
#: when is it worth it. Without one of these a sentence with no known name in it is not
#: recognised as a question for the library at all.
_EXPLANATORY_FRAME = re.compile(
    r"^\s*(?:ו)?(?:למה|מדוע|איך|כיצד|"
    r"מה\s+(?:ההבדל|היתרון|היתרונות|החסרון|החסרונות|הסיבה|הסיבות|הסיכון|הסיכונים)|"
    r"מתי\s+(?:כדאי|צריך|עדיף|נכון)|האם\s+(?:כדאי|צריך|עדיף)|"
    r"why|how|what\s+is\s+the\s+difference|when\s+should)(?![א-תA-Za-z])",
    re.IGNORECASE,
)


def _open_question(general: str) -> TechnicalQuestion:
    """A conceptual question for the library, that names no technology the library holds."""
    return TechnicalQuestion(
        subject="",
        keys=(),
        kind=Kind.EXPLANATION,
        focus=general.strip(),
        open_concept=True,
    )


def _clip(text: str, limit: int) -> str:
    """``text`` cut at a word boundary, without a closing full stop (a citation follows it)."""
    text = " ".join(text.split())
    if len(text) > limit:
        text = text[:limit].rsplit(" ", 1)[0] + " …"
    return text.rstrip(". ")


def _only_generic_terms(text: str) -> bool:
    """Whether ``text`` is made of everyday technical words and no name of anything."""
    words = re.findall(r"[A-Za-z0-9]+|[א-ת]+", text)
    return bool(words) and all(word.casefold() in GENERIC_TERMS for word in words)


#: A setting is spelled with an underscore or a dot inside one lower-case word: max_connections,
#: innodb_buffer_pool_size, vm.swappiness. A product is a name, and is capitalised or camel-cased.
_PARAMETER = re.compile(r"^[a-z][a-z0-9]*(?:[_.][a-z0-9]+)+$")


def _is_a_parameter(text: str) -> bool:
    words = re.findall(r"[A-Za-z0-9_.\-]+", text)
    return len(words) == 1 and bool(_PARAMETER.match(words[0]))


def _is_a_hebrew_concept(text: str) -> bool:
    """A subject written only in Hebrew letters: a concept, or a product spelled phonetically.

    The library knows the products it holds by name and by the spellings its authors listed. A
    Hebrew word it does not list is more likely a concept an article explains in passing
    ("אידמפוטנטיות") than a product, and "no verified document about a product called that" would
    be false of the sentences that explain it. If nothing in the library says anything about
    the word, the open route answers that.
    """
    return bool(re.search(r"[א-ת]", text)) and not re.search(r"[A-Za-z0-9]", text)


_DATASET_WORDS = re.compile(
    r"(?:פעילות|פעילויות|טיקט|טיקטים|תקל[הות]|בעיה|בעיות|בקש[הות]|incidents?|changes?|problems?)",
    re.IGNORECASE,
)


def _asks_for_dataset(clause: str) -> bool:
    """Whether a clause asks about the company's records (activities, tickets...)."""
    return bool(clause) and bool(_DATASET_WORDS.search(clause))


_RECORD_WORDS = re.compile(
    r"(?:כמה|\d+\s*(?:ה?ימים|ה?שבועות|ה?חודשים)|בספטמבר|באוקטובר|השבוע|החודש|אתמול)"
)


def _asks_for_records(text: str) -> bool:
    return bool(_RECORD_WORDS.search(text))


def _primary_key(registry: KnowledgeRegistry, mention: Mention) -> str:
    """The one document a bare definition of this mention is answered from."""
    if mention.names_technology:
        overview = registry.overview_of(mention.technology)
        if overview is not None:
            return overview.key
    return mention.keys[0] if len(mention.keys) == 1 else ""


def _from_mentions(
    registry: KnowledgeRegistry,
    mentions: list[Mention],
    *,
    focus: str,
    kind: Kind,
    company_part: bool,
    company_clause: str,
    service_framed: bool = False,
    unknown: tuple[str, ...] = (),
) -> TechnicalQuestion:
    technologies = tuple(dict.fromkeys(m.technology for m in mentions))
    terms = [m for m in mentions if not m.names_technology]
    technology_mentions = [m for m in mentions if m.names_technology]
    if terms:
        # "מה זה VACUUM?" asks about one term of PostgreSQL, not about PostgreSQL. The
        # editor's short answer defines the technology and would answer the wrong
        # question with a perfect citation, so a term is explained from the passages that
        # are about it.
        kind = Kind.EXPLANATION

    # A term is the home of one article ("RDB" is the persistence article); a technology
    # is the family of its articles. A question that names both ("TTL ב-Redis") may be
    # answered by either home, so both are candidates and the passage ranking inside
    # that small set decides which one speaks.
    keys: list[str] = []
    for mention in terms:
        keys.extend(mention.keys)
    for mention in technology_mentions:
        keys.extend(mention.keys)
    keys = list(dict.fromkeys(keys))
    if terms and len(technologies) >= 2:
        # Terms of different technologies set side by side: the article that compares them
        # is the topic's overview, and neither term names it.
        keys.extend(registry.related_overviews(tuple(keys)))
        keys = list(dict.fromkeys(keys))

    primary = mentions[0]
    single_subject = len(technologies) == 1
    primary_key = ""
    if single_subject and kind is Kind.DEFINITION:
        primary_key = (
            terms[0].keys[0]
            if terms and len(terms[0].keys) == 1
            else _primary_key(registry, technology_mentions[0] if technology_mentions else primary)
        )
    ambiguous = tuple(dict.fromkeys(name for m in mentions for name in m.ambiguous_with))
    return TechnicalQuestion(
        subject=primary.technology,
        keys=tuple(keys),
        kind=kind,
        company_part=company_part,
        technologies=technologies,
        unknown=unknown,
        ambiguous=ambiguous,
        focus=focus,
        company_clause=company_clause,
        operational_clause=company_clause if _asks_for_dataset(company_clause) else "",
        primary_key=primary_key,
        service_framed=service_framed,
    )


#: How far back the operational footprint of a service looks.
FOOTPRINT_DAYS = 90

_LAST_ITEM_FIELDS = ("number", "short_description")


def _plural(table: str, count: int) -> str:
    noun = rendering.TABLE_NOUNS.get(table, table)
    singular = ENTITY_SINGULARS.get(table, noun)
    if count == 0:
        return f"אין {noun}"
    if count == 1:
        return f"{singular} אחת" if table in rendering._FEMININE else f"{singular} אחד"
    return f"{count} {noun}"


def _latest(fact: StructuredFact, timezone: str) -> str:
    rows = list(fact.representative)
    if not rows:
        return ""
    row = rows[0]
    number, title = (row.get(field) or "" for field in _LAST_ITEM_FIELDS)
    state = rendering.state_label(fact.table, row.get("state"))
    when = rendering.format_day(
        row.get("actual_start") or row.get("planned_start") or row.get("opened_at"), timezone
    )
    details = ", ".join(part for part in (state, when) if part)
    return f" (האחרונה: {number} - {title}{f', {details}' if details else ''})".replace(
        "האחרונה:", "האחרונה:" if fact.table in rendering._FEMININE else "האחרון:"
    )


def _catalog_text(row: CmdbCiService) -> str:
    """The catalogue row as the lines a source card shows, only the fields it holds."""
    status = OPERATIONAL_STATUS_LABELS.get(row.operational_status)
    fields = [
        ("Service", row.name),
        ("Service number", row.number),
        ("Owning team", row.assignment_group),
        ("Operational status", status),
        ("Description", row.short_description),
    ]
    return " | ".join(f"{label}: {value}" for label, value in fields if value)


def _items(fact: StructuredFact, timezone: str, limit: int) -> str:
    """The first ``limit`` records of a listing, one after another, as a reader names them."""
    pieces = []
    for row in list(fact.representative)[:limit]:
        number, title = (row.get(field) or "" for field in _LAST_ITEM_FIELDS)
        state = rendering.state_label(fact.table, row.get("state"))
        when = rendering.format_day(
            row.get("actual_start") or row.get("planned_start") or row.get("opened_at"), timezone
        )
        details = ", ".join(part for part in (state, when) if part)
        pieces.append(f"{number} {title}" + (f" ({details})" if details else ""))
    return "; ".join(pieces)


def _footprint(
    session: Session,
    row: CmdbCiService,
    *,
    fact_start: int,
    now: datetime,
    timezone: str,
    window: TimeRange | None = None,
    detailed: bool = False,
) -> tuple[tuple[StructuredFact, ...], str]:
    """What was *done around* a service, counted by PostgreSQL, in one sentence.

    Not an answer to "how is it configured here" - nothing in the records says - but the
    nearest honest answer to "how is it used here": which activities touched it, which
    faults it has, which tickets were opened on it, and which requests mention it. Every
    figure is a structured fact with its own citation.
    """
    filters = PlanFilters(services=(row.name, row.sys_id))
    facts: list[StructuredFact] = []

    def span(table: str) -> TimeRange:
        # The window the question asked for, read by each dataset's own clock; the last
        # ninety days when it asked for none.
        if window is not None:
            return TimeRange(
                start=window.start, end=window.end, axis=default_axis(table), label=window.label
            )
        return TimeRange(
            start=now - timedelta(days=FOOTPRINT_DAYS),
            end=now,
            axis=default_axis(table),
            label=f"{FOOTPRINT_DAYS} הימים האחרונים",
        )

    for offset, table in enumerate((CHANGE_TABLE, PROBLEM_TABLE, INCIDENT_TABLE)):
        facts.append(
            execute(
                session,
                StructuredRequest(StructuredOperation.LIST_RECORDS, table, limit=3),
                filters=filters,
                time_range=span(table),
                evidence_id=f"Q{fact_start + offset}",
            )
        )
    mention = PlanFilters(text_terms=(row.name,))
    facts.append(
        execute(
            session,
            StructuredRequest(StructuredOperation.LIST_RECORDS, REQUEST_ITEM_TABLE, limit=3),
            filters=mention,
            time_range=span(REQUEST_ITEM_TABLE),
            evidence_id=f"Q{fact_start + 3}",
        )
    )
    pieces = []
    for fact in facts:
        total = fact.contributing_count
        piece = f"{_plural(fact.table, total)} [{fact.evidence_id}]"
        if fact.table == REQUEST_ITEM_TABLE:
            piece = (
                f"{_plural(fact.table, total)} שמזכירות את {row.name} בכותרת או בתיאור "
                f"[{fact.evidence_id}]"
                if total
                else f"אין בקשות שמזכירות את {row.name} בכותרת או בתיאור [{fact.evidence_id}]"
            )
            if total == 1:
                piece = piece.replace("שמזכירות", "שמזכירה")
        if total and detailed:
            piece += f": {_items(fact, timezone, 3)}"
        elif total and fact.table != REQUEST_ITEM_TABLE:
            piece += _latest(fact, timezone)
        pieces.append(piece)
    when = f"בטווח {window.label}" if window is not None else f"ב־{FOOTPRINT_DAYS} הימים האחרונים"
    text = (
        f"בפעילות התפעולית {when} סביב השירות: "
        + "; ".join(pieces)
        + ". הרשומות האלה מראות מה נעשה סביב השירות; הן אינן מתעדות את אופן ההטמעה או התצורה שלו."
    )
    return tuple(facts), text


def company_evidence(
    session: Session,
    subject: str,
    *,
    start: int = 2,
    question: str = "",
    fact_start: int = 1,
    now: datetime | None = None,
    timezone: str = rendering.DEFAULT_DISPLAY_TIMEZONE,
    footprint: bool = True,
    window: TimeRange | None = None,
    detailed: bool = False,
) -> CompanyEvidence:
    """Company facts come only from the catalogue, the authored profile and the records."""
    resolution = entities.exact_service(session, subject)
    if not resolution.resolved:
        resolution = entities.resolve_service(session, subject)
    if not resolution.resolved:
        return CompanyEvidence(
            f"בקטלוג השירותים של CloudVision לא נמצא שירות בשם {subject.strip()}; "
            "לכן אין בידי עובדה ארגונית מאומתת על שימוש בו."
        )
    ids = [value for value in resolution.identities if len(value) == 32]
    rows = (
        session.execute(select(CmdbCiService).where(CmdbCiService.sys_id.in_(ids))).scalars().all()
    )
    if len(rows) != 1:
        return CompanyEvidence("לא ניתן לאמת זהות שירות ארגוני יחידה בקטלוג המקומי.")
    row = rows[0]
    catalog = RecordEvidence(
        evidence_id=f"S{start}",
        evidence_type=EXACT_RECORD,
        source_kind="servicenow",
        source_table="cmdb_ci_service",
        source_identity=row.sys_id,
        source_reference=row.number or row.name,
        title=row.name,
        metadata={"knowledge_scope": "company", "service_name": row.name},
        excerpts=[_catalog_text(row)],
    )
    name = row.name or subject
    cite = f"[{catalog.evidence_id}]"
    # First sentence of every answer about a service (the owner, 2026-11-09): who answers for it.
    team = (row.assignment_group or "").strip()
    opener = (
        f"הצוות {team} אחראי על שירות ה{name} {cite}."
        if team
        else f"לא נמצא צוות אחראי מאומת לשירות ה{name} {cite}."
    )
    # The second is one short sentence about what the service is.
    blurb = _clip(row.short_description, 160) if row.short_description else ""
    parts = [opener]
    if blurb:
        parts.append(f"{blurb} {cite}.")
    explains = bool(
        re.search(r"(?:מה\s+זה|מהו|מהי|הסבר|תסביר|להסביר|explain|what\s+is)", question, re.I)
    )
    # A question about how the service is used or configured wants more than the two sentences.
    more = explains or bool(
        re.search(r"(?:משתמש|שימוש|מוגדר|תצורה|configur|usage|use)", question, re.I)
    )
    asks_team = bool(re.search(r"(?:צוות|אחראי|team|owner)", question, re.I))
    if (asks_team or re.search(r"(?:האם\s+יש|קטלוג|catalog)", question, re.I)) and not explains:
        return CompanyEvidence(" ".join(parts), (catalog,))
    if re.search(r"(?:אילו\s+מערכות|which\s+systems)", question, re.I):
        links = session.execute(
            select(CustomerSystem.name, Customer.customer_key, CustomerSystemService.id)
            .join(CustomerSystemService, CustomerSystemService.system_id == CustomerSystem.id)
            .join(Customer, Customer.id == CustomerSystem.customer_id)
            .where(CustomerSystemService.service_id == row.sys_id)
            .order_by(Customer.customer_key, CustomerSystem.name, CustomerSystemService.id)
            .limit(11)
        ).all()
        if not links:
            parts.append("לא נמצאו קשרי מערכת-שירות מאומתים למוצר זה בנתונים המקומיים.")
            return CompanyEvidence(" ".join(parts), (catalog,))
        sources = [catalog]
        for system_name, customer_key, link_id in links[:10]:
            source = RecordEvidence(
                evidence_id=f"S{start + len(sources)}",
                evidence_type=EXACT_RECORD,
                source_kind="company_knowledge",
                source_table="customer_system_services",
                source_identity=str(link_id),
                source_reference=system_name,
                title=system_name,
                metadata={"knowledge_scope": "company", "customer_key": customer_key},
            )
            sources.append(source)
            parts.append(f"{system_name} ({customer_key}) [{source.evidence_id}].")
        if len(links) > 10:
            parts.append("קיימים קשרים נוספים; הרשימה קוצרה לעשר מערכות.")
        return CompanyEvidence(" ".join(parts), tuple(sources))
    if not (more or detailed or window is not None):
        return CompanyEvidence(" ".join(parts), (catalog,))
    if row.number:
        parts.append(f"מספר השירות בקטלוג: {row.number} {cite}.")
    profile = session.execute(
        select(CloudServiceKnowledge).where(CloudServiceKnowledge.service_id == row.sys_id)
    ).scalar_one_or_none()
    asks_config = bool(re.search(r"(?:מוגדר|תצורה|configured|configuration)", question, re.I))
    usage = (
        (
            (profile.architecture_notes or profile.internal_description or "")
            if asks_config
            else (profile.customer_usage or profile.internal_description or "")
        ).strip()
        if profile
        else ""
    )
    sources = [catalog]
    if usage:
        company = RecordEvidence(
            evidence_id=f"S{start + 1}",
            evidence_type=EXACT_RECORD,
            source_kind="company_knowledge",
            source_table="cloud_service_knowledge",
            source_identity=str(profile.id),
            source_reference=name,
            title=name,
            metadata={"knowledge_scope": "company", "source_note": profile.source_note or ""},
            excerpts=[usage],
        )
        sources.append(company)
        parts.append(f"הפרופיל הארגוני מתאר: {_clip(usage, 500)} [{company.evidence_id}].")
    else:
        parts.append("לא נמצא פרופיל ארגוני מאומת שמתאר את אופן השימוש או התצורה כאן.")
    facts: tuple[StructuredFact, ...] = ()
    if footprint:
        facts, footprint_text = _footprint(
            session,
            row,
            fact_start=fact_start,
            now=now or datetime.now(UTC),
            timezone=timezone,
            window=window,
            detailed=detailed,
        )
        parts.append(footprint_text)
    return CompanyEvidence(" ".join(parts), tuple(sources), facts)


__all__ = [
    "CompanyEvidence",
    "Kind",
    "TechnicalQuestion",
    "classify",
    "company_evidence",
    "curated_short_answer",
    "direct_company_subject",
    "has_concept_cue",
    "is_company_followup",
]
