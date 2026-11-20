"""The field catalog is generated from the registry, and says every field the owner named.

``docs/servicenow/FIELD_CATALOG.md`` is never edited by hand; a test fails the build when it is not
what ``config/servicenow_schema.toml`` produces. The second half pins the owner's own field lists
(the nine photographs) to the catalog: each is there with a status - active, not needed or not
bound - and nothing the owner listed is silently missing.
"""

from __future__ import annotations

import pytest

from app.jobs import export_servicenow_schema as export
from app.services.servicenow import registry

COMPANY = registry.load_registry(profile=registry.PROFILE_COMPANY)
CATALOG = export.render()


class TestItIsGenerated:
    def test_the_file_on_disk_is_what_the_registry_produces(self) -> None:
        on_disk = export.CATALOG_PATH.read_bytes().decode("utf-8")

        assert on_disk == CATALOG, "run: python -m app.jobs.export_servicenow_schema --write"

    def test_check_exits_zero_when_current(self, capsys: pytest.CaptureFixture[str]) -> None:
        assert export.main(["--check"]) == export.EXIT_OK
        assert "current" in capsys.readouterr().out

    def test_check_exits_one_when_it_is_not(
        self, monkeypatch: pytest.MonkeyPatch, tmp_path
    ) -> None:
        stale = tmp_path / "FIELD_CATALOG.md"
        stale.write_bytes(b"old\n")
        monkeypatch.setattr(export, "CATALOG_PATH", stale)

        assert export.main(["--check"]) == export.EXIT_DRIFT

    def test_it_is_deterministic_and_has_no_times_in_it(self) -> None:
        assert export.render() == export.render()
        assert "2026-10-16T" not in CATALOG.replace("מצב", "")

    def test_it_is_written_with_unix_line_endings(self) -> None:
        assert b"\r\n" not in export.CATALOG_PATH.read_bytes()


class TestEveryRegistryEntryIsInIt:
    @pytest.mark.parametrize("key", sorted(COMPANY.sources))
    def test_each_source(self, key: str) -> None:
        source = COMPANY.source(key)

        assert f"### `{key}` — `{source.table}`" in CATALOG

    def test_each_field_of_each_source(self) -> None:
        for key, source in COMPANY.sources.items():
            for item in source.fields:
                assert f"| `{item.key}` |" in CATALOG, (key, item.key)

    def test_each_exclusion_with_its_reason(self) -> None:
        for source in COMPANY.sources.values():
            for name, why in source.excluded.items():
                assert f"- `{name}` — {why}" in CATALOG

    def test_each_choice_set_in_both_profiles(self) -> None:
        for name in COMPANY.choices:
            assert f"### `{name}`" in CATALOG
        assert "**company**" in CATALOG and "**pdi_demo**" in CATALOG

    def test_each_binding_with_its_resolution_in_each_profile(self) -> None:
        for name, bound in COMPANY.bindings.items():
            assert f"| `{name}` |" in CATALOG
            if bound:
                assert f"`{bound}`" in CATALOG

    def test_the_disabled_sources_say_why(self) -> None:
        assert "**כבוי** — company: pulling task_sla was cancelled by the owner" in CATALOG

    def test_a_condition_is_said_in_words_not_as_code(self) -> None:
        assert "מוצג כאשר: לא (`category` = `question`)" in CATALOG
        assert "eval" not in CATALOG


#: What the owner listed in the photographs and the message, by source: the catalog must name each
#: one - active, not needed, or not bound - and never leave it out.
OWNER_LISTED = {
    "problem": [
        "cmdb_ci",
        "assignment_group",
        "u_affected_services",
        "u_details_of_operational_significance",
        "u_impact",
        "u_reason_incident",
        "u_reason_incidents",
        "u_monitor",
        "u_merchav",
        "work_start",
        "work_end",
        "u_allow_show_report",
        "u_incident_report",
        "u_problem_happened_in_the_past",
        "u_past_problem_date",
        "short_description",
        "u_internal_info",
    ],
    "incident": [
        "number",
        "short_description",
        "state",
        "category",
        "impact",
        "u_environment",
        "caller_id.name",
        "caller_id.mobile_phone",
        "u_project",
        "assignment_group",
        "u_how_does_it_affect_your_business",
        "u_service_provider",
        "u_shared_group",
        "opened_at",
        "resolved_at",
        "watch_list",
        "u_subscribed_groups",
        "u_subscribed_users",
        "u_chatbot_conversation_log",
    ],
    "request_item": [
        "number",
        "cat_item",
        "cat_item.name",
        "u_requested_for",
        "variables.cluster",
        "variables.requested_cpu",
        "variables.requested_ram",
        "variables.requested_block_storage",
        "variables.requested_object_storage",
        "state",
        "assignment_group",
        "opened_at",
        "u_project",
        "variables.u_project",
        "short_description",
        "stage",
        "assigned_to",
        "watch_list",
    ],
    "request_variables": [
        "sc_item_option_mtom",
        "sc_item_option.value",
        "sc_item_option.item_option_new",
        "sc_item_option.item_option_new.name",
        "sc_item_option.sys_updated_on",
        "request_item",
    ],
}


class TestEveryFieldTheOwnerNamedIsThere:
    @pytest.mark.parametrize(
        ("source", "name"), [(s, n) for s, ns in OWNER_LISTED.items() for n in ns]
    )
    def test_it_is_in_the_catalog(self, source: str, name: str) -> None:
        start = CATALOG.index(f"### `{source}`")
        end = CATALOG.find("\n### `", start + 5)
        section = CATALOG[start : end if end != -1 else len(CATALOG)]

        assert name in section, f"{source}: {name}"

    def test_the_two_bodies_are_not_fields_of_their_own(self) -> None:
        """ "What happened?" is `description` and the second text is `business_impact`: the owner
        named both (2026-10-22), so nothing is left unbound."""
        for key in ("body_what_happened", "body_how_can_we_help"):
            assert not any(line.startswith(f"| `{key}` |") for line in CATALOG.splitlines())
        row = next(
            line for line in CATALOG.splitlines() if line.startswith("| `business_impact` |")
        )
        assert "u_how_does_it_affect_your_business" in row

    def test_the_requester_is_the_requests_own_column_in_both_profiles(self) -> None:
        row = next(line for line in CATALOG.splitlines() if line.startswith("| `requester_name` |"))
        assert row.count("`u_requested_for.name`") >= 1
        assert "variables.requested_for" not in row
        assert "u_request_for" not in CATALOG.replace("u_requested_for", "")

    def test_the_removed_fields_are_listed_with_their_reason(self) -> None:
        assert "- `stage` — USER_CONFIRMED: not needed; not read and not shown" in CATALOG
        assert "- `assigned_to` — USER_CONFIRMED: not needed on requests" in CATALOG
