"""The documents an operator reads must not teach a contract that was retired.

A stale runbook is not a cosmetic problem. Every name guarded here once *was*
the contract, so a stale mention reads exactly like a current instruction - and
the operator following it gets an empty result, a column that does not exist,
or a team label sitting over the wrong data, with nothing anywhere saying the
document was the thing that was wrong.

Three rules, and the last two are what keep this test worth having:

**Only the operator-facing documents are scanned for retired names.** `README`
and `docs/operations/` are instructions; `docs/DATABASE_MODEL.md` describes the
schema that exists.

**`docs/PROJECT_SPEC.md`, `docs/PHASES.md` and `docs/phases/**` are not.** They
are layered by design - an original specification or phase record, followed by
named amendments that supersede parts of it - and the project's own rule is
that a completed phase is amended, never rewritten. Forbidding the old names
there would force exactly the rewrite that rule exists to prevent, and would
destroy the trail explaining why the schema looks the way it does. What those
documents get instead is a **positive** check: the amendment that supersedes
the Change contract must actually be present and must say the right thing.

**A retired name is allowed where the surrounding text retires it.** These
documents are *supposed* to name the old contract - a rename table, "not
mirrored at all", "those columns do not exist" - because an operator arriving
with the old vocabulary has to be able to find it. What is forbidden is a bare
use, which is indistinguishable from a current instruction.
"""

from __future__ import annotations

import re
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[3]

#: Documents that tell an operator what to do, or describe the live schema.
#:
#: `docs/DATA_DICTIONARY.md` is absent because it is generated from the models
#: and so cannot drift from them; a stale entry there would be a bug in the
#: generator, which its own regeneration catches.
OPERATOR_DOCS: tuple[str, ...] = (
    "README.md",
    "docs/DATABASE_MODEL.md",
    "docs/operations/ACTIVITY_RECORD_SYNC.md",
    "docs/operations/CHANGE_TIMING_METRICS.md",
    "docs/operations/CHANGE_TYPE_CLASSIFICATION.md",
    "docs/operations/SERVICENOW_INCREMENTAL_SYNC.md",
    "docs/operations/SERVICENOW_INITIAL_IMPORT.md",
    "docs/operations/SEARCH_INDEX.md",
    "docs/operations/DEVELOPMENT_PROCESSES.md",
    "docs/operations/AI_ASSISTANT.md",
    "docs/operations/OFFLINE_KNOWLEDGE.md",
    "docs/operations/AI_EVALUATION.md",
)

#: Retired Change identifier -> the name that replaced it.
#:
#: A mention is accepted when the surrounding text also names the replacement:
#: that is a rename table row or a sentence explaining the change, and both
#: help an operator holding the old vocabulary.
RETIRED_NAMES: dict[str, str] = {
    "date_start_actual_db": "db_actual_start_date",
    "date_end_actual_db": "db_actual_end_date",
    "duration_actual_db": "db_actual_duration",
    "duration_delay_db": "db_delay_duration",
    "unused_percent_actual_db": "db_actual_unused_percents",
    "exceeded_percent_actual_db": "db_actual_percents_exceeded",
    "change_type_db": "db_change_type",
}

#: Source fields the Change mirror no longer carries. Nothing replaced them, so
#: only an explicit retirement marker excuses a mention.
UNMIRRORED_FIELDS: tuple[str, ...] = (
    "calendar_duration",
    "work_start",
    "work_end",
    "implementation_plan",
)

#: Phrases that mark a mention as historical rather than instructional.
#:
#: Deliberately literal. A cleverer rule - proximity scoring, sentence parsing
#: - would pass things it should not, and this test is only worth keeping if a
#: green run means something.
RETIREMENT_MARKERS: tuple[str, ...] = (
    "not mirrored",
    "no longer mirrored",
    "do not exist",
    "does not exist",
    "retired",
    "superseded",
    "Superseded",
    "pre-amendment",
    "pre-ChangeForge",
    "Phase 06",
    "used to say",
    "was removed",
    "removed with it",
    "existed under",
    "0006_calendar_duration_interval",
    "amendment",
    "Amended",
    "ChangeForge",
)


def read(rel: str) -> str:
    path = REPO_ROOT / rel
    assert path.exists(), f"{rel} is listed as a current document but does not exist"
    return path.read_text(encoding="utf-8")


def flatten(text: str) -> str:
    """One space between every word, so a wrapped phrase is still one phrase.

    Blockquote markers go too. A superseding note is written as a blockquote,
    and its `>` prefixes land mid-sentence once the wrapping is removed.
    """
    return re.sub(r"\s+", " ", re.sub(r"(?m)^\s*>\s?", "", text))


def blocks(text: str) -> list[tuple[int, str]]:
    """The document as paragraphs: runs of consecutive non-blank lines.

    Markdown wraps, so a retirement statement is routinely spread over three
    lines and a table's rows sit under the sentence introducing them. Judging a
    mention by its own line alone reported every one of those as a bare use.
    """
    found: list[tuple[int, str]] = []
    current: list[str] = []
    start = 1
    for number, line in enumerate(text.splitlines(), start=1):
        if line.strip():
            if not current:
                start = number
            current.append(line)
            continue
        if current:
            found.append((start, "\n".join(current)))
            current = []
    if current:
        found.append((start, "\n".join(current)))
    return found


def bare_uses(text: str, needle: str, replacement: str | None) -> list[tuple[int, str]]:
    """Paragraphs using ``needle`` with nothing nearby retiring it.

    "Nearby" is the paragraph plus the one before it: a table's introduction is
    where its rows are explained, and separating the two would fail documents
    that are correct.
    """
    pattern = re.compile(rf"\b{re.escape(needle)}\b")
    paragraphs = blocks(text)
    found: list[tuple[int, str]] = []
    for index, (number, block) in enumerate(paragraphs):
        if not pattern.search(block):
            continue
        context = flatten(block)
        if index:
            context = flatten(paragraphs[index - 1][1]) + " " + context
        if replacement and replacement in context:
            continue
        if any(marker in context for marker in RETIREMENT_MARKERS):
            continue
        found.append((number, flatten(block)[:160]))
    return found


class TestRetiredNamesAreNotTaughtAsCurrent:
    @pytest.mark.parametrize("doc", OPERATOR_DOCS)
    def test_no_retired_derived_column_is_used_bare(self, doc: str) -> None:
        text = read(doc)
        problems = [
            f"{doc}:{number} uses `{old}` (now `{new}`): {line}"
            for old, new in RETIRED_NAMES.items()
            for number, line in bare_uses(text, old, new)
        ]
        assert not problems, "\n".join(problems)

    @pytest.mark.parametrize("doc", OPERATOR_DOCS)
    def test_no_unmirrored_source_field_is_used_bare(self, doc: str) -> None:
        text = read(doc)
        problems = [
            f"{doc}:{number} uses `{field}`, which Change no longer has: {line}"
            for field in UNMIRRORED_FIELDS
            for number, line in bare_uses(text, field, None)
        ]
        assert not problems, "\n".join(problems)

    def test_the_rebuild_command_is_not_offered(self) -> None:
        """The job was deleted. A runbook still listing it hands over a dead command."""
        for doc in OPERATOR_DOCS:
            for number, line in bare_uses(read(doc), "rebuild_change_timing_metrics", None):
                raise AssertionError(f"{doc}:{number} still offers the removed job: {line}")


class TestTheLayeredDocumentsCarryTheirAmendment:
    """The spec and the phase plan are amended, not rewritten - so check the amendment.

    Scanning these for old names would demand the rewrite the project's own
    convention forbids. What must be true is that the superseding statement is
    present and correct, so a reader of the original text is sent to it.
    """

    def test_the_spec_states_the_current_planned_duration_authority(self) -> None:
        text = flatten(read("docs/PROJECT_SPEC.md"))
        assert "`u_duration` is the verified planned-duration authority" in text
        assert "`end_date - start_date` is not the Change planned-duration authority" in text

    def test_the_spec_carries_the_rename_table(self) -> None:
        text = flatten(read("docs/PROJECT_SPEC.md"))
        for old, new in RETIRED_NAMES.items():
            assert f"`{old}` | `{new}`" in text, f"the rename table is missing {old}"

    def test_the_spec_marks_the_original_field_list_as_gone(self) -> None:
        text = flatten(read("docs/PROJECT_SPEC.md"))
        assert "none of these columns exists" in text.lower()

    def test_the_phase_plan_records_the_source_realignment(self) -> None:
        text = flatten(read("docs/PHASES.md"))
        assert "the Change source is `u_state` and `u_type`" in text


class TestTheClassifierContract:
    """The narrowest contract in the system, and the easiest to widen by prose."""

    def setup_method(self) -> None:
        self.raw = read("docs/operations/CHANGE_TYPE_CLASSIFICATION.md")
        self.text = flatten(self.raw)

    def test_it_names_both_inputs_and_only_those(self) -> None:
        assert "`short_description` and `description`" in self.text
        # The sentence that makes it a contract rather than a list.
        assert "nothing else" in self.text

    def test_it_returns_the_seven_hebrew_categories(self) -> None:
        for label in (
            "תחזוקה",
            "שדרוג",
            "גיבוי ושחזור",
            "מיגרציה",
            "גריטה",
            "חידוש תעודות",
            "טיפול בתקלה",
        ):
            assert label in self.text, f"the taxonomy is missing {label}"

    def test_it_does_not_offer_the_retired_ascii_keys(self) -> None:
        """`maintenance`, `upgrade`, … were the stored keys before ChangeForge.

        A document still presenting them as "the stored key" would have an
        operator querying for a value no row holds.
        """
        for key in ("maintenance", "upgrade", "backup_restore"):
            for number, line in bare_uses(self.raw, key, None):
                raise AssertionError(
                    f"CHANGE_TYPE_CLASSIFICATION.md:{number} offers the retired "
                    f"stored key `{key}`: {line}"
                )

    @pytest.mark.parametrize(
        "field", ["assignment_group", "u_type", "implementation_plan", "business_service"]
    )
    def test_no_field_is_documented_as_evidence(self, field: str) -> None:
        """Each of these is named in the runbook, and each is named as excluded.

        The test is not that the word is absent - the runbook has to say why
        they are excluded - but that no sentence presents one as something the
        model reads.
        """
        for phrase in (
            f"{field} is evidence",
            f"{field} as evidence",
            f"{field} is offered",
            f"including {field}",
        ):
            assert phrase not in self.text


class TestTheTeamAuthority:
    """Change groups on `assignment_group` as stored. There is no `teams` lookup."""

    #: The mirrors that still store reference identities, and so still resolve.
    STILL_RESOLVING = ("identity-storing", "Incident", "Problem", "Request")

    @pytest.mark.parametrize("doc", ["README.md", "docs/operations/CHANGE_TYPE_CLASSIFICATION.md"])
    def test_no_operator_document_routes_change_through_the_teams_table(self, doc: str) -> None:
        for number, block in blocks(read(doc)):
            if "servicenow_group_sys_id" not in block:
                continue
            line = flatten(block)
            denied = any(
                phrase in line
                for phrase in ("not part of", "no lookup", "nothing to resolve", "never")
            )
            scoped = any(phrase in line for phrase in self.STILL_RESOLVING)
            assert denied or scoped, (
                f"{doc}:{number} still routes Change through the teams table: {line[:200]}"
            )

    def test_the_spec_scopes_the_resolver_away_from_change(self) -> None:
        text = flatten(read("docs/PROJECT_SPEC.md"))
        assert "no lookup through `teams.servicenow_group_sys_id` happens for Change" in text
        assert "display value" in text


class TestTheCadenceIsDescribedHonestly:
    """The scheduler's real behaviour, in the documents that describe it."""

    CADENCE_DOCS = (
        "docs/operations/DEVELOPMENT_PROCESSES.md",
        "docs/operations/SERVICENOW_INCREMENTAL_SYNC.md",
    )

    @pytest.mark.parametrize("doc", CADENCE_DOCS)
    def test_the_interval_is_ten_minutes(self, doc: str) -> None:
        text = flatten(read(doc))
        assert "10 minutes" in text or "10-minute" in text
        assert "30 minutes" not in text
        assert "20 minutes" not in text

    @pytest.mark.parametrize("doc", CADENCE_DOCS)
    def test_no_document_claims_a_completion_relative_schedule(self, doc: str) -> None:
        """`IntervalTrigger` fire times follow the schedule, not the last run.

        This is the specific false claim that stood in the runbook. It reads as
        a safety property - "a slow cycle just delays the next one" - so an
        operator sizing a cycle against the interval would draw exactly the
        wrong conclusion from it.
        """
        text = flatten(read(doc)).lower()
        for claim in (
            "from the end of the previous cycle",
            "from the end of the last run",
            "after the previous run completes",
            "measured from completion",
            "measured from when the previous cycle finished",
        ):
            assert claim not in text, f"{doc} claims a completion-relative schedule: {claim}"

    def test_the_scheduler_is_its_own_process_with_the_stated_overlap(self) -> None:
        text = flatten(read("docs/operations/DEVELOPMENT_PROCESSES.md"))
        assert "300" in text, "the watermark overlap is not stated"
        assert "does not run the ServiceNow scheduler" in text
        for trigger in ("`startup`", "`interval`", "`manual`"):
            assert trigger in text, f"the trigger vocabulary is missing {trigger}"
