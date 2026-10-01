"""The WhatsApp half of the Big Project page: direct source messages.

What this returns is **the messages themselves**, one row per canonical message
that names the project. Not a digest, not a group summary, not a timeline of
synthesised events.

Phase 17 built the group-event model: conversation groups became "progress
events" with a generated excerpt, a headline and a drawer holding the group's
whole conversation. It was coherent, and it answered the wrong question. A
reader of this page wants to know what was actually said about the project, and
the group model buried that under a summary of a conversation that was mostly
about something else - the accepted Phase 09 group is a burst of messages
separated by silence, so a group qualifying on one sentence dragged in
twenty-four unrelated ones as "evidence".

So the unit is the message. Five rules carry the weight.

**The published projection, never the archive and never the newest import.**
Exports overlap by design and Phase 08 keeps every appearance of a message as
provenance, so reading occurrences across imports would show one afternoon's
message three times. `current_whatsapp_boundary` resolves the published
projection, called rather than reimplemented.

It used to resolve *the most recently finished successful import*, and an
independent review reproduced what that cost: with one message visible, a
successful ingestion whose grouping then failed took this page to zero. Nothing
had been deleted - the selector had moved to an import that had no groups yet.
The published boundary advances only when a grouping run commits the groups it
names, so the previous projection stays visible until a replacement exists.

**Canonical identity, never occurrence identity.** One
`whatsapp_messages.id` is one item, however many occurrences, groups or imports
carry it. The `DISTINCT` that guarantees this is in SQL, before `LIMIT` - not in
the page after it, which would return short pages and a total nobody could
trust.

**Visibility and progress meaning are different questions.** Every message
carrying the phrase is shown, once, including the routine ones: "מתחילים
בפעילות הפרויקט הגדול" is a real thing somebody said about the project and
hiding it would make the page a curated selection rather than a source record.
What routineness decides is whether it is *labelled* as an operational routine
rather than a progress update - see `is_routine`. Phase 17 used the same
classifier to decide whether a card existed at all, which is why a day's only
project message could vanish from the history entirely.

**Correlation cardinality is decided before project membership, never after.**
A message can hold positive Phase 09 links to more than one Change. Which of
those happen to qualify for the Big Project is a fact about *those Changes*, not
a fact that gets to resolve an ambiguity Phase 09 declined to resolve. So
`_correlated_changes` reads every positive link first, regardless of membership,
and membership is consulted only afterwards - only to decide whether a single
surviving reference is allowed to attach.

**Heavy work is bounded by the page.** This is CV-17-004, and the fix is
structural rather than a smaller slice at the end. Matching happens *in
PostgreSQL*, through the same `sql_contains_any` predicate the Change mirror
uses, so the qualifying set is established by a query that returns identities
and timestamps - no message body crosses the wire to be matched in Python and
then thrown away. Ordering, the total and the page slice are all SQL too. Only
once the page's identities are known are bodies, senders, correlations and
Change detail fetched, each in one query scoped to those identities. The
statement count is therefore constant: a request for `limit=1&offset=100`
against a hundred thousand messages costs the same five statements as the first
page does.
"""

from __future__ import annotations

import math
import re
from dataclasses import dataclass
from datetime import datetime
from functools import lru_cache

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.models.correlation import MessageRecordLink
from app.models.servicenow import CHANGE_TABLE, ChangeRequest
from app.models.sync import SourceRecord
from app.models.whatsapp import ConversationGroup, ConversationGroupMessage, WhatsAppMessage
from app.schemas.time_range import OpenWindow
from app.services.big_project.terms import (
    ILIKE_ESCAPE,
    WHITESPACE_CHARS,
    collapse_whitespace,
    collapsed_column,
    escape_for_ilike,
    matching_terms,
    sql_contains_any,
)
from app.services.search.sources import current_whatsapp_boundary
from app.services.whatsapp.source_key import ORDINAL_BITS, occurred_at
from app.services.whatsapp_correlation.types import GROUP_TYPE

#: Server-side paging defaults, matching the activity list's convention exactly
#: (`membership.DEFAULT_PAGE_SIZE`/`MAX_PAGE_SIZE`) rather than inventing a
#: second page-size contract for one page's other section.
DEFAULT_PAGE_SIZE = 25
MAX_PAGE_SIZE = 100

#: A link a reviewer has marked as wrong. Everything else Phase 09 writes is
#: positive evidence - `candidate` is an exact reference it resolved locally,
#: `confirmed` is a human agreeing. A rejected link is a reviewed "these are
#: unrelated" and must never be presented as a related Change.
REJECTED_STATUS = "rejected"

#: The documented routine classes, as they are actually written in this corpus.
#: Deliberately narrow and deliberately anchored: these are phrases, not topics,
#: and a broader rule would start deciding that real updates are boilerplate.
#: `PROJECT_SPEC.md` §5.2 names the classes - activity started, activity ended,
#: bridge opened, bridge closed, daily activity list - and each pattern below
#: belongs to one of them.
#:
#: This is not a classifier and must not grow into one. A message matching none
#: of these is treated as meaningful, which is the safe direction: the cost of a
#: false negative is a message labelled as an update when it was a formality,
#: and the cost of a false positive is a real progress update mislabelled as
#: noise.
#:
#: Every pattern here is checked against a line with the matched project term(s)
#: already removed (`_strip_terms`) - see `is_routine` - so "מתחילים בפעילות"
#: still matches this line when the raw text was "מתחילים בפעילות הפרויקט
#: הגדול". Without that removal the anchored patterns below would never match a
#: real message, because a message only reaches this classifier at all when it
#: carries the project phrase.
_ROUTINE_PATTERNS: tuple[re.Pattern[str], ...] = (
    # Activity started / finished.
    re.compile(r"^\s*מתחילים(\s+בפעילות)?\s*[\W_]*$"),
    re.compile(r"^\s*סיימנו(\s+את)?(\s+הפעילות|\s+הפעילויות)?\s*[\W_]*$"),
    re.compile(r"^\s*הפעילות\s+(הסתיימה|החלה|התחילה)\s*[\W_]*$"),
    # Bridge opened / closed.
    #
    # Anchored, with a bounded remainder that may not contain a colon. The
    # accepted boilerplate is a notice and at most a short status word -
    # "פתיחת ציר רוחבית תקינה", "נשמח לפתיחת ציר עבור …" - so the remainder is
    # allowed to be short, and only short.
    #
    # These were free `.search()` before, and that was the over-filtering
    # §9.3 warns about: "סגירת ציר הפרויקט הגדול: הועברו 4 מתוך 6 שירותים, שני
    # שירותים נותרו חסומים" is a bridge closure *carrying its result*, and an
    # unanchored pattern matched the first three words and labelled the whole
    # sentence boilerplate. The colon is what separates a notice from a notice
    # with content attached, and the length bound catches the cases that omit
    # it.
    re.compile(r"^\s*(נשמח\s+ל)?פתיחת\s+ציר\b[^:]{0,25}$"),
    re.compile(r"^\s*(נשמח\s+ל)?סגירת\s+ציר\b[^:]{0,25}$"),
    re.compile(r"^\s*הציר\s+(נפתח|נסגר)\s*[\W_]*$"),
    # A pure schedule/approval clause - "מאושרת לשעה 12:00 @רועי" - is a
    # roll-call entry's timing, never its content.
    re.compile(r"^\s*מאושר(ת)?\s+לשעה\s+\d{1,2}:\d{2}(\s*@\S+)?\s*[\W_]*$"),
    # A bare scheduling clause: "בשעה 10:00" with nothing else on the line once
    # the project phrase is gone. "הפרויקט הגדול בשעה 10:00" is a diary entry.
    re.compile(r"^\s*[\W_]*בשעה\s+\d{1,2}:\d{2}\s*[\W_]*$"),
    # "- תחילת פעילות בשעה 10:00": a roll-call entry's own body.
    re.compile(r"^\s*[\W_]*(תחילת|סיום)\s+פעילות(\s+בשעה\s+\d{1,2}:\d{2})?\s*[\W_]*$"),
    # The daily activity list's own header.
    #
    # NOT a free `.search()` any more. It was, and that was the same
    # over-filtering the bridge patterns above were already fixed for:
    #
    #   "הפעילויות להיום: הפרויקט הגדול הועברו 4 מתוך 6 שירותים; שניים נותרו חסומים"
    #
    # is a roll-call header *carrying its result*, and an unanchored pattern
    # matched the first two words and labelled service counts and blockers as
    # boilerplate. The colon trick used for the bridge notices cannot work here,
    # because the accepted routine form - "הפעילויות להיום: Big Project cutover" -
    # has a colon of its own. So the header is matched, removed, and what remains
    # is judged on its own: see `_has_substantive_residual`.
    re.compile(r"^\s*[\W_]*הפעילויות\s+להיום\s*[:\-–—]?\s*$"),
    # WhatsApp's own furniture, which is not operational content at all.
    re.compile(r"^\s*You (created group|deleted this message)"),
    re.compile(r"Messages and calls are end-to-end encrypted"),
)

#: The roll-call header as a removable *prefix*, so the rest of the line can be
#: judged on its own merits.
_DAILY_LIST_PREFIX = re.compile(r"^\s*[\W_]*הפעילויות\s+להיום\s*[:\-–—]?\s*")

#: Marks of content a roll-call header does not carry.
#:
#: Deliberately specific rather than "any digit": a time of day is scheduling,
#: and "הפעילויות להיום: Big Project cutover" is a genuine roll-call whose
#: activity name must not be mistaken for a result. What is listed here is
#: progress, blockage and identity - the things that make a line a report.
_SUBSTANTIVE_RESIDUAL: tuple[re.Pattern[str], ...] = (
    # "4 מתוך 6" - a count against a total.
    re.compile(r"\d+\s*(מתוך|/)\s*\d+"),
    # A count of things: "4 שירותים", "שני שירותים".
    re.compile(r"(\d+|שני|שתי|שלושה|שלוש|ארבעה|ארבע|חמישה|חמש)\s+\S*(שירות|שרת|מערכ|לקוח)"),
    # Blockage and failure.
    re.compile(r"(חסומ|נחסמ|נכשל|כשל|תקלה|בעיה|נותר|נותרו|לא\s+הצלי|תקוע)"),
    # Progress and completion, as reported facts rather than as a notice.
    re.compile(r"(הועבר|הושלמ|בוצע|טופל|הסתיימ\S*\s+\S)"),
    # A source record identity.
    re.compile(r"\b(CHG|INC|PRB|RITM|TASK)\d{3,}\b", re.IGNORECASE),
)


def _has_substantive_residual(text: str) -> bool:
    """Whether what is left of a line still reports something.

    Used where a routine *prefix* is legitimate but what follows it may not be.
    The direction matters: an unrecognised residue counts as substantive, so the
    message is shown rather than labelled boilerplate.
    """
    candidate = text.strip()
    if not candidate:
        return False
    return any(pattern.search(candidate) for pattern in _SUBSTANTIVE_RESIDUAL)


#: A line that identifies who is speaking rather than what they said. Stripped
#: as a *prefix* - not required to be the whole line - so "צוות NOC כתבו: הפרויקט
#: הגדול הושלם" still has its real content examined after the label is gone.
_SPEAKER_LABEL = re.compile(r"^\s*צוות\s+NOC\s+כתב(ו)?\s*[:\-]?\s*")

#: A short time-of-day greeting on a line of its own ("בוקר נפלא", "ערב טוב").
#: A greeting names no project fact in either direction, so a message that is
#: otherwise entirely boilerplate must not be rescued into "meaningful" merely
#: because one of its lines says good morning.
_GREETING_LINE = re.compile(r"^\s*(בוקר|צהריים|ערב|לילה)\s+\S+\s*$")

#: A line consisting of nothing but a quoted phrase - the roll-call's "which
#: activity" half of an entry. Boilerplate only when the very next non-empty
#: line is the matching schedule clause (checked in `is_routine`); a standalone
#: quoted sentence with no adjacent scheduling line is left alone, because
#: assuming every quote is a roll-call entry is exactly the kind of
#: over-filtering that would mislabel a real update quoted from another source.
_QUOTED_ONLY_LINE = re.compile(r'^\s*["“״].*["”״]\s*$')

#: The same schedule/approval clause as in `_ROUTINE_PATTERNS`, fully anchored,
#: for the adjacency check above.
_APPROVAL_CLAUSE_LINE = re.compile(r"^\s*מאושר(ת)?\s+לשעה\s+\d{1,2}:\d{2}(\s*@\S+)?\s*[\W_]*$")


@lru_cache(maxsize=64)
def _term_pattern(term: str) -> re.Pattern[str]:
    """One configured term, as a regex that finds it regardless of spacing.

    Built from `WHITESPACE_CHARS` - the same canonical whitespace set
    `terms.collapse_whitespace` folds - so a term is recognised whether the raw
    message text glues its two words with an ordinary space, a run of them, or a
    NO-BREAK SPACE. Cached because `is_routine` is called once per message and
    the term set is small and constant for a request.
    """
    words = [re.escape(word) for word in term.split()]
    body = ("[" + WHITESPACE_CHARS + "]+").join(words) if words else re.escape(term)
    return re.compile(body, re.IGNORECASE)


def _strip_terms(text: str, terms: tuple[str, ...]) -> str:
    """A line with every configured term removed.

    The project phrase is why a message was ever considered by this classifier -
    it is the label on the box, not what is inside it. A boilerplate template
    plus the project's own name is still just the template; this is what lets
    `is_routine` judge the template on its own, the way it would if the phrase
    were not there at all.
    """
    stripped = text
    for term in terms:
        stripped = _term_pattern(term).sub(" ", stripped)
    return stripped


def is_routine(text: str | None, terms: tuple[str, ...] = ()) -> bool:
    """Whether a message is one of the documented routine classes.

    Checked per line, with three things set aside before the check: a speaker
    label ("צוות NOC כתבו:"), a bare greeting line, and every configured project
    term - none of them is content, in either direction. A message is routine
    only when every line that remains after that is one of the documented
    boilerplate templates.

    **This decides a label, not visibility.** A routine message is still shown,
    once, with its own text. Phase 17 used this same verdict to decide whether a
    timeline card existed, which is how a day whose only project message was the
    NOC roll-call ended up with that roll-call as the headline of the project's
    history - and how a day whose only project message was routine ended up with
    no entry at all.

    `terms` defaults to none, which reproduces a plain per-line check - callers
    that do not pass it get the same answer as a message with no matched term.

    A roll-call entry is the one case that spans two lines: a quoted activity
    name, then its scheduling clause on the next line. Recognised as a pair - the
    quote alone is left alone, because a real update quoted from elsewhere with
    no adjacent scheduling line is not a roll-call entry, and treating every
    quotation as one would be exactly the over-filtering this module must not do.
    """
    if not text or not text.strip():
        return True

    without_label = _SPEAKER_LABEL.sub("", text, count=1)
    lines = [line for line in without_label.splitlines() if line.strip()]
    if not lines:
        return True

    # Lines that carry no information in either direction: a bare greeting
    # ("בוקר נפלא") is neither boilerplate nor progress, and it must not force an
    # otherwise-boilerplate message to read as meaningful just because nothing in
    # `_ROUTINE_PATTERNS` happens to describe a "good morning".
    effective = [line for line in lines if not _GREETING_LINE.match(line)]
    if not effective:
        return True

    verdicts = [False] * len(effective)
    index = 0
    while index < len(effective):
        candidate = _strip_terms(effective[index], terms).strip()
        if not candidate:
            verdicts[index] = True
            index += 1
            continue
        if _QUOTED_ONLY_LINE.match(candidate) and index + 1 < len(effective):
            following = _strip_terms(effective[index + 1], terms).strip()
            if _APPROVAL_CLAUSE_LINE.match(following):
                verdicts[index] = True
                verdicts[index + 1] = True
                index += 2
                continue

        # The roll-call header is a legitimate routine prefix, but what follows
        # it on the same line may be a report. Remove the header and judge the
        # remainder: an activity name is still the roll-call; service counts,
        # blockers or a record number are not.
        header = _DAILY_LIST_PREFIX.match(candidate)
        if header is not None:
            residual = candidate[header.end() :].strip()
            verdicts[index] = not _has_substantive_residual(residual)
            index += 1
            continue

        verdicts[index] = any(pattern.search(candidate) for pattern in _ROUTINE_PATTERNS)
        index += 1

    return all(verdicts)


@dataclass(frozen=True)
class RelatedChange:
    """The Change a message is evidence for, when exactly one is correlated."""

    sys_id: str
    number: str | None
    short_description: str | None


@dataclass(frozen=True)
class ProjectMessage:
    """One canonical WhatsApp message that names the project.

    `correlation_count` is the number of *distinct positive* Change references
    Phase 09 holds for this message, reported whether or not one of them
    attached. It is what lets the page say "this was discussed alongside two
    Changes and we will not guess which" instead of silently showing nothing -
    the ambiguity is evidence, and dropping it looks identical to having no
    correlation at all.
    """

    message_id: int
    occurred_at: datetime | None
    sender: str | None
    text: str
    is_routine: bool
    matched_terms: tuple[str, ...]
    related_change: RelatedChange | None
    correlation_count: int


def _first_key_from(moment: datetime) -> int:
    """The smallest message key whose second is at or after an instant.

    A key is ``(epoch_seconds << ORDINAL_BITS) | ordinal`` and a message has
    whole-second resolution, so a bound on time is a bound on the key: no message
    can fall between two keys of one second, and every key of one second shares
    its high bits. Rounded *up*, so an instant that is not a whole second admits
    only the seconds that really are at or after it; for the half-open window
    ``start <= t < end`` the same rounding turns both ends into ``>=`` and ``<``
    on a key, and a message on a boundary belongs to exactly one window.
    """
    return math.ceil(moment.timestamp()) << ORDINAL_BITS


def _matching_messages(
    published_source_key: int,
    grouping_version: str,
    terms: tuple[str, ...],
    sender: str | None = None,
    *,
    search: str | None = None,
    window: OpenWindow | None = None,
):
    """Every canonical message in the selected projection naming a term.

    Identities and timestamps only: the predicate runs in PostgreSQL, so a body
    is never transferred in order to be matched and discarded. `DISTINCT` is on
    the canonical id, so a message occupying three positions across two groups
    of the selected import is one row here - the deduplication CV-17-001
    required, expressed where it cannot be forgotten.

    `sender` narrows to one participant, matched on `sender_raw` exactly. Exact
    rather than fuzzy because the value comes from `list_senders`, which offers
    the stored strings themselves: a substring match would quietly merge two
    colleagues whose names share a prefix, and deciding that two sender strings
    are one person is not something this page is entitled to do - the ingestion
    normaliser refuses it for the same reason.

    `search` and `window` narrow *inside* the qualified set, like the sender:
    free text matches the message body under the same whitespace contract the
    project phrase does, and a window is a bound on `source_key`, which carries
    the message's time in its high bits - so it is a comparison on an indexed
    integer rather than a decode of every row. Neither can widen the population.
    """
    statement = (
        # `source_key` carries both the identity and the time: it is
        # `(epoch_seconds << 20) | ordinal`, so ordering by it is chronological
        # and the instant is decoded rather than stored a second time.
        select(WhatsAppMessage.id, WhatsAppMessage.source_key)
        .join(
            ConversationGroupMessage,
            ConversationGroupMessage.whatsapp_message_id == WhatsAppMessage.id,
        )
        .join(
            ConversationGroup,
            ConversationGroup.id == ConversationGroupMessage.conversation_group_id,
        )
        .where(
            # The **published** projection, by stable group identity.
            #
            # This used to read `source_import_id == <the newest successful
            # import>`, and an independent review reproduced the consequence
            # directly against PostgreSQL: with one message visible, a
            # successful ingestion whose grouping then failed took the page to
            # zero. Nothing had been deleted - the selector had simply moved to
            # an import that had no groups yet. A published boundary cannot
            # move until a grouping run has committed the groups it names.
            ConversationGroup.start_source_key.is_not(None),
            ConversationGroup.start_source_key <= published_source_key,
            ConversationGroup.group_type == GROUP_TYPE,
            ConversationGroup.algorithm_version == grouping_version,
            sql_contains_any([WhatsAppMessage.message_text], terms),
        )
        .distinct()
    )
    if sender:
        statement = statement.where(WhatsAppMessage.sender_raw == sender)
    if search and search.strip():
        needle = f"%{escape_for_ilike(collapse_whitespace(search.strip()))}%"
        statement = statement.where(
            collapsed_column(WhatsAppMessage.message_text).ilike(needle, escape=ILIKE_ESCAPE)
        )
    if window is not None:
        if window.start is not None:
            statement = statement.where(WhatsAppMessage.source_key >= _first_key_from(window.start))
        if window.end is not None:
            statement = statement.where(WhatsAppMessage.source_key < _first_key_from(window.end))
    return statement


def list_senders(session: Session, terms: tuple[str, ...]) -> list[str]:
    """Who has spoken about the project, for the filter's own options.

    Scoped to the qualifying population rather than to the whole message table:
    an option that returns nothing when chosen is a worse answer than one that
    is absent. A system line has no sender and contributes no option.
    """
    if not terms:
        return []
    boundary = current_whatsapp_boundary(session)
    if boundary is None:
        return []
    rows = session.execute(
        select(WhatsAppMessage.sender_raw)
        .join(
            ConversationGroupMessage,
            ConversationGroupMessage.whatsapp_message_id == WhatsAppMessage.id,
        )
        .join(
            ConversationGroup,
            ConversationGroup.id == ConversationGroupMessage.conversation_group_id,
        )
        .where(
            ConversationGroup.start_source_key.is_not(None),
            ConversationGroup.start_source_key <= boundary.published_source_key,
            ConversationGroup.group_type == GROUP_TYPE,
            ConversationGroup.algorithm_version == boundary.grouping_version,
            WhatsAppMessage.sender_raw.is_not(None),
            sql_contains_any([WhatsAppMessage.message_text], terms),
        )
        .distinct()
        .order_by(WhatsAppMessage.sender_raw.asc())
    ).all()
    return [row[0] for row in rows]


def _correlated_changes(session: Session, message_ids: list[int]) -> dict[int, set[str]]:
    """Every positive Change reference each message holds.

    Deliberately unfiltered by project membership. A message referencing a
    qualifying Change *and* a non-qualifying one is ambiguous, and filtering the
    non-qualifying one out here would make it look like a clean single
    correlation instead. `_attach_if_unambiguous` is where membership is allowed
    to matter, and only after cardinality is already decided.
    """
    if not message_ids:
        return {}
    rows = session.execute(
        select(MessageRecordLink.whatsapp_message_id, SourceRecord.source_record_id)
        .join(SourceRecord, SourceRecord.id == MessageRecordLink.source_record_id)
        .where(
            MessageRecordLink.whatsapp_message_id.in_(message_ids),
            MessageRecordLink.correlation_status != REJECTED_STATUS,
            SourceRecord.source_table == CHANGE_TABLE,
        )
    ).all()
    linked: dict[int, set[str]] = {}
    for message_id, sys_id in rows:
        linked.setdefault(message_id, set()).add(sys_id)
    return linked


def _attach_if_unambiguous(change_ids: set[str], project_sys_ids: set[str]) -> str | None:
    """Which Change (if any) a message may be presented as being about.

    The cardinality of positive references decides this, and project membership
    is consulted only afterwards:

    * zero positive references - nothing to attach to;
    * exactly one - attach only if *that* Change qualifies for the project; a
      positive link to a Change outside the project does not pull it in;
    * more than one - ambiguous, and stays that way regardless of how many of
      the candidates individually qualify. Two positive references is the thing
      Phase 09 declined to resolve, and reducing it to one here - even by
      discarding a non-qualifying candidate first - would be resolving it on
      membership's authority, which membership does not have.

    Duplicate links to the *same* Change are one identity by construction:
    `change_ids` is a set of `sys_id`, so two rows pointing at one Change are
    one reference, not an ambiguity.
    """
    if len(change_ids) != 1:
        return None
    only = next(iter(change_ids))
    return only if only in project_sys_ids else None


def _change_details(session: Session, sys_ids: set[str]) -> dict[str, RelatedChange]:
    if not sys_ids:
        return {}
    rows = session.execute(
        select(ChangeRequest.sys_id, ChangeRequest.number, ChangeRequest.short_description).where(
            ChangeRequest.sys_id.in_(sys_ids)
        )
    ).all()
    return {
        sys_id: RelatedChange(sys_id=sys_id, number=number, short_description=short)
        for sys_id, number, short in rows
    }


def count_project_messages(
    session: Session,
    terms: tuple[str, ...],
    *,
    sender: str | None = None,
    search: str | None = None,
    window: OpenWindow | None = None,
) -> int:
    """How many canonical messages name the project, over the whole projection."""
    if not terms:
        return 0
    boundary = current_whatsapp_boundary(session)
    if boundary is None:
        return 0
    statement = _matching_messages(
        boundary.published_source_key,
        boundary.grouping_version,
        terms,
        sender,
        search=search,
        window=window,
    )
    return int(
        session.execute(
            select(func.count()).select_from(statement.order_by(None).subquery())
        ).scalar_one()
    )


def list_project_messages(
    session: Session,
    terms: tuple[str, ...],
    project_sys_ids: set[str],
    *,
    newest_first: bool = True,
    sender: str | None = None,
    search: str | None = None,
    window: OpenWindow | None = None,
    limit: int = DEFAULT_PAGE_SIZE,
    offset: int = 0,
) -> tuple[list[ProjectMessage], int]:
    """One page of direct project messages, and the size of the full population.

    Returns an empty page and a total of zero when no export has been imported,
    which is a truthful answer rather than a failure: a deployment with
    ServiceNow data and no WhatsApp export has a perfectly valid activity list
    and an empty message list.

    **Five statements, whatever the population.** The qualifying set, its order
    and its total are decided in PostgreSQL; the page's identities come back
    from a `LIMIT`/`OFFSET`; and only then are bodies, correlations and Change
    detail fetched, each once and each scoped to those identities. Nothing heavy
    is built for a message that is not on the requested page - which is the
    CV-17-004 contract, and is a property of the query shape rather than of a
    slice somebody remembered to put in the right place.
    """
    if not terms:
        return [], 0
    boundary = current_whatsapp_boundary(session)
    if boundary is None:
        return [], 0

    base = _matching_messages(
        boundary.published_source_key,
        boundary.grouping_version,
        terms,
        sender,
        search=search,
        window=window,
    )

    total = int(
        session.execute(
            select(func.count()).select_from(base.order_by(None).subquery())
        ).scalar_one()
    )
    if total == 0:
        return [], 0

    # `source_key` is chronological by construction - the timestamp is its high
    # bits - so ordering by it orders by time, and the within-second ordinal in
    # its low bits breaks ties by the order the export listed them. That is a
    # better tie-break than the canonical id, which reflects insertion order
    # rather than what was said first, and it is total: no two messages share a
    # key, so the same page requested twice returns the same messages and no
    # message can appear on two pages.
    #
    # There is no "undated" case any more. A key cannot exist without a
    # timestamp, so the `NULLS LAST` handling the old nullable column needed is
    # gone with it.
    if newest_first:
        ordered = base.order_by(WhatsAppMessage.source_key.desc())
    else:
        ordered = base.order_by(WhatsAppMessage.source_key.asc())

    bounded_limit = min(max(limit, 1), MAX_PAGE_SIZE)
    bounded_offset = max(offset, 0)
    page_ids = [
        row[0] for row in session.execute(ordered.limit(bounded_limit).offset(bounded_offset)).all()
    ]
    if not page_ids:
        return [], total

    bodies = {
        row.id: row
        for row in session.execute(
            select(
                WhatsAppMessage.id,
                WhatsAppMessage.source_key,
                # The sender as the export wrote it. `sender_normalized` was a
                # lower-cased copy of this in every row; normalising for
                # comparison is a query-time concern, not a stored column.
                WhatsAppMessage.sender_raw,
                WhatsAppMessage.message_text,
            ).where(WhatsAppMessage.id.in_(page_ids))
        ).all()
    }

    linked = _correlated_changes(session, page_ids)
    attachments = {
        message_id: _attach_if_unambiguous(linked.get(message_id, set()), project_sys_ids)
        for message_id in page_ids
    }
    details = _change_details(session, {s for s in attachments.values() if s})

    messages: list[ProjectMessage] = []
    for message_id in page_ids:
        row = bodies.get(message_id)
        if row is None:
            # Deleted between the two statements. Dropping it is the truthful
            # answer - `total` still describes the population the first query
            # saw, and inventing a placeholder would be worse than a short page.
            continue
        text = row.message_text or ""
        attached = attachments.get(message_id)
        messages.append(
            ProjectMessage(
                message_id=message_id,
                # Decoded from the key, exactly: the parser never produced a
                # sub-second component, so nothing was rounded away.
                occurred_at=occurred_at(row.source_key),
                sender=row.sender_raw,
                text=text,
                is_routine=is_routine(text, terms),
                matched_terms=matching_terms(text, terms),
                # Keyed off the fetched detail rather than the sys_id alone, so a
                # Change that vanished between the two queries reports as
                # uncorrelated rather than as correlated with nothing to show.
                related_change=details.get(attached) if attached else None,
                correlation_count=len(linked.get(message_id, set())),
            )
        )
    return messages, total


__all__ = [
    "DEFAULT_PAGE_SIZE",
    "MAX_PAGE_SIZE",
    "REJECTED_STATUS",
    "ProjectMessage",
    "RelatedChange",
    "count_project_messages",
    "is_routine",
    "list_project_messages",
    "list_senders",
]
