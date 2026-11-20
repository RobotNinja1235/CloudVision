"""The answers the owner is happy with, held still.

The assistant's lists, counts and breakdowns have a shape the owner likes: the sentence that says
how many there are (the total, not the length of the page), then one line per record, each with
its number, name, state and date, in the order and the words they are written in. Whoever changes
the registry, the planner or the renderer must not change that by accident.

Each case in ``golden_cases.py`` is rendered from fixed data under the company's registry and
compared, character for character, with its file in ``golden/``. A deliberate change regenerates
the file (``python -m tests.services.assistant.golden_cases --write`` from ``backend/``) and the
diff is reviewed with the change.

No database is involved: the renderer says a fact it is handed.
"""

from __future__ import annotations

import pytest

from tests.services.assistant import golden_cases as cases


@pytest.mark.parametrize("name", sorted(cases.CASES))
def test_the_answer_is_the_one_on_file(name: str) -> None:
    on_file = (cases.GOLDEN / f"{name}.txt").read_bytes().decode("utf-8")

    assert cases.render(name) == on_file, (
        f"{name} is not what golden/{name}.txt holds; if that is on purpose, run "
        "`python -m tests.services.assistant.golden_cases --write` and review the diff"
    )


def test_every_golden_file_has_a_case_and_every_case_a_file() -> None:
    on_disk = {path.stem for path in cases.GOLDEN.glob("*.txt")}

    assert on_disk == set(cases.CASES)


def test_golden_files_are_utf8_with_unix_line_endings() -> None:
    for path in cases.GOLDEN.glob("*.txt"):
        raw = path.read_bytes()
        raw.decode("utf-8")
        assert b"\r" not in raw, path.name
        assert raw.endswith(b"\n") and not raw.endswith(b"\n\n"), path.name


class TestWhatTheyPromise:
    """The properties behind the files, so a regenerated file cannot quietly lose one."""

    def test_a_list_says_the_total_not_the_page(self) -> None:
        said = cases.render("open_incidents_of_a_team")

        assert said.startswith("נמצאו 21 טיקטים")
        assert said.count("\n- ") == 3

    def test_a_second_page_says_which_records_it_shows(self) -> None:
        assert "להלן רשומות 11-12" in cases.render("closed_requests_second_page")

    def test_a_row_is_number_name_state_date_in_that_order(self) -> None:
        first = cases.render("open_incidents_of_a_team").splitlines()[1]

        parts = first.removeprefix("- ").split(" · ")
        assert parts[0].startswith("INC0000001: ")
        assert parts[1].startswith("סטטוס: ")
        assert parts[2].startswith("נפתח: ")

    def test_a_started_activity_is_placed_by_when_it_started_and_a_waiting_one_by_its_plan(
        self,
    ) -> None:
        lines = cases.render("activities_with_plan_and_actual").splitlines()

        assert "התחילה בפועל: " in lines[1] and "תחילה מתוכננת" not in lines[1]
        assert "תחילה מתוכננת: " in lines[2] and "בפועל" not in lines[2]

    def test_nothing_found_invents_no_rows(self) -> None:
        said = cases.render("nothing_found")

        assert said.startswith("לא נמצאו טיקטים")
        assert "INC" not in said and said.count("\n") == 1

    def test_two_states_that_share_a_word_are_one_line(self) -> None:
        said = cases.render("a_breakdown_by_state")

        assert "- בתחקור: 7" in said
        assert said.count("בתחקור") == 1

    def test_the_conditions_are_said_in_the_registrys_words(self) -> None:
        assert "עם Impact Urgent" in cases.render("an_urgent_count_with_the_level_said")
        assert "עם סביבה Production" in cases.render("nothing_found")

    def test_or_keeps_one_subject_and_and_adds_another(self) -> None:
        said = cases.render("names_with_or_and_and")

        assert "מתחיל ב'alpha' או ב'beta' ומכיל את 'two'" in said
        assert "ושמספרן מתחיל ב'RITM'" in said
