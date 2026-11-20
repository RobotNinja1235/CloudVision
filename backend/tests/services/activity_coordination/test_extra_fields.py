"""The activity record's added form fields (the owner, 2026-11-04).

``u_operational_impact_selectbox`` (a glide list of the field's own choices),
``u_affected_sites`` (a glide list of ``cmdb_ci_datacenter`` references) and ``u_merhav`` ride the
one read the Change mirror already gets, are kept in ``change_request.attributes`` and are written
for a person by :mod:`app.services.activity_coordination.extra_fields`. What is pinned here: the
sites never say *Region*, a list is joined with a comma and a space, an impact is never a bare
number, an empty field is empty, and the copy and the source read every field the same way.
"""

from __future__ import annotations

import pytest

from app.models.activity_children import KEY_FORM, SOURCE_MAPPED
from app.models.servicenow import ChangeRequest
from app.services.activity_children.mapping import SectionMapping
from app.services.activity_coordination import extra_fields as x
from app.services.activity_coordination import metadata, record, record_db
from app.services.servicenow import registry
from app.services.servicenow.datasets import requested_fields
from app.services.servicenow.importer import get_importable_source_columns

from .fake_instance import dictionary_entry
from .test_source_reads import (
    CHANGE,
    END,
    START,
    change_row,
    raw,
    read_records,
    record_instance,
    summary,
    use,  # noqa: F401 - the fixture the other module's tests use
)


class TestASiteNeverSaysRegion:
    @pytest.mark.parametrize(
        ("name", "written"),
        [
            ("Region Eyal", "Eyal"),
            ("region eyal", "eyal"),
            ("REGION Eyal", "Eyal"),
            ("Eyal Region", "Eyal"),
            ("Region   Eyal   2", "Eyal 2"),
            ("Eyal", "Eyal"),
            ("Regional Hub", "Regional Hub"),
            ("Region", ""),
        ],
    )
    def test_the_word_region_goes_and_only_the_whole_word(self, name: str, written: str) -> None:
        assert x.site_name(name) == written

    def test_a_list_of_sites_is_written_without_the_word_and_with_a_comma_and_a_space(self) -> None:
        value, display = x.stored_value(
            x.SITES_FIELD,
            {"values": ["a" * 32, "b" * 32], "label": "Region Eyal,Region  Dafna"},
        )

        assert display == "Eyal, Dafna"
        # The machine form keeps the identities, exactly as the source holds them.
        assert value == f"{'a' * 32},{'b' * 32}"

    def test_a_site_that_arrived_without_a_name_is_never_printed_as_its_identity(self) -> None:
        _, display = x.stored_value(x.SITES_FIELD, {"values": ["a" * 32], "label": "a" * 32})

        assert display is None


class TestAnImpactIsNeverABareNumber:
    def test_the_instances_own_text_wins(self) -> None:
        assert x.impact_labels(["9", "12"], "השבתה מלאה, סיכון להשפעה") == [
            "השבתה מלאה",
            "סיכון להשפעה",
        ]

    def test_without_text_the_registrys_choice_labels_stand_in(self) -> None:
        assert x.impact_labels(["999", "2", "9"], None) == ["אין השפעה", "איטיות", "השבתה מלאה"]

    def test_text_that_is_only_the_numbers_again_is_not_text(self) -> None:
        assert x.impact_labels(["9", "12"], "9, 12") == ["השבתה מלאה", "סיכון להשפעה"]

    def test_text_that_does_not_name_every_value_gives_way_to_the_labels(self) -> None:
        assert x.impact_labels(["9", "12"], "השבתה מלאה") == ["השבתה מלאה", "סיכון להשפעה"]

    def test_a_value_no_label_is_known_for_stays_as_it_is(self) -> None:
        assert x.impact_labels(["77"], None) == ["77"]

    def test_the_twelve_choices_are_the_ones_on_the_owners_photograph(self) -> None:
        labels = registry.get_registry().choice_set(x.IMPACT_CHOICES).labels()

        assert labels == {
            "999": "אין השפעה",
            "2": "איטיות",
            "3": "השבתה",
            "4": "ריצוד",
            "5": "ירידה משרידות",
            "6": "ניתוק רגעי",
            "7": "סיכון לריצודים",
            "8": "השבתה חלקית",
            "9": "השבתה מלאה",
            "10": "השבתת יכולת",
            "11": "פער בתעבורת מידע",
            "12": "סיכון להשפעה",
        }
        assert "1" not in labels

    def test_the_impact_is_joined_with_a_comma_and_a_space(self) -> None:
        value, display = x.stored_value(
            x.IMPACT_FIELD, {"values": ["2", "9"], "label": "איטיות,השבתה מלאה"}
        )

        assert (value, display) == ("2,9", "איטיות, השבתה מלאה")


class TestOneStoredShapeAndTheLiveOneAgree:
    @pytest.mark.parametrize(
        ("name", "payload"),
        [
            (x.IMPACT_FIELD, {"value": "9,12", "display_value": "השבתה מלאה, סיכון להשפעה"}),
            (x.IMPACT_FIELD, {"value": "9", "display_value": ""}),
            (
                x.SITES_FIELD,
                {"value": f"{'a' * 32},{'b' * 32}", "display_value": "Region Eyal, Region Dafna"},
            ),
            (x.MERHAV_FIELD, {"value": "1", "display_value": "נוק האוט הממשלתי"}),
            (x.MERHAV_FIELD, {"value": "free text", "display_value": "free text"}),
        ],
    )
    def test_a_live_field_reads_as_the_copy_stores_it(self, name: str, payload: dict) -> None:
        source = registry.get_registry().source("change_request")
        stored = registry.normalise_attribute(source.field(x.EXTRA_FIELDS[name]), payload)

        assert x.live_value(name, payload) == x.stored_value(name, stored)

    @pytest.mark.parametrize("name", list(x.EXTRA_FIELDS))
    def test_an_empty_field_is_empty(self, name: str) -> None:
        assert x.live_value(name, {"value": "", "display_value": ""}) == (None, None)
        assert x.stored_value(name, None) == (None, None)

    def test_a_choice_shows_its_label_and_a_text_shows_itself(self) -> None:
        assert x.stored_value(x.MERHAV_FIELD, {"value": "1", "label": "נוק האוט הממשלתי"}) == (
            "1",
            "נוק האוט הממשלתי",
        )
        assert x.stored_value(x.MERHAV_FIELD, {"value": "Other", "label": None}) == (
            "Other",
            "Other",
        )


class TestTheChangeReadCarriesThemInTheOneRequest:
    def test_the_three_are_asked_for_in_the_request_the_table_already_gets(self) -> None:
        columns = list(get_importable_source_columns("change_request"))

        asked = requested_fields("change_request", columns)

        assert {"u_operational_impact_selectbox", "u_affected_sites", "u_merhav"} <= set(asked)
        # No second request and no typed column for any of them.
        assert not {"u_operational_impact_selectbox", "u_affected_sites", "u_merhav"} & set(columns)

    def test_a_record_that_carries_them_stores_their_values_and_labels(self) -> None:
        from app.services.servicenow.conversion import convert_record

        row = convert_record(
            "change_request",
            {
                "sys_id": "a" * 32,
                "u_operational_impact_selectbox": {
                    "value": "9,12",
                    "display_value": "השבתה מלאה, סיכון להשפעה",
                },
                "u_affected_sites": {
                    "value": f"{'b' * 32},{'c' * 32}",
                    "display_value": "Region Eyal, Region Dafna",
                },
                "u_merhav": {"value": "", "display_value": ""},
            },
            {"sys_id": "GUID"},
        )

        assert row["attributes"] == {
            "operational_impact": {"values": ["9", "12"], "label": "השבתה מלאה, סיכון להשפעה"},
            # The raw display text is stored; the word Region goes when it is *shown*.
            "affected_sites": {
                "values": ["b" * 32, "c" * 32],
                "label": "Region Eyal, Region Dafna",
            },
            # Returned empty: present, and so it clears what was stored.
            "merhav": None,
        }

    def test_a_record_that_does_not_carry_them_leaves_the_stored_values_alone(self) -> None:
        from app.services.servicenow.conversion import convert_record

        row = convert_record("change_request", {"sys_id": "a" * 32}, {"sys_id": "GUID"})

        assert row["attributes"] == {}


def _change(**attributes: object) -> ChangeRequest:
    return ChangeRequest(sys_id=CHANGE, number="CHG0030061", u_state=3, attributes=attributes)


def _mapping(*names: str) -> dict[str, SectionMapping]:
    columns = tuple(
        metadata.FieldMeta(name, f"label of {name}", "glide_list", None) for name in names
    )
    return {KEY_FORM: SectionMapping(KEY_FORM, "change_request", SOURCE_MAPPED, columns=columns)}


class TestTheCopysRecordCarriesThem:
    def test_they_follow_the_ten_in_the_owners_order(self) -> None:
        fields = record_db._form_fields(_change(), {})

        names = [field.name for field in fields]
        assert names[:10] == list(record.RECORD_FIELDS)
        assert names[10:] == [x.IMPACT_FIELD, x.SITES_FIELD, x.MERHAV_FIELD]

    def test_their_values_are_what_the_registry_stored_written_for_a_person(self) -> None:
        fields = {
            field.name: field
            for field in record_db._form_fields(
                _change(
                    operational_impact={"values": ["9", "12"], "label": None},
                    affected_sites={
                        "values": ["a" * 32, "b" * 32],
                        "label": "Region Eyal, Region Dafna",
                    },
                    merhav={"value": "1", "label": "נוק האוט הממשלתי"},
                ),
                {},
            )
        }

        assert fields[x.IMPACT_FIELD].display == "השבתה מלאה, סיכון להשפעה"
        assert fields[x.SITES_FIELD].display == "Eyal, Dafna"
        assert fields[x.MERHAV_FIELD].display == "נוק האוט הממשלתי"
        assert fields[x.MERHAV_FIELD].value == "1"

    def test_an_activity_with_nothing_in_them_has_them_empty_not_absent(self) -> None:
        fields = {f.name: f for f in record_db._form_fields(_change(merhav=None), {})}

        for name in x.EXTRA_FIELDS:
            assert (fields[name].value, fields[name].display) == (None, None)

    def test_the_instances_own_label_is_kept_when_the_stored_form_has_one(self) -> None:
        fields = {
            f.name: f
            for f in record_db._form_fields(
                _change(), _mapping(*record.RECORD_FIELDS, x.IMPACT_FIELD)
            )
        }

        assert fields[x.IMPACT_FIELD].label == f"label of {x.IMPACT_FIELD}"

    def test_a_field_neither_the_dictionary_nor_the_source_knows_is_absent(self) -> None:
        # The stored form is the ten: the instance's dictionary had no such field, and no response
        # ever carried it - like the live record, it is not there.
        fields = record_db._form_fields(_change(), _mapping(*record.RECORD_FIELDS))

        assert [f.name for f in fields] == list(record.RECORD_FIELDS)

    def test_a_field_the_source_sent_is_present_even_before_the_form_is_mapped_again(self) -> None:
        fields = record_db._form_fields(_change(merhav=None), _mapping(*record.RECORD_FIELDS))

        assert [f.name for f in fields][10:] == [x.MERHAV_FIELD]
        assert fields[-1].label == "מרחב"


class TestTheSourcesRecordCarriesThemToo:
    def test_they_are_asked_for_and_read_like_the_copy_reads_them(self, use) -> None:  # noqa: F811
        instance = record_instance()
        instance.dictionary["change_request"] += [
            dictionary_entry("change_request", x.IMPACT_FIELD, "glide_list", "השפעה ייחודית"),
            dictionary_entry(
                "change_request",
                x.SITES_FIELD,
                "glide_list",
                "Affected sites",
                "cmdb_ci_datacenter",
            ),
            dictionary_entry("change_request", x.MERHAV_FIELD, "string", "מרחב"),
        ]
        instance.data["change_request"] = lambda query: (
            [
                change_row(
                    CHANGE,
                    **{
                        x.IMPACT_FIELD: raw("9,12", "השבתה מלאה, סיכון להשפעה"),
                        x.SITES_FIELD: raw(f"{'b' * 32},{'c' * 32}", "Region Eyal, Region Dafna"),
                        x.MERHAV_FIELD: raw("Other", "Other"),
                    },
                )
            ],
            None,
        )
        use(instance)

        form = read_records(summary(START, END))[CHANGE].form

        [request] = instance.calls_to("change_request")
        asked = instance.param(request, "sysparm_fields").split(",")
        assert {x.IMPACT_FIELD, x.SITES_FIELD, x.MERHAV_FIELD} <= set(asked)
        by_name = {f.name: f for f in form.fields}
        assert by_name[x.IMPACT_FIELD].display == "השבתה מלאה, סיכון להשפעה"
        assert by_name[x.SITES_FIELD].display == "Eyal, Dafna"
        assert by_name[x.MERHAV_FIELD].display == "Other"
        assert [f.name for f in form.fields][10:] == [
            x.IMPACT_FIELD,
            x.SITES_FIELD,
            x.MERHAV_FIELD,
        ]
