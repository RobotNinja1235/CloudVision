"""Reconciling stored messages with the noise policy that arrived after them.

`noise.py` keeps artefacts out at import time. It cannot do anything about rows
that were already canonical when the policy shipped, and those are the dangerous
ones: nothing about a later import mentions them, so no ordinary code path will
ever revisit them. They stay in the conversation groups, they stay in the
per-person counts, and - because the search index is built from the projection -
they stay retrievable as though somebody had written them.

So this module asks the question the importer cannot: *of the messages already
stored, which would today's policy have refused?* It answers it by running the
shipped classifier over the stored rows rather than by trusting a counter
recorded at import time, because a counter written before the policy existed
cannot report on it.

**Removal, not suppression.** A runtime filter would leave the row in every
aggregate that does not know to apply it, and `noise.py` is explicit that the
drop belongs before persistence - "a row that exists is a row something can
already have pointed at". Reconciliation therefore deletes, and the foreign keys
cascade to the occurrence and conversation-group rows that pointed at it.

**Correlation evidence is never collateral.** Those cascades include
`message_record_links`, which is a judgement someone or something made about
what a message referred to. A cleanup pass is not entitled to destroy that, so a
message carrying any link is reported and refused rather than deleted - even
though the classifier says it is noise. That is deliberately the more
conservative direction: a banner that survives is one visible row somebody can
report, and a destroyed correlation is gone with no symptom.

**The search index is not touched here.** Retiring vectors is
`reconcile_search_index`'s reverse pass, which exists precisely to notice
representations that stopped being eligible. Deleting chunks from under it would
leave its own bookkeeping describing an index that no longer exists.
"""

from __future__ import annotations

from dataclasses import dataclass, field

from sqlalchemy import delete, func, select
from sqlalchemy.orm import Session

from app.models.correlation import MessageRecordLink
from app.models.whatsapp import (
    ConversationGroupMessage,
    WhatsAppMessage,
    WhatsAppMessageOccurrence,
)
from app.services.whatsapp import noise
from app.services.whatsapp.source_key import occurred_at
from app.services.whatsapp.types import ParsedWhatsAppMessage, WhatsAppMessageKind


@dataclass(frozen=True)
class NoiseRow:
    """One stored message the current policy would not have accepted."""

    message_id: int
    category: str
    occurrences: int
    group_memberships: int
    record_links: int

    @property
    def blocked(self) -> bool:
        """Whether removing this row would destroy correlation evidence."""
        return self.record_links > 0

    def as_dict(self) -> dict[str, object]:
        return {
            "message_id": self.message_id,
            "category": self.category,
            "occurrences": self.occurrences,
            "group_memberships": self.group_memberships,
            "record_links": self.record_links,
            "blocked": self.blocked,
        }


@dataclass
class ReconcileOutcome:
    """What the pass found, and what it did about it."""

    dry_run: bool
    scanned: int = 0
    found: list[NoiseRow] = field(default_factory=list)
    removed_messages: int = 0
    removed_occurrences: int = 0
    removed_group_memberships: int = 0

    @property
    def removable(self) -> list[NoiseRow]:
        return [row for row in self.found if not row.blocked]

    @property
    def blocked(self) -> list[NoiseRow]:
        return [row for row in self.found if row.blocked]

    @property
    def by_category(self) -> dict[str, int]:
        counts: dict[str, int] = {category: 0 for category in noise.NOISE_CATEGORIES}
        for row in self.found:
            counts[row.category] = counts.get(row.category, 0) + 1
        return counts

    def as_dict(self) -> dict[str, object]:
        return {
            "dry_run": self.dry_run,
            "noise_version": noise.NOISE_VERSION,
            "scanned": self.scanned,
            "found": len(self.found),
            "removable": len(self.removable),
            "blocked": len(self.blocked),
            "by_category": self.by_category,
            "removed_messages": self.removed_messages,
            "removed_occurrences": self.removed_occurrences,
            "removed_group_memberships": self.removed_group_memberships,
        }


def _as_parsed(row) -> ParsedWhatsAppMessage:
    """A stored row in the shape the classifier judges.

    ``kind`` is reconstructed from ``sender_raw``, which is the parser's own
    definition of it - ``SYSTEM if sender_raw is None else AUTHORED`` - and the
    reason the column could be dropped rather than replaced.

    It must be reconstructed rather than assumed. `noise.classify` gates its
    membership-notice templates on a line being SYSTEM, so hardcoding AUTHORED
    here would make a stored membership notice undetectable by the very pass
    that exists to find it. And such rows do exist: the noise policy keeps any
    system line it does not positively recognise - see `noise.classify`, which
    returns "keep" when it is not certain - so a canonical row with a NULL
    sender is an ordinary thing to find, not a contradiction.
    """
    kind = WhatsAppMessageKind.SYSTEM if row.sender_raw is None else WhatsAppMessageKind.AUTHORED
    return ParsedWhatsAppMessage(
        source_message_index=0,
        source_line_start=0,
        source_line_end=0,
        timestamp_raw="",
        timestamp=occurred_at(row.source_key),
        kind=kind,
        sender_raw=row.sender_raw,
        body=row.message_text or "",
    )


#: Rows held in memory at once while scanning. Every body has to be examined -
#: the classifier is text normalisation and anchored patterns, which has no
#: SQL-side equivalent - but they do not all have to be resident at once.
SCAN_BATCH = 1000


def find_noise(session: Session) -> tuple[int, list[NoiseRow]]:
    """Every stored canonical message the current policy would refuse.

    Returns the number scanned alongside the findings, so "nothing found" can be
    told apart from "nothing looked at" - an empty corpus and a clean one are
    the same report otherwise.

    Streamed in batches rather than read whole. This pass necessarily visits
    every message, but the phase that introduced it spent its effort making the
    Big Project page stop materialising a corpus to answer a question about a
    page, and a maintenance tool that loads every body at once to find three of
    them would be the same mistake in a quieter place. Only the findings
    accumulate, and findings are meant to be rare.

    Classification and dependency counting are two passes for a mechanical
    reason: the scan streams from a server-side cursor, and issuing the count
    queries on the same session while that cursor is open interleaves statements
    on the one connection. So the stream is drained to ids first, and the counts
    run afterwards - over the findings only, which is a handful of rows.
    """
    scanned = 0
    classified: list[tuple[int, str]] = []

    stream = session.execute(
        select(
            WhatsAppMessage.id,
            WhatsAppMessage.source_key,
            WhatsAppMessage.sender_raw,
            WhatsAppMessage.message_text,
        ).order_by(WhatsAppMessage.id),
        execution_options={"yield_per": SCAN_BATCH},
    )
    for row in stream:
        scanned += 1
        category = noise.classify(_as_parsed(row))
        if category is not None:
            classified.append((int(row.id), category))

    findings = [
        NoiseRow(
            message_id=message_id,
            category=category,
            occurrences=_count(session, WhatsAppMessageOccurrence, message_id),
            group_memberships=_count(session, ConversationGroupMessage, message_id),
            record_links=_count(session, MessageRecordLink, message_id),
        )
        for message_id, category in classified
    ]
    return scanned, findings


def _count(session: Session, model, message_id: int) -> int:
    return int(
        session.execute(
            select(func.count()).select_from(model).where(model.whatsapp_message_id == message_id)
        ).scalar_one()
    )


def reconcile(session: Session, *, dry_run: bool = True) -> ReconcileOutcome:
    """Bring the stored corpus into agreement with the noise policy.

    A dry run reads and reports. A confirmed run deletes the removable rows in
    the caller's transaction, so the whole reconciliation commits or none of it
    does - a half-applied cleanup would leave conversation groups referring to
    messages that no longer exist.
    """
    scanned, findings = find_noise(session)
    outcome = ReconcileOutcome(dry_run=dry_run, scanned=scanned, found=findings)
    if dry_run:
        return outcome

    ids = [row.message_id for row in outcome.removable]
    if not ids:
        return outcome

    # Counted before the delete, because after it there is nothing left to count
    # and the report would silently claim zero dependents were affected.
    outcome.removed_occurrences = sum(row.occurrences for row in outcome.removable)
    outcome.removed_group_memberships = sum(row.group_memberships for row in outcome.removable)

    # The dependent rows are deleted explicitly rather than left to the database
    # cascade. The cascade would do it, but only the ORM-level statements are
    # visible to a session that already loaded those objects, and an explicit
    # delete is also what makes the counters above checkable against the result.
    session.execute(
        delete(ConversationGroupMessage).where(
            ConversationGroupMessage.whatsapp_message_id.in_(ids)
        )
    )
    session.execute(
        delete(WhatsAppMessageOccurrence).where(
            WhatsAppMessageOccurrence.whatsapp_message_id.in_(ids)
        )
    )
    result = session.execute(delete(WhatsAppMessage).where(WhatsAppMessage.id.in_(ids)))
    outcome.removed_messages = int(result.rowcount or 0)
    return outcome


__all__ = ["NoiseRow", "ReconcileOutcome", "find_noise", "reconcile"]
