"""The two SLA definitions an incident is given, and the one condition that asks for them.

An incident opened as Urgent carries ``Priority Critical - Iron Swords``; one opened as High,
Normal or Low carries ``Resolved Incident`` (the owner, 2026-11-10). The ``task_sla`` request asks
for the rows of those two definitions and no other SLA of the instance. Nothing here contacts
anything: it checks the condition as text, the way the transport will judge it, and the settings it
is written from.
"""

from __future__ import annotations

from datetime import UTC, datetime

import pytest
from pydantic import ValidationError

from app.core.config import Settings
from app.services.servicenow import request_rules
from app.services.sync import sla_scope
from app.services.sync.cursor import SyncCursor, build_single_query

DATABASE = "postgresql+psycopg://u:p@127.0.0.1:5432/db"
IRON = "9dff9923c3bb8f94d3819a2ed4013180"
RESOLVED = "ab12cd34ef56ab12cd34ef56ab12cd34"
IRON_NAME = "Priority Critical - Iron Swords"
RESOLVED_NAME = "Resolved Incident"


def settings(**overrides: object) -> Settings:
    return Settings(database_url=DATABASE, **overrides)  # type: ignore[arg-type]


def url_with(scope: str, *, exact: bool) -> str:
    """The address of a ``task_sla`` request with this scope, as the transport judges it."""
    cursor = SyncCursor(
        updated_at=datetime(2026, 11, 10, 9, 0, tzinfo=UTC), sys_id="a" * 32 if exact else None
    )
    query = build_single_query(
        "sys_updated_on", cursor, datetime(2026, 11, 10, 10, 0, tzinfo=UTC), scope=scope
    )
    return (
        "https://example.invalid/api/now/table/task_sla?sysparm_query="
        f"{query.replace(' ', '%20')}&sysparm_fields=sys_id,sla,task&sysparm_display_value=false"
    )


class TestTheCondition:
    def test_both_ids_given_it_is_one_in_over_the_two(self) -> None:
        chosen = settings(false_urgent_sla_sys_id=IRON, resolved_incident_sla_sys_id=RESOLVED)

        assert sla_scope.task_sla_scope(chosen) == f"slaIN{IRON},{RESOLVED}"

    def test_a_definition_without_an_id_is_asked_for_by_its_name(self) -> None:
        only_urgent = settings(false_urgent_sla_sys_id=IRON)
        only_resolved = settings(resolved_incident_sla_sys_id=RESOLVED)
        neither = settings()

        assert sla_scope.task_sla_scope(only_urgent) == f"sla={IRON}^ORsla.name={RESOLVED_NAME}"
        assert sla_scope.task_sla_scope(only_resolved) == f"sla.name={IRON_NAME}^ORsla={RESOLVED}"
        assert (
            sla_scope.task_sla_scope(neither) == f"sla.name={IRON_NAME}^ORsla.name={RESOLVED_NAME}"
        )

    def test_the_names_are_the_settings_not_constants(self) -> None:
        chosen = settings(
            false_urgent_sla_name="Critical A", resolved_incident_sla_name="Resolved B"
        )

        assert sla_scope.task_sla_scope(chosen) == "sla.name=Critical A^ORsla.name=Resolved B"

    @pytest.mark.parametrize("exact", [True, False])
    @pytest.mark.parametrize(
        "given",
        [
            {},
            {"false_urgent_sla_sys_id": IRON},
            {"resolved_incident_sla_sys_id": RESOLVED},
            {"false_urgent_sla_sys_id": IRON, "resolved_incident_sla_sys_id": RESOLVED},
        ],
    )
    def test_the_request_the_transport_will_judge_is_well_formed_on_every_branch(
        self, given: dict[str, str], exact: bool
    ) -> None:
        scope = sla_scope.task_sla_scope(settings(**given))

        url = url_with(scope, exact=exact)

        assert request_rules.violations(url) == []
        # An exact position makes a union of two branches: the scope is on both.
        branches = request_rules.parse_qs_query(url).split("^NQ")
        assert len(branches) == (2 if exact else 1)
        for branch in branches:
            assert scope in branch

    def test_what_the_scope_asks_for_is_known_by_the_setting_that_names_it(self) -> None:
        chosen = settings(false_urgent_sla_sys_id=IRON, resolved_incident_sla_sys_id=RESOLVED)

        assert sla_scope.known_ids(chosen) == {IRON: IRON_NAME, RESOLVED: RESOLVED_NAME}
        assert sla_scope.all_ids_known(chosen)
        assert not sla_scope.all_ids_known(settings(false_urgent_sla_sys_id=IRON))
        assert sla_scope.known_ids(settings()) == {}


class TestAnAnswerTheConditionDidNotNarrow:
    """An instance that does not apply a condition answers with the whole table."""

    both = settings(false_urgent_sla_sys_id=IRON, resolved_incident_sla_sys_id=RESOLVED)

    def test_rows_of_other_definitions_are_found_when_both_ids_are_known(self) -> None:
        records = [
            {"sys_id": "1", "sla": IRON},
            {"sys_id": "2", "sla": RESOLVED},
            {"sys_id": "3", "sla": "f" * 32},
            {"sys_id": "4", "sla": {"link": "x", "value": "e" * 32}},
        ]

        assert sla_scope.unexpected_definitions(records, self.both) == ["e" * 32, "f" * 32]

    def test_an_answer_of_the_two_is_fine_and_an_empty_value_is_not_a_stray(self) -> None:
        records = [
            {"sys_id": "1", "sla": IRON},
            {"sys_id": "2", "sla": {"value": RESOLVED}},
            {"sys_id": "3", "sla": ""},
            {"sys_id": "4"},
        ]

        assert sla_scope.unexpected_definitions(records, self.both) == []

    def test_a_definition_asked_for_by_name_cannot_be_recognised_by_its_id(self) -> None:
        records = [{"sys_id": "1", "sla": "f" * 32}]

        assert sla_scope.unexpected_definitions(records, settings()) == []
        assert (
            sla_scope.unexpected_definitions(records, settings(false_urgent_sla_sys_id=IRON)) == []
        )


class TestTheSettings:
    def test_the_defaults_name_the_two_definitions_and_give_no_id(self) -> None:
        chosen = settings()

        assert chosen.false_urgent_sla_name == IRON_NAME
        assert chosen.resolved_incident_sla_name == RESOLVED_NAME
        assert chosen.false_urgent_sla_sys_id is None
        assert chosen.resolved_incident_sla_sys_id is None

    def test_the_ids_come_from_the_environment(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setenv("RESOLVED_INCIDENT_SLA_SYS_ID", RESOLVED)
        monkeypatch.setenv("RESOLVED_INCIDENT_SLA_NAME", "Resolved Incident (PROD)")

        chosen = Settings(database_url=DATABASE)

        assert chosen.resolved_incident_sla_sys_id == RESOLVED
        assert chosen.resolved_incident_sla_name == "Resolved Incident (PROD)"

    def test_capitals_and_spaces_around_an_id_are_read_as_the_instance_writes_it(self) -> None:
        chosen = settings(resolved_incident_sla_sys_id=f"  {RESOLVED.upper()}  ")

        assert chosen.resolved_incident_sla_sys_id == RESOLVED

    @pytest.mark.parametrize("blank", ["", "   "])
    def test_a_blank_id_is_no_id(self, blank: str) -> None:
        chosen = settings(resolved_incident_sla_sys_id=blank, false_urgent_sla_sys_id=blank)

        assert chosen.resolved_incident_sla_sys_id is None
        assert chosen.false_urgent_sla_sys_id is None

    @pytest.mark.parametrize("wrong", ["abc", "z" * 32, RESOLVED + "0", RESOLVED[:-1]])
    @pytest.mark.parametrize("name", ["false_urgent_sla_sys_id", "resolved_incident_sla_sys_id"])
    def test_an_id_that_cannot_be_a_sys_id_stops_the_start(self, name: str, wrong: str) -> None:
        """A typo would not fail anywhere else: the request would come back empty every hour."""
        with pytest.raises(ValidationError, match="32 hexadecimal"):
            settings(**{name: wrong})

    def test_the_two_definitions_are_two(self) -> None:
        with pytest.raises(ValidationError, match="same id"):
            settings(false_urgent_sla_sys_id=IRON, resolved_incident_sla_sys_id=IRON)
        with pytest.raises(ValidationError, match="same name"):
            settings(false_urgent_sla_name="X", resolved_incident_sla_name="X")

    @pytest.mark.parametrize("bad", ["", "  ", "Resolved^Incident"])
    def test_a_name_that_cannot_be_written_in_a_query_stops_the_start(self, bad: str) -> None:
        with pytest.raises(ValidationError):
            settings(resolved_incident_sla_name=bad)
