"""The global cadence, the source contract, and the taxonomy - no database.

Small assertions about things a reader would otherwise have to trust: that the
20-minute cadence really is one global setting rather than a Change-only one,
that the Change field request list matches the amendment, and that the seven
Hebrew values are the only ones anything can write.
"""

from __future__ import annotations

import pytest

from app.core.config import Settings
from app.models.change_analysis import (
    CHANGE_TYPE_SEED,
    DEFAULT_CHANGE_TYPE,
    LEGACY_CHANGE_TYPE_KEYS,
)
from app.services.change_classification.prompt import (
    classifier_fingerprint,
    classifier_fingerprint_parts,
    version_key,
)
from app.services.change_classification.taxonomy import (
    ALLOWED_CHANGE_TYPES,
    ChangeType,
    verify_taxonomy_matches_lookup,
)
from app.services.servicenow.datasets import (
    CHANGE_FIELDS,
    COMMON_FIELDS,
    CORE_FIELDS,
    OPERATIONAL_ASSIGNMENT_FIELDS,
)
from app.services.servicenow.importer import IMPORT_ORDER
from app.services.servicenow.models import LogicalDataset
from app.services.servicenow.source_schema import (
    BASELINE_DATE_FIELD_BY_DATASET,
    DEFAULT_BASELINE_DATE_FIELD,
    DEFAULT_IMPORT_DATE_FIELD,
)
from app.services.sync.servicenow_sync import SYNC_ORDER


def _settings() -> Settings:
    return Settings(database_url="postgresql+psycopg://u:p@localhost/x")  # type: ignore[arg-type]


class TestGlobalCadence:
    """One scheduler, one interval, every dataset. The change is global."""

    def test_the_interval_is_one_hour(self) -> None:
        assert _settings().servicenow_sync_interval_minutes == 60

    def test_there_is_exactly_one_servicenow_interval_setting(self) -> None:
        """No per-*dataset* interval exists, so none can drift from the others.

        The rule this guards has always been about datasets: every ServiceNow
        table moves on one cadence, so none can quietly fall onto a schedule of
        its own. Phase 17.1 gave each *domain* - ServiceNow, WhatsApp, Grafana -
        its own interval, which is a different axis and is deliberate: they are
        separate sources with separate costs, and WhatsApp reaches no external
        system at all.

        So the assertion is stated on both axes rather than relaxed. The known
        per-domain intervals are listed explicitly, which means adding a fourth
        domain interval - or, far more importantly, a per-dataset one - still
        fails here rather than slipping past.

        One more is listed on purpose (2026-11-21): how often the wider look at
        Grafana - every dashboard the token sees, every panel's own query - is
        repeated. It is not a dataset's cadence and not a second schedule for
        the same read: it is a diagnostic that asks many times what the sync
        asks once, so it runs a day apart where the sync runs minutes apart.
        """
        interval_fields = {name for name in Settings.model_fields if "interval" in name}

        servicenow = {name for name in interval_fields if name.startswith("servicenow_")}
        assert servicenow == {"servicenow_sync_interval_minutes"}, (
            "a second ServiceNow interval would let one dataset drift from the rest"
        )

        assert interval_fields == {
            "servicenow_sync_interval_minutes",
            "whatsapp_monitor_interval_minutes",
            "grafana_sync_interval_minutes",
            "grafana_inspection_interval_hours",
        }, "one interval per domain, one for the diagnostic look at Grafana, and no others"

    def test_no_dataset_has_an_interval_of_its_own(self) -> None:
        """Named datasets must not appear in any interval setting."""
        dataset_names = {dataset.value for dataset in LogicalDataset}
        for name in Settings.model_fields:
            if "interval" not in name:
                continue
            for dataset in dataset_names:
                assert dataset not in name, f"{name} gives {dataset} its own cadence"

    def test_one_cycle_still_covers_every_dataset(self) -> None:
        """The four event tables, the service catalogue, and the group mirror.

        ChangeForge made the cadence global so no dataset could quietly fall
        onto a schedule of its own, and that is exactly why adding one has to
        fail this test rather than slip past it. `cmdb_ci_service` joined in
        Phase 15.3 and `sys_user_group` in Phase 17.1; both are mirrored on the
        same interval, in the same cycle, through the same importer. A dataset
        absent from this set is one nothing keeps current.
        """
        assert set(SYNC_ORDER) == {
            LogicalDataset.CHANGES,
            LogicalDataset.PROBLEMS,
            LogicalDataset.INCIDENTS,
            LogicalDataset.REQUEST_ITEMS,
            LogicalDataset.SERVICES,
            LogicalDataset.USER_GROUPS,
        }

    def test_the_sync_order_is_still_the_import_order(self) -> None:
        """One ordering, so a partial failure is reproducible."""
        assert SYNC_ORDER == IMPORT_ORDER


class TestBaselineSelection:
    """Change selects its baseline by creation time. Nothing else changes."""

    def test_change_uses_sys_created_on(self) -> None:
        assert BASELINE_DATE_FIELD_BY_DATASET[LogicalDataset.CHANGES.value] == "sys_created_on"

    def test_the_other_datasets_are_untouched(self) -> None:
        for dataset in (
            LogicalDataset.PROBLEMS,
            LogicalDataset.INCIDENTS,
            LogicalDataset.REQUEST_ITEMS,
        ):
            assert dataset.value not in BASELINE_DATE_FIELD_BY_DATASET
        assert DEFAULT_BASELINE_DATE_FIELD == "sys_updated_on"

    def test_incremental_sync_still_uses_sys_updated_on(self) -> None:
        """Creation time cannot answer "what may have changed"."""
        assert DEFAULT_IMPORT_DATE_FIELD == "sys_updated_on"


class TestChangeSourceContract:
    """Thirteen retained fields; six removed from Change and Change alone."""

    REMOVED = ("active", "assigned_to", "implementation_plan", "close_notes", "company")

    def _logical_names(self, specs: tuple) -> set[str]:
        return {spec.logical_name for spec in specs}

    def test_change_no_longer_requests_the_removed_fields(self) -> None:
        names = self._logical_names(CHANGE_FIELDS)
        assert "active" not in names
        assert "assigned_to" not in names
        assert "implementation_plan" not in names
        assert "close_notes" not in names
        assert "company" not in names

    def test_change_no_longer_requests_the_source_duration(self) -> None:
        """`calendar_duration` is a different field, and is not mirrored."""
        assert "source_duration" not in self._logical_names(CHANGE_FIELDS)

    def test_the_other_three_still_request_active_and_assigned_to(self) -> None:
        names = self._logical_names(COMMON_FIELDS)
        assert "active" in names
        assert "assigned_to" in names

    def test_the_core_is_what_all_four_share_apart_from_the_lifecycle_field(
        self,
    ) -> None:
        """`state` is the second field to leave the shared core.

        `active` and `assigned_to` left when ChangeForge stopped mirroring
        them; `state` left when Change was realigned onto the instance's
        custom `u_state`. Everything else in the core really is common to all
        four, and the assertion is written as that exact set difference rather
        than relaxed to a weaker containment - a `<=` that quietly tolerated
        further divergence would stop being a statement about sharing at all.
        """
        core = self._logical_names(CORE_FIELDS)
        change = self._logical_names(CHANGE_FIELDS)

        assert core & self._logical_names(OPERATIONAL_ASSIGNMENT_FIELDS) == set()
        assert core - change == {"state"}
        assert core <= self._logical_names(COMMON_FIELDS)

    def test_change_carries_u_state_where_the_others_carry_state(self) -> None:
        change = self._logical_names(CHANGE_FIELDS)
        common = self._logical_names(COMMON_FIELDS)

        assert "u_state" in change and "state" not in change
        assert "state" in common and "u_state" not in common

    def test_change_carries_u_type_and_not_the_builtin_type(self) -> None:
        change = self._logical_names(CHANGE_FIELDS)

        assert "u_type" in change
        assert "change_type" not in change, "the old logical name mapped to `type`"

    def test_planned_duration_is_required_and_prefers_u_duration(self) -> None:
        """An instance without it must fail loudly, not report no durations."""
        spec = next(f for f in CHANGE_FIELDS if f.logical_name == "planned_duration")
        assert spec.required
        assert spec.candidates[0] == "u_duration"

    def test_assignment_group_is_still_requested_for_change(self) -> None:
        assert "assignment_group" in self._logical_names(CHANGE_FIELDS)


class TestTaxonomy:
    """Seven Hebrew values, and no route by which an eighth can appear."""

    EXPECTED = (
        "תחזוקה",
        "שדרוג",
        "גיבוי ושחזור",
        "מיגרציה",
        "גריטה",
        "חידוש תעודות",
        "טיפול בתקלה",
    )

    def test_exactly_the_seven_values(self) -> None:
        assert tuple(t.value for t in ChangeType) == self.EXPECTED
        assert frozenset(self.EXPECTED) == ALLOWED_CHANGE_TYPES

    def test_the_key_and_the_label_are_the_same_string(self) -> None:
        """One representation. The English key/label split is gone."""
        for member in ChangeType:
            assert member.key == member.value == member.label

    def test_the_seed_matches_the_enum(self) -> None:
        verify_taxonomy_matches_lookup()
        assert {key for key, _en, _he, _o in CHANGE_TYPE_SEED} == set(self.EXPECTED)

    def test_the_default_is_maintenance(self) -> None:
        assert DEFAULT_CHANGE_TYPE == "תחזוקה"
        assert DEFAULT_CHANGE_TYPE in ALLOWED_CHANGE_TYPES

    def test_an_english_label_is_no_longer_parseable(self) -> None:
        """Legacy values are retired, never translated forward."""
        with pytest.raises(ValueError, match="not one of the seven"):
            ChangeType.from_label("Maintenance")

    def test_the_legacy_keys_are_named_but_not_declared(self) -> None:
        assert set(LEGACY_CHANGE_TYPE_KEYS) & ALLOWED_CHANGE_TYPES == set()

    def test_a_hebrew_label_round_trips(self) -> None:
        assert ChangeType.from_label("מיגרציה") is ChangeType.MIGRATION
        assert ChangeType.from_key("מיגרציה") is ChangeType.MIGRATION

    def test_whitespace_is_tolerated_but_a_different_word_is_not(self) -> None:
        assert ChangeType.from_label("  שדרוג  ") is ChangeType.UPGRADE
        with pytest.raises(ValueError, match="not one of the seven"):
            ChangeType.from_label("שדרוגים")


class TestClassifierFingerprint:
    """One fingerprint, covering everything that can change an answer."""

    def test_it_covers_pipeline_prompt_taxonomy_and_output_schema(self) -> None:
        parts = classifier_fingerprint_parts()
        assert len(parts) == 4
        assert all(parts)

    def test_it_fits_the_column_that_stores_it(self) -> None:
        """`change_classifications.classifier_version` is 64 characters.

        The four version strings joined together do not fit, and truncating
        them would let two different authorities share a stored value - the one
        thing a fingerprint may never do.
        """
        assert len(classifier_fingerprint()) <= 64

    def test_it_moved_for_the_amendment(self) -> None:
        """Results produced under the old authority are stale by definition."""
        assert "v2" in version_key()
        assert "taxonomy-he" in "|".join(classifier_fingerprint_parts())

    def test_it_changes_when_any_part_changes(self) -> None:
        import app.services.change_classification.prompt as prompt

        before = classifier_fingerprint()
        original = prompt.TAXONOMY_VERSION
        try:
            prompt.TAXONOMY_VERSION = "something-else"
            assert prompt.classifier_fingerprint() != before
        finally:
            prompt.TAXONOMY_VERSION = original
        assert classifier_fingerprint() == before

    def test_it_is_stable_across_calls(self) -> None:
        assert classifier_fingerprint() == classifier_fingerprint()
