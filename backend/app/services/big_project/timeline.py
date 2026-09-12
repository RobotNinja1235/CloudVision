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
update. It is the roll-call mentioning the project's name.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import datetime
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models.correlation import MessageRecordLink
from app.models.servicenow import CHANGE_TABLE, ChangeRequest
from app.models.sync import SourceRecord
from app.models.whatsapp import ConversationGroup, ConversationGroupMessage, WhatsAppMessage
from app.services.big_project.terms import matching_terms
from app.services.search.sources import current_whatsapp_boundary
from app.services.whatsapp_correlation.types import GROUP_TYPE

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
#: boilerplate. `PROJECT_SPEC.md` §5.2 names the four classes - activity
#: started, activity ended, bridge opening, daily activity list - and each
#: pattern below belongs to one of them.
#:
#: This is not a classifier and must not grow into one. A message matching
#: none of these is treated as meaningful, which is the safe direction: the
#: cost of a false negative here is an extra card, and the cost of a false
#: positive is a real progress update silently disappearing from a history.
_LOW_VALUE_PATTERNS: tuple[re.Pattern[str], ...] = (
    # Activity started / finished.
    re.compile(r"^\s*מתחילים(\s+בפעילות)?\s*$"),
    re.compile(r"^\s*סיימנו(\s+את)?(\s+הפעילות|\s+הפעילויות)?\s*[\W_]*$"),
    re.compile(r"^\s*הפעילות\s+(הסתיימה|החלה|התחילה)\s*[\W_]*$"),
    # Bridge opening.
    re.compile(r"פתיחת\s+ציר"),
    re.compile(r"^\s*נשמח\s+לפתיחת\s+ציר\s*$"),
    # The daily activity list.
    re.compile(r"הפעילויות\s+להיום"),
    # WhatsApp's own furniture, which is not operational content at all.
    re.compile(r"^\s*You (created group|deleted this message)"),
    re.compile(r"Messages and calls are end-to-end encrypted"),
)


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


def is_low_value(text: str | None) -> bool:
    """Whether a message is one of the documented low-value classes.

    Checked per line: the daily list arrives as a header followed by the
    activities, and a NOC prefix line is routinely glued to a real update.
    A message is low value only when *every* non-empty line is.
    """
    if not text or not text.strip():
        return True
    lines = [line for line in text.splitlines() if line.strip()]
    if not lines:
        return True
    return all(any(pattern.search(line) for pattern in _LOW_VALUE_PATTERNS) for line in lines)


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
    """Every group's messages, in membership order, in one query.

    One query for the page rather than one per group: the timeline reads a
    bounded set of groups and this is the join that would otherwise become N+1.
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
    for group_id, message_id, timestamp, normalized, raw in rows:
        by_group.setdefault(group_id, []).append((message_id, timestamp, normalized or raw))
    return by_group


def _correlated_changes(
    session: Session, message_ids: list[int], project_sys_ids: set[str]
) -> dict[int, set[str]]:
    """Which qualifying Changes each message is positively linked to.

    Rejected links are excluded in SQL, not filtered afterwards: a rejected
    link is a reviewed judgement that the two are unrelated, and presenting it
    as a related Change would contradict the reviewer.

    Restricted to Changes that themselves qualify for the project. A message
    correlated to some unrelated Change does not drag that Change onto a
    project timeline.
    """
    if not message_ids or not project_sys_ids:
        return {}
    rows = session.execute(
        select(MessageRecordLink.whatsapp_message_id, SourceRecord.source_record_id)
        .join(SourceRecord, SourceRecord.id == MessageRecordLink.source_record_id)
        .where(
            MessageRecordLink.whatsapp_message_id.in_(message_ids),
            MessageRecordLink.correlation_status != REJECTED_STATUS,
            SourceRecord.source_table == CHANGE_TABLE,
            SourceRecord.source_record_id.in_(project_sys_ids),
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


def build_timeline(
    session: Session,
    terms: tuple[str, ...],
    project_sys_ids: set[str],
    *,
    newest_first: bool = True,
) -> list[TimelineEvent]:
    """Every project progress event the current projection supports.

    Returns an empty list when no export has been imported, which is a
    truthful answer rather than a failure: a deployment with ServiceNow data
    and no WhatsApp export has a perfectly valid activity list and an empty
    timeline.
    """
    if not terms:
        return []
    boundary = current_whatsapp_boundary(session)
    if boundary is None:
        return []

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
        return []

    by_group = _group_messages(session, [group.id for group in groups])

    # One pass to find which groups are relevant and collect their evidence,
    # then one correlation query for all of them together.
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
                is_low_value=is_low_value(text),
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
        return []

    all_message_ids = [m.message_id for _, evidence in relevant for m in evidence]
    linked = _correlated_changes(session, all_message_ids, project_sys_ids)
    details = _change_details(session, {sys_id for ids in linked.values() for sys_id in ids})

    events: list[TimelineEvent] = []
    for group, evidence in relevant:
        # Canonical identity, so the same message appearing twice in one export
        # cannot make a group look doubly correlated.
        change_ids: set[str] = set()
        for message in evidence:
            change_ids |= linked.get(message.message_id, set())

        # Exactly one, or none. Two correlated Changes is the ambiguity Phase
        # 09 deliberately suppresses rather than resolves, and choosing one
        # here would be inventing a resolution this phase has no authority for.
        related = details.get(next(iter(change_ids))) if len(change_ids) == 1 else None
        event_id = (
            f"change:{related.sys_id}:group:{group.id}" if related else f"whatsapp:{group.id}"
        )
        timestamps = [m.timestamp for m in evidence if m.timestamp]
        events.append(
            TimelineEvent(
                event_id=event_id,
                event_kind="change_backed" if related else "whatsapp_only",
                occurred_at=group.started_at or (timestamps[0] if timestamps else None),
                started_at=group.started_at,
                ended_at=group.ended_at,
                title=_title(evidence),
                digest=_digest(evidence),
                digest_kind="deterministic",
                message_count=len({m.message_id for m in evidence}),
                related_change=related,
                evidence=tuple(evidence),
            )
        )

    # Undated events last in both directions, rather than first in one of
    # them: `reverse=True` would otherwise float "we do not know when" to the
    # top of a chronology. Sorted on the identity as a final tie-break, so two
    # groups sharing a timestamp have one stable order rather than whichever
    # the database happened to return.
    dated = [event for event in events if event.occurred_at is not None]
    undated = [event for event in events if event.occurred_at is None]
    dated.sort(key=lambda event: (event.occurred_at, event.event_id), reverse=newest_first)
    undated.sort(key=lambda event: event.event_id)
    return dated + undated


__all__ = [
    "DIGEST_TOTAL_CHARS",
    "REJECTED_STATUS",
    "EvidenceMessage",
    "RelatedChange",
    "TimelineEvent",
    "build_timeline",
    "is_low_value",
]
