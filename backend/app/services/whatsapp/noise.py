"""What is not a message, and must never be stored as one.

A WhatsApp export contains three kinds of line that are not operational
content: the client's own encryption banner, a tombstone where somebody deleted
a message, and the group's membership notices. They are artefacts of the medium.
Stored as canonical messages they inflate every count, become "evidence" in a
conversation group, and land in the search index as retrievable company text.

This module decides which of those a parsed line is, and the importer drops it
before canonical persistence - not afterwards, because a row that exists is a
row something can already have pointed at.

**Narrow, and deliberately hard to widen.** Three classes, each an anchored
template or an exact normalized string. The rule this module exists to respect
is that *operational routine is not noise*: "מתחילים בפעילות", "הפעילות
הסתיימה", a bridge notice, a NOC roll-call and anything containing the words
left / removed / approved are all real things real people wrote, and every one
of them is evidence. Phase 17.1 has a separate, later classifier for deciding
whether such a message is a *progress update* - see
`big_project.messages.is_routine` - and the two must not be confused. This one
decides whether the message exists at all.

**Membership notices require the parser's own verdict.** A line only qualifies
as a membership notice when the parser read it with the *system* grammar - no
sender before the delimiter. An authored message that happens to say "I left the
bridge" was parsed as authored and can never reach these patterns, which is what
makes a keyword list safe here and unsafe anywhere else.

**Versioned.** `NOISE_VERSION` participates in the import's semantic identity,
so tightening or relaxing a rule means identical bytes can be deliberately
reprocessed under the new policy rather than being skipped as already imported.
"""

from __future__ import annotations

import re
import unicodedata

from app.services.whatsapp.types import ParsedWhatsAppMessage, WhatsAppMessageKind

#: Bumped whenever a rule below changes, so the same export reprocesses under
#: the new policy instead of being recognised as already imported.
NOISE_VERSION = "whatsapp-noise-v1"

#: The exclusion categories, reported per import so the arithmetic is checkable:
#: parsed = retained + filtered (+ malformed, counted separately by the parser).
CATEGORY_DELETED = "deleted_message"
CATEGORY_ENCRYPTION_BANNER = "encryption_banner"
CATEGORY_MEMBERSHIP_NOTICE = "membership_notice"

NOISE_CATEGORIES: tuple[str, ...] = (
    CATEGORY_DELETED,
    CATEGORY_ENCRYPTION_BANNER,
    CATEGORY_MEMBERSHIP_NOTICE,
)

#: The deletion tombstone, as the client writes it. Exact after normalization -
#: not a substring test, because "you deleted this message from the runbook" is
#: somebody talking about a runbook.
#:
#: Both the first-person and third-person forms: WhatsApp writes the first when
#: you deleted it and the second when somebody else did.
_DELETED_EXACT: frozenset[str] = frozenset(
    {
        "you deleted this message",
        "this message was deleted",
        "הודעה זו נמחקה",
        "מחקת הודעה זו",
    }
)

#: The encryption banner's opening clause.
#:
#: **Matching this is not enough to discard a message.** It used to be: the rule
#: was a bare prefix `match`, so an authored message that *began* with the
#: banner - somebody pasting it and then writing
#:
#:     Messages and calls are end-to-end encrypted.
#:     During migration SSO failed; rollback remains blocked.
#:
#: - was classified as noise and silently never stored. A real operational
#: report, gone, because of how it started.
#:
#: The lead is therefore only the first half of the test. See
#: `_encryption_banner_residual`.
_ENCRYPTION_BANNER_LEAD = re.compile(
    r"^(?:messages and calls are end-to-end encrypted"
    r"|ההודעות והשיחות מוצפנות מקצה לקצה)"
    r"[\s.,!;:־–—-]*",
    re.IGNORECASE,
)

#: The clauses the client itself appends after that lead, in the forms it
#: writes them. Anything *else* left over is somebody's own words.
#:
#: Listed rather than matched loosely on purpose: an unrecognised remainder must
#: keep the message, so this list being incomplete is safe - it can only cause a
#: real banner to survive as a visible row, never cause authored text to vanish.
_ENCRYPTION_BANNER_TAILS: tuple[re.Pattern[str], ...] = (
    re.compile(
        r"^only people in this chat can read,?\s*listen to,?\s*or share them[\s.,!;:]*",
        re.IGNORECASE,
    ),
    # The "no one outside" clause, whose wording varies across client versions:
    # the "not even WhatsApp" aside is sometimes absent, and the verb is
    # sometimes "read", sometimes "read or listen to". All of them are the
    # client's own sentence; none is somebody's own words.
    re.compile(
        r"^no one outside of this chat(?:,?\s*not even whatsapp)?,?\s*"
        r"can (?:read or listen to|listen to or read|read|listen to)\s*them[\s.,!;:]*",
        re.IGNORECASE,
    ),
    re.compile(r"^(?:tap|click) to learn more[\s.,!;:]*", re.IGNORECASE),
    re.compile(
        r"^רק אנשים בצ'אט הזה יכולים לקרוא אותן,?\s*להאזין להן\s*(?:או )?לשתף אותן[\s.,!;:]*"
    ),
    re.compile(
        r"^אף אחד מחוץ לצ'אט הזה,?\s*(?:גם לא|אפילו לא)\s*whatsapp,?\s*"
        r"לא יכול לקרוא אותן או להאזין להן[\s.,!;:]*",
        re.IGNORECASE,
    ),
    re.compile(r"^(?:הקש|הקישו|לחץ|לחצו)\s*(?:כאן\s*)?למידע נוסף[\s.,!;:]*"),
)

#: Group membership notices, as whole-line templates.
#:
#: Reached only for a line the parser read with the system grammar, so the
#: English verbs below cannot capture an authored sentence. Each is anchored and
#: each requires the notice's own shape - a subject and the verb - rather than
#: the bare verb.
_MEMBERSHIP_PATTERNS: tuple[re.Pattern[str], ...] = (
    re.compile(r"^.{1,80}? (joined|left) using this group's invite link$", re.IGNORECASE),
    re.compile(r"^.{1,80}? (was )?(added|removed)( by .{1,80})?$", re.IGNORECASE),
    re.compile(r"^.{1,80}? (joined|left)$", re.IGNORECASE),
    re.compile(r"^.{1,80}? added .{1,80}$", re.IGNORECASE),
    re.compile(r"^.{1,80}? removed .{1,80}$", re.IGNORECASE),
    re.compile(
        r"^.{1,80}? changed (the subject|this group's icon|the group description).*$",
        re.IGNORECASE,
    ),
    re.compile(r"^.{1,80}? (הצטרפ|עזב|הוסיף|הסיר|הוסרה?|נוספ).{0,60}$"),
)


def _normalize(text: str) -> str:
    """One spelling of a line, for comparison only.

    NFKC and case folding, whitespace collapsed, and trailing punctuation left
    alone. Deliberately not the Big Project term normaliser: that one answers a
    different question and coupling them would mean a change to phrase matching
    could silently change what is stored.
    """
    folded = unicodedata.normalize("NFKC", text).casefold()
    return " ".join(folded.split())


def _encryption_banner_residual(body: str) -> str | None:
    """What is left of ``body`` after removing the banner the client writes.

    ``None`` means the text does not begin with the banner at all. An empty
    string means the text was *entirely* the banner. Anything else is the part
    the client did not write - somebody's own words, following a banner they
    quoted or pasted.
    """
    lead = _ENCRYPTION_BANNER_LEAD.match(body)
    if lead is None:
        return None

    rest = body[lead.end() :]
    # Strip the client's own continuations, in any order and any number: the
    # English banner has appeared with and without "Tap to learn more", and with
    # two different middle clauses across client versions.
    progressed = True
    while progressed and rest:
        progressed = False
        for tail in _ENCRYPTION_BANNER_TAILS:
            matched = tail.match(rest)
            if matched is not None and matched.end() > 0:
                rest = rest[matched.end() :]
                progressed = True
    return rest.strip()


def _is_encryption_banner(body: str) -> bool:
    """True only when the message is the banner and *nothing else*.

    The rule the previous prefix test got wrong: a message that merely starts
    with the banner is not the banner. If any substantive residue remains after
    the client's own clauses are removed, the message is authored content and is
    kept - the conservative direction, because a surviving banner is one visible
    row somebody can report, while a discarded operational report leaves no
    trace at all.
    """
    residual = _encryption_banner_residual(body)
    return residual == ""


def classify(message: ParsedWhatsAppMessage) -> str | None:
    """Which noise category this parsed line is, or None to keep it.

    None is the answer for anything this module is not certain about, which is
    the safe direction: an artefact that slips through is one visible row a
    person can see and report, and a real message dropped here is gone from the
    history with no symptom at all.
    """
    body = _normalize(message.body or "")
    if not body:
        # An empty body is not noise and not content; the importer's own
        # handling of blank lines decides that, not this module.
        return None

    if body in _DELETED_EXACT:
        return CATEGORY_DELETED

    if _is_encryption_banner(body):
        return CATEGORY_ENCRYPTION_BANNER

    # From here on, only lines the *parser* judged to be system events. An
    # authored message can never reach these, whatever words it contains.
    if message.kind is not WhatsAppMessageKind.SYSTEM:
        return None

    if any(pattern.match(body) for pattern in _MEMBERSHIP_PATTERNS):
        return CATEGORY_MEMBERSHIP_NOTICE

    return None


def is_noise(message: ParsedWhatsAppMessage) -> bool:
    """Whether this line must not be stored as a canonical message."""
    return classify(message) is not None


__all__ = [
    "CATEGORY_DELETED",
    "CATEGORY_ENCRYPTION_BANNER",
    "CATEGORY_MEMBERSHIP_NOTICE",
    "NOISE_CATEGORIES",
    "NOISE_VERSION",
    "classify",
    "is_noise",
]
