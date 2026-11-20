"""The table of records an answer shows, held to one definition.

The table once disagreed with everything around it: an activity's status was its raw ``-3`` while
the sentence under the table said "ממתין לביצוע", a start in fact appeared in the table for an
activity the sentence placed by its plan, and a request's service column was empty with no one the
wiser. Each of those was two places keeping their own idea of the same thing. These tests pin the
one place (``record_tables``) and the executor and replay that read from it.
"""

from __future__ import annotations

import json
from datetime import UTC, datetime
from pathlib import Path

import pytest

from app.models.servicenow import (
    CHANGE_TABLE,
    INCIDENT_TABLE,
    PROBLEM_TABLE,
    REQUEST_ITEM_TABLE,
    ChangeRequest,
    Incident,
    Problem,
    RequestItem,
)
from app.services.assistant import record_tables
from app.services.assistant.structured_queries import _record_summary

WHEN = datetime(2026, 10, 25, 4, 0, tzinfo=UTC)

#: What the page falls back to when a listing arrives without columns (its own copy, kept equal to
#: this by the page's test against the same file). Change one, change the other.
COLUMNS_FIXTURE = Path(__file__).resolve().parents[2] / "fixtures" / "record_table_columns.json"


class TestTheColumns:
    def test_each_table_has_its_columns_in_reading_order(self) -> None:
        labels = record_tables.column_labels()

        # The order and the words of the Cloud Statistics lists: the number, the name, the status,
        # the team, the service, the project, and the date under the heading the pages give it.
        assert labels[CHANGE_TABLE] == [
            "מספר",
            "שם",
            "סטטוס",
            "צוות",
            "שירות",
            "התחלה מתוכננת",
            "התחלה בפועל",
        ]
        assert labels[INCIDENT_TABLE] == [
            "מספר",
            "שם",
            "סטטוס",
            "צוות",
            "שירות",
            "פרויקט",
            "נפתח בתאריך",
        ]
        assert labels[PROBLEM_TABLE] == ["מספר", "שם", "סטטוס", "צוות", "שירות", "נפתח בתאריך"]
        # A request's cluster (its catalogue variable) stands after its project (2026-11-03).
        assert labels[REQUEST_ITEM_TABLE] == [
            "מספר",
            "שם",
            "סטטוס",
            "צוות",
            "שירות",
            "פרויקט",
            "קלאסטר",
            "נפתח בתאריך",
        ]

    def test_every_column_is_a_known_kind_with_a_unique_key(self) -> None:
        for table, columns in record_tables.RECORD_TABLE_COLUMNS.items():
            keys = [column.key for column in columns]
            assert len(keys) == len(set(keys)), table
            for column in columns:
                assert column.kind in record_tables.CELL_KINDS, (table, column.key)
                assert column.note, f"{table}.{column.key} says nothing of what it means"

    def test_the_name_is_the_first_cell_of_its_kind_and_the_only_one(self) -> None:
        for table, columns in record_tables.RECORD_TABLE_COLUMNS.items():
            assert [c.key for c in columns if c.kind == record_tables.NAME] == ["name"], table

    def test_the_project_is_dropped_where_the_registry_stopped_showing_it(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        assert "project" in [c["key"] for c in record_tables.column_payload(INCIDENT_TABLE)]

        monkeypatch.setattr(record_tables, "field_shown", lambda table, key: False)

        assert "project" not in [c["key"] for c in record_tables.column_payload(INCIDENT_TABLE)]
        assert "project" not in [c["key"] for c in record_tables.column_payload(REQUEST_ITEM_TABLE)]

    def test_the_cluster_is_a_request_column_and_is_dropped_where_the_registry_stopped_showing_it(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        shown = [c["key"] for c in record_tables.column_payload(REQUEST_ITEM_TABLE)]
        assert shown.index("cluster") == shown.index("project") + 1
        for table in (CHANGE_TABLE, INCIDENT_TABLE, PROBLEM_TABLE):
            assert "cluster" not in [c["key"] for c in record_tables.column_payload(table)]

        monkeypatch.setattr(record_tables, "field_shown", lambda table, key: key != "cluster")

        assert "cluster" not in [c["key"] for c in record_tables.column_payload(REQUEST_ITEM_TABLE)]
        assert "project" in [c["key"] for c in record_tables.column_payload(REQUEST_ITEM_TABLE)]

    def test_the_pages_fallback_is_the_same_list(self) -> None:
        """The page keeps a copy for a listing that arrives without columns. It is held to this
        file, and so is the page's (``recordColumnsParity.test.ts``)."""
        fixture = json.loads(COLUMNS_FIXTURE.read_text(encoding="utf-8"))

        assert fixture == {
            table: record_tables.column_payload(table)
            for table in record_tables.RECORD_TABLE_COLUMNS
        }

    def test_a_listing_carries_its_columns_as_plain_data(self) -> None:
        payload = record_tables.column_payload(CHANGE_TABLE)

        assert payload[0] == {
            "key": "number",
            "label": "מספר",
            "kind": "number",
            "field": "number",
        }
        assert payload[-1]["field"] == "actual_start"

    def test_the_start_in_fact_is_drawn_only_for_an_activity_that_has_started(self) -> None:
        """The rule travels with the column: the page applies it and does not know what it means."""
        columns = {column["key"]: column for column in record_tables.column_payload(CHANGE_TABLE)}

        assert columns["actual_start"]["visible_when"] == {"field": "state", "in": [-1, 3]}
        assert sorted(columns["actual_start"]["visible_when"]["in"]) == sorted(
            record_tables.STARTED_STATES
        )
        assert [key for key, column in columns.items() if "visible_when" in column] == [
            "actual_start"
        ]


class TestTheTeachingSaysTheSame:
    def test_the_knowledge_pack_lists_the_columns_the_code_draws(self) -> None:
        """What the assistant is taught about the table is its columns, as the code has them: a
        column added in ``record_tables`` and not in the pack fails here, not in an answer."""
        from app.services.assistant.domain import ENTITY_SINGULARS

        pack = (
            Path(__file__).resolve().parents[4]
            / "knowledge-packs"
            / "ai_knowledge"
            / "behavior"
            / "table_formats.md"
        ).read_text(encoding="utf-8")

        for table, labels in record_tables.column_labels().items():
            row = f"| {ENTITY_SINGULARS[table]} | {' · '.join(labels)} |"
            assert row in pack, f"the pack does not say the columns of {table}: {row}"

    def test_the_pack_says_when_a_start_in_fact_is_shown(self) -> None:
        pack = (
            Path(__file__).resolve().parents[4]
            / "knowledge-packs"
            / "ai_knowledge"
            / "behavior"
            / "table_formats.md"
        ).read_text(encoding="utf-8")

        assert "התחלה בפועל" in pack
        assert "רק לפעילות שהתחילה" in pack


class TestTheStatusWord:
    @pytest.mark.parametrize(
        ("state", "word"),
        [
            (-5, "נפתח"),
            (-2, "ממתין לאישור"),
            (-3, "ממתין לביצוע"),
            (-1, "בביצוע"),
            (3, "הסתיים"),
            (4, "בוטל"),
        ],
    )
    def test_an_activity_has_its_own_six_words(self, state: int, word: str) -> None:
        """The ``u_state`` ladder - the screen that was showing ``-3`` as it was."""
        assert record_tables.state_word(CHANGE_TABLE, state) == word

    def test_a_request_has_the_words_its_page_says(self) -> None:
        """The stage each state is drawn at on the Requests page - "נפתחה", not the registry's
        "פתוחה", and "ממתין לפונה", not "ממתינה לפונה". A state no stage draws keeps its own."""
        assert record_tables.state_word(REQUEST_ITEM_TABLE, 1) == "נפתחה"
        assert record_tables.state_word(REQUEST_ITEM_TABLE, 2) == "בטיפול"
        assert record_tables.state_word(REQUEST_ITEM_TABLE, 3) == "נסגרה"
        assert record_tables.state_word(REQUEST_ITEM_TABLE, 6) == "ממתין לפונה"
        assert record_tables.state_word(REQUEST_ITEM_TABLE, 5) == "בהמתנה"
        assert record_tables.state_word(REQUEST_ITEM_TABLE, 4) == "נסגרה (לא הושלמה)"

    def test_a_ticket_has_the_words_its_page_says(self) -> None:
        """Resolved and Closed are both "נסגר": the last shape of the Tickets rail. On Hold and
        Canceled are drawn by no stage and keep the registry's words."""
        words = {
            state: record_tables.state_word(INCIDENT_TABLE, state)
            for state in (1, 2, 3, 4, 6, 7, 8)
        }
        assert words == {
            1: "חדש",
            2: "בטיפול",
            3: "בהמתנה",
            4: "ממתין לפונה",
            6: "נסגר",
            7: "נסגר",
            8: "בוטל",
        }

    def test_a_problem_has_the_words_its_page_says(self) -> None:
        """The two stages of the Problems rail: in investigation, and resolved (closed included)."""
        assert record_tables.state_word(PROBLEM_TABLE, 101) == "בתחקור"
        assert record_tables.state_word(PROBLEM_TABLE, 102) == "בתחקור"
        assert record_tables.state_word(PROBLEM_TABLE, 106) == "נפתר"
        assert record_tables.state_word(PROBLEM_TABLE, 107) == "נפתר"

    def test_a_state_with_no_word_has_none_and_is_never_guessed(self) -> None:
        assert record_tables.state_word(REQUEST_ITEM_TABLE, -5) is None
        assert record_tables.state_word(INCIDENT_TABLE, 99) is None
        assert record_tables.state_word(CHANGE_TABLE, 0) is None

    @pytest.mark.parametrize("state", [None, "", "  ", True, "not a number"])
    def test_a_missing_or_unreadable_state_has_none(self, state: object) -> None:
        assert record_tables.state_word(CHANGE_TABLE, state) is None

    def test_a_state_is_read_as_a_number_whether_it_is_stored_as_text_or_not(self) -> None:
        assert record_tables.state_word(CHANGE_TABLE, "-3") == "ממתין לביצוע"
        assert record_tables.state_word(CHANGE_TABLE, -3.0) == "ממתין לביצוע"

    def test_the_sentence_and_the_table_use_the_same_ladder(self) -> None:
        from app.services.assistant import rendering

        for table in record_tables.RECORD_TABLE_COLUMNS:
            for code in (-5, -3, -1, 1, 2, 3, 6, 101, 107):
                assert (rendering.state_label(table, code) or None) == record_tables.state_word(
                    table, code
                ), (table, code)


class TestWhoHasStarted:
    @pytest.mark.parametrize(("state", "started"), [(-1, True), (3, True)])
    def test_in_execution_and_finished_have_started(self, state: int, started: bool) -> None:
        assert record_tables.has_started(CHANGE_TABLE, state) is started

    @pytest.mark.parametrize("state", [-5, -3, -2, 4, None, "x", True])
    def test_every_other_state_has_not(self, state: object) -> None:
        assert record_tables.has_started(CHANGE_TABLE, state) is False

    def test_only_an_activity_can_have_started(self) -> None:
        assert record_tables.has_started(INCIDENT_TABLE, 3) is False


class TestTheRowAnExecutorBuilds:
    def test_an_activity_waiting_to_run_says_its_word_and_keeps_the_start_the_mirror_holds(
        self,
    ) -> None:
        """The ChangeForge rule gives a not-yet-started activity the plan's start as its actual
        start. The row keeps it - the answer about one record says the data is inconsistent from
        it - and the *column* is what says it is not drawn (``visible_when``)."""
        row = ChangeRequest(
            sys_id="a" * 32,
            number="CHG0030116",
            short_description="העברת שירות תורים",
            u_state=-3,
            start_date=WHEN,
            end_date=WHEN,
            db_actual_start_date=WHEN,
            db_actual_end_date=WHEN,
            business_service="Kafka",
            assignment_group="Software",
        )

        summary = _record_summary(row)

        assert summary["state"] == -3
        assert summary["state_label"] == "ממתין לביצוע"
        assert summary["planned_start"] is not None
        assert summary["actual_start"] == WHEN.isoformat()
        assert summary["actual_end"] == WHEN.isoformat()

    @pytest.mark.parametrize("state", [-1, 3])
    def test_a_started_activity_has_its_start_in_fact(self, state: int) -> None:
        row = ChangeRequest(
            sys_id="b" * 32,
            number="CHG1",
            u_state=state,
            start_date=WHEN,
            db_actual_start_date=WHEN,
            db_actual_end_date=WHEN,
        )

        summary = _record_summary(row)

        assert summary["actual_start"] == WHEN.isoformat()
        assert summary["actual_end"] == WHEN.isoformat()

    def test_a_ticket_says_its_word_and_carries_its_project_and_names(self) -> None:
        row = Incident(
            sys_id="c" * 32,
            number="INC1",
            short_description="API Gateway latency",
            state=4,
            opened_at=WHEN,
            business_service="s" * 32,
            assignment_group="g" * 32,
            u_project_name="Polaris",
        )

        summary = _record_summary(
            row, service_names={"s" * 32: "API Gateway"}, team_names={"g" * 32: "Storage"}
        )

        assert summary["state_label"] == "ממתין לפונה"
        assert summary["service"] == "API Gateway"
        assert summary["team"] == "Storage"
        assert summary["project"] == "Polaris"
        assert summary["opened_at"] == WHEN.isoformat()

    def test_a_request_is_called_by_its_catalogue_item_and_has_a_project(self) -> None:
        row = RequestItem(
            sys_id="d" * 32,
            number="RITM1",
            short_description="the old title",
            state=6,
            opened_at=WHEN,
            u_project_name="CV-DEMO Project Finance",
            attributes={"catalog_item_name": "Increase Your Budget"},
        )

        summary = _record_summary(row)

        assert summary["short_description"] == "Increase Your Budget"
        assert summary["state_label"] == "ממתין לפונה"
        assert summary["state_key"] == "awaiting_caller"
        assert summary["project"] == "CV-DEMO Project Finance"
        assert summary["service"] is None

    def test_a_request_without_a_catalogue_name_falls_back_to_its_title(self) -> None:
        row = RequestItem(sys_id="e" * 32, number="RITM2", short_description="old", state=1)

        assert _record_summary(row)["short_description"] == "old"

    def test_a_problem_has_no_project_cell(self) -> None:
        row = Problem(sys_id="f" * 32, number="PRB1", state=101, opened_at=WHEN)

        summary = _record_summary(row)

        # The word is the live profile's (the demonstration instance and the company's differ on
        # 101); what matters is that it is the ladder's, not the number.
        assert summary["state_label"] == record_tables.state_word(PROBLEM_TABLE, 101)
        assert summary["state_label"]
        assert "project" not in summary

    def test_a_project_the_registry_hides_is_not_exposed(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setattr(record_tables, "field_shown", lambda table, key: False)
        row = Incident(sys_id="g" * 32, number="INC2", state=1, u_project_name="Polaris")

        assert "project" not in _record_summary(row)

    def test_every_field_a_column_reads_is_in_the_row(self) -> None:
        """No column may name a key its table's rows do not carry - an always-empty column."""
        rows = {
            CHANGE_TABLE: ChangeRequest(
                sys_id="h" * 32, number="CHG2", u_state=-1, start_date=WHEN
            ),
            INCIDENT_TABLE: Incident(sys_id="i" * 32, number="INC3", state=1, u_project_name="P"),
            PROBLEM_TABLE: Problem(sys_id="j" * 32, number="PRB2", state=101),
            REQUEST_ITEM_TABLE: RequestItem(
                sys_id="k" * 32, number="RITM3", state=1, u_project_name="P"
            ),
        }

        for table, row in rows.items():
            summary = _record_summary(row)
            for column in record_tables.columns_for(table):
                assert column.field in summary, f"{table}.{column.key} reads {column.field}"


class TestAStoredListing:
    def _stored(self, table: str, **row: object) -> dict[str, object]:
        record = {"sys_id": "x" * 32, "number": "N1", "short_description": "n", **row}
        return {
            "evidence_id": "Q1",
            "evidence_type": "structured",
            "operation": "list_records",
            "source_table": table,
            "value": [record],
            "representative_records": [record],
            "contributing_count": 1,
        }

    def test_it_is_brought_to_the_form_a_new_listing_has(self) -> None:
        stored = self._stored(
            CHANGE_TABLE,
            state=-3,
            state_label=None,
            planned_start=WHEN.isoformat(),
            actual_start=WHEN.isoformat(),
            actual_end=None,
        )

        listing = record_tables.normalised(stored)

        row = listing["value"][0]  # type: ignore[index]
        assert row["state_label"] == "ממתין לביצוע"
        # The row is as it was stored: what is drawn is the column's rule, not an edit of the row.
        assert row["actual_start"] == WHEN.isoformat()
        assert listing["representative_records"][0]["state_label"] == "ממתין לביצוע"  # type: ignore[index]
        columns = listing["columns"]  # type: ignore[assignment]
        assert [c["key"] for c in columns][-1] == "actual_start"  # type: ignore[index]
        assert columns[-1]["visible_when"]["in"] == [-1, 3]  # type: ignore[index]

    def test_a_started_activity_keeps_its_start_in_fact(self) -> None:
        stored = self._stored(CHANGE_TABLE, state=3, actual_start=WHEN.isoformat())

        row = record_tables.normalised(stored)["value"][0]  # type: ignore[index]

        assert row["actual_start"] == WHEN.isoformat()
        assert row["state_label"] == "הסתיים"

    def test_a_stored_word_is_read_again_from_the_ladder_of_today(self) -> None:
        """An answer written when the table said "נפתר" for a Resolved ticket is shown "נסגר" now,
        and carries the stage it is coloured by: the word is never kept in a form that could drift
        from the pages."""
        stored = self._stored(INCIDENT_TABLE, state=6, state_label="נפתר")

        row = record_tables.normalised(stored)["value"][0]  # type: ignore[index]

        assert row["state_label"] == "נסגר"
        assert row["state_key"] == "closed"

    def test_a_breakdown_by_status_is_given_the_groups_a_new_one_carries(self) -> None:
        stored = {
            "operation": "group_count",
            "source_table": INCIDENT_TABLE,
            "unit": "state",
            "value": {"1": 11, "2": 2, "6": 1, "7": 2},
        }

        groups = record_tables.normalised(stored)["groups"]  # type: ignore[index]

        assert [(g["label"], g["count"]) for g in groups] == [
            ("חדש", 11),
            ("נסגר", 3),
            ("בטיפול", 2),
        ]

    def test_a_breakdown_by_something_else_is_returned_as_it_was(self) -> None:
        stored = {
            "operation": "group_count",
            "source_table": INCIDENT_TABLE,
            "unit": "team",
            "value": {"a": 1},
        }

        assert record_tables.normalised(stored) == stored

    def test_something_that_is_not_a_listing_is_returned_as_it_was(self) -> None:
        count = {"operation": "count_records", "source_table": CHANGE_TABLE, "value": 3}

        assert record_tables.normalised(count) == count

    def test_a_table_the_page_does_not_draw_is_returned_as_it_was(self) -> None:
        other = {"operation": "list_records", "source_table": "cmdb_ci_service", "value": []}

        assert record_tables.normalised(other) == other

    def test_it_is_not_changed_in_place(self) -> None:
        stored = self._stored(CHANGE_TABLE, state=-3, state_label=None, actual_start="x")

        record_tables.normalised(stored)

        assert stored["value"][0]["actual_start"] == "x"  # type: ignore[index]


class TestTheStatusIsTheOneThePagesSay:
    """A ticket was "נפתר" in the answer and "נסגר" on the page that counts it. The table, the chips
    and the sentence now read the page's own function, and these tests hold them to it."""

    @pytest.mark.parametrize(
        ("table", "stages", "ladder"),
        [
            (INCIDENT_TABLE, "TICKET_STAGES", "LADDER_TICKET"),
            (PROBLEM_TABLE, "PROBLEM_STAGES", "LADDER_PROBLEM"),
            (REQUEST_ITEM_TABLE, "REQUEST_STAGES", "LADDER_REQUEST"),
        ],
    )
    def test_every_state_is_what_the_dashboards_list_says_it_is(
        self, table: str, stages: str, ladder: str
    ) -> None:
        from app.services.dashboards import common
        from app.services.dashboards import vocabulary as dashboard_vocabulary
        from app.services.servicenow import vocabulary as servicenow_vocabulary

        for state in servicenow_vocabulary.state_ladder(table, hebrew=True):
            expected = common.state_fields(
                stages=getattr(dashboard_vocabulary, stages),
                ladder=getattr(dashboard_vocabulary, ladder),
                table=table,
                state=state,
            )
            status = record_tables.status_of(table, state)
            assert status.word == expected["state_label"], (table, state)
            assert status.key == expected["state_key"], (table, state)

    def test_an_activity_has_a_word_and_no_stage(self) -> None:
        """An activity is coloured by its state number: its strip is its own ladder."""
        status = record_tables.status_of(CHANGE_TABLE, -3)

        assert status == record_tables.Status("ממתין לביצוע", None)

    def test_a_state_no_rail_draws_has_its_registry_word_and_no_stage(self) -> None:
        assert record_tables.status_of(INCIDENT_TABLE, 3) == record_tables.Status("בהמתנה", None)

    def test_an_unlisted_state_has_neither(self) -> None:
        assert record_tables.status_of(INCIDENT_TABLE, 99) == record_tables.Status(None, None)
        assert record_tables.status_of(INCIDENT_TABLE, None) == record_tables.Status(None, None)

    def test_the_ladder_a_sentence_reads_is_the_same_words(self) -> None:
        ladder = record_tables.state_ladder(INCIDENT_TABLE)

        assert ladder[6] == ladder[7] == "נסגר"


class TestStatusGroups:
    """The chips under a table: one group a word, ready to be coloured and clicked."""

    def test_the_states_that_share_a_word_are_one_group(self) -> None:
        groups = record_tables.status_groups(INCIDENT_TABLE, {"1": 11, "6": 2, "7": 1, "2": 2})

        assert groups == [
            {"label": "חדש", "key": "new", "states": [1], "count": 11},
            {"label": "נסגר", "key": "closed", "states": [6, 7], "count": 3},
            {"label": "בטיפול", "key": "in_progress", "states": [2], "count": 2},
        ]

    def test_most_records_first_then_by_word(self) -> None:
        groups = record_tables.status_groups(REQUEST_ITEM_TABLE, {"2": 4, "1": 4, "6": 9})

        assert [g["label"] for g in groups] == ["ממתין לפונה", "בטיפול", "נפתחה"]

    def test_an_activity_group_has_no_stage_and_one_state(self) -> None:
        groups = record_tables.status_groups(CHANGE_TABLE, {"-3": 5, "-1": 1})

        assert groups == [
            {"label": "ממתין לביצוע", "key": None, "states": [-3], "count": 5},
            {"label": "בביצוע", "key": None, "states": [-1], "count": 1},
        ]

    def test_a_state_with_no_word_is_said_as_its_number(self) -> None:
        groups = record_tables.status_groups(INCIDENT_TABLE, {"99": 2})

        assert groups == [{"label": "מצב 99", "key": None, "states": [99], "count": 2}]

    def test_a_record_with_no_state_is_counted_and_cannot_be_narrowed_to(self) -> None:
        groups = record_tables.status_groups(INCIDENT_TABLE, {"": 3, "1": 1})

        assert groups[0] == {"label": "ללא סטטוס", "key": None, "states": [], "count": 3}

    def test_the_counts_add_up_to_the_population(self) -> None:
        counts = {"1": 5, "2": 3, "4": 2, "6": 1, "7": 4, "8": 1}

        groups = record_tables.status_groups(INCIDENT_TABLE, counts)

        assert sum(g["count"] for g in groups) == sum(counts.values())

    def test_the_executor_sends_the_groups_with_the_breakdown(self) -> None:
        from app.services.assistant.plans import GroupDimension, StructuredOperation
        from app.services.assistant.structured_queries import StructuredFact

        fact = StructuredFact(
            evidence_id="Q2",
            operation=StructuredOperation.GROUP_COUNT,
            table=INCIDENT_TABLE,
            value={"1": 3, "6": 1},
            unit=str(GroupDimension.STATE),
            contributing_count=4,
        )

        assert fact.as_dict()["groups"] == record_tables.status_groups(
            INCIDENT_TABLE, {"1": 3, "6": 1}
        )

    def test_a_breakdown_by_something_else_has_no_groups(self) -> None:
        from app.services.assistant.plans import GroupDimension, StructuredOperation
        from app.services.assistant.structured_queries import StructuredFact

        fact = StructuredFact(
            evidence_id="Q2",
            operation=StructuredOperation.GROUP_COUNT,
            table=INCIDENT_TABLE,
            value={"Storage": 3},
            unit=str(GroupDimension.TEAM),
            contributing_count=3,
        )

        assert "groups" not in fact.as_dict()


class TestTheRowCarriesItsStage:
    def test_a_ticket_row_says_the_stage_that_colours_it(self) -> None:
        row = Incident(sys_id="1" * 32, number="INC9", state=6, impact=4, opened_at=WHEN)

        summary = _record_summary(row)

        assert summary["state_label"] == "נסגר"
        assert summary["state_key"] == "closed"

    def test_a_ticket_row_carries_its_sla_level(self) -> None:
        summary = _record_summary(Incident(sys_id="2" * 32, number="INC10", state=1, impact=4))

        assert (summary["impact"], summary["impact_label"]) == ("urgent", "Urgent")

    def test_a_ticket_with_no_level_the_profile_lists_has_none(self) -> None:
        summary = _record_summary(Incident(sys_id="3" * 32, number="INC11", state=1, impact=None))

        assert (summary["impact"], summary["impact_label"]) == (None, None)

    def test_an_activity_row_has_no_stage(self) -> None:
        summary = _record_summary(ChangeRequest(sys_id="4" * 32, number="CHG9", u_state=-1))

        assert summary["state_key"] is None
        assert "impact" not in summary
