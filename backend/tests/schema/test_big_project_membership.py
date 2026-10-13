"""Which Changes belong to the Big Project, against real PostgreSQL.

Executed rather than inspected. The rules that matter here - one row per
Change however many fields and aliases match, a wildcard character staying
literal, a cancelled activity left out - are properties of the SQL the query
builder emits, and a test that read the statement as a string would pass for a
query PostgreSQL rejects.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy import text
from sqlalchemy.orm import Session

from app.models.servicenow import ChangeRequest
from app.schemas.time_range import OpenWindow
from app.services.big_project import membership
from app.services.big_project.terms import (
    CANONICAL_PHRASE,
    WHITESPACE_RUN,
    contains_term,
    resolve_terms,
)
from app.services.search.builders import build_change_document

pytestmark = pytest.mark.integration

#: A deliberately synthetic term for the mechanical tests below - escaping,
#: paging, dedup. Those rules are about the query shape, not about the product
#: phrase, and using a Latin term keeps their failures readable.
TERMS = ("Big Project",)

#: The real rule, exercised in `TestTheCanonicalPhraseInSql`.
CANONICAL = (CANONICAL_PHRASE,)

#: Lifecycle values, named rather than repeated as bare integers.
U_STATE_OPEN = -5
U_STATE_CLOSED = 3
U_STATE_CANCELED = 4


def change(
    seed: str,
    *,
    short: str | None = "routine work",
    description: str | None = None,
    team: str | None = "Data",
    service: str | None = "PostgreSQL",
    u_state: int = U_STATE_CLOSED,
    start: datetime | None = None,
    end: datetime | None = None,
    dated: bool = True,
) -> ChangeRequest:
    return ChangeRequest(
        sys_id=seed * 32,
        number=f"CHG{seed * 7}",
        short_description=short,
        description=description,
        sys_created_on=datetime(2026, 6, 1, tzinfo=UTC),
        sys_updated_on=datetime(2026, 6, 2, tzinfo=UTC),
        u_state=u_state,
        u_type=0,
        assignment_group=team,
        business_service=service,
        start_date=(
            None
            if not dated
            else start
            if start is not None
            else datetime(2026, 6, 10, 9, tzinfo=UTC)
        ),
        end_date=None if not dated else end or datetime(2026, 6, 10, 17, tzinfo=UTC),
        u_duration=timedelta(hours=8),
        db_duration=timedelta(hours=8),
    )


def populate(db: Session, rows: list[ChangeRequest]) -> None:
    db.execute(text("DELETE FROM change_request"))
    db.add_all(rows)
    db.flush()


class TestWhichFieldsQualifyAChange:
    def test_a_term_in_the_short_description_qualifies(self, db: Session) -> None:
        populate(db, [change("1", short="Big Project migration wave 1")])

        activities, total = membership.list_activities(db, TERMS)

        assert total == 1
        assert activities[0].number == "CHG1111111"

    def test_a_term_in_the_description_qualifies(self, db: Session) -> None:
        populate(db, [change("2", short="wave 2", description="Part of the Big Project")])

        _, total = membership.list_activities(db, TERMS)

        assert total == 1

    def test_a_change_mentioning_nothing_does_not_qualify(self, db: Session) -> None:
        populate(db, [change("3", short="Certificate renewal", description="Routine")])

        activities, total = membership.list_activities(db, TERMS)

        assert (activities, total) == ([], 0)

    def test_the_declared_fields_are_the_ones_phase_10_puts_in_the_document(
        self, db: Session
    ) -> None:
        """The anti-drift guard between Phase 17's SQL and Phase 10's document.

        Two hand-written lists would agree on the day they were written. This
        asserts the agreement instead: whatever `CHANGE_TERM_FIELDS` names must
        actually be embedded by the accepted Change document builder, so a
        field added to one and not the other fails here.
        """
        row = change("4", short="SENTINEL-SHORT", description="SENTINEL-DESCRIPTION")
        document = build_change_document(row)

        for field in membership.CHANGE_TERM_FIELDS:
            value = getattr(row, field)
            assert value in document.text, f"{field} is not in the Phase 10 Change document"

        # And the derived conclusion is deliberately *not* a membership field:
        # a reclassification must not move records in and out of the project.
        assert "db_change_type" not in membership.CHANGE_TERM_FIELDS


class TestOneChangeIsOneActivity:
    def test_matching_both_fields_returns_one_row(self, db: Session) -> None:
        populate(
            db,
            [change("5", short="Big Project wave", description="Big Project again")],
        )

        activities, total = membership.list_activities(db, TERMS)

        assert total == 1
        assert len(activities) == 1

    def test_matching_several_aliases_returns_one_row(self, db: Session) -> None:
        aliases = ("Big Project", "Project Atlas", "מיזם הענן")
        populate(
            db,
            [
                change(
                    "6",
                    short="Big Project and Project Atlas",
                    description="הפעילות שייכת ל מיזם הענן",
                )
            ],
        )

        activities, total = membership.list_activities(db, aliases)

        assert total == 1
        assert len(activities) == 1
        # All three are reported as the reason, because all three are true.
        assert set(activities[0].matched_terms) == set(aliases)

    def test_the_count_and_the_page_agree(self, db: Session) -> None:
        populate(
            db,
            [change(str(index), short="Big Project work") for index in range(1, 6)],
        )

        activities, total = membership.list_activities(db, TERMS)

        assert total == membership.count_activities(db, TERMS) == 5
        assert len({activity.sys_id for activity in activities}) == 5


class TestCancelledActivitiesAreLeftOut:
    """The page shows what is planned or done, not what was called off.

    This reverses the rule the page used to have - a cancelled Change stayed, as
    part of a history - at the owner's request on 2026-10-01. It is a rule of
    *membership*, so every reader of the population has to agree: the list, the
    count, the filter options and the message-to-activity link.
    """

    def test_a_cancelled_qualifying_change_is_not_listed(self, db: Session) -> None:
        populate(db, [change("7", short="Big Project rollout", u_state=U_STATE_CANCELED)])

        activities, total = membership.list_activities(db, TERMS)

        assert (activities, total) == ([], 0)

    def test_every_other_lifecycle_state_is_still_listed(self, db: Session) -> None:
        populate(
            db,
            [
                change("8", short="Big Project a", u_state=U_STATE_OPEN),
                change("9", short="Big Project b", u_state=U_STATE_CLOSED),
                change("a", short="Big Project c", u_state=U_STATE_CANCELED),
            ],
        )

        activities, total = membership.list_activities(db, TERMS)

        assert total == 2
        assert {activity.u_state for activity in activities} == {U_STATE_OPEN, U_STATE_CLOSED}

    def test_a_change_with_no_state_is_not_cancelled(self, db: Session) -> None:
        # `u_state` is nullable, and NULL != 4 is NULL - not true - in SQL. The
        # rule has to say "no state" explicitly or this row would vanish.
        row = change("b", short="Big Project stateless")
        row.u_state = None
        populate(db, [row])

        _, total = membership.list_activities(db, TERMS)

        assert total == 1

    def test_the_count_the_identities_and_the_options_agree_with_the_list(
        self, db: Session
    ) -> None:
        populate(
            db,
            [
                change("1", short="Big Project live", team="Data", service="PostgreSQL"),
                change(
                    "2",
                    short="Big Project called off",
                    team="Network",
                    service="DNS",
                    u_state=U_STATE_CANCELED,
                ),
            ],
        )

        assert membership.count_activities(db, TERMS) == 1
        assert membership.activity_sys_ids(db, TERMS) == {"1" * 32}
        # A team or a service only a cancelled Change has is not offered: an
        # option that selects nothing is a worse answer than one that is absent.
        assert membership.list_dimensions(db, TERMS) == (["Data"], ["PostgreSQL"])


class TestWildcardsInAConfiguredTerm:
    def test_a_percent_in_a_term_matches_a_literal_percent(self, db: Session) -> None:
        """The failure this prevents is silent and looks like success.

        Unescaped, `%` inside an `ILIKE` pattern matches everything - the page
        would report the entire change mirror as the Big Project, with no
        error anywhere.
        """
        populate(
            db,
            [
                change("b", short="100% uptime programme"),
                change("c", short="Unrelated certificate work"),
            ],
        )

        activities, total = membership.list_activities(db, ("100% uptime",))

        assert total == 1
        assert activities[0].short_description == "100% uptime programme"

    def test_an_underscore_in_a_term_is_not_a_single_character_wildcard(self, db: Session) -> None:
        populate(
            db,
            [
                change("d", short="project_atlas rollout"),
                change("e", short="projectXatlas rollout"),
            ],
        )

        activities, total = membership.list_activities(db, ("project_atlas",))

        assert total == 1
        assert activities[0].short_description == "project_atlas rollout"

    def test_an_empty_term_set_is_refused_rather_than_matching_everything(
        self, db: Session
    ) -> None:
        populate(db, [change("f", short="Big Project work")])

        with pytest.raises(ValueError):
            membership.matches_any(())


class TestOrderingAndPaging:
    def _five(self) -> list[ChangeRequest]:
        return [
            change(
                str(index),
                short=f"Big Project item {index}",
                start=datetime(2026, 6, index, 9, tzinfo=UTC),
            )
            for index in range(1, 6)
        ]

    def test_newest_planned_start_first(self, db: Session) -> None:
        populate(db, self._five())

        activities, _ = membership.list_activities(db, TERMS)

        starts = [activity.planned_start for activity in activities]
        assert starts == sorted(starts, reverse=True)

    def test_paging_covers_the_population_exactly_once(self, db: Session) -> None:
        populate(db, self._five())

        first, total = membership.list_activities(db, TERMS, limit=2, offset=0)
        second, _ = membership.list_activities(db, TERMS, limit=2, offset=2)
        third, _ = membership.list_activities(db, TERMS, limit=2, offset=4)

        seen = [a.sys_id for a in first + second + third]
        assert total == 5
        assert len(seen) == len(set(seen)) == 5

    def test_the_order_is_stable_between_identical_requests(self, db: Session) -> None:
        # Identical planned starts, so only the identity tie-break can make
        # the order deterministic.
        populate(
            db,
            [change(str(index), short="Big Project same window") for index in range(1, 5)],
        )

        first, _ = membership.list_activities(db, TERMS)
        second, _ = membership.list_activities(db, TERMS)

        assert [a.sys_id for a in first] == [a.sys_id for a in second]

    def test_the_page_size_is_capped_even_when_more_is_requested(self, db: Session) -> None:
        # `sys_id` is VARCHAR(32) and is built by repeating one character, so
        # the seed has to stay a single character for this many rows.
        rows = []
        for index in range(membership.MAX_PAGE_SIZE + 5):
            row = change("1", short="Big Project bulk")
            row.sys_id = f"{index:032d}"
            row.number = f"CHG{index:07d}"
            rows.append(row)
        populate(db, rows)

        activities, total = membership.list_activities(
            db, TERMS, limit=membership.MAX_PAGE_SIZE + 50
        )

        assert total == membership.MAX_PAGE_SIZE + 5
        assert len(activities) == membership.MAX_PAGE_SIZE


class TestFiltersNarrowRatherThanWiden:
    def _mixed(self) -> list[ChangeRequest]:
        return [
            change("1", short="Big Project storage", team="Data", service="PostgreSQL"),
            change("2", short="Big Project network", team="Network", service="DNS"),
            change("3", short="Unrelated work", team="Data", service="PostgreSQL"),
        ]

    def test_a_team_filter_stays_inside_the_project(self, db: Session) -> None:
        populate(db, self._mixed())

        activities, total = membership.list_activities(db, TERMS, team="Data")

        assert total == 1
        assert activities[0].short_description == "Big Project storage"

    def test_a_service_filter_stays_inside_the_project(self, db: Session) -> None:
        populate(db, self._mixed())

        _, total = membership.list_activities(db, TERMS, service="DNS")

        assert total == 1

    def test_free_text_cannot_reach_outside_the_qualified_population(self, db: Session) -> None:
        populate(db, self._mixed())

        # "Unrelated" exists in the mirror and is not in the project.
        _, total = membership.list_activities(db, TERMS, search="Unrelated")

        assert total == 0

    def test_free_text_narrows_within_the_project(self, db: Session) -> None:
        populate(db, self._mixed())

        activities, total = membership.list_activities(db, TERMS, search="network")

        assert total == 1
        assert activities[0].short_description == "Big Project network"

    def test_the_filter_dimensions_offer_only_what_the_project_contains(self, db: Session) -> None:
        populate(db, self._mixed())

        teams, services = membership.list_dimensions(db, TERMS)

        # "Data" appears on an unrelated Change too, but is offered because a
        # project activity carries it. Nothing outside the project is offered.
        assert teams == ["Data", "Network"]
        assert services == ["DNS", "PostgreSQL"]


class TestLabels:
    def test_a_missing_team_is_reported_rather_than_invented(self, db: Session) -> None:
        populate(db, [change("1", short="Big Project work", team=None, service=None)])

        activities, _ = membership.list_activities(db, TERMS)

        assert activities[0].team == membership.UNASSIGNED_TEAM_LABEL
        assert activities[0].service == membership.UNASSIGNED_SERVICE_LABEL

    def test_whitespace_counts_as_absent(self, db: Session) -> None:
        populate(db, [change("2", short="Big Project work", team="   ", service="  ")])

        activities, _ = membership.list_activities(db, TERMS)

        assert activities[0].team == membership.UNASSIGNED_TEAM_LABEL
        assert activities[0].service == membership.UNASSIGNED_SERVICE_LABEL

    def test_a_stored_display_value_is_shown_as_stored(self, db: Session) -> None:
        populate(db, [change("3", short="Big Project work", team="Software", service="Kafka")])

        activities, _ = membership.list_activities(db, TERMS)

        assert (activities[0].team, activities[0].service) == ("Software", "Kafka")


class TestDevelopmentIsNotWritten:
    def test_listing_activities_writes_nothing(self, db: Session) -> None:
        populate(db, [change("1", short="Big Project work")])
        db.flush()

        before = db.execute(text("SELECT count(*) FROM change_request")).scalar_one()
        membership.list_activities(db, TERMS)
        membership.count_activities(db, TERMS)
        membership.list_dimensions(db, TERMS)
        after = db.execute(text("SELECT count(*) FROM change_request")).scalar_one()

        assert before == after
        assert not db.new and not db.dirty and not db.deleted


class TestTheCanonicalPhraseInSql:
    """The product rule, executed against PostgreSQL rather than in Python.

    `tests/test_big_project_terms.py` pins the same positive and negative cases
    against `contains_term`. Both halves are asserted because they are two
    different implementations of one rule - Python substring matching for
    WhatsApp bodies, `ILIKE` for the Change mirror - and a page whose two
    sections disagreed about what the Big Project is would be worse than one
    that was simply wrong.
    """

    def test_the_route_default_matches_the_canonical_phrase(self, db: Session) -> None:
        # Ties the SQL to the accessor the endpoints actually use, so a change
        # to the default cannot pass by only updating a local constant.
        populate(db, [change("1", short=f"{CANONICAL_PHRASE} - שלב א")])

        _, total = membership.list_activities(db, resolve_terms(""))

        assert total == 1

    @pytest.mark.parametrize(
        "short",
        [
            f"{CANONICAL_PHRASE} התחיל היום",
            f"עדכון בנושא {CANONICAL_PHRASE}",
            f"פעילות עבור {CANONICAL_PHRASE} - שלב ב",
            f"בדיקה: {CANONICAL_PHRASE}.",
            "הפרויקט   הגדול",
        ],
        ids=[
            "leading",
            "trailing",
            "mid-sentence-with-dash",
            "followed-by-a-full-stop",
            "repeated-spaces",
        ],
    )
    def test_a_change_whose_short_description_carries_the_phrase_qualifies(
        self, db: Session, short: str
    ) -> None:
        populate(db, [change("1", short=short)])

        _, total = membership.list_activities(db, CANONICAL)

        assert total == 1

    def test_a_change_whose_description_carries_the_phrase_qualifies(self, db: Session) -> None:
        populate(
            db,
            [
                change(
                    "2",
                    short="עבודה",
                    description=f"חלק מ{CANONICAL_PHRASE}",
                )
            ],
        )

        _, total = membership.list_activities(db, CANONICAL)

        assert total == 1

    @pytest.mark.parametrize(
        "short",
        [
            "הפרויקט החדש הגדול",
            "פרויקט גדול",
            "זה פרויקט מאוד גדול",
            "Big Project",
            "מיגרציה",
            "שדרוג",
            "Atlas",
            "הגדול הפרויקט",
        ],
        ids=[
            "a-word-between-the-two",
            "missing-the-definite-article",
            "the-words-scattered",
            "the-english-name-is-not-an-alias",
            "a-near-synonym-is-not-an-alias",
            "a-change-type-is-not-an-alias",
            "a-codename-is-not-an-alias",
            "the-words-in-the-wrong-order",
        ],
    )
    def test_a_change_that_merely_resembles_the_phrase_is_excluded(
        self, db: Session, short: str
    ) -> None:
        populate(db, [change("3", short=short)])

        _, total = membership.list_activities(db, CANONICAL)

        assert total == 0

    def test_a_resembling_change_is_excluded_even_beside_a_real_one(self, db: Session) -> None:
        """The near neighbours must not ride in on a qualifying neighbour."""
        populate(
            db,
            [
                change("1", short=f"{CANONICAL_PHRASE} שלב א"),
                change(
                    "2",
                    short="הפרויקט החדש הגדול",
                ),
                change("3", short="פרויקט גדול"),
                change("4", short="Big Project"),
            ],
        )

        activities, total = membership.list_activities(db, CANONICAL)

        assert total == 1
        assert activities[0].number == "CHG1111111"

    def test_the_phrase_in_both_fields_still_yields_one_change(self, db: Session) -> None:
        populate(
            db,
            [
                change(
                    "1",
                    short=f"{CANONICAL_PHRASE} שלב א",
                    description=f"המשך {CANONICAL_PHRASE}",
                )
            ],
        )

        activities, total = membership.list_activities(db, CANONICAL)

        assert total == 1
        assert len(activities) == 1

    def test_the_phrase_repeated_many_times_still_yields_one_change(self, db: Session) -> None:
        repeated = " ".join([CANONICAL_PHRASE] * 4)
        populate(db, [change("1", short=repeated, description=repeated)])

        activities, total = membership.list_activities(db, CANONICAL)

        assert total == 1
        assert len(activities) == 1

    def test_a_cancelled_matching_change_is_left_out(self, db: Session) -> None:
        populate(
            db,
            [
                change(
                    "1",
                    short=f"{CANONICAL_PHRASE} שלב א",
                    u_state=U_STATE_CANCELED,
                )
            ],
        )

        activities, total = membership.list_activities(db, CANONICAL)

        assert (activities, total) == ([], 0)

    def test_the_sql_half_agrees_with_the_python_half(self, db: Session) -> None:
        """One rule, two implementations, asserted against each other.

        Every case is pushed through `ILIKE` and through `contains_term`, and
        the two verdicts must be identical. This is the test that fails if
        someone widens one half - say by dropping the whitespace collapse from
        the SQL - without touching the other.
        """
        cases = [
            f"{CANONICAL_PHRASE} התחיל",
            f"בדיקה: {CANONICAL_PHRASE}.",
            "הפרויקט   הגדול",
            "הפרויקט החדש הגדול",
            "פרויקט גדול",
            "Big Project",
            "שדרוג",
        ]

        for index, text_value in enumerate(cases):
            populate(db, [change(f"{index:x}", short=text_value)])
            _, total = membership.list_activities(db, CANONICAL)
            in_sql = total == 1
            in_python = contains_term(text_value, CANONICAL_PHRASE)
            assert in_sql == in_python, f"halves disagree about {text_value!r}"


class TestUnicodeWhitespaceParity:
    """CV-17-003: NBSP/narrow-NBSP recognised identically in SQL and Python.

    Before this fix `membership._collapsed` relied on PostgreSQL's `\\s`, which
    resolves through `[:space:]`/`LC_CTYPE` and is not guaranteed to include the
    NO-BREAK SPACE family - so a Change description carrying a real NBSP between
    the phrase's two words could pass `contains_term` on the WhatsApp side and
    fail `ILIKE` here, in the same deployment, for the identical text. The fix
    builds `WHITESPACE_RUN` from explicit ARE character-entry escapes
    (`\\uwxyz`) instead, so the bytes sent to PostgreSQL are self-describing and
    independent of any server locale setting.
    """

    def test_the_pattern_sent_to_postgresql_is_not_the_locale_dependent_class(
        self,
    ) -> None:
        # The regression this whole class exists to prevent: falling back to
        # `\\s+`/`[:space:]` would pass every OTHER test here on a Unicode-aware
        # server locale while silently failing on a strict one. Pinning the
        # literal pattern text is what makes that failure mode impossible rather
        # than merely improbable.
        assert WHITESPACE_RUN == "[ \\t\\n\\r\\u00a0\\u202f]+"
        assert "[:space:]" not in WHITESPACE_RUN
        assert WHITESPACE_RUN != r"\s+"

    @pytest.mark.parametrize(
        ("glue", "glue_id"),
        [
            (" ", "space"),
            ("  ", "double-space"),
            ("\t", "tab"),
            ("\n", "newline"),
            ("\u00a0", "nbsp"),
            ("\u202f", "narrow-nbsp"),
            (" \u00a0\u202f ", "mixed-run"),
        ],
    )
    def test_a_change_carrying_the_glue_between_the_two_words_qualifies(
        self, db: Session, glue: str, glue_id: str
    ) -> None:
        short = f"הפרויקט{glue}הגדול שלב א"
        populate(db, [change("1", short=short)])

        _, total = membership.list_activities(db, (CANONICAL_PHRASE,))

        assert total == 1, f"a Change joined by {glue_id} was not recognised"

    def test_a_description_only_field_with_nbsp_still_qualifies(self, db: Session) -> None:
        # The defect as Codex reproduced it: NBSP inside `description`, not
        # `short_description` - proves the fix is not specific to one column.
        populate(
            db,
            [change("1", short="עבודה שגרתית", description="חלק מההפרויקט\u00a0הגדול")],
        )

        _, total = membership.list_activities(db, (CANONICAL_PHRASE,))

        assert total == 1

    def test_full_cross_source_parity_matrix(self, db: Session) -> None:
        """Every case a WhatsApp message might contain, checked against both
        implementations and required to agree - percent, underscore, backslash
        and Hebrew punctuation included, alongside the whitespace variants."""
        cases = [
            f"{CANONICAL_PHRASE} התחיל",
            "הפרויקט  הגדול",
            "הפרויקט\tהגדול",
            "הפרויקט\nהגדול",
            "הפרויקט\u00a0הגדול",
            "הפרויקט\u202fהגדול",
            f"בדיקה: {CANONICAL_PHRASE}.",
            f"({CANONICAL_PHRASE})",
            "הפרויקט החדש הגדול",
            "פרויקט גדול",
            "Big Project",
            "100%",
            "a_b",
            "a\\b",
        ]

        for index, text_value in enumerate(cases):
            populate(db, [change(f"{index:x}", short=text_value)])
            _, total = membership.list_activities(db, (CANONICAL_PHRASE,))
            in_sql = total == 1
            in_python = contains_term(text_value, CANONICAL_PHRASE)
            assert in_sql == in_python, f"halves disagree about {text_value!r}"


def _window(start: datetime | None = None, end: datetime | None = None) -> OpenWindow:
    return OpenWindow(start=start, end=end)


JUNE_10 = datetime(2026, 6, 10, tzinfo=UTC)
JUNE_11 = datetime(2026, 6, 11, tzinfo=UTC)
JUNE_12 = datetime(2026, 6, 12, tzinfo=UTC)


class TestSortingTheActivityTable:
    """Any column sorts the *whole* filtered list, in either direction.

    The table is paged, so a sort that only reordered the page the browser holds
    would be 25 rows of thousands. The order is PostgreSQL's, blanks go last in
    both directions, and the identity tie-break keeps two pages of one sorted
    list from repeating a row.
    """

    def _rows(self) -> list[ChangeRequest]:
        bravo = change(
            "1",
            short="Big Project bravo",
            team="Network",
            service="DNS",
            u_state=U_STATE_CLOSED,
            start=JUNE_10,
            end=JUNE_10 + timedelta(hours=3),
        )
        bravo.db_change_type = "שדרוג"
        alpha = change(
            "2",
            short="Big Project alpha",
            team="Data",
            service="PostgreSQL",
            u_state=U_STATE_OPEN,
            start=JUNE_12,
            end=JUNE_12 + timedelta(hours=1),
        )
        alpha.db_change_type = "מיגרציה"
        # Implementation: the stored number (-1) is *after* "awaiting execution"
        # (-3) but the lifecycle runs the other way round, which is why the state
        # column sorts by the strip's order and not by the number.
        charlie = change(
            "3",
            short="Big Project charlie",
            team="Software",
            service="API",
            u_state=-1,
            start=JUNE_11,
            end=JUNE_11 + timedelta(hours=2),
        )
        # No stored category: shown (and sorted) as the default one.
        return [bravo, alpha, charlie]

    def _order(self, db: Session, sort: str, *, descending: bool, **filters: object) -> list[str]:
        activities, _ = membership.list_activities(
            db,
            TERMS,
            sort=sort,
            descending=descending,
            **filters,  # type: ignore[arg-type]
        )
        return [
            (activity.short_description or "").removeprefix("Big Project ")
            for activity in activities
        ]

    @pytest.mark.parametrize(
        ("sort", "ascending"),
        [
            ("number", ["bravo", "alpha", "charlie"]),
            ("name", ["alpha", "bravo", "charlie"]),
            ("team", ["alpha", "bravo", "charlie"]),
            ("service", ["charlie", "bravo", "alpha"]),
            ("planned_start", ["bravo", "charlie", "alpha"]),
            ("planned_end", ["bravo", "charlie", "alpha"]),
            # New, implementation, closed: the order the lifecycle runs in.
            ("state", ["alpha", "charlie", "bravo"]),
            # מיגרציה, שדרוג, then the default category (תחזוקה).
            ("nature", ["alpha", "bravo", "charlie"]),
        ],
    )
    def test_each_column_sorts_both_ways(
        self, db: Session, sort: str, ascending: list[str]
    ) -> None:
        populate(db, self._rows())

        assert self._order(db, sort, descending=False) == ascending
        assert self._order(db, sort, descending=True) == list(reversed(ascending))

    def test_every_key_the_route_documents_is_covered_here(self) -> None:
        # The parametrisation above has to grow with the keys.
        assert set(membership.SORT_KEYS) == {
            "number",
            "name",
            "team",
            "service",
            "planned_start",
            "planned_end",
            "state",
            "nature",
        }

    def test_a_blank_sorts_last_in_both_directions(self, db: Session) -> None:
        rows = self._rows()
        rows.append(change("4", short="Big Project blank", team=None, dated=False))
        populate(db, rows)

        for descending in (False, True):
            assert self._order(db, "team", descending=descending)[-1] == "blank"
            assert self._order(db, "planned_start", descending=descending)[-1] == "blank"

    def test_text_is_compared_without_regard_to_case(self, db: Session) -> None:
        populate(
            db,
            [
                change("1", short="Big Project one", team="data"),
                change("2", short="Big Project two", team="Cloud"),
                change("3", short="Big Project three", team="Data"),
            ],
        )

        order = self._order(db, "team", descending=False)

        # Cloud first; "data" and "Data" are one team, so only the tie-break
        # (identity) separates them - not the accident of how a name was typed.
        assert order == ["two", "one", "three"]

    def test_the_tie_break_is_the_identity_in_either_direction(self, db: Session) -> None:
        # Identical teams: only the identity can order these, and it does not
        # flip with the direction - it is a tie-break, not part of the key.
        populate(
            db,
            [change(str(index), short=f"Big Project {index}") for index in range(1, 5)],
        )

        assert self._order(db, "team", descending=False) == ["1", "2", "3", "4"]
        assert self._order(db, "team", descending=True) == ["1", "2", "3", "4"]

    def test_a_sorted_list_still_pages_exactly_once(self, db: Session) -> None:
        populate(db, self._rows())

        seen: list[str] = []
        for offset in range(0, 3):
            page, total = membership.list_activities(
                db, TERMS, sort="team", descending=True, limit=1, offset=offset
            )
            seen.extend(activity.sys_id for activity in page)

        assert total == 3
        assert len(seen) == len(set(seen)) == 3

    def test_a_sort_composes_with_the_filters_and_the_window(self, db: Session) -> None:
        populate(db, self._rows())

        order = self._order(db, "planned_start", descending=False, window=_window(JUNE_10, JUNE_12))

        assert order == ["bravo", "charlie"]

    def test_no_sort_keeps_newest_planned_start_first(self, db: Session) -> None:
        populate(db, self._rows())

        activities, _ = membership.list_activities(db, TERMS)

        assert [a.short_description for a in activities] == [
            "Big Project alpha",
            "Big Project charlie",
            "Big Project bravo",
        ]

    def test_an_unknown_key_is_refused_rather_than_ignored(self, db: Session) -> None:
        populate(db, self._rows())

        with pytest.raises(ValueError, match="unknown sort key"):
            membership.list_activities(db, TERMS, sort="u_state; DROP TABLE change_request")


class TestThePlannedStartPlacesAnActivityInARange:
    """A date window selects the Changes that are planned to *start* inside it.

    The rule the Activities dashboard's lifecycle strip uses
    (`change_dashboard.lifecycle_counts`), on the shared half-open bracket - so
    the same range selects the same activities on both pages. The planned end
    plays no part. (An earlier version of this page used overlap, which put a
    maintenance spanning midnight in both days; the Activities page does not.)
    """

    def _numbers(self, db: Session, window: OpenWindow, **filters: object) -> set[str]:
        activities, _ = membership.list_activities(db, TERMS, window=window, **filters)  # type: ignore[arg-type]
        return {activity.short_description or "" for activity in activities}

    def test_a_change_starting_inside_the_window_is_in(self, db: Session) -> None:
        populate(
            db,
            [
                change(
                    "1",
                    short="Big Project inside",
                    start=JUNE_10 + timedelta(hours=9),
                    end=JUNE_10 + timedelta(hours=17),
                )
            ],
        )

        assert self._numbers(db, _window(JUNE_10, JUNE_11)) == {"Big Project inside"}

    def test_a_change_is_placed_by_its_start_not_by_overlap(self, db: Session) -> None:
        populate(
            db,
            [
                change(
                    "1",
                    short="Big Project overnight",
                    start=JUNE_10 - timedelta(hours=3),
                    end=JUNE_10 + timedelta(hours=3),
                )
            ],
        )

        # It started on the ninth, so it belongs to the ninth only.
        assert self._numbers(db, _window(JUNE_10 - timedelta(days=1), JUNE_10)) == {
            "Big Project overnight"
        }
        assert self._numbers(db, _window(JUNE_10, JUNE_11)) == set()

    def test_the_lower_bound_is_inclusive(self, db: Session) -> None:
        populate(db, [change("1", short="Big Project at the start", start=JUNE_10)])

        assert self._numbers(db, _window(JUNE_10, JUNE_11)) == {"Big Project at the start"}

    def test_the_upper_bound_is_exclusive(self, db: Session) -> None:
        # Half-open: the upper bound belongs to the next window.
        populate(db, [change("1", short="Big Project at the end", start=JUNE_11)])

        assert self._numbers(db, _window(JUNE_10, JUNE_11)) == set()
        assert self._numbers(db, _window(JUNE_11, JUNE_12)) == {"Big Project at the end"}

    def test_adjacent_windows_tile_so_a_change_is_in_exactly_one(self, db: Session) -> None:
        populate(db, [change("1", short="Big Project on the boundary", start=JUNE_11)])

        first = self._numbers(db, _window(JUNE_10, JUNE_11))
        second = self._numbers(db, _window(JUNE_11, JUNE_12))

        assert first == set()
        assert second == {"Big Project on the boundary"}

    def test_the_planned_end_plays_no_part(self, db: Session) -> None:
        open_ended = change("1", short="Big Project open-ended", start=JUNE_10 + timedelta(hours=1))
        open_ended.end_date = None
        runs_on = change(
            "2",
            short="Big Project runs on",
            start=JUNE_10 + timedelta(hours=2),
            end=JUNE_12 + timedelta(hours=2),
        )
        populate(db, [open_ended, runs_on])

        assert self._numbers(db, _window(JUNE_10, JUNE_11)) == {
            "Big Project open-ended",
            "Big Project runs on",
        }
        assert self._numbers(db, _window(JUNE_11, JUNE_12)) == set()

    def test_since_has_no_upper_bound(self, db: Session) -> None:
        populate(
            db,
            [
                change("1", short="Big Project early", start=JUNE_10),
                change("2", short="Big Project late", start=JUNE_12),
            ],
        )

        assert self._numbers(db, _window(start=JUNE_11)) == {"Big Project late"}

    def test_until_has_no_lower_bound(self, db: Session) -> None:
        populate(
            db,
            [
                change("1", short="Big Project early", start=JUNE_10),
                change("2", short="Big Project late", start=JUNE_12),
            ],
        )

        assert self._numbers(db, _window(end=JUNE_11)) == {"Big Project early"}

    def test_no_window_is_no_date_filter_at_all(self, db: Session) -> None:
        populate(
            db,
            [
                change("1", short="Big Project dated"),
                change("2", short="Big Project undated", dated=False),
            ],
        )

        _, total = membership.list_activities(db, TERMS)
        _, with_open = membership.list_activities(db, TERMS, window=OpenWindow())

        # An empty window narrows nothing - and so keeps the Change with no date.
        assert total == with_open == 2

    def test_the_window_composes_with_the_other_filters_and_with_paging(self, db: Session) -> None:
        populate(
            db,
            [
                change("1", short="Big Project data one", team="Data", start=JUNE_10),
                change("2", short="Big Project data two", team="Data", start=JUNE_10),
                change("3", short="Big Project network", team="Network", start=JUNE_10),
                change("4", short="Big Project data later", team="Data", start=JUNE_12),
            ],
        )
        window = _window(JUNE_10, JUNE_11)

        first, total = membership.list_activities(
            db, TERMS, team="Data", window=window, limit=1, offset=0
        )
        second, _ = membership.list_activities(
            db, TERMS, team="Data", window=window, limit=1, offset=1
        )

        assert total == 2
        assert {first[0].short_description, second[0].short_description} == {
            "Big Project data one",
            "Big Project data two",
        }

    def test_a_window_cannot_reach_outside_the_project(self, db: Session) -> None:
        populate(
            db,
            [
                change("1", short="Big Project inside", start=JUNE_10),
                change("2", short="Unrelated but dated", start=JUNE_10),
            ],
        )

        assert self._numbers(db, _window(JUNE_10, JUNE_11)) == {"Big Project inside"}

    def test_a_window_cannot_bring_a_cancelled_change_back(self, db: Session) -> None:
        populate(
            db,
            [
                change("1", short="Big Project live", start=JUNE_10),
                change(
                    "2", short="Big Project called off", start=JUNE_10, u_state=U_STATE_CANCELED
                ),
            ],
        )

        assert self._numbers(db, _window(JUNE_10, JUNE_11)) == {"Big Project live"}

    def test_the_window_is_read_in_utc_whatever_zone_it_was_written_in(self, db: Session) -> None:
        from zoneinfo import ZoneInfo

        jerusalem = ZoneInfo("Asia/Jerusalem")
        # 10 June 00:30 in Jerusalem is 9 June 21:30 UTC - the previous UTC day.
        populate(
            db,
            [
                change(
                    "1",
                    short="Big Project just after local midnight",
                    start=datetime(2026, 6, 9, 21, 30, tzinfo=UTC),
                    end=datetime(2026, 6, 9, 22, 30, tzinfo=UTC),
                )
            ],
        )

        window = _window(
            datetime(2026, 6, 10, tzinfo=jerusalem), datetime(2026, 6, 11, tzinfo=jerusalem)
        )

        assert self._numbers(db, window) == {"Big Project just after local midnight"}


class TestWhatADateFilterLeavesOut:
    """A Change with no planned start has no place on a calendar.

    It is neither inside a window nor outside it, so it is left out whenever a
    window is given - and counted, because "nothing in September" and "nothing
    dated in September, and four with no date" are different answers.
    """

    def test_an_undated_change_is_left_out_of_a_window(self, db: Session) -> None:
        populate(
            db,
            [
                change("1", short="Big Project dated", start=JUNE_10),
                change("2", short="Big Project undated", dated=False),
            ],
        )

        activities, total = membership.list_activities(db, TERMS, window=_window(JUNE_10, JUNE_11))

        assert total == 1
        assert activities[0].short_description == "Big Project dated"

    def test_the_undated_are_counted(self, db: Session) -> None:
        populate(
            db,
            [
                change("1", short="Big Project dated", start=JUNE_10),
                change("2", short="Big Project undated one", dated=False),
                change("3", short="Big Project undated two", dated=False),
            ],
        )

        assert membership.count_undated_activities(db, TERMS) == 2

    def test_the_count_follows_the_other_filters_but_never_the_window(self, db: Session) -> None:
        populate(
            db,
            [
                change("1", short="Big Project undated data", team="Data", dated=False),
                change("2", short="Big Project undated network", team="Network", dated=False),
                # Called off, so not part of the page and not counted.
                change(
                    "3",
                    short="Big Project undated cancelled",
                    team="Data",
                    u_state=U_STATE_CANCELED,
                    dated=False,
                ),
                change("4", short="Unrelated and undated", team="Data", dated=False),
            ],
        )

        assert membership.count_undated_activities(db, TERMS) == 2
        assert membership.count_undated_activities(db, TERMS, team="Data") == 1
        assert membership.count_undated_activities(db, TERMS, search="network") == 1

    def test_a_population_with_every_change_dated_has_none(self, db: Session) -> None:
        populate(db, [change("1", short="Big Project dated")])

        assert membership.count_undated_activities(db, TERMS) == 0
