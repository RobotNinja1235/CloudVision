"""The WhatsApp half of the Big Project page, against real PostgreSQL.

Two rules carry the most risk here, and both are about counting.

**One canonical message is one item.** A message carried by two exports,
occupying three positions across two groups, is one row on this page. Every way
of getting that wrong produces a number that looks perfectly plausible, so the
joins that could multiply it - occurrences against canonical messages, group
memberships against both - are exercised against the database rather than
asserted against mocks. A mock cannot multiply a row.

**Visibility and progress meaning are different questions.** Phase 17 used one
verdict for both: a group whose only project message was routine produced no
card at all, so a day's only mention of the project could disappear from its own
history. Here every matching message is returned, once, and routineness is a
label on it. The tests below assert both halves of that separately, because
collapsing them back together is exactly the regression.

The third thing under test is cost. CV-17-004 was a page that built every
message's full payload before deciding which twenty-five to return, so the work
grew with the corpus rather than with the request. `TestBoundedWork` pins the
statement count against populations of very different sizes.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import Any

import pytest
from sqlalchemy import event, text
from sqlalchemy.engine import Engine
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.models.correlation import MessageRecordLink
from app.models.servicenow import CHANGE_TABLE, ChangeRequest
from app.models.sync import SourceImport, SourceRecord
from app.models.whatsapp import (
    ConversationGroup,
    ConversationGroupMessage,
    WhatsAppMessage,
    WhatsAppMessageOccurrence,
)
from app.schemas.time_range import OpenWindow
from app.services.big_project import membership
from app.services.big_project import messages as message_rules
from app.services.big_project.terms import CANONICAL_PHRASE, resolve_terms
from app.services.whatsapp import repository as ingestion
from app.services.whatsapp.source_key import encode
from app.services.whatsapp.types import MESSAGE_VERSION, PARSER_VERSION
from app.services.whatsapp_correlation.types import GROUP_TYPE, GROUPING_VERSION

pytestmark = pytest.mark.integration


#: Ordinals handed out per (minute, seed), so the mapping is stable and, more
#: importantly, collision-free.
_ORDINALS: dict[tuple[int, str], int] = {}


def _ordinal(minute: int, seed: str) -> int:
    """A within-second ordinal for a fixture's seed.

    Fixtures name messages with short strings (`"m3"`, `"a"`); the key needs an
    integer, because `source_key` is `(epoch_seconds << 20) | ordinal` and two
    fixtures at the same minute must stay distinct - which is exactly what the
    old `fp-{seed}` identity did.

    Not `hash(seed) % n`: that is salted per interpreter run *and* can collide,
    and two seeds colliding in one minute is a duplicate `source_key`, which
    would surface as an occasional unique-constraint failure in an unrelated
    test. Counting the seeds already seen for a minute cannot collide at all.
    """
    key = (minute, seed)
    if key not in _ORDINALS:
        _ORDINALS[key] = sum(1 for (existing, _) in _ORDINALS if existing == minute)
    return _ORDINALS[key]


#: A synthetic term for the mechanical tests - dedup, projection, correlation.
#: Those rules are about joins rather than about the phrase.
TERMS = ("Big Project",)

#: The product rule, exercised in `TestTheCanonicalPhrase`.
CANONICAL = (CANONICAL_PHRASE,)

START = datetime(2026, 6, 10, 9, tzinfo=UTC)


def _clean(db: Session) -> None:
    """Remove everything these fixtures create, in dependency order."""
    for table in (
        "message_record_links",
        "conversation_group_messages",
        "conversation_groups",
        "whatsapp_message_occurrences",
        "whatsapp_messages",
        # The published boundary goes with the projection it describes. A
        # boundary left behind would point at messages the next test deleted.
        "whatsapp_sync_state",
        "source_records",
        "change_request",
    ):
        db.execute(text(f"DELETE FROM {table}"))  # noqa: S608
    db.execute(text("DELETE FROM source_imports WHERE source_name = 'whatsapp'"))


def make_import(db: Session, *, finished_minutes: int, identifier: str) -> SourceImport:
    """A successful WhatsApp import under the active ingestion semantics.

    The identifier prefix matters: Phase 09's selector only considers imports
    written under the current parser and fingerprint versions, and this reuses
    that rule rather than restating it.
    """
    record = SourceImport(
        source_name=ingestion.SOURCE_WHATSAPP,
        source_identifier=(
            f"{ingestion.source_identifier_prefix(PARSER_VERSION, MESSAGE_VERSION)}{identifier}"
        ),
        status=ingestion.STATUS_SUCCEEDED,
        finished_at=START + timedelta(minutes=finished_minutes),
    )
    db.add(record)
    db.flush()
    return record


def make_message(
    db: Session, *, seed: str, body: str, minute: int, sender: str = "דנה"
) -> WhatsAppMessage:
    # `source_key` is the whole identity now: `(epoch_seconds << 20) | ordinal`.
    # The `seed` becomes the within-second ordinal so two fixtures at the same
    # minute stay distinct, which is what the old `fp-{seed}` did.
    message = WhatsAppMessage(
        source_key=encode(START + timedelta(minutes=minute), _ordinal(minute, seed)),
        sender_raw=sender,
        message_text=body,
    )
    db.add(message)
    db.flush()
    return message


def occur(db: Session, message: WhatsAppMessage, import_: SourceImport, index: int) -> Any:
    occurrence = WhatsAppMessageOccurrence(
        whatsapp_message_id=message.id,
        source_import_id=import_.id,
        source_message_index=index,
    )
    db.add(occurrence)
    db.flush()
    return occurrence


def make_group(
    db: Session,
    import_: SourceImport,
    messages: list[WhatsAppMessage],
    *,
    start_index: int = 0,
) -> ConversationGroup:
    """One conversation group, **and the publication that makes it current**.

    Readers resolve `whatsapp_sync_state.published_source_key`, not the newest
    successful import - so a group that exists without a published boundary is
    invisible, which is exactly the point of the change. Publishing here keeps
    every test in this file describing what it means to describe: a projection
    that has been built and published.
    """
    group = ConversationGroup(
        group_type=GROUP_TYPE,
        algorithm_version=GROUPING_VERSION,
        source_import_id=import_.id,
        effective_gap_seconds=1800,
        start_source_message_index=start_index,
        end_source_message_index=start_index + len(messages) - 1,
        # The stable identity: the first message's own key, not a position
        # within one import's stream.
        start_source_key=messages[0].source_key,
        # Decoded from the key. A group's own boundaries are still real stored
        # timestamps; what changed is that they are no longer duplicated onto
        # every message inside it.
        started_at=messages[0].occurred_at,
        ended_at=messages[-1].occurred_at,
        extra={
            "conversation_key": f"{GROUPING_VERSION}|gap=1800|start_key={messages[0].source_key}"
        },
    )
    db.add(group)
    db.flush()
    for position, message in enumerate(messages):
        occurrence = occur(db, message, import_, start_index + position)
        db.add(
            ConversationGroupMessage(
                conversation_group_id=group.id,
                whatsapp_message_id=message.id,
                whatsapp_message_occurrence_id=occurrence.id,
                position=position,
            )
        )
    db.flush()
    publish_everything(db)
    return group


def publish_everything(db: Session) -> int:
    """Advance all three boundaries to cover every stored message.

    The state a healthy deployment is in between uploads: ingested, projected
    and indexed all level. Written directly rather than through the services
    because these fixtures build a projection by hand.
    """
    highest = db.execute(text("SELECT max(source_key) FROM whatsapp_messages")).scalar_one()
    if highest is None:
        return 0
    db.execute(
        text(
            """
            INSERT INTO whatsapp_sync_state (stream_name, last_source_key,
                                             published_source_key, search_acked_source_key,
                                             published_at, created_at, updated_at)
                 VALUES ('default', :key, :key, :key, NOW(), NOW(), NOW())
            ON CONFLICT (stream_name) DO UPDATE
                    SET last_source_key = GREATEST(
                            COALESCE(whatsapp_sync_state.last_source_key, 0), :key),
                        published_source_key = GREATEST(
                            COALESCE(whatsapp_sync_state.published_source_key, 0), :key),
                        search_acked_source_key = GREATEST(
                            COALESCE(whatsapp_sync_state.search_acked_source_key, 0), :key),
                        published_at = NOW(),
                        updated_at = NOW()
            """
        ),
        {"key": int(highest)},
    )
    db.flush()
    return int(highest)


def make_change(db: Session, *, seed: str, short: str) -> ChangeRequest:
    row = ChangeRequest(
        sys_id=seed * 32,
        number=f"CHG{seed * 7}",
        short_description=short,
        sys_created_on=START,
        sys_updated_on=START,
        u_state=3,
        u_type=0,
        assignment_group="Data",
        business_service="PostgreSQL",
        start_date=START,
        end_date=START + timedelta(hours=8),
    )
    db.add(row)
    db.flush()
    return row


def link(
    db: Session,
    message: WhatsAppMessage,
    change: ChangeRequest,
    *,
    status: str = "candidate",
) -> None:
    record = db.execute(
        text("SELECT id FROM source_records WHERE source_table = :t AND source_record_id = :i"),
        {"t": CHANGE_TABLE, "i": change.sys_id},
    ).scalar_one_or_none()
    if record is None:
        source_record = SourceRecord(
            source_name="servicenow",
            source_table=CHANGE_TABLE,
            source_record_id=change.sys_id,
            source_record_number=change.number,
        )
        db.add(source_record)
        db.flush()
        record = source_record.id
    db.add(
        MessageRecordLink(
            whatsapp_message_id=message.id,
            source_record_id=record,
            correlation_status=status,
        )
    )
    db.flush()


def listing(
    db: Session,
    terms: tuple[str, ...] = TERMS,
    *,
    newest_first: bool = True,
    limit: int = message_rules.MAX_PAGE_SIZE,
    offset: int = 0,
) -> list[message_rules.ProjectMessage]:
    """The message list, entered the way the route enters it.

    Defaults `limit` to the page cap rather than the documented default, so a
    test about a rule rather than about paging sees its whole fixture without
    having to know about paging. Paging tests call the service directly for the
    `(items, total)` pair.
    """
    project_sys_ids = membership.activity_sys_ids(db, terms) if terms else set()
    items, _total = message_rules.list_project_messages(
        db, terms, project_sys_ids, newest_first=newest_first, limit=limit, offset=offset
    )
    return items


class TestVisibility:
    """Every message naming the project, and nothing else."""

    def test_a_matching_message_is_returned(self, db: Session) -> None:
        _clean(db)
        import_ = make_import(db, finished_minutes=60, identifier="a")
        message = make_message(db, seed="1", body="Big Project wave one is done", minute=1)
        make_group(db, import_, [message])

        items = listing(db)

        assert len(items) == 1
        assert items[0].message_id == message.id
        assert items[0].text == "Big Project wave one is done"

    def test_a_message_that_never_names_the_project_is_absent(self, db: Session) -> None:
        _clean(db)
        import_ = make_import(db, finished_minutes=60, identifier="a")
        message = make_message(db, seed="1", body="Routine certificate renewal", minute=1)
        make_group(db, import_, [message])

        assert listing(db) == []

    def test_context_messages_are_not_dragged_in_by_their_neighbours(self, db: Session) -> None:
        """The group model's central flaw, asserted as absence.

        Phase 17 attached a qualifying group's entire conversation as evidence,
        so one sentence about the project pulled in every unrelated message
        beside it. Here a group is how Phase 09 organises the corpus, not a unit
        of display.
        """
        _clean(db)
        import_ = make_import(db, finished_minutes=60, identifier="a")
        named = make_message(db, seed="1", body="Big Project cutover complete", minute=1)
        context = make_message(db, seed="2", body="Coffee machine is broken again", minute=2)
        make_group(db, import_, [named, context])

        items = listing(db)

        assert [m.message_id for m in items] == [named.id]

    def test_the_source_text_is_returned_unchanged(self, db: Session) -> None:
        """No digest, no excerpt, no truncation, no model."""
        _clean(db)
        import_ = make_import(db, finished_minutes=60, identifier="a")
        body = "Big Project: " + ("שירות מועבר, " * 60)
        message = make_message(db, seed="1", body=body, minute=1)
        make_group(db, import_, [message])

        [item] = listing(db)
        assert item.text == body

    def test_the_sender_is_carried(self, db: Session) -> None:
        _clean(db)
        import_ = make_import(db, finished_minutes=60, identifier="a")
        message = make_message(db, seed="1", body="Big Project done", minute=1, sender="רועי")
        make_group(db, import_, [message])

        assert listing(db)[0].sender == "רועי"

    def test_the_whole_published_projection_is_read(self, db: Session) -> None:
        """Every conversation the published boundary covers, whichever run wrote it.

        **This test used to assert the opposite**, and the opposite was the
        defect. It read "only the newest import's groups are current", which was
        true while every import carried the whole export - and became a data-loss
        bug the moment ingestion went incremental: an import is the *new*
        messages only, so the newest import's groups are the last upload's tail
        and every older conversation silently left the page.

        An independent review reproduced the same rule from the other side: a
        successful import whose grouping had not run yet became the selection,
        and the page went from one message to none.

        Authority is the published boundary now. Both of these conversations are
        below it, so both are current, and the run that happened to write each is
        provenance rather than a filter.
        """
        _clean(db)
        earlier = make_import(db, finished_minutes=10, identifier="old")
        later = make_import(db, finished_minutes=99, identifier="new")
        first = make_message(db, seed="1", body="Big Project first attempt", minute=1)
        second = make_message(db, seed="2", body="Big Project second attempt", minute=2)
        make_group(db, earlier, [first])
        make_group(db, later, [second])

        assert sorted(m.message_id for m in listing(db)) == sorted([first.id, second.id])

    def test_a_conversation_above_the_published_boundary_is_not_read(self, db: Session) -> None:
        """Ingested and grouped is not published.

        The other half of the same rule: a boundary that has not moved does not
        make new work visible, so a projection built but not yet published stays
        out of the page rather than half-appearing in it.
        """
        _clean(db)
        import_ = make_import(db, finished_minutes=60, identifier="a")
        published = make_message(db, seed="1", body="Big Project one", minute=1)
        make_group(db, import_, [published])

        # A later conversation, grouped but deliberately left unpublished.
        later = make_message(db, seed="2", body="Big Project two", minute=9)
        occurrence = occur(db, later, import_, 50)
        group = ConversationGroup(
            group_type=GROUP_TYPE,
            algorithm_version=GROUPING_VERSION,
            source_import_id=import_.id,
            effective_gap_seconds=1800,
            start_source_key=later.source_key,
            start_source_message_index=50,
            end_source_message_index=50,
            started_at=later.occurred_at,
            ended_at=later.occurred_at,
            extra={"conversation_key": f"{GROUPING_VERSION}|gap=1800|start_key={later.source_key}"},
        )
        db.add(group)
        db.flush()
        db.add(
            ConversationGroupMessage(
                conversation_group_id=group.id,
                whatsapp_message_id=later.id,
                whatsapp_message_occurrence_id=occurrence.id,
                position=0,
            )
        )
        db.flush()

        assert [m.message_id for m in listing(db)] == [published.id]


class TestCanonicalIdentity:
    """One canonical message is one item, however many times it appears."""

    def test_one_message_repeated_in_a_group_is_one_item(self, db: Session) -> None:
        _clean(db)
        import_ = make_import(db, finished_minutes=60, identifier="a")
        message = make_message(db, seed="1", body="Big Project cutover", minute=1)
        make_group(db, import_, [message, message])

        items = listing(db)

        assert len(items) == 1
        assert items[0].message_id == message.id

    def test_one_message_in_two_conversations_is_one_item(self, db: Session) -> None:
        """A message quoted into a second conversation is still one item.

        The fixture changed with the identity. It used to build two groups both
        *starting* at the same message, which is no longer a state that can
        exist: a conversation is identified by the key of its first message, so
        two groups starting at one message are one group, and
        `uq_conversation_groups_identity` refuses the second. That is a stronger
        guarantee than this test was asserting, not a weaker one.

        What is still worth pinning is the `DISTINCT`: a message reachable
        through two different conversations appears once.
        """
        _clean(db)
        import_ = make_import(db, finished_minutes=60, identifier="a")
        anchor = make_message(db, seed="1", body="Big Project cutover", minute=1)
        later = make_message(db, seed="2", body="Big Project follow up", minute=9)
        make_group(db, import_, [anchor])
        # A second conversation that also carries the first message.
        make_group(db, import_, [later, anchor], start_index=5)

        assert len(listing(db)) == 2
        assert sorted(m.message_id for m in listing(db)) == sorted([anchor.id, later.id])

    def test_two_messages_each_repeated_are_two_items(self, db: Session) -> None:
        _clean(db)
        import_ = make_import(db, finished_minutes=60, identifier="a")
        first = make_message(db, seed="1", body="Big Project stage one", minute=1)
        second = make_message(db, seed="2", body="Big Project stage two", minute=2)
        make_group(db, import_, [first, first, second, second])

        items = listing(db)

        assert len({m.message_id for m in items}) == 2
        assert len(items) == 2

    def test_the_total_counts_messages_not_occurrences(self, db: Session) -> None:
        _clean(db)
        import_ = make_import(db, finished_minutes=60, identifier="a")
        message = make_message(db, seed="1", body="Big Project cutover", minute=1)
        make_group(db, import_, [message, message, message])

        _items, total = message_rules.list_project_messages(db, TERMS, set())
        assert total == 1
        assert message_rules.count_project_messages(db, TERMS) == 1


class TestRoutineIsALabelNotAFilter:
    """CV-17-005: routine messages stay visible and are labelled.

    Every case here fails against Phase 17's behaviour, which removed the
    message from the page entirely when it was the only one its group had.
    """

    ROUTINE = (
        "הפרויקט הגדול בשעה 10:00",
        "מתחילים בפעילות הפרויקט הגדול",
        "הפעילות הסתיימה - הפרויקט הגדול",
        "הפרויקט הגדול מאושרת לשעה 12:00 @רועי",
        "נשמח לפתיחת ציר עבור הפרויקט הגדול",
        "סגירת ציר הפרויקט הגדול",
        "הפעילויות להיום: הפרויקט הגדול",
    )

    MEANINGFUL = (
        "סגירת ציר הפרויקט הגדול: הועברו 4 מתוך 6 שירותים, שני שירותים נותרו חסומים",
        "צוות NOC כתבו:\nהפרויקט הגדול - הסתיימה העברת 4 מתוך 6 השירותים,\n"
        "שני שירותים ממתינים לאישור אבטחת מידע",
        "הפעילות התחילה עבור הפרויקט הגדול.\n"
        "במהלך המעבר זוהתה תקלה בשירות SSO והצוות עבר למסלול חלופי.",
        "הפרויקט הגדול - הושלמו 12 מתוך 20 שרתים, היתר מתוכננים למחר",
        "הפרויקט הגדול חסום: אין אישור אבטחת מידע להעברת בסיס הנתונים",
        "הפרויקט הגדול - הוחלט לעבור ל-ACL ייעודי במקום החוק הגורף",
    )

    @pytest.mark.parametrize("body", ROUTINE)
    def test_a_routine_message_is_shown_and_labelled(self, db: Session, body: str) -> None:
        _clean(db)
        import_ = make_import(db, finished_minutes=60, identifier="a")
        message = make_message(db, seed="1", body=body, minute=1)
        make_group(db, import_, [message])

        items = listing(db, CANONICAL)

        assert len(items) == 1, "a routine message must still be visible"
        assert items[0].is_routine is True
        assert items[0].text == body, "its own words, unedited"

    @pytest.mark.parametrize("body", MEANINGFUL)
    def test_a_substantive_message_is_not_labelled_routine(self, db: Session, body: str) -> None:
        _clean(db)
        import_ = make_import(db, finished_minutes=60, identifier="a")
        message = make_message(db, seed="1", body=body, minute=1)
        make_group(db, import_, [message])

        items = listing(db, CANONICAL)

        assert len(items) == 1
        assert items[0].is_routine is False, f"over-filtered a real update: {body!r}"

    def test_the_multiline_noc_roll_call_is_routine(self, db: Session) -> None:
        """The real DEVELOPMENT headline that made this a finding."""
        _clean(db)
        import_ = make_import(db, finished_minutes=60, identifier="a")
        body = (
            "צוות NOC כתבו:\nבוקר נפלא\nהפעילויות להיום:\nהפרויקט הגדול - תחילת פעילות בשעה 10:00"
        )
        message = make_message(db, seed="1", body=body, minute=1)
        make_group(db, import_, [message])

        [item] = listing(db, CANONICAL)
        assert item.is_routine is True
        assert item.text == body

    def test_a_noc_prefix_does_not_launder_real_content(self, db: Session) -> None:
        """The other direction, and the one that would silence a real update."""
        _clean(db)
        import_ = make_import(db, finished_minutes=60, identifier="a")
        body = (
            "צוות NOC כתבו:\n"
            "הפרויקט הגדול - הסתיימה העברת 4 מתוך 6 השירותים, "
            "שני שירותים ממתינים לאישור אבטחת מידע"
        )
        message = make_message(db, seed="1", body=body, minute=1)
        make_group(db, import_, [message])

        [item] = listing(db, CANONICAL)
        assert item.is_routine is False

    def test_a_routine_only_day_still_has_a_page(self, db: Session) -> None:
        """Phase 17's actual defect, stated as the outcome it produced.

        A day whose only project message was routine produced no entry at all,
        so the project's history simply skipped it.
        """
        _clean(db)
        import_ = make_import(db, finished_minutes=60, identifier="a")
        message = make_message(db, seed="1", body="מתחילים בפעילות הפרויקט הגדול", minute=1)
        make_group(db, import_, [message])

        items = listing(db, CANONICAL)
        assert len(items) == 1
        assert items[0].is_routine is True


class TestCorrelationAmbiguity:
    """CV-17-006, as the lettered matrix: cardinality first, membership after."""

    def test_a_one_positive_reference_that_qualifies_attaches(self, db: Session) -> None:
        _clean(db)
        import_ = make_import(db, finished_minutes=60, identifier="a")
        change = make_change(db, seed="a", short="Big Project migration")
        message = make_message(db, seed="1", body="Big Project cutover done", minute=1)
        make_group(db, import_, [message])
        link(db, message, change)

        [item] = listing(db)
        assert item.related_change is not None
        assert item.related_change.sys_id == change.sys_id
        assert item.correlation_count == 1

    def test_b_one_positive_reference_that_does_not_qualify_stays_unattached(
        self, db: Session
    ) -> None:
        _clean(db)
        import_ = make_import(db, finished_minutes=60, identifier="a")
        change = make_change(db, seed="a", short="Unrelated certificate renewal")
        message = make_message(db, seed="1", body="Big Project cutover done", minute=1)
        make_group(db, import_, [message])
        link(db, message, change)

        [item] = listing(db)
        assert item.related_change is None
        assert item.correlation_count == 1

    def test_c_two_qualifying_references_are_ambiguous(self, db: Session) -> None:
        _clean(db)
        import_ = make_import(db, finished_minutes=60, identifier="a")
        first = make_change(db, seed="a", short="Big Project migration one")
        second = make_change(db, seed="b", short="Big Project migration two")
        message = make_message(db, seed="1", body="Big Project cutover done", minute=1)
        make_group(db, import_, [message])
        link(db, message, first)
        link(db, message, second)

        [item] = listing(db)
        assert item.related_change is None, "two references must not resolve to one"
        assert item.correlation_count == 2

    def test_d_mixed_qualification_is_still_ambiguous(self, db: Session) -> None:
        """The regression CV-17-006 named.

        Filtering the non-qualifying Change out first leaves exactly one
        candidate and a page that confidently claims a single correlation.
        Membership does not get to resolve what Phase 09 declined to.
        """
        _clean(db)
        import_ = make_import(db, finished_minutes=60, identifier="a")
        qualifying = make_change(db, seed="a", short="Big Project migration")
        other = make_change(db, seed="b", short="Unrelated certificate renewal")
        message = make_message(db, seed="1", body="Big Project cutover done", minute=1)
        make_group(db, import_, [message])
        link(db, message, qualifying)
        link(db, message, other)

        [item] = listing(db)
        assert item.related_change is None
        assert item.correlation_count == 2

    def test_e_two_non_qualifying_references_leave_a_visible_message(self, db: Session) -> None:
        _clean(db)
        import_ = make_import(db, finished_minutes=60, identifier="a")
        first = make_change(db, seed="a", short="Unrelated one")
        second = make_change(db, seed="b", short="Unrelated two")
        message = make_message(db, seed="1", body="Big Project cutover done", minute=1)
        make_group(db, import_, [message])
        link(db, message, first)
        link(db, message, second)

        [item] = listing(db)
        assert item.related_change is None
        assert item.correlation_count == 2

    def test_f_a_rejected_link_is_not_a_positive_reference(self, db: Session) -> None:
        _clean(db)
        import_ = make_import(db, finished_minutes=60, identifier="a")
        good = make_change(db, seed="a", short="Big Project migration")
        wrong = make_change(db, seed="b", short="Big Project mistake")
        message = make_message(db, seed="1", body="Big Project cutover done", minute=1)
        make_group(db, import_, [message])
        link(db, message, good, status="confirmed")
        link(db, message, wrong, status="rejected")

        [item] = listing(db)
        assert item.related_change is not None
        assert item.related_change.sys_id == good.sys_id
        assert item.correlation_count == 1

    def test_g_only_rejected_links_are_no_correlation(self, db: Session) -> None:
        _clean(db)
        import_ = make_import(db, finished_minutes=60, identifier="a")
        first = make_change(db, seed="a", short="Big Project migration")
        second = make_change(db, seed="b", short="Big Project other")
        message = make_message(db, seed="1", body="Big Project cutover done", minute=1)
        make_group(db, import_, [message])
        link(db, message, first, status="rejected")
        link(db, message, second, status="rejected")

        [item] = listing(db)
        assert item.related_change is None
        assert item.correlation_count == 0

    def test_h_duplicate_links_to_one_change_cannot_become_two_references(
        self, db: Session
    ) -> None:
        """One Change referenced twice is one reference, and cannot be two.

        In the message model the guarantee is structural rather than defensive:
        `uq_message_record_pair` makes a second link from one message to one
        source record impossible, so the "duplicate link" shape the group model
        had to collapse in Python cannot reach the database at all. Both halves
        are asserted - the constraint that prevents it, and the set semantics
        that would collapse it regardless of where the identities came from.
        """
        from sqlalchemy.exc import IntegrityError

        _clean(db)
        import_ = make_import(db, finished_minutes=60, identifier="a")
        change = make_change(db, seed="a", short="Big Project migration")
        message = make_message(db, seed="1", body="Big Project cutover done", minute=1)
        make_group(db, import_, [message])
        link(db, message, change, status="candidate")

        with pytest.raises(IntegrityError):
            link(db, message, change, status="confirmed")
        db.rollback()

        # And the attachment rule reads identities as a set, so even a source
        # that somehow yielded the same sys_id twice is one reference.
        assert (
            message_rules._attach_if_unambiguous({change.sys_id, change.sys_id}, {change.sys_id})
            == change.sys_id
        )


class TestOrdering:
    def test_newest_first_by_default(self, db: Session) -> None:
        _clean(db)
        import_ = make_import(db, finished_minutes=60, identifier="a")
        first = make_message(db, seed="1", body="Big Project one", minute=1)
        second = make_message(db, seed="2", body="Big Project two", minute=5)
        make_group(db, import_, [first, second])

        assert [m.message_id for m in listing(db)] == [second.id, first.id]

    def test_oldest_first_is_available(self, db: Session) -> None:
        _clean(db)
        import_ = make_import(db, finished_minutes=60, identifier="a")
        first = make_message(db, seed="1", body="Big Project one", minute=1)
        second = make_message(db, seed="2", body="Big Project two", minute=5)
        make_group(db, import_, [first, second])

        assert [m.message_id for m in listing(db, newest_first=False)] == [first.id, second.id]

    def test_a_shared_timestamp_is_broken_by_identity(self, db: Session) -> None:
        """Without a tie-break two pages can repeat a row and omit another."""
        _clean(db)
        import_ = make_import(db, finished_minutes=60, identifier="a")
        first = make_message(db, seed="1", body="Big Project one", minute=3)
        second = make_message(db, seed="2", body="Big Project two", minute=3)
        make_group(db, import_, [first, second])

        once = [m.message_id for m in listing(db)]
        twice = [m.message_id for m in listing(db)]
        assert once == twice == sorted([first.id, second.id], reverse=True)

    def test_no_message_can_be_undated(self, db: Session) -> None:
        """There is no "undated" case left to sort.

        This replaces a test that made one message's timestamp NULL and asserted
        it sorted last in both directions. That case cannot be constructed any
        more: the instant is the high bits of `source_key`, which is the row's
        identity and `NOT NULL`, so a message without a time is not a row this
        schema can hold. The ordering is therefore total by construction rather
        than by a `NULLS LAST` clause somebody has to remember - which is the
        stronger guarantee, and the reason the old test is gone rather than
        adapted.
        """
        _clean(db)
        import_ = make_import(db, finished_minutes=60, identifier="a")
        first = make_message(db, seed="1", body="Big Project one", minute=1)
        second = make_message(db, seed="2", body="Big Project two", minute=2)
        make_group(db, import_, [first, second])

        assert all(m.occurred_at is not None for m in listing(db))

        # `noc_origin` and `created_at` both carry server defaults, so the only
        # thing this row is missing is the key - the violation is the one the
        # test is about, not an unrelated column.
        with pytest.raises(IntegrityError):
            db.execute(
                text("INSERT INTO whatsapp_messages (source_key, message_text) VALUES (NULL, 'x')")
            )
        db.rollback()


class TestPaging:
    """CV-17-004's contract, as observable behaviour."""

    @staticmethod
    def _populate(db: Session, count: int) -> SourceImport:
        _clean(db)
        import_ = make_import(db, finished_minutes=60, identifier="a")
        made = [
            make_message(db, seed=f"m{index}", body=f"Big Project step {index}", minute=index)
            for index in range(count)
        ]
        # Several groups, so group membership cannot accidentally bound the page.
        for start in range(0, count, 10):
            make_group(db, import_, made[start : start + 10], start_index=start)
        return import_

    def test_the_total_is_the_population_not_the_page(self, db: Session) -> None:
        self._populate(db, 105)
        items, total = message_rules.list_project_messages(db, TERMS, set(), limit=1, offset=0)
        assert len(items) == 1
        assert total == 105

    def test_a_deep_offset_returns_its_page(self, db: Session) -> None:
        self._populate(db, 105)
        items, total = message_rules.list_project_messages(db, TERMS, set(), limit=1, offset=100)
        assert len(items) == 1
        assert total == 105

    def test_an_offset_beyond_the_end_is_empty_with_a_real_total(self, db: Session) -> None:
        self._populate(db, 40)
        items, total = message_rules.list_project_messages(db, TERMS, set(), limit=25, offset=500)
        assert items == []
        assert total == 40

    def test_the_page_size_is_capped(self, db: Session) -> None:
        self._populate(db, 150)
        items, total = message_rules.list_project_messages(db, TERMS, set(), limit=10_000)
        assert len(items) == message_rules.MAX_PAGE_SIZE
        assert total == 150

    def test_adjacent_pages_do_not_overlap(self, db: Session) -> None:
        self._populate(db, 55)
        first, _ = message_rules.list_project_messages(db, TERMS, set(), limit=25, offset=0)
        second, _ = message_rules.list_project_messages(db, TERMS, set(), limit=25, offset=25)
        assert {m.message_id for m in first} & {m.message_id for m in second} == set()

    def test_the_pages_concatenate_to_the_whole_population(self, db: Session) -> None:
        self._populate(db, 55)
        paged: list[int] = []
        for offset in range(0, 55, 10):
            page, _ = message_rules.list_project_messages(db, TERMS, set(), limit=10, offset=offset)
            paged.extend(m.message_id for m in page)
        whole = [m.message_id for m in listing(db)]
        assert paged == whole
        assert len(set(paged)) == 55


def _minutes_into(moment: datetime) -> int:
    """How many minutes after the fixtures' `START` an instant is."""
    return int((moment - START) / timedelta(minutes=1))


#: Three local-midnight boundaries, and a message at each - so a window can be
#: aimed exactly at, just before and just after a message.
DAY_ONE = datetime(2026, 6, 10, tzinfo=UTC)
DAY_TWO = datetime(2026, 6, 11, tzinfo=UTC)
DAY_THREE = datetime(2026, 6, 12, tzinfo=UTC)


class TestSearchAndWindow:
    """Free text and a date window narrow *inside* the qualified population.

    Like the sender filter, neither can widen it: a message that does not name
    the project is not on this page however well it matches a search, and a
    window is a bound on the time already encoded in `source_key`.
    """

    @staticmethod
    def _three_days(db: Session) -> dict[str, WhatsAppMessage]:
        _clean(db)
        import_ = make_import(db, finished_minutes=60, identifier="a")
        made = {
            "one": make_message(
                db, seed="1", body="Big Project day one", minute=_minutes_into(DAY_ONE)
            ),
            "two": make_message(
                db, seed="2", body="Big Project day two", minute=_minutes_into(DAY_TWO)
            ),
            "three": make_message(
                db, seed="3", body="Big Project day three", minute=_minutes_into(DAY_THREE)
            ),
        }
        make_group(db, import_, list(made.values()))
        return made

    @staticmethod
    def _ids(db: Session, terms: tuple[str, ...] = TERMS, **filters: object) -> list[int]:
        items, _ = message_rules.list_project_messages(
            db,
            terms,
            set(),
            newest_first=False,
            **filters,  # type: ignore[arg-type]
        )
        return [item.message_id for item in items]

    # -- the window --------------------------------------------------------

    def test_the_start_is_inclusive_and_the_end_is_exclusive(self, db: Session) -> None:
        made = self._three_days(db)

        window = OpenWindow(start=DAY_TWO, end=DAY_THREE)

        # A message exactly on `start` is in; one exactly on `end` is not.
        assert self._ids(db, window=window) == [made["two"].id]

    def test_adjacent_windows_tile_so_a_message_is_in_exactly_one(self, db: Session) -> None:
        made = self._three_days(db)

        first = self._ids(db, window=OpenWindow(start=DAY_ONE, end=DAY_TWO))
        second = self._ids(db, window=OpenWindow(start=DAY_TWO, end=DAY_THREE))

        assert first == [made["one"].id]
        assert second == [made["two"].id]

    def test_since_has_no_upper_bound(self, db: Session) -> None:
        made = self._three_days(db)

        assert self._ids(db, window=OpenWindow(start=DAY_TWO)) == [
            made["two"].id,
            made["three"].id,
        ]

    def test_until_has_no_lower_bound(self, db: Session) -> None:
        made = self._three_days(db)

        assert self._ids(db, window=OpenWindow(end=DAY_THREE)) == [
            made["one"].id,
            made["two"].id,
        ]

    def test_an_empty_window_filters_nothing(self, db: Session) -> None:
        made = self._three_days(db)

        assert self._ids(db, window=OpenWindow()) == [m.id for m in made.values()]

    def test_a_window_with_no_message_in_it_is_an_empty_page_with_a_zero_total(
        self, db: Session
    ) -> None:
        self._three_days(db)

        items, total = message_rules.list_project_messages(
            db,
            TERMS,
            set(),
            window=OpenWindow(start=DAY_THREE + timedelta(days=30)),
        )

        assert (items, total) == ([], 0)

    def test_an_instant_between_two_seconds_admits_only_the_seconds_after_it(
        self, db: Session
    ) -> None:
        made = self._three_days(db)

        # Half a second past day two's message: that message is before the window.
        window = OpenWindow(start=DAY_TWO + timedelta(milliseconds=500))

        assert self._ids(db, window=window) == [made["three"].id]

    def test_the_window_is_read_in_utc_whatever_zone_it_was_written_in(self, db: Session) -> None:
        from zoneinfo import ZoneInfo

        made = self._three_days(db)
        jerusalem = ZoneInfo("Asia/Jerusalem")

        # 11 June 00:00 in Jerusalem is 10 June 21:00 UTC: day one's message
        # (00:00 UTC on the tenth) is *before* it, day two's (00:00 UTC on the
        # eleventh) is inside the local day.
        window = OpenWindow(
            start=datetime(2026, 6, 11, tzinfo=jerusalem),
            end=datetime(2026, 6, 12, tzinfo=jerusalem),
        )

        assert self._ids(db, window=window) == [made["two"].id]

    def test_the_senders_offered_do_not_depend_on_the_window(self, db: Session) -> None:
        self._three_days(db)

        # `list_senders` takes no window at all: choosing a range must not strand
        # the reader without the way back to the other senders.
        assert message_rules.list_senders(db, TERMS) == ["דנה"]

    # -- free text ---------------------------------------------------------

    def test_a_search_matches_the_body_case_insensitively(self, db: Session) -> None:
        made = self._three_days(db)

        assert self._ids(db, search="DAY TWO") == [made["two"].id]

    def test_a_search_cannot_reach_outside_the_project(self, db: Session) -> None:
        _clean(db)
        import_ = make_import(db, finished_minutes=60, identifier="a")
        inside = make_message(db, seed="1", body="Big Project storage migration", minute=1)
        outside = make_message(db, seed="2", body="Storage migration, nothing else", minute=2)
        make_group(db, import_, [inside, outside])

        # Both contain "storage"; only one names the project.
        assert self._ids(db, search="storage") == [inside.id]

    def test_a_percent_or_underscore_in_a_search_is_literal(self, db: Session) -> None:
        _clean(db)
        import_ = make_import(db, finished_minutes=60, identifier="a")
        literal = make_message(db, seed="1", body="Big Project reached 100% uptime", minute=1)
        other = make_message(db, seed="2", body="Big Project reached 1000 users", minute=2)
        underscore = make_message(db, seed="3", body="Big Project host_a is back", minute=3)
        spaced = make_message(db, seed="4", body="Big Project host b is back", minute=4)
        make_group(db, import_, [literal, other, underscore, spaced])

        assert self._ids(db, search="100%") == [literal.id]
        assert self._ids(db, search="host_a") == [underscore.id]

    def test_the_whitespace_the_phrase_contract_ignores_is_ignored_in_a_search(
        self, db: Session
    ) -> None:
        _clean(db)
        import_ = make_import(db, finished_minutes=60, identifier="a")
        nbsp = make_message(db, seed="1", body="Big Project rollback\u00a0completed", minute=1)
        make_group(db, import_, [nbsp])

        # A reader types an ordinary space; a phone wrote a no-break one.
        assert self._ids(db, search="rollback completed") == [nbsp.id]

    def test_a_blank_search_is_no_search(self, db: Session) -> None:
        made = self._three_days(db)

        assert self._ids(db, search="   ") == [m.id for m in made.values()]

    # -- composition -------------------------------------------------------

    def test_a_window_and_a_search_and_a_sender_compose_and_the_total_follows(
        self, db: Session
    ) -> None:
        _clean(db)
        import_ = make_import(db, finished_minutes=60, identifier="a")
        keep = make_message(
            db, seed="1", body="Big Project backup finished", minute=_minutes_into(DAY_TWO)
        )
        wrong_sender = make_message(
            db,
            seed="2",
            body="Big Project backup finished",
            minute=_minutes_into(DAY_TWO) + 1,
            sender="רועי",
        )
        wrong_day = make_message(
            db, seed="3", body="Big Project backup finished", minute=_minutes_into(DAY_ONE)
        )
        wrong_text = make_message(
            db, seed="4", body="Big Project network drained", minute=_minutes_into(DAY_TWO) + 2
        )
        make_group(db, import_, [wrong_day, keep, wrong_sender, wrong_text])

        items, total = message_rules.list_project_messages(
            db,
            TERMS,
            set(),
            sender="דנה",
            search="backup",
            window=OpenWindow(start=DAY_TWO, end=DAY_THREE),
        )

        assert [m.message_id for m in items] == [keep.id]
        assert total == 1

    def test_the_count_honours_both(self, db: Session) -> None:
        self._three_days(db)

        assert message_rules.count_project_messages(db, TERMS) == 3
        assert (
            message_rules.count_project_messages(
                db, TERMS, search="day", window=OpenWindow(start=DAY_TWO)
            )
            == 2
        )

    def test_paging_a_filtered_population_neither_repeats_nor_drops(self, db: Session) -> None:
        _clean(db)
        import_ = make_import(db, finished_minutes=60, identifier="a")
        made = [
            make_message(
                db,
                seed=f"m{index}",
                body=f"Big Project step {index}",
                minute=_minutes_into(DAY_TWO) + index,
            )
            for index in range(7)
        ]
        before = make_message(
            db, seed="early", body="Big Project early", minute=_minutes_into(DAY_ONE)
        )
        make_group(db, import_, [before, *made])
        window = OpenWindow(start=DAY_TWO)

        paged: list[int] = []
        for offset in range(0, 7, 3):
            page, total = message_rules.list_project_messages(
                db, TERMS, set(), newest_first=False, window=window, limit=3, offset=offset
            )
            assert total == 7
            paged.extend(m.message_id for m in page)

        assert paged == [m.id for m in made]


class TestBoundedWork:
    """The heavy work must not grow with the corpus."""

    @staticmethod
    def _count_statements(db: Session, run) -> int:  # noqa: ANN001
        statements: list[str] = []

        def record(conn, cursor, statement, parameters, context, executemany):  # noqa: ANN001
            statements.append(statement)

        bind = db.get_bind()
        event.listen(bind, "before_cursor_execute", record)
        try:
            run()
        finally:
            event.remove(bind, "before_cursor_execute", record)
        return len(statements)

    def test_a_page_costs_the_same_against_ten_messages_and_two_hundred(self, db: Session) -> None:
        TestPaging._populate(db, 10)
        db.commit()
        small = self._count_statements(
            db, lambda: message_rules.list_project_messages(db, TERMS, set(), limit=5)
        )

        TestPaging._populate(db, 200)
        db.commit()
        large = self._count_statements(
            db, lambda: message_rules.list_project_messages(db, TERMS, set(), limit=5)
        )

        assert small == large, (
            f"statement count grew with the population ({small} -> {large}); "
            "the page is not bounded"
        )

    def test_a_beyond_the_end_page_fetches_no_bodies(self, db: Session) -> None:
        """Nothing heavy is built for a page with nothing on it."""
        TestPaging._populate(db, 150)
        db.commit()
        statements: list[str] = []

        def record(conn, cursor, statement, parameters, context, executemany):  # noqa: ANN001
            statements.append(statement)

        bind = db.get_bind()
        event.listen(bind, "before_cursor_execute", record)
        try:
            items, total = message_rules.list_project_messages(
                db, TERMS, set(), limit=1, offset=9_000
            )
        finally:
            event.remove(bind, "before_cursor_execute", record)

        assert items == []
        assert total == 150
        # A statement that *selects* the body, as opposed to the two that merely
        # mention the column inside the match predicate. `sender_normalized`
        # appears only in the page fetch, which makes it the discriminator.
        body_reads = [s for s in statements if "sender_normalized" in s]
        assert body_reads == [], f"fetched bodies for an empty page: {body_reads}"

    def test_a_page_of_five_out_of_a_hundred_and_five_materializes_five(self, db: Session) -> None:
        """CV-17-004 stated as the number it was reported as.

        The defect was a page of five costing a hundred and five full
        constructions - and, in the grouped form it replaced, one whole
        conversation group's evidence for each of them. The contract now is that
        a page materializes the page: five full messages, the other hundred
        counted but never built.
        """
        TestPaging._populate(db, 105)
        db.commit()

        items, total = message_rules.list_project_messages(db, TERMS, set(), limit=5, offset=0)

        assert len(items) == 5
        assert total == 105
        # Every materialized item is a real, fully-populated message rather than
        # a placeholder standing in for one - otherwise "five were built" would
        # be true of a page that shows the reader nothing.
        assert all(item.text for item in items)
        assert all(item.message_id for item in items)

    def test_matching_happens_in_the_database(self, db: Session) -> None:
        """The structural half of CV-17-004.

        If the predicate ran in Python, every message body in the projection
        would cross the wire to be matched and mostly discarded. It runs in
        PostgreSQL, so the only statement that mentions `message_text` outside
        the page fetch is the one applying the predicate.
        """
        TestPaging._populate(db, 60)
        db.commit()
        statements: list[str] = []

        def record(conn, cursor, statement, parameters, context, executemany):  # noqa: ANN001
            statements.append(" ".join(statement.split()))

        bind = db.get_bind()
        event.listen(bind, "before_cursor_execute", record)
        try:
            message_rules.list_project_messages(db, TERMS, set(), limit=5)
        finally:
            event.remove(bind, "before_cursor_execute", record)

        # The two statements that establish the population mention `message_text`
        # only inside `regexp_replace(... ) ILIKE ...` - the predicate, executed
        # by the server. Neither returns a body: their select lists are the id
        # and the source key. The only statement that *returns* one is the page
        # fetch, identified by `sender_raw`, which nothing else selects.
        population = [s for s in statements if "ILIKE" in s]
        assert len(population) == 2, f"expected a count and a page query: {population}"
        for statement in population:
            assert "sender_raw" not in statement, (
                f"the population queries must not return message bodies: {statement}"
            )

        selecting_bodies = [s for s in statements if "sender_raw" in s]
        assert len(selecting_bodies) == 1, (
            f"expected exactly one body fetch, for the page: {selecting_bodies}"
        )
        assert "IN (" in selecting_bodies[0], "the body fetch must be scoped to the page's ids"


class TestTheCanonicalPhrase:
    """The product rule: the phrase, no aliases, and no wildcard surprises."""

    def test_the_default_term_set_is_the_canonical_phrase(self) -> None:
        assert resolve_terms(None) == (CANONICAL_PHRASE,)
        assert resolve_terms("") == (CANONICAL_PHRASE,)

    def test_a_message_carrying_the_phrase_is_returned(self, db: Session) -> None:
        _clean(db)
        import_ = make_import(db, finished_minutes=60, identifier="a")
        message = make_message(
            db, seed="1", body="השלמנו את המעבר של הפרויקט הגדול לאתר החדש", minute=1
        )
        make_group(db, import_, [message])

        assert len(listing(db, CANONICAL)) == 1

    @pytest.mark.parametrize("alias", ["Big Project", "פרויקט גדול", "מיגרציה", "שדרוג"])
    def test_no_alias_is_admitted(self, db: Session, alias: str) -> None:
        _clean(db)
        import_ = make_import(db, finished_minutes=60, identifier="a")
        message = make_message(db, seed="1", body=f"השלמנו את ה{alias} לאתר החדש", minute=1)
        make_group(db, import_, [message])

        assert listing(db, CANONICAL) == []

    @pytest.mark.parametrize(
        "glue",
        [" ", "  ", "\t", "\n", " ", " "],
        ids=["space", "double-space", "tab", "newline", "nbsp", "narrow-nbsp"],
    )
    def test_the_whitespace_contract_holds_in_sql(self, db: Session, glue: str) -> None:
        """The SQL half of CV-17-003, now that matching runs in PostgreSQL.

        The predicate moved from Python to SQL in 17.1, so the NO-BREAK SPACE
        cases are re-asserted here against the real server: a locale that did
        not treat U+00A0 as space would silently drop these messages.
        """
        _clean(db)
        import_ = make_import(db, finished_minutes=60, identifier="a")
        body = f"השלמנו את המעבר של הפרויקט{glue}הגדול"
        message = make_message(db, seed="1", body=body, minute=1)
        make_group(db, import_, [message])

        assert len(listing(db, CANONICAL)) == 1, f"glue {glue!r} was not recognised"

    @pytest.mark.parametrize(
        ("term", "body", "expected"),
        [
            ("100%", "we hit 100% of the target", 1),
            ("100%", "we hit 90 of the target", 0),
            ("a_b", "the a_b service moved", 1),
            ("a_b", "the axb service moved", 0),
            ("a\\b", "the a\\b path changed", 1),
        ],
        ids=["percent-hit", "percent-miss", "underscore-hit", "underscore-miss", "backslash-hit"],
    )
    def test_wildcards_in_a_term_stay_literal(
        self, db: Session, term: str, body: str, expected: int
    ) -> None:
        """An unescaped `%` would match every message in the projection."""
        _clean(db)
        import_ = make_import(db, finished_minutes=60, identifier="a")
        message = make_message(db, seed="1", body=body, minute=1)
        make_group(db, import_, [message])

        assert len(listing(db, (term,))) == expected


class TestEmptyStates:
    def test_no_import_at_all_is_an_empty_list(self, db: Session) -> None:
        _clean(db)
        items, total = message_rules.list_project_messages(db, TERMS, set())
        assert items == []
        assert total == 0

    def test_an_import_that_never_discussed_the_project_is_empty(self, db: Session) -> None:
        _clean(db)
        import_ = make_import(db, finished_minutes=60, identifier="a")
        message = make_message(db, seed="1", body="Certificate renewal tonight", minute=1)
        make_group(db, import_, [message])

        items, total = message_rules.list_project_messages(db, TERMS, set())
        assert items == []
        assert total == 0


@pytest.fixture(autouse=True)
def _leave_clean(db: Session, schema_engine: Engine) -> Any:
    """Leave the tables these tests write empty, whatever happened."""
    yield
    _clean(db)
    db.commit()
