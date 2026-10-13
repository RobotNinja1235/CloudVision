"""Phase 18's live ServiceNow reads, against an in-memory instance.

What is pinned here is the part a mocked HTTP layer can prove honestly: which
relationship the adapter is willing to believe, what it asks the instance for,
and how each failure surfaces as a state rather than as an empty table. Whether
the company instance actually has these tables is a live-verification question,
and nothing here claims to answer it.
"""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any

import pytest

from app.core.config import Settings
from app.services.activity_coordination import metadata, record, related
from app.services.activity_coordination.detail import MirrorSummary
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
        # The rollback steps and their total share a card (the total is attached to the steps);
        # the risk table has a card of its own.
        assert [spec.layout for spec in related.SECTIONS[-3:]] == ["full", "attached", "full"]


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


def summary(
    start: datetime, end: datetime, sys_id: str = CHANGE, number: str = "CHG0030061"
) -> MirrorSummary:
    return MirrorSummary(
        sys_id=sys_id,
        number=number,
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


# The Change fields the record shows, with the labels the instance gives them.
FORM_FIELDS = [
    ("number", "string", "Number"),
    ("assignment_group", "reference", "Assignment group"),
    ("business_service", "reference", "Service"),
    ("short_description", "string", "Short description"),
    ("description", "string", "Description"),
    ("u_state", "integer", "סטטוס פעילות"),
    ("u_type", "integer", "סוג פעילות"),
    ("start_date", "glide_date_time", "Planned start date"),
    ("u_duration", "glide_duration", "משך מתוכנן"),
    ("end_date", "glide_date_time", "Planned end date"),
]

#: Fields the form has and the record deliberately does not show.
UNSHOWN = [
    ("implementation_plan", "string", "Implementation plan"),
    ("risk", "integer", "Risk"),
    ("work_notes", "journal_input", "Work notes"),
]

FILE_A = "f" * 31 + "1"
FILE_B = "f" * 31 + "2"
FILE_C = "f" * 31 + "3"
OTHER = "b" * 32
THIRD = "c" * 32

START = datetime(2026, 9, 18, 5, 31, 13, tzinfo=UTC)
END = datetime(2026, 9, 18, 8, 31, 13, tzinfo=UTC)


def raw(value: str, shown: str | None = None) -> dict[str, str]:
    return {"value": value, "display_value": value if shown is None else shown}


def change_row(sys_id: str, **overrides: dict[str, str]) -> dict[str, Any]:
    row: dict[str, Any] = {
        "sys_id": raw(sys_id),
        "number": raw("CHG0030061"),
        "assignment_group": raw("g" * 32, "Software"),
        "business_service": raw("s" * 32, "OpenShift"),
        "short_description": raw("Upgrade"),
        "description": raw("Upgrade the workers"),
        "u_state": raw("3", "הסתיים"),
        "u_type": raw("0", "תיאום פעילות יחידתי"),
        "start_date": raw("2026-09-18 05:31:13", "18/09/2026 08:31:13"),
        "u_duration": raw("1970-01-01 03:00:00", "3 Hours"),
        "end_date": raw("2026-09-18 08:31:13", "18/09/2026 11:31:13"),
        "u_previous_a": raw("", ""),
        "u_previous_b": raw("", ""),
    }
    row.update(overrides)
    return row


def attachment_row(
    sys_id: str, parent: str, name: str, table: str = "change_request", **extra: str
):
    row = {
        "sys_id": sys_id,
        "file_name": name,
        "table_name": table,
        "table_sys_id": parent,
        "content_type": "text/plain",
        "size_bytes": "12",
        "sys_created_on": "2026-09-10 08:00:00",
        "sys_created_by": "harel",
    }
    row.update(extra)
    return row


def record_instance() -> FakeInstance:
    """A Change table with the ten fields, two file columns and one related table."""
    entries = [
        dictionary_entry("change_request", name, kind, label) for name, kind, label in FORM_FIELDS
    ]
    entries += [
        dictionary_entry("change_request", name, kind, label) for name, kind, label in UNSHOWN
    ]
    entries += [
        dictionary_entry("change_request", "u_previous_a", "file_attachment", "תחקירים קודמים"),
        dictionary_entry("change_request", "u_previous_b", "file_attachment", "תחקירים קודמים 2"),
        dictionary_entry("change_request", "", "collection", ""),
    ]
    instance = FakeInstance(
        tables={"u_perform_change"},
        dictionary={
            "change_request": entries,
            "u_perform_change": [
                dictionary_entry(
                    "u_perform_change", "u_change", "reference", "Change", "change_request"
                ),
                dictionary_entry("u_perform_change", "u_order", "integer", "Order"),
                dictionary_entry("u_perform_change", "u_subject", "string", "Subject"),
            ],
        },
        list_layouts={"u_perform_change": ["u_order", "u_subject"]},
    )
    instance.data["change_request"] = lambda query: (
        [change_row(sys_id) for sys_id in query.removeprefix("sys_idIN").split("^")[0].split(",")],
        None,
    )
    instance.data["sys_attachment"] = lambda query: ([], 0)
    instance.data["u_perform_change"] = lambda query: ([], 0)
    return instance


@pytest.fixture
def use(monkeypatch: pytest.MonkeyPatch):
    """Point the assembly at an in-memory instance instead of the configured one."""

    def _use(instance: FakeInstance) -> FakeInstance:
        monkeypatch.setattr(record, "open_client", lambda settings: instance.client())
        return instance

    return _use


def read_records(*summaries: MirrorSummary) -> dict[str, record.ActivityRecord]:
    return record.read_records(Settings(servicenow_url=None), {s.sys_id: s for s in summaries})


class TestTheNamedFields:
    def test_only_the_ten_fields_are_asked_for_and_none_of_the_rest(self, use) -> None:
        instance = use(record_instance())

        read_records(summary(START, END))

        [request] = instance.calls_to("change_request")
        asked = instance.param(request, "sysparm_fields").split(",")
        assert asked == [
            "sys_id",
            *[name for name, _, _ in FORM_FIELDS],
            "u_previous_a",
            "u_previous_b",
        ]
        for name, _, _ in UNSHOWN:
            assert name not in asked
        assert instance.param(request, "sysparm_display_value") == "all"

    def test_the_dictionary_is_asked_for_those_fields_and_for_file_columns_only(self, use) -> None:
        instance = use(record_instance())

        read_records(summary(START, END))

        queries = instance.queries_for("sys_dictionary")
        change = [q for q in queries if "u_perform_change" not in q]
        assert len(change) == 2
        named, files = change
        assert all(f"{name}" in named for name, _, _ in FORM_FIELDS)
        assert "elementIN" in named and "implementation_plan" not in named
        assert files.endswith("internal_typeINfile_attachment,user_image")

    def test_every_field_is_shown_with_the_instances_label_in_the_forms_order(self, use) -> None:
        use(record_instance())

        form = read_records(summary(START, END))[CHANGE].form

        assert form.state == "loaded"
        assert [(f.name, f.label) for f in form.fields] == [
            (name, label) for name, _, label in FORM_FIELDS
        ]
        # The technical name travels with every value: the page can show it.
        assert form.fields[0].name == "number"

    def test_the_values_are_converted_like_every_other_source_value(self, use) -> None:
        use(record_instance())

        values = {f.name: f for f in read_records(summary(START, END))[CHANGE].form.fields}

        assert values["start_date"].value == "2026-09-18T05:31:13Z"
        assert values["u_duration"].value == str(3 * 3600)
        assert values["assignment_group"].display == "Software"
        # An empty reference is empty, not the string "None".
        assert values["business_service"].display == "OpenShift"
        assert values["number"].display == "CHG0030061"

    def test_a_field_the_instances_dictionary_lacks_is_absent_not_empty(self, use) -> None:
        instance = record_instance()
        instance.dictionary["change_request"] = [
            e
            for e in instance.dictionary["change_request"]
            if e["element"]["value"] != "description"
        ]
        use(instance)

        form = read_records(summary(START, END))[CHANGE].form

        assert "description" not in [f.name for f in form.fields]
        [request] = instance.calls_to("change_request")
        assert "description" not in instance.param(request, "sysparm_fields").split(",")

    def test_a_schedule_that_moved_since_the_last_sync_is_flagged(self, use) -> None:
        use(record_instance())

        moved = summary(datetime(2026, 9, 17, tzinfo=UTC), END)
        same = summary(START, END, sys_id=OTHER)
        records = read_records(moved, same)

        assert records[CHANGE].form.schedule_changed is True
        assert records[OTHER].form.schedule_changed is False

    def test_a_record_the_instance_no_longer_has_is_not_found(self, use) -> None:
        instance = record_instance()
        instance.data["change_request"] = lambda query: ([], 0)
        use(instance)

        records = read_records(summary(START, END))

        assert records[CHANGE].form.state == "not_found"
        # The mirror's summary is still there to open with.
        assert records[CHANGE].summary.number == "CHG0030061"

    def test_a_denied_read_is_forbidden_and_the_rest_still_loads(self, use) -> None:
        instance = record_instance()
        instance.data["change_request"] = lambda query: 403
        use(instance)

        loaded = read_records(summary(START, END))[CHANGE]

        assert loaded.form.state == "forbidden"
        assert loaded.attachments.state == "loaded"
        assert {s.state for s in loaded.sections if s.spec.key == "execution"} == {"loaded"}


class TestTheFiles:
    def test_a_file_column_lists_the_file_it_holds(self, use) -> None:
        instance = record_instance()
        instance.data["change_request"] = lambda query: (
            [change_row(CHANGE, u_previous_a=raw(FILE_A, "perfect.txt"))],
            None,
        )
        instance.data["sys_attachment"] = lambda query: (
            [attachment_row(FILE_A, CHANGE, "perfect.txt", table="ZZ_YYchange_request")],
            1,
        )
        use(instance)

        groups = read_records(summary(START, END))[CHANGE].attachments.groups

        assert [(g.field, g.label, [f.file_name for f in g.files]) for g in groups] == [
            ("u_previous_a", "תחקירים קודמים", ["perfect.txt"]),
            # A column with no file is listed, and says nothing was uploaded.
            ("u_previous_b", "תחקירים קודמים 2", []),
        ]
        only = groups[0].files[0]
        assert (only.sys_id, only.content_type, only.size_bytes, only.created_by) == (
            FILE_A,
            "text/plain",
            12,
            "harel",
        )
        assert only.created_at == datetime(2026, 9, 10, 8, 0, tzinfo=UTC)

    def test_a_file_is_found_by_its_columns_name_when_the_column_holds_nothing(self, use) -> None:
        instance = record_instance()
        instance.data["sys_attachment"] = lambda query: (
            [attachment_row(FILE_B, CHANGE, "u_previous_b", table="ZZ_YYchange_request")],
            1,
        )
        use(instance)

        groups = read_records(summary(START, END))[CHANGE].attachments.groups

        assert [(g.field, len(g.files)) for g in groups] == [
            ("u_previous_a", 0),
            ("u_previous_b", 1),
        ]

    def test_files_added_to_the_record_are_listed_apart_from_the_columns(self, use) -> None:
        instance = record_instance()
        instance.data["sys_attachment"] = lambda query: (
            [
                attachment_row(FILE_C, CHANGE, "screenshot.png", content_type="image/png"),
                attachment_row(FILE_A, CHANGE, "notes.docx"),
            ],
            2,
        )
        use(instance)

        groups = read_records(summary(START, END))[CHANGE].attachments.groups

        loose = groups[-1]
        assert (loose.field, loose.label) == (None, record.GENERAL_FILES_LABEL)
        assert [f.file_name for f in loose.files] == ["screenshot.png", "notes.docx"]

    def test_each_activity_gets_only_its_own_files(self, use) -> None:
        instance = record_instance()
        instance.data["sys_attachment"] = lambda query: (
            [
                attachment_row(FILE_A, CHANGE, "mine.txt"),
                attachment_row(FILE_B, OTHER, "theirs.txt"),
            ],
            2,
        )
        use(instance)

        records = read_records(summary(START, END), summary(START, END, sys_id=OTHER))

        def names(sys_id: str) -> list[str]:
            return [f.file_name for g in records[sys_id].attachments.groups for f in g.files]

        assert names(CHANGE) == ["mine.txt"]
        assert names(OTHER) == ["theirs.txt"]

    def test_files_are_asked_for_by_identity_in_the_two_table_names(self, use) -> None:
        instance = use(record_instance())

        read_records(summary(START, END), summary(START, END, sys_id=OTHER))

        [request] = instance.calls_to("sys_attachment")
        query = instance.param(request, "sysparm_query")
        assert query.startswith(f"table_sys_idIN{CHANGE},{OTHER}")
        assert "table_nameINchange_request,ZZ_YYchange_request" in query

    def test_no_file_is_downloaded_in_the_background(self, use) -> None:
        instance = record_instance()
        instance.data["sys_attachment"] = lambda query: (
            [attachment_row(FILE_A, CHANGE, "big.zip", size_bytes="9999999")],
            1,
        )
        use(instance)

        read_records(summary(START, END))

        assert not [p for p in instance.paths() if p.startswith("/api/now/attachment/")]

    def test_a_failed_file_list_does_not_blank_the_form_or_the_tables(self, use) -> None:
        instance = record_instance()
        instance.data["sys_attachment"] = lambda query: 500
        use(instance)

        loaded = read_records(summary(START, END))[CHANGE]

        assert loaded.attachments.state == "error"
        assert loaded.attachments.groups == []
        assert loaded.form.state == "loaded"
        assert [s.state for s in loaded.sections if s.spec.key == "execution"] == ["loaded"]


def step(sys_id: str, change: str, order: int) -> dict[str, Any]:
    return {
        "sys_id": raw(sys_id),
        "u_change": raw(change, "CHG"),
        "u_order": raw(str(order)),
        "u_subject": raw(f"step {order}"),
    }


class TestSeveralRecordsCostOneSetOfRequests:
    def test_twenty_activities_cost_the_requests_one_does(self, use) -> None:
        one = use(record_instance())
        read_records(summary(START, END))
        for_one = len(one.requests)

        # Metadata is cached per instance; the second run must pay for it too.
        metadata.clear_cache()
        many_ids = [f"{index:032x}" for index in range(record.MAX_RECORDS_PER_REQUEST)]
        many = use(record_instance())
        read_records(*[summary(START, END, sys_id=sys_id) for sys_id in many_ids])

        assert len(many.requests) == for_one
        # One read of the form fields, one of the files, one per related table.
        assert len(many.calls_to("change_request")) == 1
        assert len(many.calls_to("sys_attachment")) == 1
        assert len(many.calls_to("u_perform_change")) == 1

    def test_the_rows_are_divided_among_the_activities_by_their_parent(self, use) -> None:
        instance = record_instance()
        instance.data["u_perform_change"] = lambda query: (
            [
                step("s1", CHANGE, 1),
                step("s2", OTHER, 1),
                step("s3", CHANGE, 2),
                step("s4", OTHER, 2),
                step("s5", OTHER, 3),
            ],
            5,
        )
        use(instance)

        records = read_records(summary(START, END), summary(START, END, sys_id=OTHER))

        def execution(sys_id: str) -> record.RecordSection:
            return next(s for s in records[sys_id].sections if s.spec.key == "execution")

        assert [r.sys_id for r in execution(CHANGE).rows] == ["s1", "s3"]
        assert [r.sys_id for r in execution(OTHER).rows] == ["s2", "s4", "s5"]
        assert (execution(CHANGE).total, execution(OTHER).total) == (2, 3)
        # Step order is the plan, and it is the query's: not re-sorted here.
        [request] = instance.calls_to("u_perform_change")
        query = instance.param(request, "sysparm_query")
        assert query == f"u_changeIN{CHANGE},{OTHER}^ORDERBYu_order^ORDERBYsys_id"

    def test_an_activity_with_nothing_in_a_table_has_a_real_empty_answer(self, use) -> None:
        instance = record_instance()
        instance.data["u_perform_change"] = lambda query: ([step("s1", OTHER, 1)], 1)
        use(instance)

        records = read_records(summary(START, END), summary(START, END, sys_id=OTHER))

        empty = next(s for s in records[CHANGE].sections if s.spec.key == "execution")
        assert (empty.state, empty.rows, empty.total, empty.has_more) == ("loaded", [], 0, False)

    def test_a_section_shows_fifty_rows_and_says_more_exist(self, use) -> None:
        instance = record_instance()
        many = [step(f"m{index:03d}", CHANGE, index) for index in range(60)]
        few = [step("o1", OTHER, 1), step("o2", OTHER, 2)]
        instance.data["u_perform_change"] = lambda query: (many + few, 62)
        use(instance)

        records = read_records(summary(START, END), summary(START, END, sys_id=OTHER))

        big = next(s for s in records[CHANGE].sections if s.spec.key == "execution")
        small = next(s for s in records[OTHER].sections if s.spec.key == "execution")
        assert len(big.rows) == record.SECTION_ROW_LIMIT
        # The read reached the end of the table, so what the activity has is known
        # even though only the first fifty are shown.
        assert (big.total, big.has_more) == (60, True)
        assert (len(small.rows), small.total, small.has_more) == (2, 2, False)

    def test_a_read_that_stopped_at_its_page_cap_does_not_look_complete(self, use) -> None:
        instance = record_instance()
        served: list[int] = []

        def endless(query: str):
            served.append(1)
            page = [step(f"p{len(served)}-{i}", OTHER, i) for i in range(200)]
            return page, 5000

        instance.data["u_perform_change"] = endless
        use(instance)

        records = read_records(summary(START, END))

        assert len(served) == 5
        section = next(s for s in records[CHANGE].sections if s.spec.key == "execution")
        # Nothing for this activity was seen, but the read did not reach the end, so
        # "none" is not what is known.
        assert (section.rows, section.total, section.has_more) == ([], None, True)

    def test_a_table_that_fails_does_not_blank_the_others(self, use) -> None:
        instance = record_instance()
        instance.data["u_perform_change"] = lambda query: 403
        use(instance)

        loaded = read_records(summary(START, END))[CHANGE]

        by_key = {s.spec.key: s for s in loaded.sections}
        assert (by_key["execution"].state, by_key["execution"].reason) == (
            "forbidden",
            "rows_forbidden",
        )
        # The five tables this instance does not have are said to be unavailable.
        assert {by_key[k].state for k in ("participants", "rollback", "risk")} == {"unavailable"}
        assert loaded.form.state == "loaded"

    def test_every_request_is_a_get(self, use) -> None:
        instance = use(record_instance())

        read_records(summary(START, END), summary(START, END, sys_id=OTHER))

        assert instance.requests and {r.method for r in instance.requests} == {"GET"}

    def test_metadata_is_reused_so_the_second_call_asks_only_for_data(self, use) -> None:
        instance = use(record_instance())
        read_records(summary(START, END))
        first = len(instance.requests)

        read_records(summary(START, END, sys_id=OTHER))

        # The form fields, the files, and the one related table this instance has:
        # data only. The dictionary, the table catalogue and the layouts are cached,
        # and so is the answer "this table does not exist".
        later = [request.url.path for request in instance.requests[first:]]
        assert sorted(later) == [
            "/api/now/table/change_request",
            "/api/now/table/sys_attachment",
            "/api/now/table/u_perform_change",
        ]


class TestTheCallsLimits:
    def test_more_than_the_limit_is_a_programming_error_and_asks_nothing(self, use) -> None:
        instance = use(record_instance())
        too_many = [
            summary(START, END, sys_id=f"{index:032x}")
            for index in range(record.MAX_RECORDS_PER_REQUEST + 1)
        ]

        with pytest.raises(ValueError, match="at most"):
            read_records(*too_many)
        assert instance.requests == []

    def test_a_malformed_identity_is_refused_before_any_request(self, use) -> None:
        instance = use(record_instance())

        with pytest.raises(ValueError, match="32 lowercase"):
            read_records(summary(START, END, sys_id="x' OR 1=1"))
        assert instance.requests == []

    def test_nothing_asked_is_nothing_read(self, use) -> None:
        instance = use(record_instance())

        assert read_records() == {}
        assert instance.requests == []

    def test_an_unconfigured_instance_still_returns_every_summary(self) -> None:
        records = read_records(summary(START, END))

        loaded = records[CHANGE]
        assert loaded.summary.number == "CHG0030061"
        assert loaded.form.state == "not_configured"
        assert loaded.attachments.state == "not_configured"
        assert {s.state for s in loaded.sections} == {"not_configured"}
