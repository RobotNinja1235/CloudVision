"""Phase 18's live ServiceNow reads, against an in-memory instance.

What is pinned here is the part a mocked HTTP layer can prove honestly: which
relationship the adapter is willing to believe, what it asks the instance for,
and how each failure surfaces as a state rather than as an empty table. Whether
the company instance actually has these tables is a live-verification question,
and nothing here claims to answer it.
"""

from __future__ import annotations

from datetime import UTC, datetime

import pytest

from app.services.activity_coordination import metadata, related
from app.services.activity_coordination.detail import MirrorSummary, read_live_form
from app.services.activity_coordination.metadata import FieldMeta
from app.services.activity_coordination.values import convert, plain_text

from .fake_instance import FakeInstance, dictionary_entry

CHANGE = "a" * 32
EXECUTION = related.SECTIONS_BY_KEY["execution"]


@pytest.fixture(autouse=True)
def _fresh_metadata() -> None:
    metadata.clear_cache()


def execution_table(**overrides: object) -> FakeInstance:
    instance = FakeInstance(
        tables={"u_perform_change"},
        dictionary={
            "u_perform_change": [
                dictionary_entry(
                    "u_perform_change", "u_change", "reference", "Change", "change_request"
                ),
                dictionary_entry("u_perform_change", "u_order", "integer", "Order"),
                dictionary_entry("u_perform_change", "u_subject", "string", "Subject"),
                dictionary_entry("u_perform_change", "u_duration", "glide_duration", "Duration"),
                dictionary_entry("u_perform_change", "u_notes", "journal", "Notes"),
                dictionary_entry(
                    "u_perform_change", "sys_created_on", "glide_date_time", "Created"
                ),
            ]
        },
        list_layouts={"u_perform_change": ["u_order", "u_subject", "u_duration", "u_notes"]},
    )
    for key, value in overrides.items():
        setattr(instance, key, value)
    return instance


def read(instance: FakeInstance, spec: related.SectionSpec = EXECUTION) -> related.SectionResult:
    with instance.client() as client:
        return related.read_section(client, spec, CHANGE, offset=0, limit=50, ttl_seconds=60)


class TestWhichRelationshipIsBelieved:
    def test_a_table_the_instance_does_not_have_is_unavailable(self) -> None:
        instance = FakeInstance()
        result = read(instance)
        assert (result.state, result.reason) == ("unavailable", "table_not_found")
        # Asked the catalogue, never the Table API with a guessed query.
        assert "/api/now/table/u_perform_change" not in instance.paths()

    def test_the_forms_own_related_list_names_the_parent_column(self) -> None:
        instance = execution_table(form_related_lists=["u_perform_change.u_parent_task"])
        instance.data["u_perform_change"] = lambda query: ([], 0)
        result = read(instance)
        assert (result.parent_field, result.relationship_source) == (
            "u_parent_task",
            "form_related_list",
        )

    def test_one_dictionary_reference_to_a_change_is_the_fallback(self) -> None:
        instance = execution_table()
        instance.data["u_perform_change"] = lambda query: ([], 0)
        result = read(instance)
        assert (result.parent_field, result.relationship_source) == (
            "u_change",
            "dictionary_reference",
        )

    def test_two_references_and_no_form_entry_is_not_guessed(self) -> None:
        instance = execution_table()
        instance.dictionary["u_perform_change"].append(
            dictionary_entry(
                "u_perform_change", "u_origin", "reference", "Origin", "change_request"
            )
        )
        result = read(instance)
        assert (result.state, result.reason) == ("unmapped", "ambiguous_parent_reference")
        assert instance.queries_for("u_perform_change") == []

    def test_no_reference_at_all_is_unmapped(self) -> None:
        instance = execution_table()
        instance.dictionary["u_perform_change"] = instance.dictionary["u_perform_change"][1:]
        result = read(instance)
        assert (result.state, result.reason) == ("unmapped", "no_parent_reference")


class TestReadingRows:
    def test_rows_are_read_by_the_parent_column_in_step_order(self) -> None:
        instance = execution_table()
        instance.data["u_perform_change"] = lambda query: (
            [
                {
                    "sys_id": {"value": "r1", "display_value": "r1"},
                    "u_order": {"value": "1", "display_value": "1"},
                    "u_subject": {"value": "Deploy", "display_value": "Deploy"},
                    "u_duration": {"value": "1970-01-01 00:00:00", "display_value": "0 Minutes"},
                }
            ],
            7,
        )
        result = read(instance)

        assert result.state == "loaded"
        assert instance.queries_for("u_perform_change") == [
            f"u_change={CHANGE}^ORDERBYu_order^ORDERBYsys_id"
        ]
        # List layout order; the journal column and sys_ columns are not shown,
        # and neither is the parent reference itself.
        assert [column.name for column in result.columns] == ["u_order", "u_subject", "u_duration"]
        assert result.total == 7
        cells = {cell.name: cell for cell in result.rows[0].cells}
        # A zero duration is a measured zero, not an empty cell.
        assert cells["u_duration"].value == "0"

    def test_a_table_without_an_order_column_reads_in_creation_order(self) -> None:
        instance = execution_table()
        instance.dictionary["u_perform_change"] = [
            e for e in instance.dictionary["u_perform_change"] if e["element"]["value"] != "u_order"
        ]
        instance.list_layouts = {}
        instance.data["u_perform_change"] = lambda query: ([], 0)
        read(instance)
        assert instance.queries_for("u_perform_change") == [
            f"u_change={CHANGE}^ORDERBYsys_created_on^ORDERBYsys_id"
        ]

    def test_an_empty_relationship_is_a_successful_empty_answer(self) -> None:
        instance = execution_table()
        instance.data["u_perform_change"] = lambda query: ([], 0)
        result = read(instance)
        assert (result.state, result.rows, result.total) == ("loaded", [], 0)

    def test_a_denied_read_is_forbidden_not_empty(self) -> None:
        instance = execution_table()
        instance.data["u_perform_change"] = lambda query: 403
        result = read(instance)
        assert (result.state, result.reason, result.rows) == ("forbidden", "rows_forbidden", [])

    def test_a_failed_read_is_an_error_not_empty(self) -> None:
        instance = execution_table()
        instance.data["u_perform_change"] = lambda query: 500
        result = read(instance)
        assert result.state == "error"

    def test_a_malformed_change_identity_is_refused_before_any_request(self) -> None:
        instance = execution_table()
        with instance.client() as client, pytest.raises(ValueError):
            related.read_section(client, EXECUTION, "x' OR 1=1", offset=0, limit=10, ttl_seconds=60)
        assert instance.requests == []

    def test_metadata_is_reused_within_its_lifetime(self) -> None:
        instance = execution_table()
        instance.data["u_perform_change"] = lambda query: ([], 0)
        read(instance)
        first = len(instance.requests)
        read(instance)
        # The second open costs one request: the rows.
        assert len(instance.requests) - first == 1


class TestTheCatalogue:
    def test_six_sections_in_the_products_order(self) -> None:
        assert [spec.table for spec in related.SECTIONS] == [
            "u_list_activity_promotions",
            "u_preliminary_actions_preparations",
            "u_perform_change",
            "u_roll_back",
            "u_total_roll_back",
            "u_risk_management",
        ]
        assert [spec.layout for spec in related.SECTIONS[-2:]] == ["narrow", "wide"]


class TestValues:
    @staticmethod
    def meta(kind: str) -> FieldMeta:
        return FieldMeta("f", "Field", kind, None)

    def test_a_date_time_becomes_an_iso_instant_not_the_accounts_display(self) -> None:
        value = convert(
            {"value": "2026-09-08 05:31:13", "display_value": "08/09/2026 08:31:13"},
            self.meta("glide_date_time"),
        )
        assert value.value == "2026-09-08T05:31:13Z"

    def test_a_duration_is_whole_seconds_from_the_epoch_marker(self) -> None:
        value = convert(
            {"value": "1970-01-02 10:20:00", "display_value": "1 Day 10 Hours"},
            self.meta("glide_duration"),
        )
        assert value.value == str(34 * 3600 + 20 * 60)

    def test_markup_never_reaches_the_browser(self) -> None:
        value = convert(
            {"value": "<p>Step<script>x()</script></p><br/>two", "display_value": ""},
            self.meta("html"),
        )
        assert value.display is not None and "<" not in value.display
        assert plain_text("a<br>b &amp; c") == "a\nb & c"

    def test_a_reference_shows_the_name_and_keeps_the_identity(self) -> None:
        value = convert(
            {"value": "b" * 32, "display_value": "Daniel Cohen"}, self.meta("reference")
        )
        assert (value.value, value.display) == ("b" * 32, "Daniel Cohen")

    def test_false_is_not_empty(self) -> None:
        value = convert({"value": "false", "display_value": "false"}, self.meta("boolean"))
        assert (value.value, value.display) == ("false", "לא")

    def test_an_empty_field_is_empty(self) -> None:
        value = convert({"value": "", "display_value": ""}, self.meta("string"))
        assert (value.value, value.display) == (None, None)


def summary(start: datetime, end: datetime) -> MirrorSummary:
    return MirrorSummary(
        sys_id=CHANGE,
        number="CHG0030061",
        title="Upgrade",
        team="Software",
        service="OpenShift",
        planned_start=start,
        planned_end=end,
        u_state=-5,
        state_label="נפתח",
        u_type=0,
        type_label="תיאום פעילות יחידתי",
        planned_duration_seconds=3600,
        actual_start=None,
        actual_end=None,
        change_type=None,
    )


def change_form() -> FakeInstance:
    entries = [
        ("number", "string", "Number"),
        ("short_description", "string", "Short description"),
        ("description", "string", "Description"),
        ("implementation_plan", "string", "Implementation plan"),
        ("backout_plan", "string", "Backout plan"),
        ("risk", "integer", "Risk"),
        ("assigned_to", "reference", "Assigned to"),
        ("start_date", "glide_date_time", "Planned start date"),
        ("end_date", "glide_date_time", "Planned end date"),
        ("work_notes", "journal_input", "Work notes"),
    ]
    return FakeInstance(
        dictionary={
            "change_request": [
                dictionary_entry("change_request", n, t, label) for n, t, label in entries
            ]
        },
        form_sections=[
            (
                "",
                [
                    ("process_flow.xml", "formatter"),
                    ("number", ""),
                    (".split", ".split"),
                    ("risk", ""),
                ],
            ),
            ("Planning", [("implementation_plan", ""), ("backout_plan", ""), ("cmdb_ci.name", "")]),
            ("Notes", [("work_notes", "")]),
        ],
        records={
            CHANGE: {
                "sys_id": {"value": CHANGE, "display_value": CHANGE},
                "number": {"value": "CHG0030061", "display_value": "CHG0030061"},
                "risk": {"value": "3", "display_value": "Moderate"},
                "assigned_to": {"value": "c" * 32, "display_value": "Daniel Cohen"},
                "description": {
                    "value": "Upgrade the workers",
                    "display_value": "Upgrade the workers",
                },
                "implementation_plan": {"value": "1. drain", "display_value": "1. drain"},
                "backout_plan": {"value": "", "display_value": ""},
                "start_date": {"value": "2026-09-18 05:31:13", "display_value": "x"},
                "end_date": {"value": "2026-09-18 08:31:13", "display_value": "x"},
            }
        },
    )


class TestTheLiveForm:
    def test_the_form_is_laid_out_as_the_instance_lays_it_out(self) -> None:
        instance = change_form()
        with instance.client() as client:
            form = read_live_form(
                client,
                CHANGE,
                summary(
                    datetime(2026, 9, 18, 5, 31, 13, tzinfo=UTC),
                    datetime(2026, 9, 18, 8, 31, 13, tzinfo=UTC),
                ),
                ttl_seconds=60,
            )

        assert form.state == "loaded"
        assert [(s.caption, [f.name for f in s.fields]) for s in form.sections] == [
            ("", ["number", "risk"]),
            ("Planning", ["implementation_plan", "backout_plan"]),
        ]
        # Excluded, and said so - never silently dropped.
        assert dict(form.excluded) == {
            "cmdb_ci.name": "dot_walked",
            "work_notes": "activity_stream",
        }
        assert [(f.label, f.display) for f in form.narrative] == [
            ("תיאור", "Upgrade the workers"),
            ("תוכנית יישום", "1. drain"),
            ("ביטול (Rollback)", None),
        ]
        assert form.extras["risk"].display == "Moderate"
        assert form.extras["assigned_to"].display == "Daniel Cohen"
        assert form.schedule_changed is False

    def test_a_schedule_moved_since_the_last_sync_is_flagged(self) -> None:
        instance = change_form()
        with instance.client() as client:
            form = read_live_form(
                client,
                CHANGE,
                summary(
                    datetime(2026, 9, 17, tzinfo=UTC), datetime(2026, 9, 18, 8, 31, 13, tzinfo=UTC)
                ),
                ttl_seconds=60,
            )
        assert form.schedule_changed is True

    def test_a_record_the_instance_no_longer_has_is_not_found(self) -> None:
        instance = change_form()
        instance.records = {}
        with instance.client() as client:
            form = read_live_form(
                client,
                CHANGE,
                summary(datetime(2026, 9, 17, tzinfo=UTC), datetime(2026, 9, 18, tzinfo=UTC)),
                ttl_seconds=60,
            )
        assert form.state == "not_found"

    def test_a_denied_record_is_forbidden(self) -> None:
        instance = change_form()
        instance.records = {CHANGE: 403}
        with instance.client() as client:
            form = read_live_form(
                client,
                CHANGE,
                summary(datetime(2026, 9, 17, tzinfo=UTC), datetime(2026, 9, 18, tzinfo=UTC)),
                ttl_seconds=60,
            )
        assert form.state == "forbidden"

    def test_every_request_is_a_get(self) -> None:
        instance = change_form()
        with instance.client() as client:
            read_live_form(
                client,
                CHANGE,
                summary(datetime(2026, 9, 17, tzinfo=UTC), datetime(2026, 9, 18, tzinfo=UTC)),
                ttl_seconds=60,
            )
        assert instance.requests and {r.method for r in instance.requests} == {"GET"}
