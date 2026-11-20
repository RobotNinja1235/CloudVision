"""The participants table's contract: six plain-text columns, and nothing the instance adds.

The owner, 2026-11-07: ``u_list_activity_promotions`` holds ``u_name`` (name), ``u_facility`` (the
facility to report at), ``u_number_mobile`` (mobile phone), ``u_role`` (role), ``u_seniority``
(seniority / experience: did they do this activity before) and ``u_team`` (team / company) - every
one text, none a reference. The section keeps exactly those, in that order, whatever the table's
list layout shows and whatever an administrator adds; a column the instance does not have is not
invented. (``u_change``, the link to the activity, is the table's parent: it is read as the
relationship and never drawn as a column.)
"""

from __future__ import annotations

import pytest

from app.services.activity_coordination import metadata, related

from .fake_instance import FakeInstance, dictionary_entry

TABLE = "u_list_activity_promotions"
PARTICIPANTS = related.SECTIONS_BY_KEY["participants"]

CONTRACT = ["u_name", "u_facility", "u_number_mobile", "u_role", "u_seniority", "u_team"]


@pytest.fixture(autouse=True)
def _fresh_metadata() -> None:
    metadata.clear_cache()


def entries(*extra: str, leave_out: tuple[str, ...] = ()) -> list[dict[str, object]]:
    """The demonstration's table as it was before the change (a reference to the user, the order,
    the planned times, the status, the free text), plus whatever ``extra`` adds."""
    rows = [
        dictionary_entry(TABLE, "u_change", "reference", "Activity", "change_request"),
        dictionary_entry(TABLE, "u_user", "reference", "Participant", "sys_user"),
        dictionary_entry(TABLE, "u_description", "string", "Description"),
        dictionary_entry(TABLE, "u_order", "integer", "Order"),
        dictionary_entry(TABLE, "u_planned_start", "glide_date_time", "Planned Start"),
        dictionary_entry(TABLE, "u_planned_end", "glide_date_time", "Planned End"),
        dictionary_entry(TABLE, "u_status", "string", "Status"),
        *(dictionary_entry(TABLE, name, "string", name) for name in CONTRACT),
        *(dictionary_entry(TABLE, name, "string", name) for name in extra),
    ]
    return [row for row in rows if row["element"]["value"] not in leave_out]  # type: ignore[index]


def instance(rows: list[dict[str, object]], layout: list[str] | None = None) -> FakeInstance:
    return FakeInstance(
        tables={TABLE},
        dictionary={TABLE: rows},
        list_layouts={
            TABLE: layout or ["u_change", "u_number_mobile", "u_order", "u_role", "u_user"]
        },
    )


def kept(fake: FakeInstance) -> list[metadata.FieldMeta]:
    with fake.client() as client:
        meta = metadata.read_related_table(
            client, PARTICIPANTS.table, renames=PARTICIPANTS.renames, fields=PARTICIPANTS.fields
        )
    assert meta.parent_field == "u_change"
    return list(meta.columns)


class TestTheSixColumns:
    def test_the_contract_is_the_owners_six_in_the_owners_order(self) -> None:
        assert list(related.PARTICIPANT_FIELDS) == CONTRACT
        assert PARTICIPANTS.fields == related.PARTICIPANT_FIELDS

    def test_exactly_those_are_kept_whatever_the_list_layout_shows(self) -> None:
        # The layout the demonstration still had before the change: it names the old columns.
        columns = kept(instance(entries()))

        assert [column.name for column in columns] == CONTRACT

    def test_no_kept_column_is_a_reference(self) -> None:
        columns = kept(instance(entries()))

        assert {column.internal_type for column in columns} == {"string"}
        assert all(column.reference is None for column in columns)

    def test_the_old_columns_and_the_parent_are_not_kept(self) -> None:
        names = {column.name for column in kept(instance(entries()))}

        assert not names & {
            "u_user",
            "u_order",
            "u_planned_start",
            "u_planned_end",
            "u_status",
            "u_description",
            "u_change",
        }

    def test_a_column_an_administrator_adds_is_not_suddenly_shown(self) -> None:
        fake = instance(entries("u_notes"), layout=[*CONTRACT, "u_notes"])

        assert [column.name for column in kept(fake)] == CONTRACT

    def test_a_column_the_instance_lacks_is_not_invented(self) -> None:
        fake = instance(entries(leave_out=("u_seniority", "u_facility")))

        assert [column.name for column in kept(fake)] == [
            "u_name",
            "u_number_mobile",
            "u_role",
            "u_team",
        ]

    def test_the_list_layout_is_not_even_read(self) -> None:
        fake = instance(entries())

        kept(fake)

        assert fake.calls_to("sys_ui_list") == [] and fake.calls_to("sys_ui_list_element") == []

    def test_the_relationship_is_still_the_parent_reference(self) -> None:
        fake = instance(entries())
        with fake.client() as client:
            meta = metadata.read_related_table(client, TABLE, fields=PARTICIPANTS.fields)

        assert (meta.parent_field, meta.relationship_source) == (
            "u_change",
            "dictionary_reference",
        )


class TestTheOtherSectionsStillFollowTheirLayout:
    def test_only_the_participants_state_their_columns(self) -> None:
        stated = {spec.key for spec in related.SECTIONS if spec.fields}

        assert stated == {"participants"}

    def test_a_section_without_a_contract_keeps_the_list_layout_as_before(self) -> None:
        table = "u_risk_management"
        fake = FakeInstance(
            tables={table},
            dictionary={
                table: [
                    dictionary_entry(table, "u_change", "reference", "Change", "change_request"),
                    dictionary_entry(table, "u_risk", "string", "Risk"),
                    dictionary_entry(table, "u_hardware", "string", "Hardware"),
                ]
            },
            list_layouts={table: ["u_risk"]},
        )

        with fake.client() as client:
            meta = metadata.read_related_table(client, table)

        assert [column.name for column in meta.columns] == ["u_risk"]
