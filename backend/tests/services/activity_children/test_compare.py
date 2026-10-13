"""The shadow check: the copy against ServiceNow, said as differences.

Pure functions over two records, so what counts as a difference is pinned without a
database or an instance: a form value that differs, a file in another column, a table
whose rows differ, and - kept apart - what the copy has not published yet, which is a
matter of coverage and not of being wrong.
"""

from __future__ import annotations

from app.services.activity_children.compare import compare_records
from app.services.activity_coordination import related
from app.services.activity_coordination.detail import MirrorSummary
from app.services.activity_coordination.record import (
    ActivityRecord,
    AttachmentFile,
    AttachmentGroup,
    RecordAttachments,
    RecordForm,
    RecordSection,
)
from app.services.activity_coordination.values import FieldValue

A = "a" * 32
SUMMARY = MirrorSummary(
    sys_id=A,
    number="CHG1",
    title="t",
    team=None,
    service=None,
    planned_start=None,
    planned_end=None,
    u_state=None,
    state_label=None,
    u_type=None,
    type_label=None,
    planned_duration_seconds=None,
    actual_start=None,
    actual_end=None,
    change_type=None,
)


def cell(value: str) -> FieldValue:
    return FieldValue("u_subject", "Subject", "text", value, value)


def rec(
    *,
    fields: list[FieldValue] | None = None,
    files: list[AttachmentGroup] | None = None,
    files_state: str = "loaded",
    rows: list[tuple[str, str]] | None = None,
    state: str = "loaded",
) -> ActivityRecord:
    return ActivityRecord(
        summary=SUMMARY,
        form=RecordForm(state="loaded", fields=fields or []),
        attachments=RecordAttachments(state=files_state, groups=files or []),
        sections=[
            RecordSection(
                spec,
                state if spec.key == "execution" else "unavailable",
                None,
                rows=[related.RelatedRow(sys_id=i, cells=[cell(v)]) for i, v in (rows or [])],
                total=len(rows or []),
            )
            for spec in related.SECTIONS
        ],
    )


def test_identical_records_match() -> None:
    mine = rec(fields=[FieldValue("number", "Number", "text", "CHG1", "CHG1")], rows=[("r1", "x")])
    theirs = rec(
        fields=[FieldValue("number", "Number", "text", "CHG1", "CHG1")], rows=[("r1", "x")]
    )

    result = compare_records({A: mine}, {A: theirs})

    assert result.compared == 1 and result.matching


def test_a_reference_is_compared_by_the_name_not_the_identity() -> None:
    mine = rec(fields=[FieldValue("assignment_group", "Group", "reference", "Data", "Data")])
    theirs = rec(fields=[FieldValue("assignment_group", "Group", "reference", "g1", "Data")])

    assert compare_records({A: mine}, {A: theirs}).matching


def test_a_form_value_that_differs_is_a_content_difference() -> None:
    mine = rec(fields=[FieldValue("u_state", "State", "choice", "-3", "x")])
    theirs = rec(fields=[FieldValue("u_state", "State", "choice", "3", "y")])

    difference = compare_records({A: mine}, {A: theirs}).content_differences[0]

    assert (difference.piece, difference.kind) == ("form.u_state", "content")


def test_a_file_in_another_column_is_a_difference() -> None:
    file = AttachmentFile("f" * 32, "a.txt", None, None, None, None)
    mine = rec(files=[AttachmentGroup("u_previous_a", "L", [file])])
    theirs = rec(files=[AttachmentGroup(None, "attached", [file])])

    result = compare_records({A: mine}, {A: theirs})

    assert [d.piece for d in result.content_differences] == ["files"]


def test_a_table_whose_rows_differ_is_a_difference() -> None:
    result = compare_records(
        {A: rec(rows=[("r1", "x")])}, {A: rec(rows=[("r1", "x"), ("r2", "y")])}
    )

    assert [d.piece for d in result.content_differences] == ["execution"]


def test_a_section_the_copy_has_not_published_is_coverage_not_a_wrong_answer() -> None:
    mine = rec(state="not_synced", files_state="not_synced")
    theirs = rec(rows=[("r1", "x")])

    result = compare_records({A: mine}, {A: theirs})

    assert result.content_differences == []
    assert {d.kind for d in result.differences} == {"coverage"}


def test_an_activity_only_one_side_has_is_not_compared() -> None:
    result = compare_records({A: rec()}, {})

    assert result.compared == 0 and result.matching
