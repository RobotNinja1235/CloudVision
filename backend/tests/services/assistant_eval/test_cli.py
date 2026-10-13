"""The evaluation command's status must agree with the report it prints."""

from app.jobs.ai_evaluate import EXIT_FAILED, EXIT_OK, _report_exit_code


def test_all_cases_passing_returns_success() -> None:
    assert _report_exit_code({"summary": {"passed": 3, "cases": 3}}) == EXIT_OK


def test_completed_run_with_a_failed_case_returns_failure() -> None:
    assert _report_exit_code({"summary": {"passed": 2, "cases": 3}}) == EXIT_FAILED
