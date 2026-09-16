"""Duplicate protection, provenance, correlation, organisation and DCI.

Every assertion here is about a guarantee PostgreSQL enforces. Python-level
checks are not enough: a second importer, a manual fix or a concurrent run
would bypass them.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.models import (
    ChangeStateHistory,
    ConversationGroup,
    ConversationGroupMessage,
    DciLink,
    DciObservation,
    DciSite,
    MessageRecordLink,
    OrgRelationship,
    OrgUnit,
    Person,
    SourceImport,
    SourceRecord,
    SyncRun,
    SyncState,
    Team,
    TeamMembership,
    WhatsAppMessage,
    WhatsAppMessageOccurrence,
)
from app.models.common import SOURCE_SERVICENOW, SOURCE_WHATSAPP
from app.models.servicenow import CHANGE_TABLE, INCIDENT_TABLE, ChangeRequest
from app.services.whatsapp.source_key import encode

pytestmark = pytest.mark.integration

NOW = datetime(2026, 8, 19, 12, 0, tzinfo=UTC)

#: The instant every fixture message is placed at. They are distinguished by
#: the within-second ordinal, which is what `source_key` carries it for.
MESSAGE_INSTANT = NOW


# --- factories: obviously fake data only ----------------------------------


def make_import(db: Session, identifier: str) -> SourceImport:
    record = SourceImport(
        source_name=SOURCE_WHATSAPP, source_identifier=identifier, status="succeeded"
    )
    db.add(record)
    db.flush()
    return record


#: One `source_key` per seed, so a named fixture message keeps one identity
#: however often it is referred to. `source_key` is what `fingerprint` was: the
#: canonical row's identity, and the column the unique constraint is on.
_KEYS: dict[str, int] = {}


def make_message(db: Session, seed: str, textual: str = "fake message") -> WhatsAppMessage:
    key = _KEYS.setdefault(seed, encode(MESSAGE_INSTANT, len(_KEYS)))
    message = WhatsAppMessage(source_key=key, sender_raw="דנה", message_text=textual)
    db.add(message)
    db.flush()
    return message


def make_source_record(db: Session, table: str, record_id: str, number: str) -> SourceRecord:
    record = SourceRecord(
        source_name=SOURCE_SERVICENOW,
        source_table=table,
        source_record_id=record_id,
        source_record_number=number,
    )
    db.add(record)
    db.flush()
    return record


def make_site(db: Session, key: str) -> DciSite:
    site = DciSite(site_key=key, display_name=key)
    db.add(site)
    db.flush()
    return site


class TestSyncMetadata:
    def test_one_watermark_per_source_and_table(self, db: Session) -> None:
        db.add(SyncState(source_name=SOURCE_SERVICENOW, source_table=CHANGE_TABLE))
        db.flush()

        db.add(SyncState(source_name=SOURCE_SERVICENOW, source_table=CHANGE_TABLE))
        with pytest.raises(IntegrityError):
            db.flush()

    def test_different_tables_get_independent_watermarks(self, db: Session) -> None:
        db.add(SyncState(source_name=SOURCE_SERVICENOW, source_table=CHANGE_TABLE))
        db.add(SyncState(source_name=SOURCE_SERVICENOW, source_table=INCIDENT_TABLE))

        db.flush()

    def test_the_watermark_table_ships_empty(self, db: Session) -> None:
        """Seeding a watermark would make the first sync skip older records."""
        count = db.execute(text("SELECT count(*) FROM sync_state")).scalar_one()

        assert count == 0

    def test_an_unknown_run_status_is_rejected(self, db: Session) -> None:
        db.add(SyncRun(source_name=SOURCE_SERVICENOW, run_type="incremental_sync", status="banana"))

        with pytest.raises(IntegrityError):
            db.flush()

    def test_an_unknown_run_type_is_rejected(self, db: Session) -> None:
        db.add(SyncRun(source_name=SOURCE_SERVICENOW, run_type="teleport", status="running"))

        with pytest.raises(IntegrityError):
            db.flush()

    def test_a_valid_run_records_its_watermark_window(self, db: Session) -> None:
        run = SyncRun(
            source_name=SOURCE_SERVICENOW,
            source_table=CHANGE_TABLE,
            run_type="incremental_sync",
            status="succeeded",
            watermark_from=NOW - timedelta(minutes=30),
            watermark_to=NOW,
            records_seen=5,
        )
        db.add(run)
        db.flush()

        assert run.id is not None
        assert run.extra == {} or run.extra is not None


class TestSourceRecordIdentity:
    def test_identity_is_table_scoped(self, db: Session) -> None:
        """The same sys_id in two ServiceNow tables is two different records."""
        shared = "a" * 32
        make_source_record(db, CHANGE_TABLE, shared, "CHG0001")
        make_source_record(db, INCIDENT_TABLE, shared, "INC0001")

        count = db.execute(
            text("SELECT count(*) FROM source_records WHERE source_record_id = :rid"),
            {"rid": shared},
        ).scalar_one()
        assert count == 2

    def test_duplicate_table_scoped_identity_is_rejected(self, db: Session) -> None:
        make_source_record(db, CHANGE_TABLE, "b" * 32, "CHG0002")

        make_source_record_again = SourceRecord(
            source_name=SOURCE_SERVICENOW,
            source_table=CHANGE_TABLE,
            source_record_id="b" * 32,
            source_record_number="CHG0002",
        )
        db.add(make_source_record_again)
        with pytest.raises(IntegrityError):
            db.flush()

    def test_a_record_number_may_repeat_across_tables(self, db: Session) -> None:
        """Record numbers are not globally unique, so nothing may assume it."""
        make_source_record(db, CHANGE_TABLE, "c" * 32, "NUM0001")
        make_source_record(db, INCIDENT_TABLE, "d" * 32, "NUM0001")

        db.flush()


class TestWhatsAppCanonicalVersusOccurrence:
    def test_a_duplicate_source_key_is_rejected(self, db: Session) -> None:
        """Identity is still enforced by the database, on the column that holds it.

        This was `test_duplicate_fingerprint_is_rejected`. The constraint moved
        from `fingerprint` to `source_key` with migration 0027; what it
        guarantees - one row per canonical message - did not.
        """
        first = make_message(db, "duplicate")

        db.add(
            WhatsAppMessage(
                source_key=first.source_key, sender_raw="דנה", message_text="fake message"
            )
        )
        with pytest.raises(IntegrityError):
            db.flush()

    def test_one_canonical_message_may_appear_in_several_imports(self, db: Session) -> None:
        """The overlapping-export case: provenance grows, messages do not."""
        message = make_message(db, "overlap")
        export_a = make_import(db, "fake-export-a.txt")
        export_b = make_import(db, "fake-export-b.txt")

        db.add(
            WhatsAppMessageOccurrence(
                whatsapp_message_id=message.id,
                source_import_id=export_a.id,
                source_message_index=10,
            )
        )
        db.add(
            WhatsAppMessageOccurrence(
                whatsapp_message_id=message.id,
                source_import_id=export_b.id,
                source_message_index=12,
            )
        )
        db.flush()

        canonical = db.execute(
            text("SELECT count(*) FROM whatsapp_messages WHERE source_key = :key"),
            {"key": message.source_key},
        ).scalar_one()
        occurrences = db.execute(
            text(
                "SELECT count(*) FROM whatsapp_message_occurrences WHERE whatsapp_message_id = :mid"
            ),
            {"mid": message.id},
        ).scalar_one()

        assert canonical == 1, "an overlapping export must not duplicate the message"
        assert occurrences == 2, "each import must leave its own provenance row"

    def test_the_same_position_in_the_same_import_is_rejected(self, db: Session) -> None:
        """Re-running one import cannot inflate provenance either."""
        message = make_message(db, "fp-position")
        export = make_import(db, "fake-export-c.txt")
        db.add(
            WhatsAppMessageOccurrence(
                whatsapp_message_id=message.id,
                source_import_id=export.id,
                source_message_index=10,
            )
        )
        db.flush()

        db.add(
            WhatsAppMessageOccurrence(
                whatsapp_message_id=message.id,
                source_import_id=export.id,
                source_message_index=10,
            )
        )
        with pytest.raises(IntegrityError):
            db.flush()

    def test_a_message_may_belong_to_several_conversation_groups(self, db: Session) -> None:
        """Grouping is an interpretation, so it may be redone another way."""
        message = make_message(db, "fp-grouped")
        first = ConversationGroup(group_type="incident_thread", algorithm_version="v1")
        second = ConversationGroup(group_type="daily_digest", algorithm_version="v2")
        db.add_all([first, second])
        db.flush()

        db.add(
            ConversationGroupMessage(
                conversation_group_id=first.id, whatsapp_message_id=message.id, position=0
            )
        )
        db.add(
            ConversationGroupMessage(
                conversation_group_id=second.id, whatsapp_message_id=message.id, position=3
            )
        )
        db.flush()

    def test_one_canonical_message_may_hold_two_places_in_a_group(self, db: Session) -> None:
        """Membership is per occurrence, not per message.

        Phase 03 assumed a canonical message appears at most once in a group,
        and a message-keyed constraint would silently drop the second position.

        What produces the second position has changed with `source_key`, but
        the constraint's shape has not. It used to be two identical lines in one
        minute-precision export sharing a fingerprint. It is now a *re-imported*
        export - a deliberate parser-version reprocessing - where the same
        canonical row is reached again, because the key is derived from the
        export's own content and position and so comes out the same, and
        acquires a second occurrence under the new import.
        """
        message = make_message(db, "group-repeat")
        source_import = make_import(db, "repeat-export")
        group = ConversationGroup(group_type="incident_thread")
        db.add(group)
        db.flush()

        for index in (0, 1):
            occurrence = WhatsAppMessageOccurrence(
                whatsapp_message_id=message.id,
                source_import_id=source_import.id,
                source_message_index=index,
            )
            db.add(occurrence)
            db.flush()
            db.add(
                ConversationGroupMessage(
                    conversation_group_id=group.id,
                    whatsapp_message_id=message.id,
                    whatsapp_message_occurrence_id=occurrence.id,
                    position=index,
                )
            )
        db.flush()

    def test_the_same_occurrence_twice_in_one_group_is_rejected(self, db: Session) -> None:
        """What replaced it: one appearance cannot be counted twice."""
        message = make_message(db, "fp-occurrence-dup")
        source_import = make_import(db, "dup-export")
        group = ConversationGroup(group_type="incident_thread")
        db.add(group)
        db.flush()
        occurrence = WhatsAppMessageOccurrence(
            whatsapp_message_id=message.id,
            source_import_id=source_import.id,
            source_message_index=0,
        )
        db.add(occurrence)
        db.flush()

        for _ in range(2):
            db.add(
                ConversationGroupMessage(
                    conversation_group_id=group.id,
                    whatsapp_message_id=message.id,
                    whatsapp_message_occurrence_id=occurrence.id,
                )
            )
        with pytest.raises(IntegrityError):
            db.flush()


class TestCorrelation:
    def test_a_message_record_pair_can_exist_only_once(self, db: Session) -> None:
        """This is what stops correlation evidence inflating event counts."""
        message = make_message(db, "fp-link")
        record = make_source_record(db, CHANGE_TABLE, "e" * 32, "CHG0003")
        db.add(
            MessageRecordLink(
                whatsapp_message_id=message.id,
                source_record_id=record.id,
                evidence={"record_number": {"matched": True}},
            )
        )
        db.flush()

        db.add(
            MessageRecordLink(
                whatsapp_message_id=message.id,
                source_record_id=record.id,
                evidence={"time_proximity": {"seconds": 120}},
            )
        )
        with pytest.raises(IntegrityError):
            db.flush()

    def test_evidence_accumulates_on_the_existing_link(self, db: Session) -> None:
        """A second signal enriches the pair rather than creating a row."""
        message = make_message(db, "fp-evidence")
        record = make_source_record(db, CHANGE_TABLE, "f" * 32, "CHG0004")
        link = MessageRecordLink(
            whatsapp_message_id=message.id,
            source_record_id=record.id,
            evidence={"record_number": {"matched": True}},
        )
        db.add(link)
        db.flush()

        link.evidence = {
            **link.evidence,
            "semantic_similarity": {"score": 0.88, "model_version": "fake-v1"},
        }
        link.confidence = 0.95
        link.correlation_status = "confirmed"
        db.flush()

        rows = db.execute(
            text(
                "SELECT evidence, confidence, correlation_status FROM message_record_links "
                "WHERE whatsapp_message_id = :mid AND source_record_id = :rid"
            ),
            {"mid": message.id, "rid": record.id},
        ).all()
        assert len(rows) == 1
        assert set(rows[0][0]) == {"record_number", "semantic_similarity"}
        assert rows[0][2] == "confirmed"

    def test_confidence_outside_zero_to_one_is_rejected(self, db: Session) -> None:
        message = make_message(db, "fp-confidence")
        record = make_source_record(db, CHANGE_TABLE, "1" * 32, "CHG0005")

        db.add(
            MessageRecordLink(
                whatsapp_message_id=message.id, source_record_id=record.id, confidence=1.5
            )
        )
        with pytest.raises(IntegrityError):
            db.flush()

    def test_an_unknown_correlation_status_is_rejected(self, db: Session) -> None:
        message = make_message(db, "fp-status")
        record = make_source_record(db, CHANGE_TABLE, "2" * 32, "CHG0006")

        db.add(
            MessageRecordLink(
                whatsapp_message_id=message.id,
                source_record_id=record.id,
                correlation_status="maybe",
            )
        )
        with pytest.raises(IntegrityError):
            db.flush()


class TestChangeStateHistory:
    def test_a_transition_is_recorded_against_the_change(self, db: Session) -> None:
        db.add(ChangeRequest(sys_id="3" * 32, sys_updated_on=NOW, number="CHG0007", u_state=-1))
        db.flush()
        db.add(
            ChangeStateHistory(
                change_sys_id="3" * 32,
                previous_state=-2,
                new_state=-1,
                source_sys_updated_on=NOW,
            )
        )

        db.flush()

    def test_an_identical_transition_observation_is_rejected(self, db: Session) -> None:
        db.add(ChangeRequest(sys_id="4" * 32, sys_updated_on=NOW, u_state=-1))
        db.flush()
        for _ in range(2):
            db.add(
                ChangeStateHistory(
                    change_sys_id="4" * 32,
                    previous_state=-2,
                    new_state=-1,
                    source_sys_updated_on=NOW,
                )
            )
        with pytest.raises(IntegrityError):
            db.flush()

    def test_a_duplicate_first_observation_is_also_rejected(self, db: Session) -> None:
        """The first transition has no previous state.

        Under default NULL semantics two such rows would both be accepted,
        which is why the constraint uses NULLS NOT DISTINCT.
        """
        db.add(ChangeRequest(sys_id="5" * 32, sys_updated_on=NOW, u_state=-5))
        db.flush()
        for _ in range(2):
            db.add(
                ChangeStateHistory(
                    change_sys_id="5" * 32,
                    previous_state=None,
                    new_state=-5,
                    source_sys_updated_on=NOW,
                )
            )
        with pytest.raises(IntegrityError):
            db.flush()

    def test_history_for_an_unknown_change_is_rejected(self, db: Session) -> None:
        db.add(ChangeStateHistory(change_sys_id="9" * 32, new_state=3, source_sys_updated_on=NOW))

        with pytest.raises(IntegrityError):
            db.flush()


class TestOrganisation:
    def test_two_people_may_share_a_display_name(self, db: Session) -> None:
        db.add(Person(display_name="Fake Person"))
        db.add(Person(display_name="Fake Person"))

        db.flush()

    def test_one_person_holds_several_roles_without_duplication(self, db: Session) -> None:
        """A team leader who also manages a department is still one person."""
        person = Person(display_name="Fake Leader", external_key="fake-emp-001")
        unit = OrgUnit(unit_key="fake-dept", display_name="Fake Department")
        db.add_all([person, unit])
        db.flush()
        team = Team(team_key="fake-team", display_name="Fake Team", org_unit_id=unit.id)
        db.add(team)
        db.flush()

        db.add(TeamMembership(team_id=team.id, person_id=person.id, role="team_leader"))
        db.add(
            OrgRelationship(person_id=person.id, org_unit_id=unit.id, relationship_type="manager")
        )
        db.flush()

        people = db.execute(
            text("SELECT count(*) FROM people WHERE external_key = 'fake-emp-001'")
        ).scalar_one()
        assert people == 1, "roles are relationships, never extra person rows"

    def test_a_ceo_is_a_relationship_on_the_root_unit(self, db: Session) -> None:
        person = Person(display_name="Fake Chief")
        root = OrgUnit(unit_key="fake-root", display_name="Fake Company", parent_unit_id=None)
        db.add_all([person, root])
        db.flush()

        db.add(
            OrgRelationship(
                person_id=person.id, org_unit_id=root.id, relationship_type="executive_owner"
            )
        )
        db.flush()

    def test_duplicate_external_key_is_rejected(self, db: Session) -> None:
        db.add(Person(display_name="Fake A", external_key="fake-emp-002"))
        db.flush()

        db.add(Person(display_name="Fake B", external_key="fake-emp-002"))
        with pytest.raises(IntegrityError):
            db.flush()

    def test_many_people_may_have_no_external_key(self, db: Session) -> None:
        db.add(Person(display_name="Fake C", external_key=None))
        db.add(Person(display_name="Fake D", external_key=None))

        db.flush()

    def test_an_unknown_team_role_is_rejected(self, db: Session) -> None:
        person = Person(display_name="Fake E")
        unit = OrgUnit(unit_key="fake-dept-2", display_name="Fake Department 2")
        db.add_all([person, unit])
        db.flush()
        team = Team(team_key="fake-team-2", display_name="Fake Team 2", org_unit_id=unit.id)
        db.add(team)
        db.flush()

        db.add(TeamMembership(team_id=team.id, person_id=person.id, role="overlord"))
        with pytest.raises(IntegrityError):
            db.flush()


class TestDci:
    def test_several_links_may_connect_the_same_two_sites(self, db: Session) -> None:
        """Two data circuits plus an OOB circuit between one pair is normal."""
        site_a = make_site(db, "FAKE-DC1")
        site_b = make_site(db, "FAKE-DC2")

        for key, link_type in (
            ("fake-data-1", "data"),
            ("fake-data-2", "data"),
            ("fake-oob-1", "OOB"),
        ):
            db.add(
                DciLink(link_key=key, site_a_id=site_a.id, site_b_id=site_b.id, link_type=link_type)
            )
        db.flush()

        count = db.execute(
            text("SELECT count(*) FROM dci_links WHERE site_a_id = :a AND site_b_id = :b"),
            {"a": site_a.id, "b": site_b.id},
        ).scalar_one()
        assert count == 3

    def test_duplicate_link_key_is_rejected(self, db: Session) -> None:
        site_a = make_site(db, "FAKE-DC3")
        site_b = make_site(db, "FAKE-DC4")
        db.add(
            DciLink(link_key="fake-dup", site_a_id=site_a.id, site_b_id=site_b.id, link_type="data")
        )
        db.flush()

        db.add(
            DciLink(link_key="fake-dup", site_a_id=site_b.id, site_b_id=site_a.id, link_type="OOB")
        )
        with pytest.raises(IntegrityError):
            db.flush()

    def test_duplicate_site_key_is_rejected(self, db: Session) -> None:
        make_site(db, "FAKE-DC5")

        db.add(DciSite(site_key="FAKE-DC5", display_name="again"))
        with pytest.raises(IntegrityError):
            db.flush()

    def test_an_unknown_link_type_is_rejected(self, db: Session) -> None:
        site_a = make_site(db, "FAKE-DC6")
        site_b = make_site(db, "FAKE-DC7")

        # Short enough to fit the column, so the CHECK constraint is what
        # rejects it rather than a length error.
        db.add(
            DciLink(
                link_key="fake-bad-type",
                site_a_id=site_a.id,
                site_b_id=site_b.id,
                link_type="mgmt",
            )
        )
        with pytest.raises(IntegrityError):
            db.flush()

    def test_a_link_to_itself_is_rejected(self, db: Session) -> None:
        site = make_site(db, "FAKE-DC8")

        db.add(
            DciLink(link_key="fake-self", site_a_id=site.id, site_b_id=site.id, link_type="data")
        )
        with pytest.raises(IntegrityError):
            db.flush()

    def test_unknown_is_a_valid_observation_status(self, db: Session) -> None:
        """A stale Grafana read must be recordable as unknown, not invented."""
        site_a = make_site(db, "FAKE-DC9")
        site_b = make_site(db, "FAKE-DC10")
        link = DciLink(
            link_key="fake-unknown", site_a_id=site_a.id, site_b_id=site_b.id, link_type="data"
        )
        db.add(link)
        db.flush()

        db.add(
            DciObservation(
                dci_link_id=link.id, observed_at=NOW, status="unknown", source_name="grafana"
            )
        )
        db.flush()

    def test_an_unknown_observation_status_is_rejected(self, db: Session) -> None:
        site_a = make_site(db, "FAKE-DC11")
        site_b = make_site(db, "FAKE-DC12")
        link = DciLink(
            link_key="fake-bad-status",
            site_a_id=site_a.id,
            site_b_id=site_b.id,
            link_type="data",
        )
        db.add(link)
        db.flush()

        db.add(
            DciObservation(
                dci_link_id=link.id, observed_at=NOW, status="flapping", source_name="grafana"
            )
        )
        with pytest.raises(IntegrityError):
            db.flush()

    def test_re_reading_the_same_point_in_time_is_idempotent(self, db: Session) -> None:
        site_a = make_site(db, "FAKE-DC13")
        site_b = make_site(db, "FAKE-DC14")
        link = DciLink(
            link_key="fake-idem", site_a_id=site_a.id, site_b_id=site_b.id, link_type="data"
        )
        db.add(link)
        db.flush()
        db.add(
            DciObservation(dci_link_id=link.id, observed_at=NOW, status="up", source_name="grafana")
        )
        db.flush()

        db.add(
            DciObservation(
                dci_link_id=link.id, observed_at=NOW, status="down", source_name="grafana"
            )
        )
        with pytest.raises(IntegrityError):
            db.flush()
