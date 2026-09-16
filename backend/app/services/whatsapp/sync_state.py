"""The WhatsApp ingestion watermark, and the rule that moves it.

The watermark is **pipeline state**, in one row, exactly as ServiceNow's
`sync_state` is. It is deliberately not a per-message column: "how far have we
ingested" is one fact, and storing it a million times would be a million copies
of the same answer.

**Three positions are tracked, and keeping them apart is the point.** There were
two, and an independent review showed what the missing one cost:

``last_source_key``
    **ingested.** The highest key whose database publication has committed.

``published_source_key``
    **projected.** The highest key the current published projection covers.
    *This* is what readers resolve. It was not stored at all: readers inferred
    the projection from "the most recently finished successful import", so an
    ingestion that succeeded and was then not grouped became the selected
    projection and took the conversation to nothing.

``search_acked_source_key``
    **indexed.** The highest key whose search publication has been
    acknowledged. It lags whenever indexing failed, which is exactly the state
    that must leave owed work behind rather than roll the database back.

The invariant is ``acked <= published <= last`` and it is **enforced here, not
assumed**. :func:`publish` refuses to publish past what is ingested, and
:func:`acknowledge_search` refuses to acknowledge past what is published - which
is the second half of the review's finding: indexing captured a boundary, did
its work, and then read the *current* ingestion watermark to decide what it had
just indexed. With ingestion advancing concurrently that acknowledged 120 for
work that covered 100, and the twenty messages in between were never indexed and
never owed again.

Callers still capture the exact boundary they are working on before they start
(see :func:`current`), and pass that exact value back. The guard here is what
makes a caller that forgets - or a future one that never knew - unable to do
damage rather than merely discouraged.

**Every position only ever moves forward.** A stale worker that began before a
newer batch committed must not be able to drag one back - so each advance is a
conditional update, not an assignment, and a refused advance is reported rather
than silently ignored.

**Reading never writes.** :func:`current` is called from every Big Project page
render and every search build, and it used to go through the same
create-on-first-use helper the writers do - which takes a row lock. A reader
that locks queues behind any ingestion transaction holding that row, so a page
would have blocked behind a long import. It was found as a hang between a test's
open arranging transaction and the indexer's own session, but the production
shape is the same and worse. Readers now take the row as it is, and an absent
row is an answer - "nothing has been ingested" - rather than something to create.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, datetime

from sqlalchemy import select, update
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session

from app.core.logging import get_logger
from app.models.whatsapp import DEFAULT_STREAM, WhatsAppSyncState
from app.services.whatsapp.source_key import EMPTY_WATERMARK

logger = get_logger(__name__)

COMPONENT = "whatsapp_sync_state"


@dataclass(frozen=True)
class Watermark:
    """Where each stage of the pipeline has reached."""

    last_source_key: int
    published_source_key: int
    search_acked_source_key: int
    last_batch_id: int | None = None
    semantics: str | None = None
    published_at: datetime | None = None

    @property
    def projection_owes_work(self) -> bool:
        """Whether grouping is behind what ingestion has committed.

        The stage a crash between ingestion and grouping leaves behind, and the
        one that has to be executed before the search stage rather than instead
        of it.
        """
        return self.published_source_key < self.last_source_key

    @property
    def search_owes_work(self) -> bool:
        """Whether indexing is behind the **published projection**.

        Against ``published_source_key``, never ``last_source_key``. Measuring
        the index against ingestion would make the scheduler try to index
        messages that have not been grouped yet - which is the same confusion,
        approached from the other end: there is nothing to index until there is
        a projection.
        """
        return self.search_acked_source_key < self.published_source_key

    @property
    def has_projection(self) -> bool:
        """Whether anything has ever been published."""
        return self.published_source_key > EMPTY_WATERMARK


def _row(session: Session, stream: str = DEFAULT_STREAM) -> WhatsAppSyncState:
    """The state row for this stream, **created on first use**.

    ``ON CONFLICT DO NOTHING`` then read, rather than "check then insert": two
    processes starting at once would both see "absent" and both insert.

    **For writers only.** It takes a row lock, so a reader that went through it
    would block behind any ingestion transaction that had touched the row - and
    readers here are Big Project pages and search builds, which must not queue
    behind a long import. :func:`current` reads without it.
    """
    session.execute(
        insert(WhatsAppSyncState.__table__)
        .values(stream_name=stream)
        .on_conflict_do_nothing(index_elements=["stream_name"])
    )
    return session.execute(
        select(WhatsAppSyncState).where(WhatsAppSyncState.stream_name == stream)
    ).scalar_one()


def _read_row(session: Session, stream: str = DEFAULT_STREAM) -> WhatsAppSyncState | None:
    """The state row, or ``None``. Reads only; creates nothing, locks nothing."""
    return session.execute(
        select(WhatsAppSyncState).where(WhatsAppSyncState.stream_name == stream)
    ).scalar_one_or_none()


def current(session: Session, stream: str = DEFAULT_STREAM) -> Watermark:
    """How far ingestion and indexing have got.

    A stream that has never accepted anything reads as
    :data:`~app.services.whatsapp.source_key.EMPTY_WATERMARK`, so callers need
    no ``None`` special case: every real key is greater than it.
    """
    row = _read_row(session, stream)
    if row is None:
        # Nothing has ever been ingested on this stream. An answer, not a state
        # to create: this is called from every Big Project page render and every
        # search build, and a read that inserts would take a row lock on the one
        # row an ingestion transaction is holding - so a page would block behind
        # a long import, and in a test where the arranging session stays open it
        # blocks for ever. Found exactly that way.
        return Watermark(
            last_source_key=EMPTY_WATERMARK,
            published_source_key=EMPTY_WATERMARK,
            search_acked_source_key=EMPTY_WATERMARK,
        )
    return Watermark(
        last_source_key=row.last_source_key or EMPTY_WATERMARK,
        published_source_key=row.published_source_key or EMPTY_WATERMARK,
        search_acked_source_key=row.search_acked_source_key or EMPTY_WATERMARK,
        last_batch_id=row.last_batch_id,
        semantics=row.semantics,
        published_at=row.published_at,
    )


def advance(
    session: Session,
    *,
    to_source_key: int,
    batch_id: int | None = None,
    semantics: str | None = None,
    stream: str = DEFAULT_STREAM,
) -> bool:
    """Move the database watermark forward. Returns whether it moved.

    **Conditional, not assigned.** The update carries
    ``WHERE last_source_key IS NULL OR last_source_key < :to``, so a worker
    holding an older boundary cannot overwrite a newer one that committed while
    it was running. That is the whole stale-writer defence, and it lives in the
    statement rather than in a check the caller could forget.

    Called inside the caller's transaction, deliberately: the watermark and the
    messages it describes commit together or not at all. A watermark that
    advanced without its rows would declare messages ingested that are not
    there, and the next upload would skip them for ever.
    """
    if to_source_key <= EMPTY_WATERMARK:
        return False

    _row(session, stream)  # ensure it exists
    values: dict[str, object] = {"last_source_key": to_source_key}
    if batch_id is not None:
        values["last_batch_id"] = batch_id
    if semantics is not None:
        values["semantics"] = semantics

    result = session.execute(
        update(WhatsAppSyncState.__table__)
        .where(
            WhatsAppSyncState.__table__.c.stream_name == stream,
            (WhatsAppSyncState.__table__.c.last_source_key.is_(None))
            | (WhatsAppSyncState.__table__.c.last_source_key < to_source_key),
        )
        .values(**values)
    )
    moved = bool(result.rowcount)
    if not moved:
        logger.warning(
            "whatsapp_watermark_not_advanced",
            extra={
                "component": COMPONENT,
                "reason": "a newer boundary is already published",
                "attempted": to_source_key,
            },
        )
    return moved


def publish(
    session: Session,
    *,
    to_source_key: int,
    stream: str = DEFAULT_STREAM,
    published_at: datetime | None = None,
) -> bool:
    """Record that the projection now covers ``to_source_key``. Returns whether it moved.

    **This is the moment a projection becomes current**, and it is deliberately
    a separate call from :func:`advance`. Ingesting says bytes are stored;
    publishing says groups exist for them and readers may resolve them. Between
    the two the previous projection stays current, which is the whole of the
    fix: a grouping run that fails simply never reaches this call, and the page
    keeps showing what it showed before.

    Called inside the caller's transaction, together with the group rows it
    describes, so the two commit or fail as one. A boundary that moved without
    its groups would point readers at a projection that does not exist.

    Refuses to publish past what has been ingested. There is no legitimate way
    to have grouped messages that were never stored, so a request to do so is a
    caller bug and is reported rather than written.
    """
    if to_source_key <= EMPTY_WATERMARK:
        return False

    row = _row(session, stream)
    ingested = row.last_source_key or EMPTY_WATERMARK
    if to_source_key > ingested:
        logger.warning(
            "whatsapp_publication_refused",
            extra={
                "component": COMPONENT,
                "reason": "the projection would claim messages that were never ingested",
                "attempted": to_source_key,
                "ingested": ingested,
            },
        )
        return False

    result = session.execute(
        update(WhatsAppSyncState.__table__)
        .where(
            WhatsAppSyncState.__table__.c.stream_name == stream,
            (WhatsAppSyncState.__table__.c.published_source_key.is_(None))
            | (WhatsAppSyncState.__table__.c.published_source_key < to_source_key),
        )
        .values(
            published_source_key=to_source_key,
            published_at=published_at or datetime.now(UTC),
        )
    )
    moved = bool(result.rowcount)
    if not moved:
        logger.warning(
            "whatsapp_publication_not_advanced",
            extra={
                "component": COMPONENT,
                "reason": "a newer projection is already published",
                "attempted": to_source_key,
            },
        )
    return moved


def acknowledge_search(
    session: Session, *, to_source_key: int, stream: str = DEFAULT_STREAM
) -> bool:
    """Record that indexing has caught up to ``to_source_key``.

    ``to_source_key`` must be **the exact boundary the caller proved it
    indexed**, captured before the work started. It must not be re-read from the
    watermark afterwards: an independent review reproduced a run that indexed
    projection 100, then read the current ingestion watermark - by then 120,
    because another upload had landed - and acknowledged 120. Twenty messages
    were never indexed and, because the acknowledgement had passed them, never
    owed again.

    Two things stop that now. Callers capture their target first, and this
    function **refuses to acknowledge past the published projection**: there is
    nothing to index beyond it, so an acknowledgement above it can only be a
    boundary the caller did not actually cover. A refusal is logged and
    reported, leaving the work owed, which is the safe direction - re-indexing
    something already indexed costs a cycle, while skipping it loses it.

    Separate from :func:`publish` because the two genuinely differ: a projection
    whose database work committed and whose indexing failed must leave the
    published boundary forward and this one behind, so the next cycle still owes
    the publication. Monotonic for the same reason as the others.
    """
    if to_source_key <= EMPTY_WATERMARK:
        return False

    row = _row(session, stream)
    published = row.published_source_key or EMPTY_WATERMARK
    if to_source_key > published:
        logger.warning(
            "whatsapp_search_ack_refused",
            extra={
                "component": COMPONENT,
                "reason": "the acknowledgement is beyond the published projection",
                "attempted": to_source_key,
                "published": published,
            },
        )
        return False

    result = session.execute(
        update(WhatsAppSyncState.__table__)
        .where(
            WhatsAppSyncState.__table__.c.stream_name == stream,
            (WhatsAppSyncState.__table__.c.search_acked_source_key.is_(None))
            | (WhatsAppSyncState.__table__.c.search_acked_source_key < to_source_key),
        )
        .values(search_acked_source_key=to_source_key)
    )
    return bool(result.rowcount)


__all__ = ["Watermark", "acknowledge_search", "advance", "current", "publish"]
