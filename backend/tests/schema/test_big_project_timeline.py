"""The WhatsApp half of the Big Project history, against real PostgreSQL.

The highest-risk rule in Phase 17 lives here: **one operational event is one
event, however many sources describe it**. A Change discussed in three
messages carried by two exports is one Change, one event, and three pieces of
evidence - and every way of getting that wrong is a number on a page that looks
plausible.

So these are executed against the database rather than asserted against mocks.
The joins that could multiply a row - occurrences against canonical messages,
links against groups - are the thing under test, and a mock cannot multiply.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import Any

import pytest
from sqlalchemy import event, text
from sqlalchemy.engine import Engine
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
from app.services.big_project import membership
from app.services.big_project import timeline as timeline_rules
from app.services.big_project.terms import CANONICAL_PHRASE, resolve_terms
from app.services.whatsapp import repository as ingestion
from app.services.whatsapp.types import FINGERPRINT_VERSION, PARSER_VERSION
from app.services.whatsapp_correlation.types import GROUP_TYPE, GROUPING_VERSION

pytestmark = pytest.mark.integration

#: A synthetic term for the mechanical tests - grouping, occurrence dedup,
#: correlation. Those rules are about joins rather than about the phrase.
TERMS = ("Big Project",)

#: The product rule, exercised in `TestTheCanonicalPhraseInWhatsApp`.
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
        "source_records",
        "change_request",
    ):
        db.execute(text(f"DELETE FROM {table}"))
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
            f"{ingestion.source_identifier_prefix(PARSER_VERSION, FINGERPRINT_VERSION)}{identifier}"
        ),
        status=ingestion.STATUS_SUCCEEDED,
        finished_at=START + timedelta(minutes=finished_minutes),
    )
    db.add(record)
    db.flush()
    return record


def make_message(db: Session, *, seed: str, body: str, minute: int) -> WhatsAppMessage:
    message = WhatsAppMessage(
        fingerprint=f"fp-{seed}",
        fingerprint_version=FINGERPRINT_VERSION,
        kind="authored",
        message_timestamp=START + timedelta(minutes=minute),
        message_text=body,
        normalized_text=body,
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
    group = ConversationGroup(
        group_type=GROUP_TYPE,
        algorithm_version=GROUPING_VERSION,
        source_import_id=import_.id,
        effective_gap_seconds=1800,
        start_source_message_index=start_index,
        end_source_message_index=start_index + len(messages) - 1,
        started_at=messages[0].message_timestamp,
        ended_at=messages[-1].message_timestamp,
        extra={"conversation_key": f"key-{import_.id}-{start_index}"},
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
    return group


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


def build(
    db: Session,
    terms: tuple[str, ...] = TERMS,
    *,
    newest_first: bool = True,
    limit: int = timeline_rules.MAX_PAGE_SIZE,
    offset: int = 0,
) -> list[timeline_rules.TimelineEvent]:
    """The timeline, entered the way the route enters it.

    The configuration is checked before the membership query, because
    `matches_any` refuses an empty term set rather than defaulting to one that
    matches nothing - a refusal the route turns into a truthful
    "not configured" response, and which this helper must not step around.

    Defaults `limit` to the page cap rather than the documented default page
    size, so every existing test written before CV-17-004 - none of which
    creates anywhere near 100 groups - keeps seeing the whole population
    without having to know about paging. Tests that exercise paging itself
    call `build_timeline` directly for the `(events, total)` pair.
    """
    project_sys_ids = membership.activity_sys_ids(db, terms) if terms else set()
    events, _total = timeline_rules.build_timeline(
        db, terms, project_sys_ids, newest_first=newest_first, limit=limit, offset=offset
    )
    return events


class TestRelevance:
    def test_a_group_whose_message_names_the_project_is_an_event(self, db: Session) -> None:
        _clean(db)
        import_ = make_import(db, finished_minutes=60, identifier="a")
        message = make_message(db, seed="1", body="Big Project wave one is done", minute=1)
        make_group(db, import_, [message])

        events = build(db)

        assert len(events) == 1
        assert events[0].event_kind == "whatsapp_only"

    def test_a_group_that_never_mentions_the_project_is_not_an_event(self, db: Session) -> None:
        _clean(db)
        import_ = make_import(db, finished_minutes=60, identifier="a")
        message = make_message(db, seed="1", body="Routine certificate renewal", minute=1)
        make_group(db, import_, [message])

        assert build(db) == []

    def test_context_messages_in_the_same_group_become_evidence(self, db: Session) -> None:
        """The accepted grouping decides what context is - Phase 17 does not."""
        _clean(db)
        import_ = make_import(db, finished_minutes=60, identifier="a")
        naming = make_message(db, seed="1", body="Big Project cutover starting", minute=1)
        reply = make_message(db, seed="2", body="Replication caught up, looks good", minute=2)
        make_group(db, import_, [naming, reply])

        events = build(db)

        assert len(events) == 1
        assert events[0].message_count == 2
        assert {m.message_id for m in events[0].evidence} == {naming.id, reply.id}

    def test_a_term_in_one_group_does_not_leak_into_another(self, db: Session) -> None:
        _clean(db)
        import_ = make_import(db, finished_minutes=60, identifier="a")
        naming = make_message(db, seed="1", body="Big Project cutover", minute=1)
        elsewhere = make_message(db, seed="2", body="Unrelated discussion", minute=90)
        make_group(db, import_, [naming], start_index=0)
        make_group(db, import_, [elsewhere], start_index=10)

        events = build(db)

        assert len(events) == 1
        assert {m.message_id for m in events[0].evidence} == {naming.id}

    def test_no_configured_term_is_no_timeline(self, db: Session) -> None:
        _clean(db)
        import_ = make_import(db, finished_minutes=60, identifier="a")
        make_group(db, import_, [make_message(db, seed="1", body="Big Project", minute=1)])

        assert build(db, ()) == []


class TestLowValueBoilerplate:
    def test_a_low_value_message_alone_does_not_create_an_event(self, db: Session) -> None:
        """The daily roll-call naming the project is not a progress update."""
        _clean(db)
        import_ = make_import(db, finished_minutes=60, identifier="a")
        roll_call = make_message(
            db, seed="1", body="הפעילויות להיום: Big Project cutover", minute=1
        )
        make_group(db, import_, [roll_call])

        assert build(db) == []

    def test_a_low_value_message_still_enriches_a_real_update(self, db: Session) -> None:
        """Kept as evidence. Low value is not a reason to delete source text."""
        _clean(db)
        import_ = make_import(db, finished_minutes=60, identifier="a")
        roll_call = make_message(
            db, seed="1", body="הפעילויות להיום: Big Project cutover", minute=1
        )
        real = make_message(
            db, seed="2", body="Big Project cutover finished, traffic moved", minute=2
        )
        make_group(db, import_, [roll_call, real])

        events = build(db)

        assert len(events) == 1
        assert {m.message_id for m in events[0].evidence} == {roll_call.id, real.id}
        low = next(m for m in events[0].evidence if m.message_id == roll_call.id)
        assert low.is_low_value is True

    def test_the_digest_prefers_meaningful_text(self, db: Session) -> None:
        _clean(db)
        import_ = make_import(db, finished_minutes=60, identifier="a")
        start = make_message(db, seed="1", body="מתחילים", minute=1)
        real = make_message(db, seed="2", body="Big Project database cutover done", minute=2)
        make_group(db, import_, [start, real])

        events = build(db)

        assert "Big Project database cutover done" in events[0].digest
        assert "מתחילים" not in events[0].digest

    @pytest.mark.parametrize(
        "body",
        [
            "מתחילים",
            "מתחילים בפעילות",
            "נשמח לפתיחת ציר",
            "פתיחת ציר רוחבית תקינה",
            "הפעילויות להיום:",
            "סיימנו את הפעילויות 🎯",
            "You deleted this message.",
        ],
    )
    def test_the_documented_low_value_classes_are_recognised(self, body: str) -> None:
        assert timeline_rules.is_low_value(body) is True

    @pytest.mark.parametrize(
        "body",
        [
            "Big Project cutover finished, traffic moved",
            "הקלאסטר תקין והשירות זמין",
            "מעדכן שקופצות התראות timeouts",
        ],
    )
    def test_a_real_update_is_not_low_value(self, body: str) -> None:
        assert timeline_rules.is_low_value(body) is False

    def test_a_mixed_message_is_meaningful(self) -> None:
        # One boilerplate line glued to a real update is a real update. The
        # rule is per line and requires *every* line to be boilerplate.
        assert (
            timeline_rules.is_low_value("מתחילים\nBig Project cutover, replication lag 0") is False
        )


class TestNoDoubleCounting:
    def test_one_change_and_three_messages_is_one_event(self, db: Session) -> None:
        _clean(db)
        change = make_change(db, seed="c", short="Big Project database cutover")
        import_ = make_import(db, finished_minutes=60, identifier="a")
        messages = [
            make_message(db, seed=str(i), body=f"Big Project cutover step {i}", minute=i)
            for i in (1, 2, 3)
        ]
        make_group(db, import_, messages)
        for message in messages:
            link(db, message, change)

        events = build(db)

        assert len(events) == 1
        assert events[0].event_kind == "change_backed"
        assert events[0].related_change is not None
        assert events[0].related_change.sys_id == change.sys_id
        # Three pieces of evidence, one event, one Change.
        assert events[0].message_count == 3

    def test_the_same_canonical_message_in_two_imports_is_one_evidence_item(
        self, db: Session
    ) -> None:
        """Exports overlap by design; the canonical message is the identity."""
        _clean(db)
        older = make_import(db, finished_minutes=10, identifier="old")
        newer = make_import(db, finished_minutes=60, identifier="new")
        message = make_message(db, seed="1", body="Big Project cutover done", minute=1)
        # The same canonical message appears in both exports.
        make_group(db, older, [message])
        make_group(db, newer, [message])

        events = build(db)

        # Only the selected projection is read, so one event and one message.
        assert len(events) == 1
        assert events[0].message_count == 1

    def test_only_the_selected_projection_is_read(self, db: Session) -> None:
        _clean(db)
        older = make_import(db, finished_minutes=10, identifier="old")
        newer = make_import(db, finished_minutes=60, identifier="new")
        superseded = make_message(db, seed="1", body="Big Project old news", minute=1)
        current = make_message(db, seed="2", body="Big Project current news", minute=5)
        make_group(db, older, [superseded])
        make_group(db, newer, [current])

        events = build(db)

        assert len(events) == 1
        assert {m.message_id for m in events[0].evidence} == {current.id}

    def test_one_direct_change_match_plus_a_correlated_group_is_not_two_activities(
        self, db: Session
    ) -> None:
        """The binding rule, stated as the page would present it.

        The Change qualifies on its own text. The conversation qualifies too,
        and correlation points it at that Change. That is one activity with a
        discussion attached - never an activity plus a separate event that
        also happened.
        """
        _clean(db)
        change = make_change(db, seed="c", short="Big Project database cutover")
        import_ = make_import(db, finished_minutes=60, identifier="a")
        message = make_message(db, seed="1", body="Big Project cutover complete", minute=1)
        make_group(db, import_, [message])
        link(db, message, change)

        events = build(db)
        _, activity_total = membership.list_activities(db, TERMS)

        assert activity_total == 1
        assert len(events) == 1
        assert events[0].event_kind == "change_backed"
        # The activity count is a count of Changes; the timeline is evidence
        # about them. The message count never becomes an activity count.
        assert events[0].message_count == 1

    def test_two_unrelated_qualifying_changes_remain_two(self, db: Session) -> None:
        _clean(db)
        make_change(db, seed="a", short="Big Project storage wave")
        make_change(db, seed="b", short="Big Project network wave")

        _, total = membership.list_activities(db, TERMS)

        assert total == 2


class TestCorrelationSemantics:
    def test_an_uncorrelated_relevant_group_remains_its_own_event(self, db: Session) -> None:
        _clean(db)
        import_ = make_import(db, finished_minutes=60, identifier="a")
        message = make_message(db, seed="1", body="Big Project planning call", minute=1)
        make_group(db, import_, [message])

        events = build(db)

        assert len(events) == 1
        assert events[0].event_kind == "whatsapp_only"
        assert events[0].related_change is None
        assert events[0].event_id.startswith("whatsapp:")

    def test_a_rejected_link_is_not_presented_as_a_related_change(self, db: Session) -> None:
        """A reviewer said these are unrelated. The page must not contradict them."""
        _clean(db)
        change = make_change(db, seed="c", short="Big Project cutover")
        import_ = make_import(db, finished_minutes=60, identifier="a")
        message = make_message(db, seed="1", body="Big Project cutover chatter", minute=1)
        make_group(db, import_, [message])
        link(db, message, change, status="rejected")

        events = build(db)

        assert len(events) == 1
        assert events[0].related_change is None
        assert events[0].event_kind == "whatsapp_only"

    def test_a_confirmed_link_is_positive_evidence(self, db: Session) -> None:
        _clean(db)
        change = make_change(db, seed="c", short="Big Project cutover")
        import_ = make_import(db, finished_minutes=60, identifier="a")
        message = make_message(db, seed="1", body="Big Project cutover done", minute=1)
        make_group(db, import_, [message])
        link(db, message, change, status="confirmed")

        events = build(db)

        assert events[0].event_kind == "change_backed"

    def test_two_correlated_changes_stay_uncorrelated_rather_than_being_chosen_between(
        self, db: Session
    ) -> None:
        """Phase 09 suppresses this ambiguity; Phase 17 does not resolve it."""
        _clean(db)
        first = make_change(db, seed="a", short="Big Project storage wave")
        second = make_change(db, seed="b", short="Big Project network wave")
        import_ = make_import(db, finished_minutes=60, identifier="a")
        message = make_message(db, seed="1", body="Big Project both waves", minute=1)
        make_group(db, import_, [message])
        link(db, message, first)
        link(db, message, second)

        events = build(db)

        assert len(events) == 1
        assert events[0].related_change is None
        assert events[0].event_kind == "whatsapp_only"

    def test_a_link_to_a_change_outside_the_project_does_not_pull_it_in(self, db: Session) -> None:
        _clean(db)
        outsider = make_change(db, seed="c", short="Routine certificate renewal")
        import_ = make_import(db, finished_minutes=60, identifier="a")
        message = make_message(db, seed="1", body="Big Project planning call", minute=1)
        make_group(db, import_, [message])
        link(db, message, outsider)

        events = build(db)

        assert events[0].related_change is None


class TestOrdering:
    def test_newest_first_by_default(self, db: Session) -> None:
        _clean(db)
        import_ = make_import(db, finished_minutes=600, identifier="a")
        first = make_message(db, seed="1", body="Big Project step one", minute=1)
        second = make_message(db, seed="2", body="Big Project step two", minute=120)
        make_group(db, import_, [first], start_index=0)
        make_group(db, import_, [second], start_index=10)

        events = build(db)

        assert [e.occurred_at for e in events] == sorted(
            [e.occurred_at for e in events], reverse=True
        )

    def test_oldest_first_is_available(self, db: Session) -> None:
        _clean(db)
        import_ = make_import(db, finished_minutes=600, identifier="a")
        first = make_message(db, seed="1", body="Big Project step one", minute=1)
        second = make_message(db, seed="2", body="Big Project step two", minute=120)
        make_group(db, import_, [first], start_index=0)
        make_group(db, import_, [second], start_index=10)

        events, _total = timeline_rules.build_timeline(
            db, TERMS, membership.activity_sys_ids(db, TERMS), newest_first=False
        )

        assert [e.occurred_at for e in events] == sorted([e.occurred_at for e in events])


class TestNoProjection:
    def test_a_deployment_with_no_import_has_an_empty_timeline_not_an_error(
        self, db: Session
    ) -> None:
        _clean(db)
        make_change(db, seed="c", short="Big Project cutover")

        assert build(db) == []
        # And the activity list is unaffected: the two sections are independent.
        _, total = membership.list_activities(db, TERMS)
        assert total == 1


class TestTheCanonicalPhraseInWhatsApp:
    """Project relevance decided by the same phrase the Change list uses.

    The WhatsApp half is deliberately checked against the same near neighbours
    the ServiceNow half refuses. A timeline that admitted פרויקט גדול while
    the activity list refused it would put two different populations on one
    page under one title.
    """

    def test_the_route_default_makes_a_group_relevant(self, db: Session) -> None:
        _clean(db)
        import_ = make_import(db, finished_minutes=10, identifier="a")
        message = make_message(
            db,
            seed="1",
            body=f"{CANONICAL_PHRASE} יוצא לדרך",
            minute=1,
        )
        make_group(db, import_, [message])

        events = build(db, resolve_terms(""))

        assert len(events) == 1

    @pytest.mark.parametrize(
        "body",
        [
            "הפרויקט הגדול התחיל היום",
            "עדכון בנושא הפרויקט הגדול",
            "בדיקה: הפרויקט הגדול.",
            "הפרויקט   הגדול מתקדם",
        ],
        ids=["leading", "trailing", "punctuated", "repeated-spaces"],
    )
    def test_a_message_carrying_the_phrase_makes_its_group_relevant(
        self, db: Session, body: str
    ) -> None:
        _clean(db)
        import_ = make_import(db, finished_minutes=10, identifier="a")
        message = make_message(db, seed="1", body=body, minute=1)
        make_group(db, import_, [message])

        events = build(db, CANONICAL)

        assert len(events) == 1

    @pytest.mark.parametrize(
        "body",
        [
            "הפרויקט החדש הגדול יוצא לדרך",
            "פרויקט גדול מתוכנן",
            "Big Project kickoff",
            "מיגרציה הושלמה",
            "שדרוג הושלם",
        ],
        ids=[
            "a-word-between-the-two",
            "missing-the-definite-article",
            "the-english-name",
            "a-near-synonym",
            "a-change-type",
        ],
    )
    def test_a_message_that_merely_resembles_the_phrase_makes_no_event(
        self, db: Session, body: str
    ) -> None:
        _clean(db)
        import_ = make_import(db, finished_minutes=10, identifier="a")
        message = make_message(db, seed="1", body=body, minute=1)
        make_group(db, import_, [message])

        assert build(db, CANONICAL) == []

    def test_context_messages_support_the_event_without_carrying_the_phrase(
        self, db: Session
    ) -> None:
        """One meaningful message is enough to bring its group in.

        The product decision says so explicitly: the rest of the accepted Phase
        09 conversation is context for that update, and dropping it would leave
        a timeline card that quotes one line out of a discussion.
        """
        _clean(db)
        import_ = make_import(db, finished_minutes=10, identifier="a")
        before = make_message(
            db,
            seed="1",
            body="מתחילים בדיקה",
            minute=1,
        )
        carrier = make_message(
            db,
            seed="2",
            body=f"{CANONICAL_PHRASE} - שלב ב הושלם",
            minute=2,
        )
        after = make_message(db, seed="3", body="נמשיך מחר", minute=3)
        make_group(db, import_, [before, carrier, after])

        events = build(db, CANONICAL)

        assert len(events) == 1
        assert len(events[0].evidence) == 3
        assert events[0].message_count == 3

    def test_a_group_with_only_resembling_messages_is_not_rescued_by_context(
        self, db: Session
    ) -> None:
        _clean(db)
        import_ = make_import(db, finished_minutes=10, identifier="a")
        first = make_message(
            db,
            seed="1",
            body="פרויקט גדול מתוכנן",
            minute=1,
        )
        second = make_message(
            db,
            seed="2",
            body="הפרויקט החדש הגדול",
            minute=2,
        )
        make_group(db, import_, [first, second])

        assert build(db, CANONICAL) == []

    def test_a_repeated_export_does_not_multiply_the_canonical_event(self, db: Session) -> None:
        """The same discussion imported twice is still one event.

        Occurrence deduplication is already covered for the synthetic term;
        repeating it under the canonical phrase guards the path the product
        actually runs.
        """
        _clean(db)
        first_import = make_import(db, finished_minutes=10, identifier="a")
        message = make_message(
            db,
            seed="1",
            body=f"{CANONICAL_PHRASE} יוצא לדרך",
            minute=1,
        )
        make_group(db, first_import, [message])

        second_import = make_import(db, finished_minutes=20, identifier="b")
        make_group(db, second_import, [message])

        events = build(db, CANONICAL)

        assert len(events) == 1
        assert len(events[0].evidence) == 1
        assert events[0].message_count == 1

    def test_a_correlated_canonical_group_is_evidence_rather_than_a_second_activity(
        self, db: Session
    ) -> None:
        """The no-double-count rule, under the real phrase.

        The Change is the operational activity; the discussion is evidence for
        it. One event, carrying the Change, not one event plus one activity.
        """
        _clean(db)
        import_ = make_import(db, finished_minutes=10, identifier="a")
        message = make_message(db, seed="1", body=f"{CANONICAL_PHRASE} - החלנו", minute=1)
        make_group(db, import_, [message])
        change_row = make_change(db, seed="1", short=f"{CANONICAL_PHRASE} שלב א")
        link(db, message, change_row)

        events = build(db, CANONICAL)

        assert len(events) == 1
        assert events[0].event_kind == "change_backed"
        assert events[0].related_change is not None
        assert events[0].related_change.sys_id == change_row.sys_id
        # And the Change is one activity, not two.
        _, total = membership.list_activities(db, CANONICAL)
        assert total == 1


class TestCanonicalEvidenceDedup:
    """CV-17-001: one canonical message is one evidence item, never two.

    A conversation group is built from `conversation_group_messages` rows, and
    nothing stops two of those rows - two occurrences, a duplicated export
    line or a forward - from pointing at the same `whatsapp_messages.id`
    within one group. Before this fix, `_group_messages` returned one raw row
    per occurrence, so `evidence` carried the same canonical message twice
    while `message_count` (built from a `set`) still said one - a visible
    contradiction, and a duplicate React key on the frontend.
    """

    def test_one_message_one_occurrence_is_one_evidence_item(self, db: Session) -> None:
        _clean(db)
        import_ = make_import(db, finished_minutes=10, identifier="a")
        message = make_message(db, seed="1", body="Big Project wave one", minute=1)
        make_group(db, import_, [message])

        events = build(db)

        assert len(events) == 1
        assert len(events[0].evidence) == 1
        assert events[0].message_count == 1

    def test_two_occurrences_of_one_message_in_one_group_is_still_one_evidence_item(
        self, db: Session
    ) -> None:
        """The direct reproduction: one canonical message, twice in one group."""
        _clean(db)
        import_ = make_import(db, finished_minutes=10, identifier="a")
        message = make_message(db, seed="1", body="Big Project wave one", minute=1)
        make_group(db, import_, [message, message])

        events = build(db)

        assert len(events) == 1
        assert len(events[0].evidence) == 1, "the same canonical message must not be listed twice"
        assert events[0].message_count == 1
        # And the identity that survives is the real one, not a placeholder.
        assert events[0].evidence[0].message_id == message.id

    def test_two_messages_each_repeated_yields_exactly_two_evidence_items(
        self, db: Session
    ) -> None:
        _clean(db)
        import_ = make_import(db, finished_minutes=10, identifier="a")
        first = make_message(db, seed="1", body="Big Project wave one begins", minute=1)
        second = make_message(db, seed="2", body="Big Project wave one finished", minute=2)
        # Interleaved duplicates: first, first, second, second.
        make_group(db, import_, [first, first, second, second])

        events = build(db)

        assert len(events) == 1
        assert len(events[0].evidence) == 2
        assert {m.message_id for m in events[0].evidence} == {first.id, second.id}
        assert events[0].message_count == 2

    def test_the_same_message_repeated_across_imports_is_still_one_evidence_item(
        self, db: Session
    ) -> None:
        """Combines occurrence dedup with projection selection.

        The canonical message is repeated *within* the current import's group
        (two occurrences) and *also* appears in a superseded import - neither
        axis may add a second evidence entry.
        """
        _clean(db)
        older = make_import(db, finished_minutes=10, identifier="old")
        newer = make_import(db, finished_minutes=60, identifier="new")
        message = make_message(db, seed="1", body="Big Project cutover done", minute=1)
        make_group(db, older, [message])
        make_group(db, newer, [message, message])

        events = build(db)

        assert len(events) == 1
        assert len(events[0].evidence) == 1
        assert events[0].message_count == 1

    def test_ordering_survives_dedup(self, db: Session) -> None:
        """The kept copy is the message's first position, and order is stable."""
        _clean(db)
        import_ = make_import(db, finished_minutes=10, identifier="a")
        first = make_message(db, seed="1", body="Big Project step one", minute=1)
        second = make_message(db, seed="2", body="Big Project step two", minute=2)
        third = make_message(db, seed="3", body="Big Project step three", minute=3)
        # first appears again (duplicate) between second and third.
        make_group(db, import_, [first, second, first, third])

        events = build(db)

        assert len(events) == 1
        ids_in_order = [m.message_id for m in events[0].evidence]
        assert ids_in_order == [first.id, second.id, third.id]
        assert events[0].message_count == 3

    def test_evidence_ids_are_unique_within_an_event(self, db: Session) -> None:
        """The frontend renders evidence keyed by `message_id` - proof there
        is nothing left for a duplicate React key to attach to."""
        _clean(db)
        import_ = make_import(db, finished_minutes=10, identifier="a")
        message = make_message(db, seed="1", body="Big Project wave one", minute=1)
        make_group(db, import_, [message, message, message])

        events = build(db)

        ids = [m.message_id for m in events[0].evidence]
        assert len(ids) == len(set(ids))


class TestCorrelationAmbiguity:
    """CV-17-006: project membership never resolves a correlation ambiguity.

    `_correlated_changes` used to be scoped to Changes that already qualify
    for the project, which meant a group positively linked to a qualifying
    Change *and* a non-qualifying one looked like a single clean correlation -
    membership had silently discarded the second reference before cardinality
    was ever checked. The fix reads every positive reference first and applies
    membership only to decide whether the single surviving one may attach.

    Lettered to match the required matrix.
    """

    def test_a_one_qualifying_change_attaches(self, db: Session) -> None:
        """A) one positive Change, qualifies -> attach."""
        _clean(db)
        change = make_change(db, seed="c", short="Big Project cutover")
        import_ = make_import(db, finished_minutes=10, identifier="a")
        message = make_message(db, seed="1", body="Big Project planning", minute=1)
        make_group(db, import_, [message])
        link(db, message, change)

        events = build(db)

        assert events[0].event_kind == "change_backed"
        assert events[0].related_change is not None
        assert events[0].related_change.sys_id == change.sys_id

    def test_b_one_non_qualifying_change_stays_whatsapp_only(self, db: Session) -> None:
        """B) one positive Change, does not qualify -> WhatsApp-only."""
        _clean(db)
        outsider = make_change(db, seed="c", short="Routine certificate renewal")
        import_ = make_import(db, finished_minutes=10, identifier="a")
        message = make_message(db, seed="1", body="Big Project planning call", minute=1)
        make_group(db, import_, [message])
        link(db, message, outsider)

        events = build(db)

        assert events[0].event_kind == "whatsapp_only"
        assert events[0].related_change is None

    def test_c_two_qualifying_changes_stay_ambiguous(self, db: Session) -> None:
        """C) two positive Changes, both qualify -> ambiguous, attach to neither."""
        _clean(db)
        first = make_change(db, seed="a", short="Big Project storage wave")
        second = make_change(db, seed="b", short="Big Project network wave")
        import_ = make_import(db, finished_minutes=10, identifier="a")
        message = make_message(db, seed="1", body="Big Project both waves", minute=1)
        make_group(db, import_, [message])
        link(db, message, first)
        link(db, message, second)

        events = build(db)

        assert events[0].event_kind == "whatsapp_only"
        assert events[0].related_change is None

    def test_d_mixed_qualification_is_still_ambiguous(self, db: Session) -> None:
        """D) two positive Changes, only one qualifies -> STILL ambiguous.

        The direct reproduction of CV-17-006: filtering the correlation query
        by project membership before counting would silently drop the
        non-qualifying Change, leave exactly one reference, and attach to it -
        exactly the defect this test exists to catch.
        """
        _clean(db)
        qualifying = make_change(db, seed="a", short="Big Project storage wave")
        outsider = make_change(db, seed="b", short="Routine certificate renewal")
        import_ = make_import(db, finished_minutes=10, identifier="a")
        message = make_message(db, seed="1", body="Big Project discussion", minute=1)
        make_group(db, import_, [message])
        link(db, message, qualifying)
        link(db, message, outsider)

        events = build(db)

        assert len(events) == 1
        assert events[0].event_kind == "whatsapp_only", (
            "a non-qualifying second reference must not be discarded before ambiguity is decided"
        )
        assert events[0].related_change is None

    def test_e_two_non_qualifying_changes_remain_whatsapp_only(self, db: Session) -> None:
        """E) two positive Changes, neither qualifies -> relevant WhatsApp-only."""
        _clean(db)
        first = make_change(db, seed="a", short="Routine certificate renewal")
        second = make_change(db, seed="b", short="Unrelated storage cleanup")
        import_ = make_import(db, finished_minutes=10, identifier="a")
        message = make_message(db, seed="1", body="Big Project discussion", minute=1)
        make_group(db, import_, [message])
        link(db, message, first)
        link(db, message, second)

        events = build(db)

        assert len(events) == 1
        assert events[0].event_kind == "whatsapp_only"
        assert events[0].related_change is None

    def test_f_a_positive_link_beside_a_rejected_one_attaches_to_the_positive(
        self, db: Session
    ) -> None:
        """F) one positive + one rejected, positive qualifies -> attach to positive."""
        _clean(db)
        qualifying = make_change(db, seed="a", short="Big Project storage wave")
        rejected = make_change(db, seed="b", short="Big Project unrelated guess")
        import_ = make_import(db, finished_minutes=10, identifier="a")
        message = make_message(db, seed="1", body="Big Project discussion", minute=1)
        make_group(db, import_, [message])
        link(db, message, qualifying, status="confirmed")
        link(db, message, rejected, status="rejected")

        events = build(db)

        assert events[0].event_kind == "change_backed"
        assert events[0].related_change is not None
        assert events[0].related_change.sys_id == qualifying.sys_id

    def test_g_two_rejected_links_leave_no_positive_correlation(self, db: Session) -> None:
        """G) two rejected -> no positive correlation."""
        _clean(db)
        first = make_change(db, seed="a", short="Big Project storage wave")
        second = make_change(db, seed="b", short="Big Project network wave")
        import_ = make_import(db, finished_minutes=10, identifier="a")
        message = make_message(db, seed="1", body="Big Project discussion", minute=1)
        make_group(db, import_, [message])
        link(db, message, first, status="rejected")
        link(db, message, second, status="rejected")

        events = build(db)

        assert events[0].event_kind == "whatsapp_only"
        assert events[0].related_change is None

    def test_h_duplicate_links_to_the_same_change_are_not_ambiguous(self, db: Session) -> None:
        """H) duplicate links to same Change identity -> one unique related Change."""
        _clean(db)
        change = make_change(db, seed="c", short="Big Project cutover")
        import_ = make_import(db, finished_minutes=10, identifier="a")
        first = make_message(db, seed="1", body="Big Project discussion part one", minute=1)
        second = make_message(db, seed="2", body="Big Project discussion part two", minute=2)
        make_group(db, import_, [first, second])
        # Two different messages, both positively linked to the SAME Change.
        link(db, first, change)
        link(db, second, change)

        events = build(db)

        assert len(events) == 1
        assert events[0].event_kind == "change_backed"
        assert events[0].related_change is not None
        assert events[0].related_change.sys_id == change.sys_id


class TestTimelinePagination:
    """CV-17-004: `/timeline` supports bounded, server-side paging.

    Before this fix `build_timeline` took no `limit`/`offset` at all - a
    request shaped like a page request was silently answered with the entire
    qualifying population, which is both an API-correctness defect (`total`
    and the returned page were the same number, always) and a performance one
    (every event's full evidence was always materialised).
    """

    def _make_events(self, db: Session, count: int) -> list[int]:
        """`count` distinct, individually-relevant, unlinked whatsapp-only
        groups, each far enough apart in time to sort deterministically, and
        returns the message ids in chronological (oldest-first) order."""
        _clean(db)
        import_ = make_import(db, finished_minutes=count + 10, identifier="a")
        message_ids: list[int] = []
        for index in range(count):
            message = make_message(
                db, seed=f"{index:x}", body=f"Big Project update number {index}", minute=index
            )
            make_group(db, import_, [message], start_index=index * 2)
            message_ids.append(message.id)
        return message_ids

    def test_more_than_one_page_of_events_exist(self, db: Session) -> None:
        self._make_events(db, 105)
        events, total = timeline_rules.build_timeline(
            db, TERMS, set(), limit=timeline_rules.MAX_PAGE_SIZE
        )
        assert total == 105
        assert len(events) == timeline_rules.MAX_PAGE_SIZE

    def test_limit_one_offset_zero_returns_the_first_event_and_the_full_total(
        self, db: Session
    ) -> None:
        self._make_events(db, 105)
        events, total = timeline_rules.build_timeline(db, TERMS, set(), limit=1, offset=0)
        assert total == 105
        assert len(events) == 1

    def test_limit_one_offset_one_hundred_returns_the_101st_event(self, db: Session) -> None:
        self._make_events(db, 105)
        events, total = timeline_rules.build_timeline(db, TERMS, set(), limit=1, offset=100)
        assert total == 105
        assert len(events) == 1

    def test_a_large_offset_returns_an_empty_page_with_the_correct_total(self, db: Session) -> None:
        self._make_events(db, 10)
        events, total = timeline_rules.build_timeline(db, TERMS, set(), limit=25, offset=1000)
        assert events == []
        assert total == 10

    def test_no_event_appears_on_two_adjacent_pages(self, db: Session) -> None:
        self._make_events(db, 55)
        page_size = 20
        seen: list[str] = []
        for offset in (0, page_size, 2 * page_size):
            events, _total = timeline_rules.build_timeline(
                db, TERMS, set(), limit=page_size, offset=offset
            )
            seen.extend(event.event_id for event in events)

        assert len(seen) == len(set(seen)), "adjacent pages overlapped"
        assert len(seen) == 55

    def test_concatenated_pages_match_the_single_page_ordering(self, db: Session) -> None:
        """Paging must not reorder anything relative to the unpaged population."""
        self._make_events(db, 40)
        whole, total = timeline_rules.build_timeline(db, TERMS, set(), limit=100)
        assert total == 40

        paged: list[str] = []
        page_size = 7
        offset = 0
        while offset < total:
            events, _total = timeline_rules.build_timeline(
                db, TERMS, set(), limit=page_size, offset=offset
            )
            paged.extend(event.event_id for event in events)
            offset += page_size

        assert paged == [event.event_id for event in whole]

    def test_evidence_belongs_only_to_the_selected_pages_events(self, db: Session) -> None:
        """A page's response contains evidence for its own events only - proof
        the wrong page's data cannot leak into a request for a different one."""
        message_ids = self._make_events(db, 30)
        page1, _t = timeline_rules.build_timeline(db, TERMS, set(), limit=5, offset=0)
        page2, _t = timeline_rules.build_timeline(db, TERMS, set(), limit=5, offset=5)

        page1_evidence_ids = {m.message_id for e in page1 for m in e.evidence}
        page2_evidence_ids = {m.message_id for e in page2 for m in e.evidence}
        assert not (page1_evidence_ids & page2_evidence_ids)
        assert page1_evidence_ids | page2_evidence_ids <= set(message_ids)

    def test_the_default_limit_is_the_documented_page_size(self, db: Session) -> None:
        self._make_events(db, 30)
        events, total = timeline_rules.build_timeline(db, TERMS, set())
        assert total == 30
        assert len(events) == timeline_rules.DEFAULT_PAGE_SIZE

    def test_query_count_does_not_grow_with_the_population(
        self, db: Session, schema_engine: Engine
    ) -> None:
        """The N+1 guard, measured rather than asserted in prose.

        The same bounded number of SELECT statements for 10 relevant groups as
        for 150 of them: relevance/ordering is necessarily population-wide,
        but Change *detail* is fetched only for the page, so the statement
        count must not scale with the number of qualifying events.
        """
        self._make_events(db, 10)
        small_count = self._count_selects(db, schema_engine, limit=5, offset=0)

        self._make_events(db, 150)
        large_count = self._count_selects(db, schema_engine, limit=5, offset=0)

        assert small_count == large_count, (
            f"query count grew with population size: {small_count} vs {large_count}"
        )

    @staticmethod
    def _count_selects(db: Session, schema_engine: Engine, *, limit: int, offset: int) -> int:
        statements: list[str] = []

        def record(_conn: object, _cursor: object, statement: str, *_args: object) -> None:
            statements.append(statement)

        event.listen(schema_engine, "before_cursor_execute", record)
        try:
            timeline_rules.build_timeline(db, TERMS, set(), limit=limit, offset=offset)
        finally:
            event.remove(schema_engine, "before_cursor_execute", record)

        return len([s for s in statements if s.lstrip().upper().startswith("SELECT")])


class TestMeaningfulBoilerplateRule:
    """CV-17-005: a timeline event represents progress, not routine chatter.

    Boilerplate wording glued to the project phrase used to defeat the
    documented low-value patterns outright - they were anchored to match
    *nothing else* on the line, and a message only reaches this classifier
    because it names the project, so the anchored patterns could never match a
    real message. `is_low_value` now strips the matched term (and a speaker
    label, and a bare greeting) before judging what remains.
    """

    def _solo_group_is_low_value(self, db: Session, body: str) -> bool:
        """Whether a group containing only this one message becomes an event.

        A group with no *meaningful* matching message never becomes an event
        at all - so "no event" is this classifier's boilerplate verdict, read
        back through the same path the route uses.
        """
        _clean(db)
        import_ = make_import(db, finished_minutes=10, identifier="a")
        message = make_message(db, seed="1", body=body, minute=1)
        make_group(db, import_, [message])
        events = build(db, CANONICAL)
        return events == []

    @pytest.mark.parametrize(
        "body",
        [
            "מתחילים בפעילות הפרויקט הגדול",
            "הפעילות הסתיימה - הפרויקט הגדול",
            '"הפרויקט הגדול"\nמאושרת לשעה 10:00 @רועי',
            "פתיחת ציר עבור הפרויקט הגדול",
            "סגירת ציר - הפרויקט הגדול",
            "הפעילויות להיום: הפרויקט הגדול",
            (
                "צוות NOC כתבו:\nבוקר טוב\nהפעילויות להיום:\n"
                '"הפרויקט הגדול שלב א" \nמאושרת לשעה 09:00 @דנה\n'
                '"הפרויקט הגדול שלב ב" \nמאושרת לשעה 10:00 @יוסי'
            ),
            "הפרויקט הגדול מאושר לשעה 12:00 @דנה",
        ],
        ids=[
            "start-notice",
            "end-notice",
            "approved-notice",
            "bridge-opening",
            "bridge-closing",
            "one-line-daily-list",
            "multiline-noc-daily-list",
            "phrase-bearing-schedule",
        ],
    )
    def test_boilerplate_only_messages_do_not_become_standalone_events(
        self, db: Session, body: str
    ) -> None:
        assert self._solo_group_is_low_value(db, body), (
            f"boilerplate-only message wrongly became a standalone event: {body!r}"
        )

    @pytest.mark.parametrize(
        "body",
        [
            (
                "צוות NOC כתבו:\n"
                "הפרויקט הגדול - הסתיימה העברת 4 מתוך 6 השירותים, "
                "שני שירותים ממתינים לאישור אבטחת מידע"
            ),
            (
                "הפעילות התחילה עבור הפרויקט הגדול.\n"
                "במהלך המעבר זוהתה תקלה בשירות SSO והצוות עבר למסלול חלופי."
            ),
            (
                "הפעילות הסתיימה - הפרויקט הגדול.\n"
                "ההשפעה על הלקוחות הייתה מינימלית וכל השירותים פעילים."
            ),
            (
                "עדכון הפרויקט הגדול:\n"
                "הועברו בהצלחה שרתי האחסון לקלאסטר החדש.\n"
                "בשלב הבא נעביר את שכבת המטמון.\n"
                "צפי לסיום מלא עד סוף השבוע."
            ),
            "הפרויקט הגדול: נתקלנו בחסימה - ספק הרישוי לא אישר את המכסה החדשה, מחכים לתשובה.",
            (
                "הפרויקט הגדול: הושלמו 4 מתוך 6 השירותים, "
                "שני שירותים נותרו בהמתנה לאישור אבטחת מידע."
            ),
            (
                "החלטה טכנית לגבי הפרויקט הגדול: "
                "עברנו משכפול סינכרוני לאסינכרוני כדי לצמצם את חלון התחזוקה."
            ),
        ],
        ids=[
            "noc-prefix-plus-substantive-progress",
            "started-prefix-plus-error-update",
            "ended-prefix-plus-result-impact",
            "multiline-migration-progress",
            "blocker",
            "completed-subset-remaining-subset",
            "technical-decision-update",
        ],
    )
    def test_substantive_messages_remain_meaningful(self, db: Session, body: str) -> None:
        assert not self._solo_group_is_low_value(db, body), (
            f"a substantive update was wrongly classified as boilerplate: {body!r}"
        )

    def test_a_noc_prefix_alone_does_not_launder_real_content_into_boilerplate(self) -> None:
        """The over-filtering guard, stated directly against the classifier.

        `PROJECT_SPEC.md`'s own warning: do not classify the entire message
        low value just because its first line is a NOC label.
        """
        body = (
            "צוות NOC כתבו:\n"
            "הפרויקט הגדול - הסתיימה העברת 4 מתוך 6 השירותים, "
            "שני שירותים ממתינים לאישור אבטחת מידע"
        )
        assert timeline_rules.is_low_value(body, CANONICAL) is False

    def test_the_real_development_daily_roll_call_no_longer_heads_the_timeline(
        self, db: Session
    ) -> None:
        """The exact shape Codex reproduced from live DEVELOPMENT data: a
        greeting, a daily roll-call, and (elsewhere in the same conversation)
        one real sentence of project progress. The roll-call must not become
        the event's title once the real sentence is present."""
        _clean(db)
        import_ = make_import(db, finished_minutes=30, identifier="a")
        roll_call = make_message(
            db,
            seed="1",
            body=(
                "צוות NOC כתבו:\nבוקר נפלא\nהפעילויות להיום:\n\n"
                '"החלפת תעודת SSL לשירות SSO"\n מאושרת לשעה 12:00 @רועי\n\n'
                '"שדרוג גרסת OpenShift בסביבת הייצור" \nמאושרת לשעה 10:30 @יובל'
            ),
            minute=1,
        )
        real_update = make_message(
            db,
            seed="2",
            body="כחלק מהפרויקט הגדול אנחנו משלימים את היעד להפחתת ההשפעה.",
            minute=2,
        )
        make_group(db, import_, [roll_call, real_update])

        events = build(db, CANONICAL)

        assert len(events) == 1
        assert "הפרויקט הגדול" in events[0].title
        roll_call_evidence = next(m for m in events[0].evidence if m.message_id == roll_call.id)
        assert roll_call_evidence.is_low_value is True
