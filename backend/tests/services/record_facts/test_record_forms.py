"""Reading what a request's catalogue form said - the pure part.

The rule under every assertion here: a fact is stated only when the form says it. An answer that
is not recognisably a checkbox's is unanswered, a quantity that cannot be converted exactly is no
quantity, and a resource named twice with two answers is dropped - because each of the opposite
choices draws a believable chart from nothing.
"""

from __future__ import annotations

from decimal import Decimal
from pathlib import Path

import pytest

from app.services.record_facts import forms
from app.services.record_facts.forms import (
    FormMapping,
    convert_quantity,
    load_mapping,
    parse_checkbox,
    parse_date,
    parse_description_resources,
    parse_project_from_title,
    parse_quantity_text,
    read_form,
)

D = Decimal


class TestUrgentFlag:
    """The urgent question is a *checkbox*: ServiceNow stores it as ``true`` or ``false``."""

    @pytest.mark.parametrize("raw", ["true", "True", " TRUE ", "1", True])
    def test_checked_spellings(self, raw: object) -> None:
        assert parse_checkbox(raw) is True

    @pytest.mark.parametrize("raw", ["false", "False", " FALSE ", "0", False])
    def test_unchecked_spellings(self, raw: object) -> None:
        assert parse_checkbox(raw) is False

    @pytest.mark.parametrize(
        "raw",
        [None, "", "  ", "maybe", "2", "urgent", "null", "yes", "Y", "on", "כן", "לא", "no"],
    )
    def test_anything_else_is_unanswered_and_never_true_or_normal(self, raw: object) -> None:
        """A non-empty string is not a checked box, and neither is a Yes/No question's word -
        the variable is no longer a Yes/No - so none of them is read as an answer."""
        assert parse_checkbox(raw) is None

    def test_the_variable_is_the_products_own_definition(self) -> None:
        facts = read_form(
            {"is_an_urgent_production_issue": "true"},
            title=None,
            description=None,
            mapping=FormMapping(),
        )

        assert facts.urgent is True

    def test_a_form_without_the_variable_is_unanswered(self) -> None:
        facts = read_form({"other": "true"}, title=None, description=None, mapping=FormMapping())

        assert facts.urgent is None

    def test_priority_like_words_in_the_text_never_make_a_request_urgent(self) -> None:
        facts = read_form(
            {},
            title="URGENT production issue",
            description="This is urgent!",
            mapping=FormMapping(),
        )

        assert facts.urgent is None


class TestUnits:
    @pytest.mark.parametrize(
        ("resource", "number", "unit", "expected"),
        [
            ("object_storage", "10", "TB", D("10.000")),
            ("object_storage", "10", "tb", D("10.000")),
            ("object_storage", "2000", "GB", D("2.000")),
            ("block_storage", "1", "PB", D("1000.000")),
            ("block_storage", "500000", "MB", D("0.500")),
            ("memory", "32", "GB", D("32.000")),
            ("memory", "1", "TB", D("1000.000")),
            ("memory", "1024", "MB", D("1.024")),
            # The owner's CPU figure is in GB. "vCPU" was the dashboard's own word for the
            # number, so it reads as the number it carries; a byte unit is converted.
            ("cpu", "8", "vCPU", D("8.000")),
            ("cpu", "8", "cores", D("8.000")),
            ("cpu", "8", None, D("8.000")),
            ("cpu", "8", "GB", D("8.000")),
            ("cpu", "2000", "MB", D("2.000")),
            ("cpu", "1", "TB", D("1000.000")),
        ],
    )
    def test_each_resource_is_converted_into_its_one_canonical_unit(
        self, resource: str, number: str, unit: str | None, expected: Decimal
    ) -> None:
        assert convert_quantity(resource, number, unit) == expected

    def test_binary_and_decimal_units_are_different_units(self) -> None:
        assert convert_quantity("memory", "1", "GB") == D("1.000")
        assert convert_quantity("memory", "1", "GiB") == D("1.074")
        assert convert_quantity("object_storage", "1", "TiB") == D("1.100")

    def test_a_missing_unit_means_the_canonical_one(self) -> None:
        assert convert_quantity("object_storage", "50", None) == D("50.000")
        assert convert_quantity("memory", "64", None) == D("64.000")

    @pytest.mark.parametrize(
        ("resource", "unit"),
        [("memory", "furlongs"), ("object_storage", "cores"), ("cpu", "furlongs")],
    )
    def test_an_unknown_or_foreign_unit_is_a_refusal_not_a_guess(
        self, resource: str, unit: str
    ) -> None:
        assert convert_quantity(resource, "8", unit) is None

    def test_a_negative_quantity_is_not_a_quantity(self) -> None:
        assert convert_quantity("memory", "-4", "GB") is None

    @pytest.mark.parametrize(
        ("text", "expected"),
        [
            ("50", D("50.000")),
            ("50 TB", D("50.000")),
            ("1,280 GB", D("1280.000")),
            (" 8 vCPU", D("8.000")),
        ],
    )
    def test_a_variables_value_with_a_unit_or_without(self, text: str, expected: Decimal) -> None:
        resource = "cpu" if "vCPU" in text else "object_storage" if "TB" in text else "memory"
        assert parse_quantity_text(resource, text) == expected

    @pytest.mark.parametrize("text", [None, "", "lots", "about 5 TB", "5 TB or so"])
    def test_prose_is_not_a_quantity(self, text: str | None) -> None:
        assert parse_quantity_text("object_storage", text) is None


DESCRIPTION = """נושא: הגדלת Object Storage לפרויקט Data Lake - Data
סביבה: Production
נדרש לבדוק את ההשפעה על השירותים הרלוונטיים.
משאבים מבוקשים:
Object Storage: 10 TB
Block Storage: 2 TB
Memory: 32 GB
CPU: 8 vCPU
המשאבים מיועדים להרחבת תשתית קיימת."""


class TestDescriptionBlock:
    def test_the_explicit_block_is_read(self) -> None:
        assert parse_description_resources(DESCRIPTION) == {
            "object_storage": D("10.000"),
            "block_storage": D("2.000"),
            "memory": D("32.000"),
            "cpu": D("8.000"),
        }

    def test_text_that_merely_mentions_a_resource_is_not_read(self) -> None:
        assert parse_description_resources("We need Object Storage: 10 TB soon.") == {}
        assert parse_description_resources("Object Storage: 10 TB\nMemory: 32 GB") == {}

    def test_the_block_ends_at_the_first_line_that_is_not_a_resource(self) -> None:
        text = "משאבים מבוקשים:\nMemory: 32 GB\nסוף\nCPU: 99 vCPU"

        assert parse_description_resources(text) == {"memory": D("32.000")}

    def test_a_resource_named_twice_is_ambiguous_and_dropped(self) -> None:
        text = "משאבים מבוקשים:\nMemory: 32 GB\nMemory: 64 GB\nCPU: 8 vCPU"

        assert parse_description_resources(text) == {"cpu": D("8.000")}

    def test_a_line_with_an_unconvertible_unit_is_dropped(self) -> None:
        text = "משאבים מבוקשים:\nMemory: 32 furlongs\nCPU: 8 vCPU"

        assert parse_description_resources(text) == {"cpu": D("8.000")}

    @pytest.mark.parametrize("text", [None, "", "no block here"])
    def test_no_block_no_resources(self, text: str | None) -> None:
        assert parse_description_resources(text) == {}

    def test_windows_line_endings_are_fine(self) -> None:
        text = DESCRIPTION.replace("\n", "\r\n")

        assert parse_description_resources(text)["memory"] == D("32.000")

    def test_the_english_header_is_accepted_too(self) -> None:
        assert parse_description_resources("Requested resources:\nCPU: 4") == {"cpu": D("4.000")}


class TestProject:
    @pytest.mark.parametrize(
        ("title", "project"),
        [
            ("הגדלת Object Storage לפרויקט Data Lake - Data", "Data Lake"),
            ("הקצאת Block Storage לסביבת Kubernetes - Production", "Kubernetes"),
            ("הגדלת Memory לשירות Analytics - Staging", "Analytics"),
            ("הקצאת CPU לסביבת AI Research - Development", "AI Research"),
            ("הגדלת CPU לשרת Application", "Application"),
        ],
    )
    def test_the_name_after_the_phrase_up_to_the_suffix(self, title: str, project: str) -> None:
        assert parse_project_from_title(title) == project

    @pytest.mark.parametrize("title", [None, "", "Apple iPad 3", "פתיחת Model Endpoint בשירות AI"])
    def test_a_title_without_the_phrase_names_no_project(self, title: str | None) -> None:
        assert parse_project_from_title(title) is None


class TestReadForm:
    def mapping(self) -> FormMapping:
        return FormMapping(
            project=("project_name",),
            planned_date=("planned_date",),
            resources={"memory": ("memory_size",), "cpu": ("cpu_count",)},
        )

    def test_a_variable_beats_the_description_and_the_title(self) -> None:
        facts = read_form(
            {"project_name": "Atlas", "memory_size": "64 GB"},
            title="הגדלת Memory לפרויקט Data Lake - Data",
            description=DESCRIPTION,
            mapping=self.mapping(),
        )

        assert facts.project == "Atlas"
        assert facts.project_source == "variables"
        assert facts.resources["memory"] == D("64.000")
        # What the form did not carry is filled in from the description.
        assert facts.resources["cpu"] == D("8.000")
        assert facts.resources_source == "variables"

    def test_the_description_is_the_source_when_no_variable_gives_a_resource(self) -> None:
        facts = read_form({}, title=None, description=DESCRIPTION, mapping=self.mapping())

        assert facts.resources_source == "description"
        assert set(facts.resources) == {"object_storage", "block_storage", "memory", "cpu"}

    def test_the_title_is_the_weakest_source_and_says_so(self) -> None:
        facts = read_form(
            {}, title="הגדלת CPU לפרויקט Atlas - Data", description=None, mapping=FormMapping()
        )

        assert (facts.project, facts.project_source) == ("Atlas", "title")
        assert facts.resources == {}
        assert facts.resources_source is None

    def test_a_request_that_asks_for_nothing_has_no_resources_at_all(self) -> None:
        facts = read_form({}, title="Apple iPad 3", description=None, mapping=FormMapping())

        assert facts == forms.FormFacts()

    def test_the_planned_date_is_read_from_a_date_or_a_datetime(self) -> None:
        assert parse_date("2026-09-01") is not None
        assert str(parse_date("2026-09-01 12:30:00")) == "2026-09-01"
        assert parse_date("soon") is None
        assert parse_date(None) is None

        facts = read_form(
            {"planned_date": "2026-10-05 08:00:00"},
            title=None,
            description=None,
            mapping=self.mapping(),
        )
        assert str(facts.planned_date) == "2026-10-05"


class TestMappingFile:
    def test_with_no_file_only_the_urgent_variable_is_known(self, tmp_path: Path) -> None:
        mapping = load_mapping(tmp_path / "missing.toml")

        assert mapping.urgent == ("is_an_urgent_production_issue",)
        assert mapping.project == ()
        assert mapping.resources == {}

    def test_names_are_lowered_and_may_be_one_or_several(self, tmp_path: Path) -> None:
        path = tmp_path / "forms.toml"
        path.write_text(
            '[variables]\nproject = "Project_Name"\nmemory = ["Memory_Size", "ram"]\n',
            encoding="utf-8",
        )

        mapping = load_mapping(path)

        assert mapping.project == ("project_name",)
        assert mapping.resources["memory"] == ("memory_size", "ram")
        assert mapping.urgent == ("is_an_urgent_production_issue",)
        assert mapping.names() >= {"project_name", "memory_size", "ram"}

    def test_the_shipped_file_is_valid_and_names_the_urgent_variable(self) -> None:
        mapping = load_mapping()

        assert "is_an_urgent_production_issue" in mapping.urgent
