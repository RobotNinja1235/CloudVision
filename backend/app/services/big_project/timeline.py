"""The WhatsApp half of the Big Project history.

What this builds is a list of **progress events**, not a chat replay. The unit
is the accepted Phase 09 conversation group: a burst of messages separated by
less silence than the configured gap. Phase 17 does not re-decide those
boundaries, does not re-correlate anything, and does not introduce a second
notion of what a conversation is - it reads the groups Phase 09 materialised
and asks one new question of them: does this discussion mention the project?

Four rules carry the weight here.

**The projection, never the archive.** Only the currently selected successful
import is read. Exports overlap by design and Phase 08 keeps every appearance
of a message as provenance, so reading occurrences across imports would make
one afternoon's discussion appear three times. `current_whatsapp_boundary` is
Phase 09's own selection rule, called rather than reimplemented.

**Canonical identity, never occurrence identity.** Evidence is counted and
listed by `whatsapp_messages.id`. The same canonical message occupying two
positions in one export is one piece of evidence.

**A correlated Change is the event.** When the accepted Phase 09 links point a
relevant group at exactly one Change, that Change is the underlying operational
event and the messages are its evidence - not a second thing that also
happened. Two sources describing one migration is one migration.

**Low-value boilerplate cannot stand alone.** "מתחילים", "סיימנו", a bridge
opening, a daily list: these are real evidence and are kept inside a group, but
a group whose *only* project-term match is one of them is not a progress
update. It is the roll-call mentioning the project's name. Boilerplate wording
glued to the project phrase - "מתחילים בפעילות הפרויקט הגדול" - is still
boilerplate; the phrase is why the message was considered, not content of its
own, and `is_low_value` strips it before judging what is left.

**Correlation cardinality is decided before project membership, never after.**
A group can hold positive Phase 09 links to more than one Change. Which of
those Changes happen to qualify for the Big Project is a fact about *those
Changes*, not a fact that gets to resolve an ambiguity Phase 09 declined to
resolve. So `_correlated_changes` reads every positive link first, on every
Change table row regardless of project membership, and project membership is
consulted only afterward, only to decide whether the single surviving
reference (if there is exactly one) is allowed to attach.

**One canonical message is one piece of evidence, never two.** A conversation
group is built from `conversation_group_messages` rows, and Phase 08's own
provenance keeps every occurrence a message had - so two rows in one group can
legitimately point at the same `whatsapp_messages.id` (a duplicated export
line, a re-sent forward). `_group_messages` collapses those to the message's
first position in the group before anything downstream ever sees them, so
`message_count` and `evidence` agree by construction rather than by one of them
remembering to deduplicate.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import datetime
from functools import lru_cache
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models.correlation import MessageRecordLink
from app.models.servicenow import CHANGE_TABLE, ChangeRequest
from app.models.sync import SourceRecord
from app.models.whatsapp import ConversationGroup, ConversationGroupMessage, WhatsAppMessage
from app.services.big_project.terms import WHITESPACE_CHARS, matching_terms
from app.services.search.sources import current_whatsapp_boundary
from app.services.whatsapp_correlation.types import GROUP_TYPE

#: Server-side paging defaults for the timeline, matching the activity list's
#: convention exactly (`membership.DEFAULT_PAGE_SIZE`/`MAX_PAGE_SIZE`) rather
#: than inventing a second page-size contract for one page's other section.
DEFAULT_PAGE_SIZE = 25
MAX_PAGE_SIZE = 100

#: A link a reviewer has marked as wrong. Everything else Phase 09 writes is
#: positive evidence - `candidate` is an exact reference it resolved locally,
#: `confirmed` is a human agreeing. A rejected link is a reviewed "these are
#: unrelated" and must never be presented as a related Change.
REJECTED_STATUS = "rejected"

#: How much of one message reaches a digest before it is cut. Bounded so a
#: single long message cannot become the whole summary.
DIGEST_MESSAGE_CHARS = 160

#: How much of the whole digest survives. A timeline card is a headline, and
#: the evidence drawer is where the full text lives.
DIGEST_TOTAL_CHARS = 420

#: How many messages a digest draws from, at most.
DIGEST_MESSAGE_COUNT = 4

#: What a headline is cut to.
TITLE_CHARS = 90

#: The documented low-value classes, as they are actually written in this
#: corpus. Deliberately narrow and deliberately anchored: these are phrases,
#: not topics, and a broader rule would start deciding that real updates are
#: boilerplate. `PROJECT_SPEC.md` §5.2 names the classes - activity started,
#: activity ended, bridge opened, bridge closed, daily activity list - and each
#: pattern below belongs to one of them.
#:
#: This is not a classifier and must not grow into one. A message matching
#: none of these is treated as meaningful, which is the safe direction: the
#: cost of a false negative here is an extra card, and the cost of a false
#: positive is a real progress update silently disappearing from a history.
#:
#: Every pattern here is checked against a line with the matched project
#: term(s) already removed (`_strip_terms`) - see `is_low_value` - so "מתחילים
#: בפעילות" still matches this line when the raw text was "מתחילים בפעילות
#: הפרויקט הגדול". Without that removal the anchored patterns below would never
#: match a real message, because a message only reaches this classifier at all
#: when it carries the project phrase.
_LOW_VALUE_PATTERNS: tuple[re.Pattern[str], ...] = (
    # Activity started / finished.
    re.compile(r"^\s*מתחילים(\s+בפעילות)?\s*[\W_]*$"),
    re.compile(r"^\s*סיימנו(\s+את)?(\s+הפעילות|\s+הפעילויות)?\s*[\W_]*$"),
    re.compile(r"^\s*הפעילות\s+(הסתיימה|החלה|התחילה)\s*[\W_]*$"),
    # Bridge opened / closed. Free `.search()`, not anchored: an existing,
    # accepted case ("פתיחת ציר רוחבית תקינה") is boilerplate regardless of a
    # short trailing status word, and the same holds for a closing notice.
    re.compile(r"(נשמח\s+ל)?פתיחת\s+ציר"),
    re.compile(r"(נשמח\s+ל)?סגירת\s+ציר"),
    re.compile(r"^\s*הציר\s+(נפתח|נסגר)\s*[\W_]*$"),
    # A pure schedule/approval clause - "מאושרת לשעה 12:00 @רועי" - is a
    # roll-call entry's timing, never its content.
    re.compile(r"^\s*מאושר(ת)?\s+לשעה\s+\d{1,2}:\d{2}(\s*@\S+)?\s*[\W_]*$"),
    # The daily activity list's own header. Free `.search()`, matching the
    # existing accepted behaviour for "הפעילויות להיום: Big Project cutover"
    # on one line - not anchored, the same way the bridge patterns above are
    # not: the header identifies the whole message as the roll-call, and a
    # short trailing note glued to the same line does not change that.
    re.compile(r"הפעילויות\s+להיום"),
    # WhatsApp's own furniture, which is not operational content at all.
    re.compile(r"^\s*You (created group|deleted this message)"),
    re.compile(r"Messages and calls are end-to-end encrypted"),
)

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
#: line is the matching schedule clause (checked in `is_low_value`); a
#: standalone quoted sentence with no adjacent scheduling line is left alone,
#: because assuming every quote is a roll-call entry is exactly the kind of
#: over-filtering that would delete a real update quoted from another source.
_QUOTED_ONLY_LINE = re.compile(r'^\s*["“״].*["”״]\s*$')

#: The same schedule/approval clause as in `_LOW_VALUE_PATTERNS`, fully
#: anchored, for the adjacency check above.
_APPROVAL_CLAUSE_LINE = re.compile(r"^\s*מאושר(ת)?\s+לשעה\s+\d{1,2}:\d{2}(\s*@\S+)?\s*[\W_]*$")


@lru_cache(maxsize=64)
def _term_pattern(term: str) -> re.Pattern[str]:
    """One configured term, as a regex that finds it regardless of spacing.

    Built from `WHITESPACE_CHARS` - the same canonical whitespace set
    `terms.collapse_whitespace` folds - so a term is recognised whether the
    raw message text glues its two words with an ordinary space, a run of
    them, or a NO-BREAK SPACE. Cached because `is_low_value` is called once
    per message and the term set is small and constant for a request.
    """
    words = [re.escape(word) for word in term.split()]
    body = ("[" + WHITESPACE_CHARS + "]+").join(words) if words else re.escape(term)
    return re.compile(body, re.IGNORECASE)


def _strip_terms(text: str, terms: tuple[str, ...]) -> str:
    """A line with every configured term removed.

    The project phrase is why a message was ever considered for this
    classifier - it is the label on the box, not what is inside it. A
    boilerplate template plus the project's own name is still just the
    template; this is what lets `is_low_value` judge the template on its own,
    the way it would if the phrase were not there at all.
    """
    stripped = text
    for term in terms:
        stripped = _term_pattern(term).sub(" ", stripped)
    return stripped


@dataclass(frozen=True)
class EvidenceMessage:
    """One canonical message behind an event."""

    message_id: int
    timestamp: datetime | None
    text: str
    is_low_value: bool
    matched_terms: tuple[str, ...]


@dataclass(frozen=True)
class RelatedChange:
    """The Change an event is evidence for, when exactly one is correlated."""

    sys_id: str
    number: str | None
    short_description: str | None


@dataclass(frozen=True)
class TimelineEvent:
    """One progress update on the project timeline."""

    event_id: str
    event_kind: str
    occurred_at: datetime | None
    started_at: datetime | None
    ended_at: datetime | None
    title: str
    digest: str
    digest_kind: str
    message_count: int
    related_change: RelatedChange | None
    evidence: tuple[EvidenceMessage, ...]


def is_low_value(text: str | None, terms: tuple[str, ...] = ()) -> bool:
    """Whether a message is one of the documented low-value classes.

    Checked per line, with three things set aside before the check: a speaker
    label ("צוות NOC כתבו:"), a bare greeting line, and every configured
    project term - none of them is content, in either direction. A message is
    low value only when every line that remains after that is one of the
    documented boilerplate templates.

    `terms` defaults to none, which reproduces the original per-line check
    exactly - callers that do not pass it (existing tests, a message with no
    matched term) get the same answer as before.

    A roll-call entry is the one case that spans two lines: a quoted activity
    name, then its scheduling clause on the next line. Recognised as a pair -
    the quote alone is left alone, because a real update quoted from elsewhere
    with no adjacent scheduling line is not a roll-call entry, and treating
    every quotation as one would be exactly the over-filtering this module
    must not do.
    """
    if not text or not text.strip():
        return True

    without_label = _SPEAKER_LABEL.sub("", text, count=1)
    lines = [line for line in without_label.splitlines() if line.strip()]
    if not lines:
        return True

    # Lines that carry no information in either direction: a bare greeting
    # ("בוקר נפלא") is neither boilerplate nor progress, and it must not force
    # an otherwise-boilerplate message to read as meaningful just because
    # nothing in `_LOW_VALUE_PATTERNS` happens to describe a "good morning".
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
        verdicts[index] = any(pattern.search(candidate) for pattern in _LOW_VALUE_PATTERNS)
        index += 1

    return all(verdicts)


def _clean(text: str) -> str:
    """One message, collapsed to a single line for a digest."""
    return " ".join(text.split())


def _digest(messages: list[EvidenceMessage]) -> str:
    """A source-backed excerpt, built with no model involved.

    Meaningful messages in timestamp order, each trimmed, exact repeats
    dropped, joined with a separator a reader can see. Bounded twice - per
    message and in total - so one long message cannot become the whole digest
    and the whole digest cannot become the page.

    Labelled by the caller as an excerpt rather than a summary, because that is
    what it is: every character in it was written by somebody in the group.
    """
    meaningful = [m for m in messages if not m.is_low_value]
    chosen = meaningful or messages
    pieces: list[str] = []
    seen: set[str] = set()
    for message in chosen[:DIGEST_MESSAGE_COUNT]:
        cleaned = _clean(message.text)
        if not cleaned or cleaned in seen:
            continue
        seen.add(cleaned)
        if len(cleaned) > DIGEST_MESSAGE_CHARS:
            cleaned = cleaned[:DIGEST_MESSAGE_CHARS].rstrip() + "…"
        pieces.append(cleaned)
    digest = " · ".join(pieces)
    if len(digest) > DIGEST_TOTAL_CHARS:
        digest = digest[:DIGEST_TOTAL_CHARS].rstrip() + "…"
    return digest


def _title(messages: list[EvidenceMessage]) -> str:
    """A headline, taken from the first meaningful message rather than invented."""
    meaningful = [m for m in messages if not m.is_low_value]
    source = (meaningful or messages)[0]
    cleaned = _clean(source.text)
    if len(cleaned) > TITLE_CHARS:
        cleaned = cleaned[:TITLE_CHARS].rstrip() + "…"
    return cleaned or "עדכון ללא טקסט"


def _group_messages(session: Session, group_ids: list[int]) -> dict[int, list[Any]]:
    """Every group's messages, in membership order, in one query - deduplicated
    to one entry per canonical message per group.

    One query for the page rather than one per group: the timeline reads a
    bounded set of groups and this is the join that would otherwise become N+1.

    **Canonical identity within a group, not row identity.** A group can hold
    more than one `conversation_group_messages` row for the same
    `whatsapp_messages.id` - a duplicated export line, a message forwarded
    twice, both grouped into the same conversation by Phase 09's own rule.
    Nothing upstream de-duplicates that for this purpose, so it is done here,
    once, before any evidence object is built: the first occurrence at its
    position wins (the query is already ordered by position), and every later
    row for the same message in the same group is dropped. That keeps
    `message_count` and `evidence` in agreement by construction - there is no
    second place either one could disagree with the other, because both are
    built from this one deduplicated list.
    """
    if not group_ids:
        return {}
    rows = session.execute(
        select(
            ConversationGroupMessage.conversation_group_id,
            WhatsAppMessage.id,
            WhatsAppMessage.message_timestamp,
            WhatsAppMessage.normalized_text,
            WhatsAppMessage.message_text,
        )
        .join(
            WhatsAppMessage,
            WhatsAppMessage.id == ConversationGroupMessage.whatsapp_message_id,
        )
        .where(ConversationGroupMessage.conversation_group_id.in_(group_ids))
        .order_by(
            ConversationGroupMessage.conversation_group_id.asc(),
            ConversationGroupMessage.position.asc().nullslast(),
            ConversationGroupMessage.id.asc(),
        )
    ).all()

    by_group: dict[int, list[Any]] = {}
    seen_per_group: dict[int, set[int]] = {}
    for group_id, message_id, timestamp, normalized, raw in rows:
        seen = seen_per_group.setdefault(group_id, set())
        if message_id in seen:
            continue
        seen.add(message_id)
        by_group.setdefault(group_id, []).append((message_id, timestamp, normalized or raw))
    return by_group


def _correlated_changes(session: Session, message_ids: list[int]) -> dict[int, set[str]]:
    """Which Changes each message is positively linked to - every one of them.

    Rejected links are excluded in SQL, not filtered afterwards: a rejected
    link is a reviewed judgement that the two are unrelated, and presenting it
    as a related Change would contradict the reviewer.

    **Deliberately not restricted to Changes that qualify for the project.**
    Correlation cardinality has to be settled before project membership is
    even consulted: a group with positive links to two Changes is an ambiguity
    Phase 09 declined to resolve, and it stays that ambiguity whether zero, one
    or both of those Changes happen to mention the project phrase. Filtering
    to `project_sys_ids` here, before counting, would let membership quietly
    resolve an ambiguity it has no authority over - a group positively linked
    to a qualifying Change *and* a non-qualifying one would look like a clean
    single correlation instead of the ambiguity it actually is. `build_timeline`
    is where membership is allowed to matter, and only after cardinality is
    already decided.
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


@dataclass(frozen=True)
class _PreparedEvent:
    """A relevant group, resolved as far as sorting needs - before paging.

    Everything sorting and identity require (`occurred_at`, `event_id`) is
    settled here, over the *whole* qualifying population. What is deliberately
    not settled yet is `RelatedChange` detail (`number`, `short_description`):
    that is one extra query, and it is fetched in `build_timeline` only for
    the sys_ids the selected page actually needs.
    """

    group: ConversationGroup
    evidence: list[EvidenceMessage]
    attached_sys_id: str | None
    event_id: str
    occurred_at: datetime | None


def _attach_if_unambiguous(change_ids: set[str], project_sys_ids: set[str]) -> str | None:
    """Which Change (if any) a group's evidence may be presented as backing.

    The cardinality of positive references decides this, and project
    membership is consulted only afterward:

    * zero positive references - nothing to attach to;
    * exactly one - attach only if *that* Change qualifies for the project;
      a positive link to a Change outside the project does not pull it in;
    * more than one - ambiguous, and stays that way regardless of how many of
      the candidates individually qualify. Two positive references is the
      thing Phase 09 declined to resolve, and reducing it to one here - even
      by discarding a non-qualifying candidate first - would be resolving it
      on membership's authority, which membership does not have.
    """
    if len(change_ids) != 1:
        return None
    only = next(iter(change_ids))
    return only if only in project_sys_ids else None


def build_timeline(
    session: Session,
    terms: tuple[str, ...],
    project_sys_ids: set[str],
    *,
    newest_first: bool = True,
    limit: int = DEFAULT_PAGE_SIZE,
    offset: int = 0,
) -> tuple[list[TimelineEvent], int]:
    """One page of project progress events, and the size of the full population.

    Returns an empty page and a total of zero when no export has been
    imported, which is a truthful answer rather than a failure: a deployment
    with ServiceNow data and no WhatsApp export has a perfectly valid activity
    list and an empty timeline.

    **Paged in two stages, not sliced at the end.** Relevance and correlation
    ambiguity are population-wide questions - whether a group is a progress
    update, and whether it may attach to one Change, cannot be answered by
    looking at only the requested page, because the sort key(`occurred_at`,
    and the event id used to break a tie) depends on facts about every
    relevant group. So the qualifying population is fully determined first
    (`_PreparedEvent`, cheap: no per-event Change lookup), ordered, and
    counted for `total` - and only *then* is the page sliced out of it, with
    `RelatedChange` detail fetched from a single query scoped to just the
    sys_ids that page needs. A request for `limit=1&offset=100` therefore
    still executes a bounded, constant number of statements, not one that
    grows with how many events exist.
    """
    if not terms:
        return [], 0
    boundary = current_whatsapp_boundary(session)
    if boundary is None:
        return [], 0

    groups = list(
        session.execute(
            select(ConversationGroup)
            .where(
                ConversationGroup.source_import_id == boundary.source_import_id,
                ConversationGroup.group_type == GROUP_TYPE,
                ConversationGroup.algorithm_version == boundary.grouping_version,
            )
            .order_by(ConversationGroup.id.asc())
        )
        .scalars()
        .all()
    )
    if not groups:
        return [], 0

    by_group = _group_messages(session, [group.id for group in groups])

    # One pass to find which groups are relevant and collect their (already
    # deduplicated) evidence, then one correlation query for all of them
    # together.
    relevant: list[tuple[ConversationGroup, list[EvidenceMessage]]] = []
    for group in groups:
        raw_messages = by_group.get(group.id, [])
        if not raw_messages:
            continue
        evidence = [
            EvidenceMessage(
                message_id=message_id,
                timestamp=timestamp,
                text=text or "",
                is_low_value=is_low_value(text, terms),
                matched_terms=matching_terms(text, terms),
            )
            for message_id, timestamp, text in raw_messages
        ]
        # Relevance needs a *meaningful* message to carry the term. A daily
        # list naming the project is the roll-call, not a progress update -
        # it stays as evidence inside a group that qualifies some other way.
        if not any(m.matched_terms and not m.is_low_value for m in evidence):
            continue
        relevant.append((group, evidence))

    if not relevant:
        return [], 0

    all_message_ids = [m.message_id for _, evidence in relevant for m in evidence]
    linked = _correlated_changes(session, all_message_ids)

    prepared: list[_PreparedEvent] = []
    for group, evidence in relevant:
        # Canonical identity, so the same message appearing twice in one group
        # cannot make a group look doubly correlated.
        change_ids: set[str] = set()
        for message in evidence:
            change_ids |= linked.get(message.message_id, set())

        attached = _attach_if_unambiguous(change_ids, project_sys_ids)
        event_id = f"change:{attached}:group:{group.id}" if attached else f"whatsapp:{group.id}"
        timestamps = [m.timestamp for m in evidence if m.timestamp]
        occurred_at = group.started_at or (timestamps[0] if timestamps else None)
        prepared.append(
            _PreparedEvent(
                group=group,
                evidence=evidence,
                attached_sys_id=attached,
                event_id=event_id,
                occurred_at=occurred_at,
            )
        )

    total = len(prepared)

    # Undated events last in both directions, rather than first in one of
    # them: `reverse=True` would otherwise float "we do not know when" to the
    # top of a chronology. Sorted on the identity as a final tie-break, so two
    # groups sharing a timestamp have one stable order rather than whichever
    # the database happened to return - and so the same page, requested twice,
    # returns the same events both times.
    dated = [item for item in prepared if item.occurred_at is not None]
    undated = [item for item in prepared if item.occurred_at is None]
    dated.sort(key=lambda item: (item.occurred_at, item.event_id), reverse=newest_first)
    undated.sort(key=lambda item: item.event_id)
    ordered = dated + undated

    bounded_limit = min(max(limit, 1), MAX_PAGE_SIZE)
    bounded_offset = max(offset, 0)
    page = ordered[bounded_offset : bounded_offset + bounded_limit]

    # The one query the page defers: Change detail, fetched only for the sys
    # ids the selected page actually attaches to - never for an off-page
    # event's correlation, however large the full population is.
    page_sys_ids = {item.attached_sys_id for item in page if item.attached_sys_id}
    details = _change_details(session, page_sys_ids)

    events: list[TimelineEvent] = []
    for item in page:
        related = details.get(item.attached_sys_id) if item.attached_sys_id else None
        events.append(
            TimelineEvent(
                event_id=item.event_id,
                # Keyed off the fetched detail, not the sys_id alone, so a
                # Change that vanished between the two queries reports as
                # whatsapp_only rather than as change_backed with nothing to
                # show for it.
                event_kind="change_backed" if related else "whatsapp_only",
                occurred_at=item.occurred_at,
                started_at=item.group.started_at,
                ended_at=item.group.ended_at,
                title=_title(item.evidence),
                digest=_digest(item.evidence),
                digest_kind="deterministic",
                message_count=len({m.message_id for m in item.evidence}),
                related_change=related,
                evidence=tuple(item.evidence),
            )
        )
    return events, total


__all__ = [
    "DEFAULT_PAGE_SIZE",
    "DIGEST_TOTAL_CHARS",
    "MAX_PAGE_SIZE",
    "REJECTED_STATUS",
    "EvidenceMessage",
    "RelatedChange",
    "TimelineEvent",
    "build_timeline",
    "is_low_value",
]
