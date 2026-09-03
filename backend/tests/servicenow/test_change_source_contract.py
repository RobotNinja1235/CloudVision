"""The Change source contract, enforced where it can actually be broadened.

The mirror having exactly thirteen columns is a fact about today. Discovery
decides what tomorrow's mirror may contain, so a contract asserted only against
the ORM is asserted one layer too late: a candidate list is a standing
permission for a future run to resolve a logical field onto a column the
contract does not include.

That is not hypothetical. ChangeForge removed ``work_start`` and ``work_end``
from Change, and they survived as fallback candidates for ``planned_start`` and
``planned_end`` - so an instance without ``start_date`` would have quietly
re-admitted a column the amendment had just taken out, and the exact-thirteen
test would have gone on passing until it did.
"""

from __future__ import annotations

import pytest

from app.services.servicenow.datasets import (
    CHANGE_FIELDS,
    DATASET_SPECS,
    OPERATIONAL_ASSIGNMENT_FIELDS,
    FieldSpec,
)
from app.services.servicenow.datasets import (
    CHANGE_SOURCE_CONTRACT as DECLARED_CONTRACT,
)
from app.services.servicenow.models import LogicalDataset
from app.services.servicenow.source_schema import load_discovery_result, resolve_schema

#: The amended Change source contract, written out here on purpose.
#:
#: `datasets.CHANGE_SOURCE_CONTRACT` declares the same thirteen names, and the
#: two are compared below. A test that imported the production constant and
#: asserted against it would agree with any value that constant happened to
#: hold, including a wrong one - which is the whole failure this file exists to
#: catch.
CHANGE_SOURCE_CONTRACT = frozenset(
    {
        "sys_id",
        "number",
        "sys_created_on",
        "sys_updated_on",
        "u_state",
        "short_description",
        "description",
        "u_type",
        "start_date",
        "end_date",
        "assignment_group",
        "business_service",
        "u_duration",
    }
)

#: Columns ChangeForge took off `change_request`. A candidate list may probe an
#: alternative *name* for a contracted concept - `u_service` for
#: `business_service`, say - but naming one of these is different in kind: it is
#: a route back to a column the amendment deliberately removed.
REMOVED_FROM_CHANGE = frozenset(
    {
        "active",
        "assigned_to",
        "close_notes",
        "implementation_plan",
        "company",
        "calendar_duration",
        "work_start",
        "work_end",
    }
)


def change_candidates() -> dict[str, tuple[str, ...]]:
    """Every Change logical field and the internal names it may resolve to."""
    return {spec.logical_name: spec.candidates for spec in CHANGE_FIELDS}


class TestNoRemovedColumnCanBeResolved:
    def test_work_start_is_not_a_candidate_for_any_change_field(self) -> None:
        offenders = {
            name: candidates
            for name, candidates in change_candidates().items()
            if "work_start" in candidates
        }
        assert offenders == {}, f"work_start can still be resolved by: {sorted(offenders)}"

    def test_work_end_is_not_a_candidate_for_any_change_field(self) -> None:
        offenders = {
            name: candidates
            for name, candidates in change_candidates().items()
            if "work_end" in candidates
        }
        assert offenders == {}, f"work_end can still be resolved by: {sorted(offenders)}"

    def test_no_change_candidate_names_a_removed_column(self) -> None:
        """The general form, so the next removal is covered without a new test."""
        offenders = {
            name: sorted(set(candidates) & REMOVED_FROM_CHANGE)
            for name, candidates in change_candidates().items()
            if set(candidates) & REMOVED_FROM_CHANGE
        }
        assert offenders == {}, f"removed columns still reachable: {offenders}"


class TestTheCandidateUnionIsTheContract:
    """The property CV-CF-IMPL-001 turned on, asserted as an equality.

    Containment is not enough in either direction. A candidate outside the
    contract is a standing permission to resolve a fourteenth physical column;
    a contracted column with no candidate is a field that can never resolve at
    all. Equality catches both, and catches them here rather than on the day an
    instance happens to be shaped differently.
    """

    def test_the_union_equals_the_accepted_contract(self) -> None:
        union = {candidate for spec in CHANGE_FIELDS for candidate in spec.candidates}

        assert union == CHANGE_SOURCE_CONTRACT

    def test_the_production_constant_matches_the_contract(self) -> None:
        assert DECLARED_CONTRACT == CHANGE_SOURCE_CONTRACT

    def test_no_candidate_is_outside_the_contract(self) -> None:
        outside = {
            name: sorted(set(spec.candidates) - CHANGE_SOURCE_CONTRACT)
            for name, spec in ((f.logical_name, f) for f in CHANGE_FIELDS)
            if set(spec.candidates) - CHANGE_SOURCE_CONTRACT
        }

        assert outside == {}, f"these could resolve outside the contract: {outside}"

    @pytest.mark.parametrize(
        "alias",
        [
            "work_start",
            "work_end",
            "on_updated_sys",
            "u_team",
            "support_group",
            "duration",
            "work_duration",
            "service_offering",
            "cmdb_ci",
            "u_service",
            "category",
        ],
    )
    def test_each_legacy_alias_is_gone(self, alias: str) -> None:
        """Named individually so a failure says which one came back."""
        union = {candidate for spec in CHANGE_FIELDS for candidate in spec.candidates}

        assert alias not in union

    def test_the_import_time_invariant_rejects_a_widened_list(self) -> None:
        """`datasets` checks itself on import; this proves that check works.

        Without exercising it, the guard is a line of code nobody has ever seen
        fail - which is indistinguishable from one that cannot.
        """
        from app.services.servicenow import datasets

        original = datasets.CHANGE_FIELDS
        widened = original + (
            FieldSpec("smuggled", ("u_smuggled_column",), description="not contracted"),
        )
        try:
            datasets.CHANGE_FIELDS = widened  # type: ignore[misc]
            with pytest.raises(RuntimeError, match="outside the contract"):
                datasets._assert_change_candidates_match_the_contract()
        finally:
            datasets.CHANGE_FIELDS = original  # type: ignore[misc]

        datasets._assert_change_candidates_match_the_contract()


class TestThePlannedDateAuthorities:
    """`start_date` and `end_date` are the authorities, and the only ones."""

    def test_planned_start_resolves_only_to_start_date(self) -> None:
        assert change_candidates()["planned_start"] == ("start_date",)

    def test_planned_end_resolves_only_to_end_date(self) -> None:
        assert change_candidates()["planned_end"] == ("end_date",)

    def test_the_planned_duration_source_is_only_u_duration(self) -> None:
        assert change_candidates()["planned_duration"] == ("u_duration",)

    @pytest.mark.parametrize("logical_name", ["planned_start", "planned_end"])
    def test_the_planned_date_fields_stay_required(self, logical_name: str) -> None:
        """A single candidate is only safe if its absence fails loudly.

        With no fallback left, an instance lacking the column must stop the
        mapping rather than resolve nothing and let a dashboard report an empty
        axis as though it were an empty period.
        """
        spec = next(f for f in CHANGE_FIELDS if f.logical_name == logical_name)
        assert spec.required


class TestEveryChangeCandidateIsInTheContract:
    def test_the_planned_and_service_fields_probe_only_contracted_columns(self) -> None:
        """Each Change-specific field's candidates, against the contract.

        Restricted to the fields ChangeForge actually governs. The shared core
        is checked separately below, because narrowing it would change what the
        other three mirrors probe for - and this amendment is Change-only.
        """
        change_specific = {
            "planned_start",
            "planned_end",
            "planned_duration",
            "service",
            "change_type",
        }
        outside = {
            name: sorted(set(candidates) - CHANGE_SOURCE_CONTRACT)
            for name, candidates in change_candidates().items()
            if name in change_specific and set(candidates) - CHANGE_SOURCE_CONTRACT
        }
        # Alternative names for a contracted concept are permitted; columns the
        # amendment removed are not. This asserts the second, and reports the
        # first so a reader can see what a future run might resolve.
        forbidden = {
            name: sorted(set(values) & REMOVED_FROM_CHANGE) for name, values in outside.items()
        }
        assert not any(forbidden.values()), f"removed columns reachable: {forbidden}"

    def test_change_does_not_request_the_operational_assignment_fields(self) -> None:
        """`active` and `assigned_to` belong to the other three mirrors."""
        change_names = set(change_candidates())
        operational = {spec.logical_name for spec in OPERATIONAL_ASSIGNMENT_FIELDS}
        assert change_names & operational == set()


class TestTheResolvedContractIsExactlyThirteen:
    """End to end: the committed artifact, through the resolver, to a mapping.

    Candidate inspection covers what a *future* discovery run may resolve. This
    covers the other direction - what the *last* run already recorded. The
    artifact keeps evidence of columns CloudVision has stopped mirroring, which
    is worth keeping and is exactly why the resolver must not simply mirror it
    back: a field spec removed from the code has to actually narrow the
    mapping, not merely stop discovery looking next time.
    """

    def test_the_change_mapping_is_the_thirteen_contracted_columns(self) -> None:
        schema = resolve_schema(load_discovery_result())
        resolved = set(schema.table(LogicalDataset.CHANGES).fields.values())

        assert resolved == CHANGE_SOURCE_CONTRACT

    def test_no_removed_column_survives_into_the_change_mapping(self) -> None:
        schema = resolve_schema(load_discovery_result())
        resolved = set(schema.table(LogicalDataset.CHANGES).fields.values())

        assert resolved & REMOVED_FROM_CHANGE == set()

    def test_the_change_baseline_is_still_selected_by_creation_time(self) -> None:
        """Unchanged by this fix, asserted so narrowing cannot quietly move it."""
        table = resolve_schema(load_discovery_result()).table(LogicalDataset.CHANGES)

        assert table.baseline_date_field == "sys_created_on"
        assert table.import_date_field == "sys_updated_on"


class TestOtherDatasetsAreUntouched:
    """This amendment is Change-only; the other three keep their candidates."""

    OTHERS = (LogicalDataset.INCIDENTS, LogicalDataset.PROBLEMS, LogicalDataset.REQUEST_ITEMS)

    @pytest.mark.parametrize("dataset", OTHERS)
    def test_the_other_mirrors_still_request_active_and_assigned_to(
        self, dataset: LogicalDataset
    ) -> None:
        names = {field.logical_name for field in DATASET_SPECS[dataset].fields}
        assert "active" in names
        assert "assigned_to" in names

    @pytest.mark.parametrize("dataset", OTHERS)
    def test_the_other_mirrors_still_resolve_them(self, dataset: LogicalDataset) -> None:
        """The resolver narrowing is per dataset, driven by each one's own spec.

        A mapping that lost `active` here would mean the intersection had been
        applied with the wrong set - the failure mode of narrowing anything
        shared, and the reason this is asserted rather than reasoned about.
        """
        resolved = set(resolve_schema(load_discovery_result()).table(dataset).fields.values())

        assert "active" in resolved
        assert "assigned_to" in resolved
