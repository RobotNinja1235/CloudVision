"""A lifecycle filter must read each dataset's own authority.

The predicate was ``COALESCE(u_state, state)``, and the trouble with that is
the index outlives a document version. A Change indexed under ``v2`` carries
``state`` - ServiceNow's built-in ladder - and no ``u_state``. A coalesce falls
through to it, so a filter for "finished" would match a Change whose *retired*
state happened to be 3, from a ladder CloudVision no longer reads.

It would be wrong only for the documents that had not been rebuilt yet, which
is the hardest kind of wrong answer to notice.
"""

from __future__ import annotations

import pytest

from app.models.servicenow import (
    CHANGE_TABLE,
    INCIDENT_TABLE,
    PROBLEM_TABLE,
    REQUEST_ITEM_TABLE,
)
from app.services.search.filters import STATE_KEY_BY_TABLE, SearchFilters


def rendered(filters: SearchFilters) -> str:
    """The SQL the filter actually produces, as text."""
    return " ".join(
        str(predicate.compile(compile_kwargs={"literal_binds": True}))
        for predicate in filters.predicates()
    )


class TestEachTableReadsItsOwnKey:
    def test_change_is_declared_against_u_state(self) -> None:
        assert STATE_KEY_BY_TABLE[CHANGE_TABLE] == "u_state"

    @pytest.mark.parametrize("table", [INCIDENT_TABLE, PROBLEM_TABLE, REQUEST_ITEM_TABLE])
    def test_the_others_are_not_declared_and_fall_to_state(self, table: str) -> None:
        assert table not in STATE_KEY_BY_TABLE

    def test_a_change_filter_never_mentions_the_retired_key(self) -> None:
        sql = rendered(SearchFilters(source_tables=(CHANGE_TABLE,), states=(3,)))

        assert "u_state" in sql
        assert "'state'" not in sql, "the retired built-in authority is still reachable"

    @pytest.mark.parametrize("table", [INCIDENT_TABLE, PROBLEM_TABLE, REQUEST_ITEM_TABLE])
    def test_the_other_mirrors_filter_on_state(self, table: str) -> None:
        sql = rendered(SearchFilters(source_tables=(table,), states=(3,)))

        assert "'state'" in sql
        assert "u_state" not in sql, "a non-Change mirror must not be asked for u_state"


class TestThereIsNoFallback:
    def test_the_predicate_is_not_a_coalesce(self) -> None:
        """Stated directly, because the fix is the absence of one thing."""
        sql = rendered(SearchFilters(source_tables=(CHANGE_TABLE,), states=(3,)))

        assert "coalesce" not in sql.lower()

    def test_a_mixed_query_pairs_each_table_with_its_own_key(self) -> None:
        """Not one predicate over both keys - one branch per table.

        A Change is compared against ``u_state`` and an incident against
        ``state``, in the same statement, and neither can be matched by the
        other's authority.
        """
        sql = rendered(
            SearchFilters(source_tables=(CHANGE_TABLE, INCIDENT_TABLE), states=(3,))
        ).lower()

        assert "u_state" in sql and "'state'" in sql
        assert "coalesce" not in sql
        assert sql.count("source_table") >= 2, "the branches are not table-qualified"

    def test_an_unfiltered_query_still_covers_every_table(self) -> None:
        """Naming no source table must not mean "no state filtering at all"."""
        sql = rendered(SearchFilters(states=(3,))).lower()

        for table in (CHANGE_TABLE, INCIDENT_TABLE, PROBLEM_TABLE, REQUEST_ITEM_TABLE):
            assert table in sql

    def test_a_change_with_no_u_state_matches_nothing(self) -> None:
        """The behaviour the coalesce was hiding.

        A legacy Change document carries ``state`` and no ``u_state``. Under
        the fix it simply does not match a state filter, which is correct:
        nothing is known about its lifecycle under the contract being asked
        about. Under the coalesce it matched on the retired ladder.
        """
        sql = rendered(SearchFilters(source_tables=(CHANGE_TABLE,), states=(3,)))

        # The only metadata key the Change branch reads.
        assert sql.count("u_state") == 1
        assert "'state'" not in sql
