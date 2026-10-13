"""The coordination page's search: every field of every activity, from PostgreSQL alone.

What is pinned here, against a real database:

* it finds a word wherever the record shows it - the Change's own fields (number, title,
  description *as text*, team, service, the labels of its status and type), the values of
  its related tables, and its files' names;
* every word of a query must be found, but not necessarily in the same field;
* the user's characters are data: ``%`` and ``_`` match themselves;
* what the board leaves out (the cancellation rule) is left out of the search too, and a
  related row or file the source stopped returning does not count;
* the order is the meeting's - what is coming nearest first, then what has passed;
* each hit says where it matched, with the words around the match;
* a search is one more read of the copy: it never reaches ServiceNow.
"""

from __future__ import annotations

from collections.abc import Iterator
from datetime import timedelta
from typing import Any

import pytest
from sqlalchemy import Engine
from sqlalchemy.orm import Session, sessionmaker

from app.models.activity_children import ActivityAttachmentFile, ActivityChildRow
from app.models.servicenow import ChangeRequest
from app.services.activity_children.mapping import load_mappings
from app.services.activity_coordination import search

from .attachment_world import INSTANCE, NOW, A, B, C, mirror, wipe

pytestmark = pytest.mark.integration

#: The board's rule: states 4 and -2 are left out (cancelled).
EXCLUDED = {4, -2}


@pytest.fixture
def session_factory(schema_engine: Engine) -> Iterator[sessionmaker[Session]]:
    wipe(schema_engine)
    yield sessionmaker(bind=schema_engine, expire_on_commit=False)
    wipe(schema_engine)


def change(session_factory: sessionmaker[Session], sys_id: str, **values: Any) -> None:
    with session_factory() as session:
        row = session.get(ChangeRequest, sys_id)
        assert row is not None
        for name, value in values.items():
            setattr(row, name, value)
        session.commit()


def child(
    session_factory: sessionmaker[Session],
    activity: str,
    n: int,
    cells: dict[str, str | tuple[str, str]],
    *,
    section: str = "execution",
    missing: bool = False,
) -> None:
    """A related row: each cell is a value, or a (value, display value) pair."""
    values: dict[str, Any] = {}
    for column, cell in cells.items():
        raw, shown = (cell, cell) if isinstance(cell, str) else cell
        values[column] = {"value": raw, "display_value": shown}
    with session_factory() as session:
        session.add(
            ActivityChildRow(
                source_table="u_perform_change",
                sys_id=f"{n:032x}",
                section_key=section,
                activity_sys_id=activity,
                values=values,
                missing_at=NOW if missing else None,
            )
        )
        session.commit()


def file(
    session_factory: sessionmaker[Session],
    activity: str,
    n: int,
    name: str,
    *,
    instance: str = INSTANCE,
    missing: bool = False,
) -> None:
    with session_factory() as session:
        session.add(
            ActivityAttachmentFile(
                source_instance=instance,
                sys_id=f"{n:032x}",
                activity_sys_id=activity,
                table_name="change_request",
                file_name=name,
                missing_at=NOW if missing else None,
            )
        )
        session.commit()


def found(session_factory: sessionmaker[Session], query: str, **kw: Any) -> list[str]:
    return [hit.sys_id for hit in run(session_factory, query, **kw).hits]


def run(session_factory: sessionmaker[Session], query: str, **kw: Any) -> search.SearchResult:
    with session_factory() as session:
        return search.search_activities(
            session,
            query,
            excluded_states=kw.pop("excluded", EXCLUDED),
            mappings=load_mappings(session),
            instance=kw.pop("instance", INSTANCE),
            now=NOW,
            **kw,
        )


@pytest.fixture
def three(session_factory: sessionmaker[Session]) -> sessionmaker[Session]:
    mirror(session_factory, A, B, C)
    change(session_factory, A, short_description="Firewall rules for Data07", number="CHG1001")
    change(session_factory, B, short_description="Database upgrade", number="CHG1002")
    change(session_factory, C, short_description="Network cabling", number="CHG1003")
    return session_factory


class TestWhereItLooks:
    def test_the_number_the_title_and_the_team(self, three: sessionmaker[Session]) -> None:
        change(three, B, assignment_group="Storage team")

        assert found(three, "CHG1001") == [A]
        assert found(three, "database") == [B]
        assert found(three, "storage") == [B]

    def test_the_service(self, three: sessionmaker[Session]) -> None:
        change(three, C, business_service="Outlook Web Access (OWA)")

        assert found(three, "owa") == [C]

    def test_the_description_as_text_not_markup(self, three: sessionmaker[Session]) -> None:
        # ``mirror`` gives every activity "<p>Move the <b>workloads</b></p>".
        assert sorted(found(three, "workloads")) == sorted([A, B, C])
        assert found(three, "<b>") == []  # the tag is not text
        assert found(three, "<p>") == []

    def test_the_labels_of_the_status_and_the_type_not_their_integers(
        self, three: sessionmaker[Session]
    ) -> None:
        change(three, A, u_state=-1, u_type=1)  # -1: being carried out, 1: emergent

        assert found(three, "בביצוע") == [A]  # the others are awaiting execution
        assert A not in found(three, "ממתין לביצוע")
        assert found(three, "מתפרצת") == [A]
        assert found(three, "-1") == []  # the integer is not what the page shows

    def test_the_values_of_the_related_tables(self, three: sessionmaker[Session]) -> None:
        child(three, B, 1, {"u_subject": "Restart the replica"})
        child(three, C, 2, {"u_subject": ("raw-1", "Verify the failover")}, section="rollback")

        assert found(three, "replica") == [B]
        assert found(three, "failover") == [C]
        assert found(three, "raw-1") == [C]  # the value, when it is what the source holds

    def test_the_names_of_the_files(self, three: sessionmaker[Session]) -> None:
        file(three, A, 1, "diagram-final.PNG")

        assert found(three, "diagram") == [A]
        assert found(three, ".png") == [A]

    def test_ignoring_case_in_any_script(self, three: sessionmaker[Session]) -> None:
        change(three, A, short_description="עדכון Firewall לרשת")

        assert found(three, "FIREWALL") == [A]
        assert found(three, "לרשת") == [A]

    def test_inside_a_word(self, three: sessionmaker[Session]) -> None:
        assert found(three, "ewall") == [A]


class TestWhatCounts:
    def test_a_related_row_the_source_stopped_returning_does_not(
        self, three: sessionmaker[Session]
    ) -> None:
        child(three, B, 1, {"u_subject": "Retired step"}, missing=True)

        assert found(three, "retired") == []

    def test_a_file_the_source_stopped_returning_does_not(
        self, three: sessionmaker[Session]
    ) -> None:
        file(three, A, 1, "gone.txt", missing=True)

        assert found(three, "gone.txt") == []

    def test_a_file_of_another_instance_is_not_this_instances(
        self, three: sessionmaker[Session]
    ) -> None:
        file(three, A, 1, "elsewhere.txt", instance="another.service-now.test")

        assert found(three, "elsewhere") == []

    def test_what_the_board_leaves_out_is_left_out(self, three: sessionmaker[Session]) -> None:
        change(three, B, u_state=4)  # cancelled

        assert found(three, "database") == []
        assert found(three, "database", excluded=set()) == [B]

    def test_an_activity_with_no_state_is_not_a_cancelled_one(
        self, three: sessionmaker[Session]
    ) -> None:
        change(three, B, u_state=None)

        assert found(three, "database") == [B]


class TestTheTerms:
    def test_every_word_must_be_found_but_not_in_one_field(
        self, three: sessionmaker[Session]
    ) -> None:
        change(three, A, assignment_group="Data")
        file(three, A, 1, "runbook.docx")

        assert found(three, "firewall data") == [A]  # title + team
        assert found(three, "firewall runbook") == [A]  # title + a file
        assert found(three, "firewall storage") == []  # the second is nowhere in it

    def test_the_order_of_the_words_does_not_matter_and_repeats_do_not_count(
        self, three: sessionmaker[Session]
    ) -> None:
        assert found(three, "rules firewall") == found(three, "firewall rules FIREWALL")

    def test_extra_whitespace_is_ignored(self, three: sessionmaker[Session]) -> None:
        assert found(three, "  firewall   rules ") == [A]

    def test_percent_and_underscore_are_ordinary_characters(
        self, three: sessionmaker[Session]
    ) -> None:
        change(three, A, short_description="Raise quota to 50% for a_b")
        change(three, B, short_description="Raise quota to 500 for axb")

        assert found(three, "50%") == [A]
        assert found(three, "a_b") == [A]
        assert found(three, "to 50%") == [A]  # a literal percent sign, not "anything"
        assert found(three, "to %%") == []

    def test_a_backslash_is_an_ordinary_character(self, three: sessionmaker[Session]) -> None:
        change(three, A, short_description=r"Share \\server\files")

        assert found(three, "\\server") == [A]
        assert found(three, "\\\\") == [A]

    @pytest.mark.parametrize("query", ["", " ", "a", "  x "])
    def test_a_query_that_says_nothing_is_refused(
        self, three: sessionmaker[Session], query: str
    ) -> None:
        with pytest.raises(search.QueryError):
            run(three, query)

    def test_too_long_or_too_many_words_are_refused(self, three: sessionmaker[Session]) -> None:
        with pytest.raises(search.QueryError):
            run(three, "x" * (search.MAX_QUERY_LENGTH + 1))
        with pytest.raises(search.QueryError):
            run(three, " ".join(f"word{i}" for i in range(search.MAX_TERMS + 1)))

    def test_quotes_and_sql_are_just_text(self, three: sessionmaker[Session]) -> None:
        for query in ("'; DROP TABLE change_request; --", '" OR 1=1', "$1 :x %(a)s"):
            assert found(three, query) == []
        assert found(three, "database") == [B]

    def test_a_nul_byte_is_not_text(self, three: sessionmaker[Session]) -> None:
        assert found(three, "data\x00base") == [B]  # the byte is dropped, not sent
        with pytest.raises(search.QueryError):
            run(three, "\x00\x00")


class TestTheOrder:
    def test_what_is_coming_comes_first_nearest_first_then_the_past_most_recent_first(
        self, session_factory: sessionmaker[Session]
    ) -> None:
        mirror(session_factory, A, B, C)
        d, e = "d" * 32, "e" * 32
        mirror(session_factory, d, e)
        for sys_id, label, days in ((A, "t", 2), (B, "t", 5), (C, "t", -3), (d, "t", -10)):
            change(
                session_factory,
                sys_id,
                short_description=f"common {label} {sys_id[:1]}",
                start_date=NOW + timedelta(days=days),
                end_date=NOW + timedelta(days=days, hours=1),
            )
        change(session_factory, e, short_description="common none", start_date=None, end_date=None)

        assert found(session_factory, "common") == [A, B, C, d, e]

    def test_the_total_is_exact_when_the_answer_is_cut(
        self, session_factory: sessionmaker[Session]
    ) -> None:
        mirror(session_factory, A, B, C)

        result = run(session_factory, "workloads", limit=2)

        assert (result.total, len(result.hits)) == (3, 2)


class TestWhereAHitMatched:
    def test_each_place_is_named_with_the_words_around_it(
        self, three: sessionmaker[Session]
    ) -> None:
        child(three, A, 1, {"u_subject": "Open the firewall change window with the network team"})
        file(three, A, 2, "firewall-plan.pdf")

        hit = run(three, "firewall").hits[0]

        fields = [m.field for m in hit.matches]
        assert fields[0] == "short_description"
        assert "execution.u_subject" in fields
        assert "file" in fields
        snippet = next(m.snippet for m in hit.matches if m.field == "execution.u_subject")
        assert "firewall" in snippet.casefold() and "window" in snippet

    def test_a_long_text_is_shown_as_the_words_around_the_match(
        self, three: sessionmaker[Session]
    ) -> None:
        filler = "word " * 60
        change(three, A, description=f"<p>{filler}needle{filler}</p>")

        match = next(m for m in run(three, "needle").hits[0].matches if m.field == "description")

        assert "needle" in match.snippet
        assert match.snippet.startswith("…") and match.snippet.endswith("…")
        assert len(match.snippet) < 140

    def test_a_hit_found_only_in_a_table_still_names_it(self, three: sessionmaker[Session]) -> None:
        child(three, C, 1, {"u_subject": "unique-marker-xyz"}, section="risk")

        hit = run(three, "unique-marker-xyz").hits[0]

        assert [m.field for m in hit.matches] == ["risk.u_subject"]
        assert "ניהול סיכונים" in hit.matches[0].label

    def test_at_most_a_few_places_are_listed(self, three: sessionmaker[Session]) -> None:
        for n in range(1, 9):
            child(three, A, n, {f"col{n}": "needle everywhere"})

        assert len(run(three, "needle").hits[0].matches) == search.MAX_MATCHES_PER_HIT
