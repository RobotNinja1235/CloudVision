"""Reconciling stored messages with a noise policy that arrived after them.

The bug this module exists to prevent is invisible by construction. A message
stored before the policy shipped is not mentioned by any later import, so no
ordinary code path revisits it: it keeps inflating the conversation groups and
stays retrievable through search, and every unit test passes, because every
fixture is built by the importer that now filters it.

So these tests store the artefacts *directly*, the way history did, and then ask
the reconciliation what it makes of them.
"""

from __future__ import annotations

from datetime import UTC, datetime
from itertools import count as count_up
from typing import Any

import pytest
from sqlalchemy import func, select, text
from sqlalchemy.orm import Session

from app.models.correlation import MessageRecordLink
from app.models.sync import SourceImport, SourceRecord
from app.models.whatsapp import (
    ConversationGroup,
    ConversationGroupMessage,
    WhatsAppMessage,
    WhatsAppMessageOccurrence,
)
from app.services.whatsapp import noise
from app.services.whatsapp import repository as ingestion
from app.services.whatsapp.reconcile import find_noise, reconcile
from app.services.whatsapp.source_key import encode
from app.services.whatsapp.types import MESSAGE_VERSION, PARSER_VERSION

pytestmark = pytest.mark.integration

NOW = datetime(2026, 9, 14, 12, tzinfo=UTC)

BANNER = (
    "Messages and calls are end-to-end encrypted. Only people in this chat can "
    "read, listen to, or share them."
)


@pytest.fixture(autouse=True)
def _clean(db: Session) -> Any:
    def empty() -> None:
        db.rollback()
        db.execute(text("DELETE FROM message_record_links"))
        db.execute(text("DELETE FROM conversation_group_messages"))
        db.execute(text("DELETE FROM conversation_groups"))
        db.execute(text("DELETE FROM whatsapp_message_occurrences"))
        db.execute(text("DELETE FROM whatsapp_messages"))
        # `source_records` too: the linked-banner fixture creates one, and its
        # (table, record id) pair is unique - a leaked row would make the second
        # test that needs a link fail on an insert that has nothing to do with
        # what it is testing.
        db.execute(text("DELETE FROM source_records"))
        db.execute(text("DELETE FROM source_imports WHERE source_name = 'whatsapp'"))
        db.commit()

    empty()
    yield
    empty()


def an_import(db: Session) -> int:
    record = SourceImport(
        source_name=ingestion.SOURCE_WHATSAPP,
        source_identifier=(
            f"{ingestion.source_identifier_prefix(PARSER_VERSION, MESSAGE_VERSION)}reconcile"
        ),
        status=ingestion.STATUS_SUCCEEDED,
        finished_at=NOW,
    )
    db.add(record)
    db.commit()
    return int(record.id)


#: Ordinals already used at `NOW`, so each stored row gets its own key.
_ordinals = count_up()


def store(
    db: Session,
    text_body: str,
    *,
    kind: str = "authored",
    sender: str | None = "Harel Mor",
) -> int:
    """A canonical row written directly, as a pre-policy import would have.

    `kind` still reads the way the export does, but it no longer writes a
    column: the parser defines it as `SYSTEM if sender_raw is None`, so what
    records a system line is the absent sender. The callers below already pass
    `sender=None` alongside `kind="system"`, which is the same statement made
    twice - only the sender half now reaches the database.
    """
    message = WhatsAppMessage(
        source_key=encode(NOW, next(_ordinals)),
        sender_raw=None if kind == "system" else sender,
        message_text=text_body,
    )
    db.add(message)
    db.commit()
    return int(message.id)


def attach(db: Session, message_id: int, import_id: int, *, index: int) -> None:
    """Give a stored message the provenance and group membership history gave it."""
    occurrence = WhatsAppMessageOccurrence(
        whatsapp_message_id=message_id,
        source_import_id=import_id,
        source_message_index=index,
    )
    db.add(occurrence)
    db.commit()

    group = db.execute(
        select(ConversationGroup).where(ConversationGroup.source_import_id == import_id)
    ).scalar_one_or_none()
    if group is None:
        group = ConversationGroup(
            group_type="whatsapp_conversation",
            algorithm_version="whatsapp-conversation-v1",
            source_import_id=import_id,
        )
        db.add(group)
        db.commit()

    db.add(
        ConversationGroupMessage(
            conversation_group_id=group.id,
            whatsapp_message_id=message_id,
            whatsapp_message_occurrence_id=occurrence.id,
            position=index,
        )
    )
    db.commit()


def count(db: Session, model) -> int:
    return int(db.execute(select(func.count()).select_from(model)).scalar_one())


class TestWhatItFinds:
    def test_a_stored_banner_is_found(self, db: Session) -> None:
        store(db, BANNER)
        scanned, found = find_noise(db)

        assert scanned == 1
        assert [row.category for row in found] == [noise.CATEGORY_ENCRYPTION_BANNER]

    def test_a_real_message_is_never_found(self, db: Session) -> None:
        store(db, "מתחילים בפעילות התחזוקה על הפרויקט הגדול")
        store(db, "הפעילות הסתיימה בהצלחה")
        store(db, "סבב בוקר: הכול תקין")

        scanned, found = find_noise(db)

        assert scanned == 3
        assert found == []

    def test_an_authored_line_that_reads_like_a_membership_notice_is_kept(
        self, db: Session
    ) -> None:
        """The parser's verdict decides, not the words.

        Somebody writing "Dana left" in the group is reporting something. Only a
        line the parser itself read with the system grammar can be a membership
        notice, and that distinction is the whole reason a keyword list is safe
        in `noise.py` at all.
        """
        store(db, "Dana left", kind="authored", sender="Harel Mor")

        _, found = find_noise(db)

        assert found == []

    def test_a_system_membership_notice_is_found(self, db: Session) -> None:
        store(db, "Dana left", kind="system", sender=None)

        _, found = find_noise(db)

        assert [row.category for row in found] == [noise.CATEGORY_MEMBERSHIP_NOTICE]

    def test_scanned_distinguishes_a_clean_corpus_from_an_empty_one(self, db: Session) -> None:
        scanned, found = find_noise(db)
        assert (scanned, found) == (0, [])

        store(db, "הפעילות הסתיימה")
        scanned, found = find_noise(db)
        assert (scanned, found) == (1, [])


class TestDryRunChangesNothing:
    def test_a_dry_run_reports_without_deleting(self, db: Session) -> None:
        import_id = an_import(db)
        banner = store(db, BANNER)
        attach(db, banner, import_id, index=1)

        outcome = reconcile(db, dry_run=True)

        assert outcome.dry_run is True
        assert len(outcome.found) == 1
        assert outcome.removed_messages == 0
        assert count(db, WhatsAppMessage) == 1
        assert count(db, WhatsAppMessageOccurrence) == 1
        assert count(db, ConversationGroupMessage) == 1

    def test_the_dry_run_reports_the_dependents_it_would_take(self, db: Session) -> None:
        import_id = an_import(db)
        banner = store(db, BANNER)
        attach(db, banner, import_id, index=1)

        outcome = reconcile(db, dry_run=True)
        row = outcome.found[0]

        assert (row.occurrences, row.group_memberships, row.record_links) == (1, 1, 0)


class TestConfirmedRemoval:
    def test_the_banner_and_its_dependents_go(self, db: Session) -> None:
        import_id = an_import(db)
        banner = store(db, BANNER)
        keeper = store(db, "מתחילים בפעילות")
        attach(db, banner, import_id, index=1)
        attach(db, keeper, import_id, index=2)

        outcome = reconcile(db, dry_run=False)
        db.commit()

        assert outcome.removed_messages == 1
        assert outcome.removed_occurrences == 1
        assert outcome.removed_group_memberships == 1
        assert count(db, WhatsAppMessage) == 1
        assert db.get(WhatsAppMessage, banner) is None
        assert db.get(WhatsAppMessage, keeper) is not None

    def test_the_surviving_message_keeps_its_own_provenance(self, db: Session) -> None:
        """Removing one row must not disturb another's history."""
        import_id = an_import(db)
        banner = store(db, BANNER)
        keeper = store(db, "הפעילות הסתיימה")
        attach(db, banner, import_id, index=1)
        attach(db, keeper, import_id, index=2)

        reconcile(db, dry_run=False)
        db.commit()

        assert count(db, WhatsAppMessageOccurrence) == 1
        assert count(db, ConversationGroupMessage) == 1
        surviving = db.execute(select(WhatsAppMessageOccurrence.whatsapp_message_id)).scalar_one()
        assert surviving == keeper

    def test_a_clean_corpus_is_left_entirely_alone(self, db: Session) -> None:
        import_id = an_import(db)
        keeper = store(db, "סבב בוקר: הכול תקין")
        attach(db, keeper, import_id, index=1)

        outcome = reconcile(db, dry_run=False)
        db.commit()

        assert outcome.found == []
        assert outcome.removed_messages == 0
        assert count(db, WhatsAppMessage) == 1


class TestCorrelationEvidenceIsNeverCollateral:
    """The cascade would take the link; the policy must not let it.

    `message_record_links.whatsapp_message_id` is ``ON DELETE CASCADE``, so a
    delete issued without this check destroys a correlation judgement silently
    and leaves no symptom at all.
    """

    def _linked_banner(self, db: Session) -> int:
        import_id = an_import(db)
        banner = store(db, BANNER)
        attach(db, banner, import_id, index=1)
        source_record = SourceRecord(
            source_name="servicenow",
            source_table="change_request",
            source_record_id="sys-1",
            source_record_number="CHG0000001",
        )
        db.add(source_record)
        db.commit()
        db.add(
            MessageRecordLink(
                whatsapp_message_id=banner,
                source_record_id=source_record.id,
                correlation_status="confirmed",
            )
        )
        db.commit()
        return banner

    def test_a_linked_message_is_reported_as_blocked(self, db: Session) -> None:
        self._linked_banner(db)

        outcome = reconcile(db, dry_run=True)

        assert len(outcome.blocked) == 1
        assert outcome.removable == []

    def test_a_confirmed_run_refuses_to_delete_it(self, db: Session) -> None:
        banner = self._linked_banner(db)

        outcome = reconcile(db, dry_run=False)
        db.commit()

        assert outcome.removed_messages == 0
        assert db.get(WhatsAppMessage, banner) is not None
        assert count(db, MessageRecordLink) == 1

    def test_a_blocked_row_does_not_stop_an_unblocked_one(self, db: Session) -> None:
        self._linked_banner(db)
        loose = store(db, "הודעה זו נמחקה")

        outcome = reconcile(db, dry_run=False)
        db.commit()

        assert outcome.removed_messages == 1
        assert db.get(WhatsAppMessage, loose) is None
        assert len(outcome.blocked) == 1


class TestIdempotence:
    def test_running_it_twice_removes_nothing_the_second_time(self, db: Session) -> None:
        import_id = an_import(db)
        banner = store(db, BANNER)
        attach(db, banner, import_id, index=1)

        first = reconcile(db, dry_run=False)
        db.commit()
        second = reconcile(db, dry_run=False)
        db.commit()

        assert first.removed_messages == 1
        assert second.removed_messages == 0
        assert second.found == []
