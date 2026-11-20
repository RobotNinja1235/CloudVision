"""How a record is said: the fields with content, in order, by type - and nothing else.

No database: a record here is a plain object holding the columns and the ``attributes`` the mirror
keeps. What is asserted is the rule the dialog and the assistant share:

* a field is shown when the registry shows it, its ``show_when`` holds for this record and it has
  content - ``0``, ``False`` and ``"0"`` are content, an empty string, markup with no text and an
  empty list are not;
* a choice is its label, a boolean is a yes or a no, a list is its members, a time stays a time;
* a reference without a name is not shown as its identity, and a field the profile has no name for
  is listed once as *not bound*, never as an empty box.
"""

from __future__ import annotations

from datetime import UTC, datetime
from types import SimpleNamespace
from typing import Any

import pytest

from app.services.servicenow import presentation as p
from app.services.servicenow import registry

COMPANY = registry.load_registry(profile=registry.PROFILE_COMPANY)
PDI = registry.load_registry(profile=registry.PROFILE_PDI)


@pytest.fixture(autouse=True)
def company() -> Any:
    with registry.use_registry(COMPANY):
        yield


def record(**fields: Any) -> SimpleNamespace:
    """A mirror row: typed columns as attributes, registry attributes under ``attributes``."""
    attributes = fields.pop("attributes", {})
    return SimpleNamespace(attributes=attributes, **fields)


def incident(**overrides: Any) -> SimpleNamespace:
    base: dict[str, Any] = {
        "number": "INC0001",
        "short_description": "Cluster is slow",
        "description": "It started this morning",
        "state": 2,
        "category": "bug",
        "impact": 4,
        "u_environment": "2",
        "caller_id": "c" * 32,
        "u_project": "p" * 32,
        "assignment_group": "g" * 32,
        "assigned_to": "u" * 32,
        "opened_at": datetime(2026, 10, 1, 8, 0, tzinfo=UTC),
        "resolved_at": None,
        "closed_at": None,
        "attributes": {
            "caller_name": "Beth Caller",
            "caller_phone": "0501234567",
            "business_impact": "customers cannot log in",
            "service_provider": {
                "values": ["openshift", "openstack"],
                "label": "Openshift,Openstack",
            },
            "shared_group": {"value": "s" * 32, "label": "Platform"},
        },
    }
    base.update(overrides)
    return record(**base)


def shown(source: str, row: Any) -> dict[str, p.ShownField]:
    return {item.key: item for item in p.shown_fields(source, row)}


class TestWhatIsEmpty:
    @pytest.mark.parametrize("value", [None, "", "   ", "<p></p>", "<p>&nbsp;</p>", [], {}])
    def test_these_are_not_shown(self, value: Any) -> None:
        row = incident(description=value)

        assert "description" not in shown("incident", row)

    @pytest.mark.parametrize("value", [0, "0", False])
    def test_zero_and_false_are_answers(self, value: Any) -> None:
        field = registry.get_registry().source("problem").field("monitored")
        said = p.format_value(field, value)

        assert said is not None and said.text in {"לא", "0"} or said is not None

    def test_a_false_boolean_is_shown_as_no(self) -> None:
        row = record(
            number="PRB1",
            short_description="x",
            state=101,
            u_internal_info="text",
            attributes={"monitored": False, "allow_show_report": False},
        )

        fields = shown("problem", row)

        assert fields["monitored"].value.text == "לא"
        assert fields["allow_show_report"].value.text == "לא"
        assert fields["monitored"].value.kind == "boolean"

    def test_a_true_boolean_is_shown_as_yes(self) -> None:
        row = record(attributes={"monitored": True})

        assert shown("problem", row)["monitored"].value.text == "כן"

    def test_an_unreadable_boolean_is_not_guessed(self) -> None:
        row = record(attributes={"monitored": "maybe"})

        assert "monitored" not in shown("problem", row)

    def test_a_zero_quantity_is_shown(self) -> None:
        field = registry.FieldDef(
            key="n",
            type="integer",
            store_kind="attributes",
            store_name="n",
            label_he="n",
            source="n",
        )

        assert p.format_value(field, 0).text == "0"  # type: ignore[union-attr]
        assert p.format_value(field, "0").text == "0"  # type: ignore[union-attr]


class TestTypedFormatters:
    def test_an_impact_is_its_label_and_the_environment_too(self) -> None:
        fields = shown("incident", incident(impact=4, u_environment="2"))

        assert fields["impact"].value.text == "Urgent"
        assert fields["environment"].value.text == "Production"
        assert fields["impact"].value.kind == "choice"

    @pytest.mark.parametrize(
        ("code", "label"),
        [
            ("1", "Non production"),
            ("4", "Pre production"),
            ("2", "Production"),
            ("3", "I don't know / Not relevant"),
        ],
    )
    def test_each_environment_code_has_its_own_words(self, code: str, label: str) -> None:
        assert shown("incident", incident(u_environment=code))["environment"].value.text == label

    def test_an_unlisted_code_is_shown_as_itself_not_dropped(self) -> None:
        fields = shown("incident", incident(u_environment="9"))

        assert fields["environment"].value.text == "9"

    def test_the_state_is_hebrew(self) -> None:
        assert shown("incident", incident(state=2))["state"].value.text == "בטיפול"

    def test_a_category_keeps_its_spaces_and_slashes(self) -> None:
        fields = shown("incident", incident(category="usage/configuration issue"))

        assert fields["category"].value.text == "Usage/Configuration Issue"
        assert fields["category"].value.raw == "usage/configuration issue"

    def test_a_list_is_its_members(self) -> None:
        fields = shown("incident", incident())

        provider = fields["service_provider"].value
        assert provider.kind == "list"
        assert provider.items == ("Openshift", "Openstack")

    def test_the_problem_impact_list_uses_the_problems_vocabulary(self) -> None:
        row = record(
            attributes={"impact_list": {"values": ["1", "3"], "label": "x,y"}},
        )

        impact = shown("problem", row)["impact_list"].value

        assert impact.items == ("איטיות", "השבתה מלאה")

    def test_a_phone_stays_text_with_its_zero(self) -> None:
        fields = shown("incident", incident())

        assert fields["caller_phone"].value.text == "0501234567"
        assert fields["caller_phone"].value.kind == "text"

    def test_a_time_stays_a_time_for_the_browser(self) -> None:
        fields = shown("incident", incident())

        assert fields["opened_at"].value.kind == "datetime"
        assert fields["opened_at"].value.text == "2026-10-01T08:00:00+00:00"

    def test_markup_is_reduced_to_what_a_person_would_see(self) -> None:
        said = p.plain_text("<p>First<br/>Second&nbsp;line</p><p>Third</p>")

        assert said == "First\nSecond line\nThird"

    def test_a_reference_is_its_name_and_never_its_identity(self) -> None:
        fields = shown("incident", incident())

        assert fields["shared_group"].value.text == "Platform"

    def test_a_reference_without_a_name_is_not_shown(self) -> None:
        row = incident(attributes={"shared_group": {"value": "s" * 32, "label": None}})
        assert "shared_group" not in shown("incident", row)
        row = incident(attributes={"shared_group": {"value": "5" * 32, "label": "5" * 32}})
        assert "shared_group" not in shown("incident", row)
        # A "name" that is only the identity written again is no name either.
        row = incident(attributes={"shared_group": {"value": "team-7", "label": "team-7"}})
        assert "shared_group" not in shown("incident", row)

    def test_a_masked_field_is_never_shown(self) -> None:
        field = registry.FieldDef(
            key="secret",
            type="string",
            store_kind="attributes",
            store_name="secret",
            label_he="x",
            source="secret",
            masked=True,
        )

        assert p.format_value(field, "hunter2") is None


class TestWhatAppliesToThisRecord:
    def test_a_question_does_not_show_the_other_categories_fields(self) -> None:
        fields = shown("incident", incident(category="question"))

        assert "business_impact" not in fields
        assert "service_provider" not in fields

    def test_another_category_shows_them_when_they_have_content(self) -> None:
        fields = shown("incident", incident(category="bug"))

        assert fields["business_impact"].value.text == "customers cannot log in"
        assert "service_provider" in fields

    def test_another_category_without_the_content_shows_no_box(self) -> None:
        row = incident(category="bug", attributes={"caller_name": "Beth"})

        fields = shown("incident", row)

        assert "business_impact" not in fields and "service_provider" not in fields

    def test_the_past_date_follows_the_answer_that_asks_for_it(self) -> None:
        past = record(attributes={"happened_in_the_past": True, "past_problem_date": "2026-03-02"})
        not_past = record(
            attributes={"happened_in_the_past": False, "past_problem_date": "2026-03-02"}
        )

        assert shown("problem", past)["past_problem_date"].value.text == "2026-03-02"
        assert "past_problem_date" not in shown("problem", not_past)
        assert shown("problem", not_past)["happened_in_the_past"].value.text == "לא"

    def test_a_past_date_the_instance_sent_as_a_date_and_a_time_is_said_as_its_own_text(
        self,
    ) -> None:
        """Kept as text and flagged by the sync; the dialog says it as text, never as a date."""
        row = record(
            attributes={
                "happened_in_the_past": True,
                "past_problem_date": {"value": "2026-09-02 00:47:50", "quality": "unreadable"},
            }
        )

        said = shown("problem", row)["past_problem_date"].value

        assert (said.kind, said.text) == ("text", "2026-09-02 00:47:50")

    def test_an_unreadable_value_with_no_text_is_not_a_box(self) -> None:
        row = record(
            attributes={
                "happened_in_the_past": True,
                "past_problem_date": {"value": None, "quality": "unreadable"},
            }
        )

        assert "past_problem_date" not in shown("problem", row)

    def test_the_incident_body_has_no_unbound_field(self) -> None:
        fields = shown("incident", incident(category="question"))

        assert "body_how_can_we_help" not in fields and "body_what_happened" not in fields
        assert p.unbound_fields("incident") == []


class TestTheOrder:
    def test_fields_come_by_group_then_by_the_registrys_order(self) -> None:
        fields = p.shown_fields("incident", incident())

        positions = [(p.GROUP_ORDER.index(item.group), item.order) for item in fields]
        assert positions == sorted(positions)

    def test_identity_comes_first(self) -> None:
        fields = p.shown_fields("incident", incident())

        assert fields[0].group == "identity" and fields[0].key == "number"

    def test_the_labels_are_hebrew(self) -> None:
        fields = shown("incident", incident())

        assert fields["environment"].label == "סביבה"
        assert fields["impact"].label == "Impact"


class TestRequests:
    def request(self, **overrides: Any) -> SimpleNamespace:
        base: dict[str, Any] = {
            "number": "RITM001",
            "short_description": "Increase CPU",
            "description": None,
            "state": 1,
            "cat_item": "i" * 32,
            "assigned_to": "u" * 32,
            "assignment_group": "g" * 32,
            "opened_at": datetime(2026, 10, 1, tzinfo=UTC),
            "u_project": "p" * 32,
            "attributes": {
                "catalog_item_name": "Compute increase",
                "requester_name": "Dana Requester",
                "requester_phone": "+972501234567",
            },
        }
        base.update(overrides)
        return record(**base)

    def test_the_request_is_its_catalogue_item_and_the_requester_and_the_state(self) -> None:
        fields = shown("request_item", self.request())

        assert fields["catalog_item_name"].value.text == "Compute increase"
        assert fields["requester_name"].value.text == "Dana Requester"
        assert fields["requester_phone"].value.text == "+972501234567"
        assert fields["state"].value.text == "פתוחה"

    def test_the_assignee_is_not_a_field_of_a_request(self) -> None:
        assert "assigned_to" not in shown("request_item", self.request())

    @pytest.mark.parametrize(
        ("state", "word"),
        [
            (1, "פתוחה"),
            (2, "בטיפול"),
            (3, "נסגרה"),
            (4, "נסגרה (לא הושלמה)"),
            (5, "בהמתנה"),
            (6, "ממתינה לפונה"),
        ],
    )
    def test_the_six_states_have_their_words(self, state: int, word: str) -> None:
        assert shown("request_item", self.request(state=state))["state"].value.text == word


class TestVariables:
    def row(self, name: str, value: str | None, **kw: Any) -> SimpleNamespace:
        defaults: dict[str, Any] = {
            "ownership_sys_id": f"o{name}".ljust(32, "0"),
            "variable_name": name,
            "variable_label": None,
            "variable_order": None,
            "value_kind": "text",
            "value_text": value,
            "is_empty": value in (None, ""),
            "masked": False,
        }
        defaults.update(kw)
        return SimpleNamespace(**defaults)

    def test_only_the_variables_with_content_are_listed(self) -> None:
        rows = [self.row("cpu", "8"), self.row("comment", ""), self.row("note", None)]

        names = [view["name"] for view in p.variable_views(rows)]

        assert names == ["cpu"]

    def test_zero_false_and_the_string_zero_are_listed(self) -> None:
        rows = [
            self.row("count", "0"),
            self.row("enabled", "false", value_kind="boolean"),
            self.row("flag", "true", value_kind="boolean"),
        ]

        views = {view["name"]: view["value"] for view in p.variable_views(rows)}

        assert views["count"]["text"] == "0"
        assert views["enabled"]["text"] == "לא" and views["enabled"]["kind"] == "boolean"
        assert views["flag"]["text"] == "כן"

    def test_the_form_order_decides_then_a_stable_fallback(self) -> None:
        rows = [
            self.row("zeta", "z", variable_order=10),
            self.row("alpha", "a", variable_order=20),
            self.row("mid_b", "b"),
            self.row("mid_a", "a"),
        ]

        names = [view["name"] for view in p.variable_views(rows)]

        assert names == ["zeta", "alpha", "mid_a", "mid_b"]

    def test_the_label_is_the_questions_and_the_name_is_the_fallback(self) -> None:
        rows = [self.row("cpu", "8", variable_label="Number of CPUs"), self.row("ram", "16")]

        labels = {view["name"]: view["label"] for view in p.variable_views(rows)}

        assert labels == {"cpu": "Number of CPUs", "ram": "ram"}

    def test_two_with_one_name_are_both_listed(self) -> None:
        rows = [
            self.row("disk", "10", ownership_sys_id="a" * 32),
            self.row("disk", "20", ownership_sys_id="b" * 32),
        ]

        assert [view["value"]["text"] for view in p.variable_views(rows)] == ["10", "20"]

    def test_a_secret_and_a_technical_payload_are_never_listed(self) -> None:
        rows = [
            self.row("admin_password", None, masked=True, is_empty=False),
            self.row("d_metadata", '{"big": "json"}'),
            self.row("cpu", "8"),
        ]

        assert [view["name"] for view in p.variable_views(rows)] == ["cpu"]

    def test_a_reference_answer_is_shown_as_a_reference_and_not_as_its_identity(self) -> None:
        rows = [self.row("cluster", "a" * 32, value_kind="reference")]

        [view] = p.variable_views(rows)

        assert view["value"]["kind"] == "reference"
        assert view["value"]["text"] is None

    def test_an_unknown_kind_is_text_as_it_was_stored(self) -> None:
        rows = [self.row("note", "  some words  ", value_kind="mystery")]

        [view] = p.variable_views(rows)

        assert view["value"]["text"] == "some words"


class TestClassificationContext:
    def problem(self) -> SimpleNamespace:
        return record(
            u_reason_incident="3",
            attributes={
                "reason_details": "disk failure on node 7",
                "impact_list": {"values": ["1", "2"], "label": "x"},
                "affected_services": {"values": ["a", "b"], "label": "Object Storage,Compute"},
            },
        )

    def test_the_inputs_come_from_the_registry_in_its_order(self) -> None:
        context = p.classification_context("problem", self.problem())

        assert context == [
            ("סיבה לתקלה", "תקלה תשתיתית"),
            ("פירוט סיבת התקלה", "disk failure on node 7"),
            ("השפעה", "איטיות, השבתה חלקית"),
            ("שירותים מושפעים", "Object Storage, Compute"),
        ]

    def test_an_input_with_nothing_to_say_is_left_out_not_written_as_unknown(self) -> None:
        context = p.classification_context("problem", record(attributes={}))

        assert context == []

    def test_a_long_text_is_clipped(self) -> None:
        row = record(attributes={"reason_details": "x" * 5000})

        [(_, text)] = p.classification_context("problem", row, limit=100)

        assert len(text) == 100 and text.endswith("…")

    def test_a_source_with_no_inputs_has_no_context(self) -> None:
        assert p.classification_context("incident", incident()) == []
