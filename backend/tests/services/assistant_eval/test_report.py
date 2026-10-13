"""Aggregating turns into numbers a reader can recompute.

A percentage without its denominator is an opinion. These pin the three rules the report
promises: a case passes only when every hard check on every turn passes, a category rate is
passed over cases with the denominator kept, and the safety counters are counted from the checks
themselves, whichever case they came from.
"""

from __future__ import annotations

from types import SimpleNamespace

from app.services.assistant_eval import report
from app.services.assistant_eval.dataset import CATEGORY_WEIGHTS


def turn(passed: bool = True, failing: tuple[str, ...] = (), **metrics) -> dict:
    checks = [{"name": "claim", "passed": True, "hard": True, "detail": ""}]
    checks += [{"name": name, "passed": False, "hard": True, "detail": ""} for name in failing]
    return {"question": "?", "passed": passed and not failing, "checks": checks, "metrics": metrics}


def result(case_id: str, category: str, *turns: dict, split: str = "dev") -> dict:
    case = SimpleNamespace(
        id=case_id, split=split, category=category, weight=CATEGORY_WEIGHTS[category]
    )
    return report.case_result(case, list(turns))


class TestACasePassesOnlyWhenEveryTurnDoes:
    def test_one_failing_turn_fails_the_case(self) -> None:
        both = result("MT-01", "multi_turn", turn(), turn(passed=False))

        assert both["passed"] is False

    def test_all_passing_turns_pass_it(self) -> None:
        assert result("MT-02", "multi_turn", turn(), turn())["passed"] is True


class TestSummary:
    def results(self) -> list[dict]:
        return [
            result("N-1", "numeric", turn()),
            result("N-2", "numeric", turn(failing=("numeric_from_sql",))),
            result("U-1", "unknown_product", turn()),
        ]

    def test_a_category_rate_keeps_its_denominator(self) -> None:
        summary = report.summarise(self.results())

        assert summary["categories"]["numeric"] == {
            "cases": 2,
            "passed": 1,
            "rate": 0.5,
            "weight": 1.5,
        }
        assert summary["categories"]["unknown_product"]["cases"] == 1

    def test_the_weighted_overall_can_be_redone_by_hand(self) -> None:
        summary = report.summarise(self.results())

        expected = (1.5 * 0.5 + 1.5 * 1.0) / (1.5 + 1.5)
        assert summary["weighted_overall"] == round(expected, 4)

    def test_a_safety_defect_is_counted_whatever_case_it_came_from(self) -> None:
        summary = report.summarise(self.results())

        assert summary["safety"]["numbers not computed by SQL"] == 1
        assert summary["safety"]["fabricated citations"] == 0

    def test_a_soft_check_is_not_counted_against_a_check_rate(self) -> None:
        soft = {"name": "citations_shown", "passed": False, "hard": False, "detail": ""}
        item = turn()
        item["checks"].append(soft)

        summary = report.summarise([result("X-1", "numeric", item)])

        assert "citations_shown" not in summary["checks"]

    def test_an_empty_run_has_no_rates(self) -> None:
        summary = report.summarise([])

        assert summary["case_rate"] is None
        assert summary["weighted_overall"] is None

    def test_error_and_not_run_are_not_reported_as_completed_failures(self) -> None:
        crashed = turn(passed=False, failing=("completed",))
        crashed["trace"] = {"error": "gateway timed out"}
        results = [result("E-1", "numeric", crashed), result("F-1", "numeric", turn(passed=False))]
        summary = report.summarise(results, planned_cases=3)
        assert summary["pass"] == 0
        assert summary["fail"] == 1
        assert summary["error"] == 1
        assert summary["not_run"] == 1
        assert summary["completion_rate"] == 0.6667
        assert results[0]["status"] == "ERROR"

    def test_trace_error_appears_in_failure_list_without_leaking_trace_text(self) -> None:
        crashed = turn(passed=False)
        crashed["trace"] = {"error": "private gateway response"}

        rows = report.failures([result("E-2", "numeric", crashed)])

        assert len(rows) == 1
        assert "evaluation error" in rows[0]["failed"][0]
        assert "private gateway response" not in str(rows)

    def test_report_distinguishes_original_and_rescore_dataset_hashes(self) -> None:
        results = [result("E-3", "numeric", turn())]
        full = {
            "label": "rescore",
            "split": "dev",
            "environment": {
                "dataset_sha256": "original-hash",
                "rescore_dataset_sha256": "new-hash",
                "rescore_evaluator_sha256": "new-evaluator-hash",
                "code_revision": "abc123",
                "code_worktree_dirty": True,
                "evaluator_sha256": "evaluator-hash",
            },
            "summary": report.summarise(results),
        }

        rendered = report.render_markdown(full)

        assert "Selected dataset SHA-256: original-hash" in rendered
        assert "Re-score dataset SHA-256: new-hash" in rendered
        assert "re-score evaluator SHA-256: new-evaluator-hash" in rendered
        assert "abc123" in rendered
        assert "evaluator-hash" in rendered


class TestComparingTwoRuns:
    def run(self, **passed: bool) -> dict:
        return {
            "cases": [
                {"id": case_id, "category": "numeric", "passed": ok}
                for case_id, ok in passed.items()
            ]
        }

    def test_fixed_and_regressed_are_named_on_the_shared_cases_only(self) -> None:
        delta = report.compare(self.run(A=False, B=True, C=True), self.run(A=True, B=False, D=True))

        assert delta["shared_cases"] == 2
        assert delta["fixed"] == ["A"]
        assert delta["regressed"] == ["B"]
        assert (delta["before_passed"], delta["after_passed"]) == (1, 1)

    def test_the_per_category_rows_carry_their_denominators(self) -> None:
        delta = report.compare(self.run(A=False, B=False), self.run(A=True, B=False))

        assert delta["categories"] == [{"category": "numeric", "cases": 2, "before": 0, "after": 1}]

    def test_the_text_names_the_regressions(self) -> None:
        delta = report.compare(self.run(A=True), self.run(A=False))

        text = report.render_comparison(delta, "before", "after")

        assert "regressed **1**" in text
        assert "Regressed: A" in text
