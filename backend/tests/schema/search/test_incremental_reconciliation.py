"""F01 and RR01: reconciliation costs what changed, and retires what is current.

Two defects an independent review reproduced, both in the same pass and both
invisible to a correctness test that only asks whether the index ends up right.

**F01 - the shape of the work.** Grouping was made incremental in Phase 17.1:
an upload extends the tail group and touches nothing else. Search reconciliation
had not caught up. It asked the candidate query whether *anything* was owed and
then re-walked the entire published projection to find out what, so one edited
conversation in a corpus of eighty-one cost eighty-one documents built - each
one a join over its membership and a read of every message body behind it -
eighty of which were hashed, recognised as unchanged and thrown away. The index
was correct and the cost was O(corpus) per cycle.

The regression below is a *scale-shape* test, not a timing test. It counts
payload materialisations, which is a property of the algorithm rather than of
the machine it runs on: 80 historical groups and 1 changed group must cost
about one payload, not eighty-one.

**RR01 - the age of the authority.** Reverse reconciliation decided what to
retire from a boundary captured at the top of the pass, minutes of embedding
earlier, and publication does not wait for the search writer barrier. A worker
that captured the projection at 100 and resumed its reverse pass after
publication had reached 120 retired every document above 100: freshly published,
correctly indexed, genuinely current content, deleted by a worker holding a
stale snapshot - while the acknowledgement went on reporting a healthy index,
because acknowledgement is computed from what a worker proved it indexed rather
than from what survived afterwards.
"""

from __future__ import annotations

from collections.abc import Iterator

import pytest
from sqlalchemy import select, text
from sqlalchemy.orm import Session, sessionmaker

from app.models.search import SearchDocument
from app.models.whatsapp import ConversationGroup
from app.services.search import repository, retrieval, sources
from app.services.search import service as service_module
from app.services.search.sources import current_whatsapp_boundary
from app.services.whatsapp import sync_state
from app.services.whatsapp_correlation.types import GROUP_TYPE, GROUPING_VERSION
from tests.schema.search.conftest import (
    add_whatsapp_projection,
    builder,
    documents_of,
    service,
)

pytestmark = pytest.mark.integration

#: The review's number. Large enough that "rebuild everything" and "rebuild what
#: changed" cannot be confused for one another, small enough to stay a test.
HISTORICAL = 80


@pytest.fixture
def payloads(monkeypatch: pytest.MonkeyPatch) -> Iterator[list[int]]:
    """Every conversation payload materialised, in order, by group id.

    Counted at :func:`app.services.search.sources._conversation_messages`,
    which is the expensive half of building a conversation document: the join
    from the group's membership rows to the canonical messages, and the read of
    every message body in it. One call is one payload.

    Counting here rather than counting embeddings is the point. The freshness
    rule has always kept unchanged documents out of the embedding backend, so
    embedding counts looked perfect while the pass was rebuilding the whole
    corpus underneath them. That is exactly the defect this file exists for.
    """
    seen: list[int] = []
    original = sources._conversation_messages

    def counting(session: Session, group_id: int) -> list[tuple[str, str]]:
        seen.append(group_id)
        return original(session, group_id)

    monkeypatch.setattr(sources, "_conversation_messages", counting)
    yield seen


def add_conversations(db: Session, count: int, *, prefix: str) -> list[ConversationGroup]:
    """``count`` published conversations, each its own group."""
    groups = []
    for index in range(count):
        _, group = add_whatsapp_projection(
            db,
            identifier_suffix=f"{prefix}{index:04d}",
            bodies=[f"{prefix} conversation {index}: the payments migration continues"],
        )
        groups.append(group)
    return groups


def touch(db: Session, group: ConversationGroup, *, body: str) -> None:
    """Change one conversation's content the way a re-import would.

    The body moves and the group row's own write time moves with it, which is
    the pair the candidate query looks for: a representation whose recorded
    ``source_version`` is behind the projection row that produced it.
    """
    db.execute(
        text(
            """
            UPDATE whatsapp_messages SET message_text = :body
             WHERE id IN (SELECT whatsapp_message_id FROM conversation_group_messages
                           WHERE conversation_group_id = :group_id)
            """
        ),
        {"body": body, "group_id": group.id},
    )
    db.execute(
        text("UPDATE conversation_groups SET updated_at = now() + interval '1 hour' WHERE id = :i"),
        {"i": group.id},
    )
    db.commit()


def current_whatsapp_identities(db: Session, generation_id: int) -> set[str]:
    return {
        row.source_identity
        for row in documents_of(db, generation_id)
        if row.source_kind == "whatsapp" and row.status == repository.DOC_CURRENT
    }


def published_conversation_keys(db: Session) -> set[str]:
    """Every conversation the published projection currently contains."""
    boundary = current_whatsapp_boundary(db)
    if boundary is None:
        return set()
    rows = db.execute(
        select(ConversationGroup.extra).where(
            ConversationGroup.group_type == GROUP_TYPE,
            ConversationGroup.algorithm_version == GROUPING_VERSION,
            ConversationGroup.start_source_key.is_not(None),
            ConversationGroup.start_source_key <= boundary.published_source_key,
        )
    ).all()
    return {row[0]["conversation_key"] for row in rows if row[0]}


# -- F01 --------------------------------------------------------------------


class TestReconciliationCostsWhatChanged:
    """The scale-shape regression the review asked for."""

    def test_one_changed_conversation_in_eighty_one_costs_one_payload(
        self,
        db: Session,
        session_factory: sessionmaker[Session],
        backend,
        payloads: list[int],
    ) -> None:
        """80 historical + 1 changed => ~1 payload materialised, not 81."""
        groups = add_conversations(db, HISTORICAL, prefix="old")
        _, changed = add_whatsapp_projection(
            db, identifier_suffix="changed", bodies=["The original afternoon"]
        )
        db.commit()

        outcome = builder(session_factory, backend).build()
        assert outcome.activated
        assert len(current_whatsapp_identities(db, outcome.generation_id)) == HISTORICAL + 1

        touch(db, changed, body="A completely rewritten afternoon")
        payloads.clear()

        repaired = service(session_factory, backend).reconcile()

        assert payloads == [changed.id], (
            "reconciliation must materialise the conversation that owes work and no "
            f"other; it built {len(payloads)} of {HISTORICAL + 1}"
        )
        # And it must be the *right* one: the changed body is what got embedded.
        assert repaired.counters.embedded >= 1
        assert len(current_whatsapp_identities(db, outcome.generation_id)) == HISTORICAL + 1
        assert retrieval.search(
            session_factory, backend, "rewritten afternoon", source_kinds=("whatsapp",)
        )
        assert {group.id for group in groups}.isdisjoint(payloads)

    def test_an_unchanged_projection_materialises_nothing(
        self,
        db: Session,
        session_factory: sessionmaker[Session],
        backend,
        payloads: list[int],
    ) -> None:
        """The steady state, which is most cycles.

        Before this, an idle deployment rebuilt its whole conversation corpus on
        every scheduled reconciliation and discarded all of it.
        """
        add_conversations(db, 12, prefix="idle")
        db.commit()
        builder(session_factory, backend).build()
        payloads.clear()

        outcome = service(session_factory, backend).reconcile()

        assert payloads == []
        assert outcome.counters.embedded == 0

    def test_an_appended_conversation_costs_only_itself(
        self,
        db: Session,
        session_factory: sessionmaker[Session],
        backend,
        payloads: list[int],
    ) -> None:
        """The ordinary upload: incremental grouping, now incrementally indexed.

        A new export extends the projection rather than replacing it, so the
        historical groups are untouched - and must not be re-read.
        """
        add_conversations(db, 20, prefix="history")
        db.commit()
        builder(session_factory, backend).build()
        payloads.clear()

        _, appended = add_whatsapp_projection(
            db, identifier_suffix="appended", bodies=["A brand new afternoon arrives"]
        )
        db.commit()

        service(session_factory, backend).reconcile()

        assert payloads == [appended.id]
        assert retrieval.search(
            session_factory, backend, "brand new afternoon", source_kinds=("whatsapp",)
        )

    def test_the_reverse_pass_reads_identities_and_never_payloads(
        self,
        db: Session,
        session_factory: sessionmaker[Session],
        backend,
        payloads: list[int],
    ) -> None:
        """Retirement is allowed compact identity queries and nothing heavier.

        A superseding rebuild retires the whole previous projection here, which
        is the reverse pass doing the most work it ever does - and it still must
        not reconstruct a single historical message payload to decide it.
        """
        add_conversations(db, 15, prefix="super")
        db.commit()
        builder(session_factory, backend).build()

        add_whatsapp_projection(
            db,
            supersede=True,
            identifier_suffix="replacement",
            bodies=["One replacement conversation"],
        )
        db.commit()
        payloads.clear()

        from app.services.search.reconciliation import reconcile as run

        with session_factory() as session:
            generation = repository.active_generation(session)
            assert generation is not None
            boundary = current_whatsapp_boundary(session)
        counters = run(
            session_factory,
            generation,
            service(session_factory, backend)._indexer,
            forward=False,
            whatsapp_boundary=boundary,
        )

        assert counters.retired == 15
        assert payloads == []


# -- RR01 -------------------------------------------------------------------


class TestRetirementUsesCurrentPublicationAuthority:
    """A worker holding a stale snapshot must not retire a newer publication."""

    def test_a_stale_worker_does_not_retire_content_published_after_it_captured(
        self, db: Session, session_factory: sessionmaker[Session], backend, monkeypatch
    ) -> None:
        """The review's reproduction, in full.

        Worker A captures the published projection. Publication moves on, and
        the new conversations are indexed by a worker that saw them. A then
        resumes its reverse pass carrying the old boundary.
        """
        add_whatsapp_projection(
            db, identifier_suffix="captured", bodies=["The payments migration is starting"]
        )
        db.commit()
        outcome = builder(session_factory, backend).build()
        assert outcome.activated

        # Worker A's snapshot, taken before the pass it is still inside.
        stale = current_whatsapp_boundary(db)
        assert stale is not None

        # Publication moves: a later export appends conversations and publishes.
        _, later = add_whatsapp_projection(
            db, identifier_suffix="later", bodies=["A newer afternoon, published after A captured"]
        )
        db.commit()
        advanced = current_whatsapp_boundary(db)
        assert advanced is not None
        assert advanced.published_source_key > stale.published_source_key

        # A worker that saw the newer publication indexes it.
        service(session_factory, backend).reconcile()
        later_key = later.extra["conversation_key"]
        assert later_key in current_whatsapp_identities(db, outcome.generation_id)

        # Worker A resumes, still holding the boundary it captured.
        monkeypatch.setattr(service_module, "current_whatsapp_boundary", lambda session: stale)
        resumed = service(session_factory, backend).reconcile()

        assert resumed.reconciliation is not None
        assert resumed.reconciliation.retired == 0, (
            "a worker carrying a stale boundary retired a publication newer than itself"
        )
        survivor = next(
            row
            for row in documents_of(db, outcome.generation_id)
            if row.source_identity == later_key
        )
        assert survivor.status == repository.DOC_CURRENT
        assert retrieval.search(
            session_factory, backend, "newer afternoon", source_kinds=("whatsapp",)
        )

    def test_the_acknowledgement_stays_truthful_across_the_stale_pass(
        self, db: Session, session_factory: sessionmaker[Session], backend, monkeypatch
    ) -> None:
        """What made the old behaviour dangerous rather than merely wasteful.

        The acknowledgement records the projection a worker proved it indexed.
        Retiring documents *after* that proof left the watermark claiming
        coverage the index no longer had, and nothing owed the work again. The
        invariant asserted here is the one the acknowledgement rests on: every
        conversation in the published projection still answers.
        """
        add_whatsapp_projection(db, identifier_suffix="first", bodies=["The first afternoon"])
        db.commit()
        outcome = builder(session_factory, backend).build()
        stale = current_whatsapp_boundary(db)

        add_whatsapp_projection(db, identifier_suffix="second", bodies=["The second afternoon"])
        db.commit()
        service(session_factory, backend).reconcile()

        # The monitor's acknowledgement: captured before the work, written after.
        # Idempotent - the fixture publishes level, so this may already hold -
        # and what matters is where the watermark ends up, not who moved it.
        with session_factory() as session:
            target = sync_state.current(session).published_source_key
            sync_state.acknowledge_search(session, to_source_key=target)
            session.commit()
        assert sync_state.current(db).search_acked_source_key == target

        monkeypatch.setattr(service_module, "current_whatsapp_boundary", lambda session: stale)
        service(session_factory, backend).reconcile()

        watermark = sync_state.current(db)
        assert watermark.search_acked_source_key == watermark.published_source_key
        assert not watermark.search_owes_work
        assert current_whatsapp_identities(db, outcome.generation_id) == (
            published_conversation_keys(db)
        ), "the acknowledgement claims coverage the index must actually still have"

    def test_a_withdrawn_projection_is_still_retired(
        self, db: Session, session_factory: sessionmaker[Session], backend, monkeypatch
    ) -> None:
        """Revalidation must not become a way of never retiring anything.

        The other direction of the same re-read: if the projection a worker
        captured has since been *withdrawn*, the live authority says there is no
        published projection and everything WhatsApp-shaped goes.
        """
        add_whatsapp_projection(db, identifier_suffix="doomed", bodies=["An afternoon"])
        db.commit()
        outcome = builder(session_factory, backend).build()
        stale = current_whatsapp_boundary(db)
        assert stale is not None

        db.execute(text("UPDATE whatsapp_sync_state SET published_source_key = NULL"))
        db.commit()

        monkeypatch.setattr(service_module, "current_whatsapp_boundary", lambda session: stale)
        resumed = service(session_factory, backend).reconcile()

        assert resumed.reconciliation is not None
        assert resumed.reconciliation.retired == 1
        assert current_whatsapp_identities(db, outcome.generation_id) == set()

    def test_retirement_still_removes_a_superseded_projection(
        self, db: Session, session_factory: sessionmaker[Session], backend
    ) -> None:
        """The behaviour the reverse pass exists for, unchanged by RR01."""
        _, first = add_whatsapp_projection(
            db, identifier_suffix="before", bodies=["The payments migration is starting"]
        )
        db.commit()
        outcome = builder(session_factory, backend).build()

        add_whatsapp_projection(
            db, supersede=True, identifier_suffix="after", bodies=["A different afternoon"]
        )
        db.commit()

        counters = service(session_factory, backend).reconcile()

        assert counters.reconciliation is not None
        assert counters.reconciliation.retired == 1
        gone = next(
            row
            for row in db.execute(
                select(SearchDocument).where(
                    SearchDocument.generation_id == outcome.generation_id,
                    SearchDocument.source_identity == first.extra["conversation_key"],
                )
            )
            .scalars()
            .all()
        )
        assert gone.status == repository.DOC_STALE
