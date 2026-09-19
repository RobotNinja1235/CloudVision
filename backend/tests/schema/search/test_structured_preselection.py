"""Constraints the index cannot express still narrow retrieval before ranking.

Team, service and customer live on the ServiceNow mirror as reference sys_ids.
Phase 10 does not put them in the searchable document, and this phase does not
change that: they are structured facts, and the structured layer is where they
are interpreted.

So the eligible population is decided in SQL and handed to retrieval **as a
query**:

    entity resolution -> eligibility SELECT
                      -> retrieval WHERE source_identity IN (that SELECT)
                      -> vector ranking -> LIMIT k

The tests here exist because the tempting shortcut - rank globally, then drop
the rows that do not belong - is wrong in a way that produces empty answers
rather than errors. If the nearest chunks all belong to another team, a
post-filter returns nothing while the right team's records sit just below the
cut, indexed and current.
"""

from __future__ import annotations

from datetime import timedelta

import pytest
from sqlalchemy import Engine, delete
from sqlalchemy.orm import Session, sessionmaker

from app.models.organization import Team
from app.models.servicenow import CHANGE_TABLE, CmdbCiService
from app.services.assistant import entities
from app.services.assistant.plans import PlanFilters, TimeAxis, TimeRange
from app.services.assistant.structured_queries import eligible_identities
from app.services.search import retrieval
from app.services.search.embedding import DeterministicFakeEmbeddingBackend
from app.services.search.filters import SearchFilters
from tests.schema.search.conftest import NOW, add_change, builder

pytestmark = pytest.mark.integration

TEAM_A = "a" * 32
TEAM_B = "b" * 32
QUESTION = "database migration for the payments platform"


def _seed(db: Session, *, team_a: int, team_b: int) -> dict[str, list[str]]:
    """Records for two teams, all saying the same thing.

    Identical text on purpose: the point is that similarity cannot separate
    them, so only the structured constraint can.
    """
    owned: dict[str, list[str]] = {TEAM_A: [], TEAM_B: []}
    index = 0
    for team, count in ((TEAM_A, team_a), (TEAM_B, team_b)):
        for _ in range(count):
            identity = f"{index:032d}"
            row = add_change(db, identity, number=f"CHG005{index:04d}", title=QUESTION)
            row.assignment_group = team
            owned[team].append(identity)
            index += 1
    db.commit()
    return owned


def _team_filter(team: str) -> SearchFilters:
    return SearchFilters(
        eligible_identities=eligible_identities(
            CHANGE_TABLE, filters=PlanFilters(teams=(team,)), time_range=None
        )
    )


class TestStructuredPreselectionConstrainsRanking:
    def test_a_team_constraint_reaches_records_outside_the_global_top_k(
        self,
        db: Session,
        session_factory: sessionmaker[Session],
        backend: DeterministicFakeEmbeddingBackend,
        schema_engine: Engine,
    ) -> None:
        """Requirements 1, 2 and 6 in one scenario.

        Team B owns a single record among fourteen. Whether it lands inside an
        unfiltered top-k is up to the embedding, so the test asserts what must
        hold either way: constrained retrieval returns it, and returns nothing
        that belongs to team A.
        """
        owned = _seed(db, team_a=13, team_b=1)
        assert builder(session_factory, backend).build().activated

        target = owned[TEAM_B][0]
        limit = 5

        unfiltered = retrieval.search(session_factory, backend, QUESTION, limit=limit)
        assert len(unfiltered) == limit

        filtered = retrieval.search(
            session_factory, backend, QUESTION, limit=limit, filters=_team_filter(TEAM_B)
        )

        assert [result.source_identity for result in filtered] == [target], (
            "the eligible record was not returned, or an ineligible one was"
        )
        assert not {result.source_identity for result in filtered} & set(owned[TEAM_A]), (
            "a record outside the eligible population was ranked in"
        )

    def test_higher_similarity_cannot_buy_a_way_into_the_population(
        self,
        db: Session,
        session_factory: sessionmaker[Session],
        backend: DeterministicFakeEmbeddingBackend,
    ) -> None:
        """Requirement 6, stated on its own.

        Team A's records are an exact match for the query text. Team B's says
        something else entirely, so it ranks worse on every reasonable metric.
        Constrained to team B, similarity is not a vote it gets to cast.
        """
        for index in range(8):
            row = add_change(db, f"{index:032d}", number=f"CHG006{index:04d}", title=QUESTION)
            row.assignment_group = TEAM_A
        outsider = add_change(
            db, "f" * 32, number="CHG0069999", title="unrelated certificate rotation"
        )
        outsider.assignment_group = TEAM_B
        db.commit()
        assert builder(session_factory, backend).build().activated

        results = retrieval.search(
            session_factory, backend, QUESTION, limit=10, filters=_team_filter(TEAM_B)
        )
        assert [result.source_identity for result in results] == ["f" * 32]

    def test_the_eligible_set_is_never_materialised(self) -> None:
        """Requirement: large populations stay in PostgreSQL.

        The filter carries a ``SELECT``. A list of identities would mean the
        application had already fetched every eligible row - forty thousand of
        them for a busy team - to ask a question the database could answer.
        """
        from sqlalchemy import Select

        filters = _team_filter(TEAM_A)
        assert isinstance(filters.eligible_identities, Select)

        rendered = str(filters.predicates()[0])
        assert "SELECT" in rendered and "change_request" in rendered


class TestBothPathsShareOneDefinition:
    def test_preselection_and_retrieval_use_the_same_window(
        self,
        db: Session,
        session_factory: sessionmaker[Session],
        backend: DeterministicFakeEmbeddingBackend,
    ) -> None:
        """Requirement 3.

        The count and the narrative must describe one population. They are
        built from the same ``constraints`` helper, so this asserts the
        observable consequence: a record outside the window is absent from
        retrieval exactly as it is absent from the eligibility query.
        """
        inside = add_change(db, "a" * 32, number="CHG0070001", title=QUESTION, updated=NOW)
        inside.assignment_group = TEAM_A
        inside.sys_created_on = NOW
        outside = add_change(
            db, "b" * 32, number="CHG0070002", title=QUESTION, updated=NOW + timedelta(days=60)
        )
        outside.assignment_group = TEAM_A
        outside.sys_created_on = NOW + timedelta(days=60)
        db.commit()
        assert builder(session_factory, backend).build().activated

        window = TimeRange(
            start=NOW - timedelta(days=1),
            end=NOW + timedelta(days=1),
            axis=TimeAxis.CREATED,
            label="window",
        )
        eligible = eligible_identities(
            CHANGE_TABLE, filters=PlanFilters(teams=(TEAM_A,)), time_range=window
        )

        with session_factory() as session:
            selected = {row[0] for row in session.execute(eligible).all()}
        assert selected == {"a" * 32}

        results = retrieval.search(
            session_factory,
            backend,
            QUESTION,
            limit=10,
            filters=SearchFilters(eligible_identities=eligible),
        )
        assert {result.source_identity for result in results} == {"a" * 32}

    def test_an_empty_population_returns_nothing_rather_than_falling_back(
        self,
        db: Session,
        session_factory: sessionmaker[Session],
        backend: DeterministicFakeEmbeddingBackend,
    ) -> None:
        """Requirement 4, and the most important one here.

        A constraint matching no records must produce no evidence. The failure
        this guards against is subtle: dropping an unsatisfiable filter and
        answering from whatever the global ranking returned looks like a
        helpful answer and is about entirely the wrong records.
        """
        row = add_change(db, "a" * 32, number="CHG0080001", title=QUESTION)
        row.assignment_group = TEAM_A
        db.commit()
        assert builder(session_factory, backend).build().activated

        assert retrieval.search(session_factory, backend, QUESTION, limit=10), (
            "the unconstrained query must find something, or this proves nothing"
        )

        results = retrieval.search(
            session_factory,
            backend,
            QUESTION,
            limit=10,
            filters=_team_filter("c" * 32),
        )
        assert results == []


@pytest.fixture
def clean_teams(db: Session) -> Session:
    """Empty the resolution catalogues around each resolution test.

    The search fixture truncates source and index tables; the organisation and
    catalogue tables are not its business, so leftovers from one test would
    otherwise decide the next one - and "is this name ambiguous?" is exactly the
    question a stray row silently changes the answer to.
    """

    def empty() -> None:
        db.execute(delete(Team))
        db.execute(delete(CmdbCiService))
        db.commit()

    empty()
    yield db
    db.rollback()
    empty()


class TestEntityResolutionRefusesToGuess:
    def test_an_unambiguous_team_name_resolves(self, clean_teams: Session) -> None:
        db = clean_teams
        db.add(
            Team(
                team_key="platform",
                display_name="צוות פלטפורמה",
                servicenow_group_sys_id=TEAM_A,
            )
        )
        db.commit()

        resolution = entities.resolve_team(db, "צוות פלטפורמה")
        assert resolution.resolved
        assert resolution.identities == (TEAM_A,)
        assert not resolution.needs_clarification

    def test_an_ambiguous_team_name_asks_rather_than_picks(self, clean_teams: Session) -> None:
        db = clean_teams
        """Requirement 5.

        Two plausible teams is a genuinely ambiguous question, not a near miss
        for a heuristic to break. Choosing one silently answers about the wrong
        team with full confidence and correct-looking sources.
        """
        db.add(
            Team(
                team_key="storage-a", display_name="צוות אחסון ראשי", servicenow_group_sys_id=TEAM_A
            )
        )
        db.add(
            Team(
                team_key="storage-b", display_name="צוות אחסון משני", servicenow_group_sys_id=TEAM_B
            )
        )
        db.commit()

        resolution = entities.resolve_team(db, "אחסון")
        assert not resolution.resolved
        assert resolution.needs_clarification
        assert "אחסון" in resolution.clarification

    def test_an_unknown_team_asks_rather_than_returning_nothing(self, clean_teams: Session) -> None:
        db = clean_teams
        resolution = entities.resolve_team(db, "צוות שלא קיים")
        assert not resolution.resolved
        assert resolution.needs_clarification

    def test_a_change_team_resolves_without_any_catalogue_row(self, clean_teams: Session) -> None:
        """The bug this replaces, stated as the behaviour that fixes it.

        Under the ChangeForge contract `change_request.assignment_group` holds
        the reference's display value, and `teams` is empty in a deployment
        nobody has populated. Resolving only through the catalogue answered
        every team question with "לא מצאתי צוות בשם 'Software'" - a false
        statement about a value sitting in the column.
        """
        db = clean_teams
        change = add_change(db, "c" * 32, number="CHG0100001")
        change.assignment_group = "Software"
        db.commit()

        resolution = entities.resolve_team(db, "Software")

        assert resolution.resolved
        # The name, because that is what the Change column is compared against.
        assert "Software" in resolution.identities
        assert not resolution.needs_clarification

    def test_a_change_team_is_found_inside_a_hebrew_question(self, clean_teams: Session) -> None:
        db = clean_teams
        change = add_change(db, "d" * 32, number="CHG0100002")
        change.assignment_group = "Software"
        db.commit()

        found = entities.team_mentions(db, "תן לי סיכום של הפעילויות של צוות Software.")

        assert [resolution.identities for resolution in found] == [("Software",)]

    def test_a_team_in_both_places_carries_both_spellings(self, clean_teams: Session) -> None:
        """Two mirrors store two different things for one team.

        Change holds the name; incident, problem and request item hold the
        `sys_id`. Both are returned, and that is safe rather than sloppy: the
        filter compares them with `IN` against whichever table the question
        targets, and a 32-character identity never equals a team name.
        """
        db = clean_teams
        db.add(Team(team_key="software", display_name="Software", servicenow_group_sys_id=TEAM_A))
        change = add_change(db, "e" * 32, number="CHG0100003")
        change.assignment_group = "Software"
        db.commit()

        resolution = entities.resolve_team(db, "Software")

        assert set(resolution.identities) == {"Software", TEAM_A}

    def test_an_unknown_team_still_asks(self, clean_teams: Session) -> None:
        """The Change column is a catalogue, not a licence to match loosely."""
        db = clean_teams
        change = add_change(db, "f" * 32, number="CHG0100004")
        change.assignment_group = "Software"
        db.commit()

        resolution = entities.resolve_team(db, "צוות שלא קיים")

        assert not resolution.resolved
        assert resolution.needs_clarification

    def test_two_change_teams_sharing_a_fragment_ask_rather_than_pick(
        self, clean_teams: Session
    ) -> None:
        db = clean_teams
        for index, name in enumerate(("Software Core", "Software Edge")):
            change = add_change(db, chr(ord("g") + index) * 32, number=f"CHG010001{index}")
            change.assignment_group = name
        db.commit()

        resolution = entities.resolve_team(db, "Software")

        # Two candidates is a real ambiguity. Choosing one would answer about
        # the wrong team with full confidence and correct-looking sources.
        assert not resolution.resolved
        assert resolution.needs_clarification

    def test_a_customer_says_the_mapping_is_missing(self, clean_teams: Session) -> None:
        """Honest about the limit rather than silently returning no records.

        ``company`` is a reference sys_id and CloudVision holds no customer
        catalogue to join it against. "I cannot map that name" and "there are no
        such records" are different statements, and only one of them is true.

        Services used to sit here for the same stated reason, and the reason had
        stopped being true: ``cmdb_ci_service`` is a real local catalogue. See
        :class:`TestServiceResolution` below.
        """
        resolution = entities.resolve_customer(clean_teams, "Contoso")
        assert not resolution.resolved
        assert resolution.needs_clarification
        assert "מיפוי מקומי" in resolution.clarification


class TestServiceResolution:
    """A service name to what the mirror stores for it.

    The catalogue is read for real here rather than mocked: resolution is a
    question about data, and a test that stubs the catalogue proves only that
    the code calls it.
    """

    def test_an_empty_catalogue_says_so_rather_than_inventing_a_miss(
        self, clean_teams: Session
    ) -> None:
        """Nothing to check a name against is a different answer from "no such
        service", and a reader cannot tell them apart from "לא מצאתי"."""
        resolution = entities.resolve_service(clean_teams, "Payments")
        assert not resolution.resolved
        assert "ריק" in resolution.clarification

    def test_a_catalogued_service_resolves_to_both_stored_forms(self, clean_teams: Session) -> None:
        """Change stores the display name, Incident stores the sys_id.

        Both come back, and the one that does not belong to the queried table
        matches nothing - a 32-character sys_id never equals a service name.
        """
        db = clean_teams
        db.add(
            CmdbCiService(
                sys_id="e" * 32,
                name="MongoDB",
                number="BSN0001058",
                sys_updated_on=NOW,
                sys_created_on=NOW,
            )
        )
        db.commit()

        for term in ("MongoDB", "mongodb", "mongo", "Mongo DB", "BSN0001058"):
            resolution = entities.resolve_service(db, term)
            assert resolution.resolved, term
            assert set(resolution.identities) == {"MongoDB", "e" * 32}, term
