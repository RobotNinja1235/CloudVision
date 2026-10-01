"""Rows to a candidate inventory: what is published, what is rejected, and why."""

from __future__ import annotations

from datetime import timedelta

import pytest

from app.services.dci import contract, identity
from app.services.dci.mapping import Candidate, Rejection, build_candidate
from tests.services.dci.builders import (
    EAST,
    NORTH,
    SITES,
    SOUTH,
    T0,
    WEST,
    both_ways,
    inventory,
    make_config,
    row,
    sparse_rows,
)


def candidate(rows: list[dict], **kwargs: object) -> Candidate:
    config = kwargs.pop("config", None) or make_config()
    result = build_candidate(inventory(rows, **kwargs), config)  # type: ignore[arg-type]
    assert isinstance(result, Candidate), result
    return result


def rejection(rows: list[dict], **kwargs: object) -> Rejection:
    config = kwargs.pop("config", None) or make_config()
    result = build_candidate(inventory(rows, **kwargs), config)  # type: ignore[arg-type]
    assert isinstance(result, Rejection), result
    return result


class TestSparseTopology:
    def test_only_pairs_with_a_real_line_exist(self) -> None:
        result = candidate(sparse_rows())

        assert set(result.sites) == set(SITES)
        # Six pairs are possible between four sites; the source defines three.
        assert set(result.pairs) == {
            identity.canonical_pair(NORTH, SOUTH),
            identity.canonical_pair(NORTH, EAST),
            identity.canonical_pair(SOUTH, WEST),
        }
        assert identity.canonical_pair(EAST, WEST) not in result.pairs

    def test_a_line_reported_from_both_ends_is_one_circuit(self) -> None:
        result = candidate(sparse_rows())

        assert len(result.links) == 5
        assert result.diagnostics["duplicate_rows"] == 5

    def test_parallel_circuits_on_one_pair_stay_separate(self) -> None:
        rows = sparse_rows()
        for index in range(4, 10):
            rows += both_ways(NORTH, SOUTH, f"D-{index}")
        result = candidate(rows)

        assert len(result.pairs[identity.canonical_pair(NORTH, SOUTH)]) == 3 + 6

    def test_a_pair_can_have_only_data_or_only_oob(self) -> None:
        result = candidate(sparse_rows())
        families = {pair: {link.family for link in links} for pair, links in result.pairs.items()}

        assert families[identity.canonical_pair(NORTH, EAST)] == {contract.FAMILY_DATA}
        assert families[identity.canonical_pair(SOUTH, WEST)] == {contract.FAMILY_OOB}

    def test_a_site_with_no_line_is_kept_when_the_site_variable_names_it(self) -> None:
        rows = both_ways(NORTH, SOUTH, "D-1") + both_ways(SOUTH, EAST, "D-2")
        result = candidate(rows, site_values=SITES)

        assert set(result.sites) == set(SITES)
        assert WEST not in {site for pair in result.pairs for site in pair}

    def test_four_sites_and_no_line_at_all_is_a_valid_inventory(self) -> None:
        """Distinct from a failed query, which never reaches mapping."""
        result = candidate([], site_values=SITES)

        assert result.links == ()
        assert result.pairs == {}


class TestIdentity:
    def test_endpoint_order_does_not_change_the_key(self) -> None:
        assert identity.link_key(NORTH, SOUTH, "D-1") == identity.link_key(SOUTH, NORTH, "D-1")
        assert identity.pair_id(NORTH, SOUTH) == identity.pair_id(SOUTH, NORTH)

    def test_the_same_label_on_two_pairs_is_two_circuits(self) -> None:
        """Per-pair numbering - DATA-01 on every pair - must not collapse."""
        rows = both_ways(NORTH, SOUTH, "DATA-01") + both_ways(EAST, WEST, "DATA-01")
        result = candidate(rows)

        assert len(result.links) == 2
        assert len({link.key for link in result.links}) == 2

    def test_a_long_identity_is_hashed_within_the_column_width(self) -> None:
        long_line = "circuit-" + "x" * 120
        key = identity.link_key(NORTH, SOUTH, long_line)

        assert len(key) <= identity.LINK_KEY_MAX
        assert key == identity.link_key(SOUTH, NORTH, long_line)

    def test_names_are_unicode_normalised_and_trimmed(self) -> None:
        composed = "café"
        decomposed = "café"
        rows = both_ways(composed, SOUTH, "D-1") + both_ways(f" {decomposed} ", EAST, "D-2")
        result = candidate(rows, site_values=(WEST,))

        assert composed in result.sites
        assert len(result.sites) == 4

    def test_a_numeric_line_label_keeps_its_integer_form(self) -> None:
        rows = [row(NORTH, SOUTH, 17.0), row(EAST, WEST, 18)]  # type: ignore[arg-type]
        result = candidate(rows)

        assert {link.line for link in result.links} == {"17", "18"}


class TestFamilyAndStatus:
    def test_family_values_match_without_regard_to_case(self) -> None:
        rows = [row(NORTH, SOUTH, "a", "DATA"), row(EAST, WEST, "b", "oob")]
        result = candidate(rows)

        assert {link.family for link in result.links} == {"DATA", "OOB"}

    def test_an_unknown_family_rejects_the_run_rather_than_becoming_data(self) -> None:
        rows = sparse_rows() + [row(EAST, WEST, "X-1", "mgmt")]
        result = rejection(rows)

        assert result.kind == contract.ERROR_LINE_TYPE_UNRECOGNIZED

    def test_an_unknown_status_is_unknown_and_the_run_still_publishes(self) -> None:
        rows = [row(NORTH, SOUTH, "a", status="flapping"), row(EAST, WEST, "b")]
        result = candidate(rows)

        states = {link.line: link.status for link in result.links}
        assert states["a"] == contract.STATUS_UNKNOWN
        assert result.diagnostics["status_unrecognized"] == 1

    def test_a_missing_status_is_unknown_not_down(self) -> None:
        rows = [row(NORTH, SOUTH, "a", status=""), row(EAST, WEST, "b")]  # type: ignore[arg-type]
        result = candidate(rows)

        assert {link.line: link.status for link in result.links}["a"] == contract.STATUS_UNKNOWN

    def test_two_ends_disagreeing_about_a_status_choose_neither(self) -> None:
        rows = [
            row(NORTH, SOUTH, "a", status="up"),
            row(SOUTH, NORTH, "a", status="down"),
            row(EAST, WEST, "b"),
        ]
        result = candidate(rows)

        assert {link.line: link.status for link in result.links}["a"] == contract.STATUS_UNKNOWN
        assert result.diagnostics["status_conflicts"] == 1

    def test_one_line_reported_as_both_families_is_rejected(self) -> None:
        rows = [row(NORTH, SOUTH, "a", "data"), row(SOUTH, NORTH, "a", "OOB"), row(EAST, WEST, "b")]
        assert rejection(rows).kind == contract.ERROR_MAPPING_AMBIGUOUS


class TestRejections:
    @pytest.mark.parametrize("missing", ["dc", "peer", "line"])
    def test_a_row_that_cannot_be_named_rejects_the_run(self, missing: str) -> None:
        broken = row(NORTH, SOUTH, "a")
        broken[missing] = None
        assert rejection([broken, row(EAST, WEST, "b")]).kind == (
            contract.ERROR_LINE_IDENTITY_INVALID
        )

    def test_a_line_from_a_site_to_itself_is_rejected(self) -> None:
        assert rejection([row(NORTH, NORTH, "a"), row(EAST, WEST, "b")]).kind == (
            contract.ERROR_LINE_IDENTITY_INVALID
        )

    @pytest.mark.parametrize("sites", [3, 5])
    def test_a_site_count_other_than_four_is_rejected(self, sites: int) -> None:
        names = [f"site {index}" for index in range(sites)]
        rows = [row(names[index], names[index + 1], f"L{index}") for index in range(sites - 1)]
        result = rejection(rows)

        assert result.kind == contract.ERROR_SITE_COUNT_INVALID
        assert f"defines {sites}" in result.detail

    def test_the_expected_count_is_configuration(self) -> None:
        rows = [row("a", "b", "1"), row("b", "c", "2")]
        result = build_candidate(inventory(rows), make_config(expected_site_count=3))
        assert isinstance(result, Candidate)

    def test_a_missing_field_is_a_malformed_response(self) -> None:
        result = rejection([], field_names={"dc", "peer", "line", "type"})
        assert result.kind == contract.ERROR_RESPONSE_MALFORMED
        assert "'status'" in result.detail


class TestSampleTime:
    def config(self):  # noqa: ANN201
        return make_config(fields={**make_config().fields, "time": "ts"})

    def test_without_a_time_field_a_sample_is_observed_when_queried(self) -> None:
        result = candidate(sparse_rows())
        assert {link.observed_at for link in result.links} == {T0}

    def test_epoch_milliseconds_and_iso_strings_are_both_read(self) -> None:
        epoch = int((T0 - timedelta(minutes=2)).timestamp() * 1000)
        rows = [
            row(NORTH, SOUTH, "a", ts=epoch),
            row(EAST, WEST, "b", ts="2026-09-29T11:58:00+03:00"),
        ]
        result = candidate(rows, config=self.config())

        assert {link.observed_at for link in result.links} == {T0 - timedelta(minutes=2)}

    def test_the_latest_report_of_a_line_wins(self) -> None:
        older = int((T0 - timedelta(minutes=5)).timestamp() * 1000)
        newer = int((T0 - timedelta(minutes=1)).timestamp() * 1000)
        rows = [
            row(NORTH, SOUTH, "a", status="up", ts=older),
            row(SOUTH, NORTH, "a", status="down", ts=newer),
            row(EAST, WEST, "b", ts=newer),
        ]
        result = candidate(rows, config=self.config())

        assert {link.line: link.status for link in result.links}["a"] == contract.STATUS_DOWN

    @pytest.mark.parametrize("value", ["yesterday", "2026-09-29T09:00:00", None, True])
    def test_an_unreadable_time_rejects_the_run(self, value: object) -> None:
        rows = [row(NORTH, SOUTH, "a", ts=value), row(EAST, WEST, "b", ts=value)]
        assert rejection(rows, config=self.config()).kind == contract.ERROR_TIMESTAMP_INVALID

    def test_a_far_future_time_is_rejected_not_trusted(self) -> None:
        future = int((T0 + timedelta(hours=1)).timestamp() * 1000)
        rows = [row(NORTH, SOUTH, "a", ts=future), row(EAST, WEST, "b", ts=future)]
        assert rejection(rows, config=self.config()).kind == contract.ERROR_TIMESTAMP_INVALID
