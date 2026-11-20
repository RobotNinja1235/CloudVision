"""``refresh_record_facts --drain``: the first fill of the problems' nature in one command.

No database, no model, no ServiceNow. A fake job answers pass after pass the way the real step
does - ``written`` is how many problems the pass asked about, ``outcomes`` what came of them - so
what is under test is the loop: when it goes on, when it stops, and what the exit code says.
"""

from __future__ import annotations

import contextlib
import json
from typing import Any

import pytest

from app.jobs import refresh_record_facts as cli
from app.jobs.domains.base import STATUS_FAILED, STATUS_OK, JobOutcome
from app.jobs.domains.record_facts_job import RecordFactsDomainJob
from app.services.record_facts.results import StepResult


def pass_of(asked: int, **outcomes: int) -> JobOutcome:
    """One run of the job whose problem-nature step asked about ``asked`` problems."""
    step = {
        "step": "problem_nature",
        "status": "ok",
        "considered": asked,
        "written": asked,
        "outcomes": outcomes,
    }
    return JobOutcome(domain="record_facts", status=STATUS_OK, detail={"steps": [step]})


class FakeJob:
    """Runs through ``passes`` and then keeps answering the last one."""

    enabled = True

    def __init__(self, *passes: JobOutcome) -> None:
        self._passes = list(passes)
        self.runs = 0

    def restricted_to(self, _names: Any) -> FakeJob:
        return self

    def run_once(self, *, trigger: str) -> JobOutcome:
        assert trigger == "manual"
        index = min(self.runs, len(self._passes) - 1)
        self.runs += 1
        return self._passes[index]


class TestTheLoop:
    def test_it_asks_again_until_a_pass_has_nothing_left_to_ask(self) -> None:
        job = FakeJob(
            pass_of(200, accepted=190, low_confidence=10),
            pass_of(200, accepted=180, insufficient_evidence=15, empty_input=5),
            pass_of(37, accepted=37),
            pass_of(0),
        )

        _outcome, summary = cli.drain(job)  # type: ignore[arg-type]

        assert job.runs == 4
        assert summary == {
            "passes": 4,
            "asked": 437,
            "outcomes": {
                "accepted": 407,
                "empty_input": 5,
                "insufficient_evidence": 15,
                "low_confidence": 10,
            },
            "stopped": cli.DRAINED,
        }

    def test_a_settled_table_costs_one_pass(self) -> None:
        job = FakeJob(pass_of(0))

        _outcome, summary = cli.drain(job)  # type: ignore[arg-type]

        assert job.runs == 1
        assert summary["passes"] == 1
        assert summary["stopped"] == cli.DRAINED

    def test_it_returns_the_last_pass_so_the_caller_prints_how_it_ended(self) -> None:
        last = pass_of(0)
        job = FakeJob(pass_of(200, accepted=200), last)

        outcome, _summary = cli.drain(job)  # type: ignore[arg-type]

        assert outcome is last

    def test_a_pass_in_which_the_model_could_not_be_reached_ends_it(self) -> None:
        job = FakeJob(pass_of(200, model_unavailable=200), pass_of(200, accepted=200))

        _outcome, summary = cli.drain(job)  # type: ignore[arg-type]

        assert job.runs == 1
        assert summary["stopped"] == cli.STOPPED_SILENT_MODEL

    def test_a_pass_of_answers_that_are_not_answers_ends_it_too(self) -> None:
        job = FakeJob(pass_of(200, invalid_response=190, model_unavailable=10))

        _outcome, summary = cli.drain(job)  # type: ignore[arg-type]

        assert job.runs == 1
        assert summary["stopped"] == cli.STOPPED_SILENT_MODEL

    def test_one_answer_among_failures_is_enough_to_go_on(self) -> None:
        job = FakeJob(pass_of(200, accepted=1, model_unavailable=199), pass_of(0))

        _outcome, summary = cli.drain(job)  # type: ignore[arg-type]

        assert job.runs == 2
        assert summary["stopped"] == cli.DRAINED

    def test_a_failed_step_ends_it(self) -> None:
        failed = JobOutcome(
            domain="record_facts",
            status=STATUS_FAILED,
            detail={"steps": [StepResult(step="problem_nature", status="failed").as_dict()]},
        )
        job = FakeJob(failed, pass_of(200, accepted=200))

        _outcome, summary = cli.drain(job)  # type: ignore[arg-type]

        assert job.runs == 1
        assert summary["stopped"] == cli.STOPPED_STEP_FAILED

    def test_it_cannot_go_on_for_ever(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setattr(cli, "MAX_DRAIN_PASSES", 3)
        job = FakeJob(pass_of(200, accepted=200))  # a step that is always owed something

        _outcome, summary = cli.drain(job)  # type: ignore[arg-type]

        assert job.runs == 3
        assert summary["stopped"] == cli.STOPPED_PASS_LIMIT
        assert summary["asked"] == 600


class TestTheCommand:
    @pytest.fixture
    def wired(self, monkeypatch: pytest.MonkeyPatch) -> dict[str, Any]:
        """The command with its settings, logging and ServiceNow context stubbed out."""
        holder: dict[str, Any] = {"job": FakeJob(pass_of(0))}
        monkeypatch.setattr(cli, "get_settings", lambda: object())
        monkeypatch.setattr(cli, "configure_logging", lambda _settings: None)
        monkeypatch.setattr(cli, "build_record_facts_job", lambda _stack, _settings: holder["job"])
        monkeypatch.setattr(cli, "manual_context", lambda *_a, **_k: contextlib.nullcontext())
        # The command checks the job is the real class; the fake stands in for it.
        monkeypatch.setattr(cli, "RecordFactsDomainJob", FakeJob)
        return holder

    def test_drain_needs_the_nature_step_and_only_it(self, capsys: Any) -> None:
        for argv in (["--drain"], ["--drain", "--only", "feeds"]):
            with pytest.raises(SystemExit) as raised:
                cli.main(argv)
            assert raised.value.code == 2
        assert "--drain works only with --only problem_nature" in capsys.readouterr().err

    def test_a_finished_fill_exits_zero_and_prints_how_it_went(
        self, wired: dict[str, Any], capsys: Any
    ) -> None:
        wired["job"] = FakeJob(pass_of(200, accepted=200), pass_of(0))

        code = cli.main(["--only", "problem_nature", "--drain"])

        assert code == cli.EXIT_OK
        printed = json.loads(capsys.readouterr().out)
        assert printed["drain"]["passes"] == 2
        assert printed["drain"]["asked"] == 200
        assert printed["drain"]["stopped"] == cli.DRAINED

    def test_a_silent_model_exits_one_and_says_what_to_do(
        self, wired: dict[str, Any], capsys: Any
    ) -> None:
        wired["job"] = FakeJob(pass_of(200, model_unavailable=200))

        code = cli.main(["--only", "problem_nature", "--drain"])

        assert code == cli.EXIT_STEP_FAILED
        captured = capsys.readouterr()
        assert json.loads(captured.out)["drain"]["stopped"] == cli.STOPPED_SILENT_MODEL
        assert "thirty minutes" in captured.err

    def test_without_drain_it_is_one_pass_as_before(
        self, wired: dict[str, Any], capsys: Any
    ) -> None:
        wired["job"] = FakeJob(pass_of(200, accepted=200))

        code = cli.main(["--only", "problem_nature"])

        assert code == cli.EXIT_OK
        assert wired["job"].runs == 1
        assert "drain" not in json.loads(capsys.readouterr().out)


class TestAStepThatIsNotConfigured:
    def test_naming_it_when_it_cannot_run_is_an_exit_of_its_own(
        self, monkeypatch: pytest.MonkeyPatch, capsys: Any
    ) -> None:
        """A job that holds only the ServiceNow steps has nothing for ``--only problem_nature``.

        Reporting that as a clean run with no steps in it is how a missing classifier endpoint
        looks like a fill that finished.
        """
        job = RecordFactsDomainJob([("sla_matches", lambda: StepResult(step="sla_matches"))])
        monkeypatch.setattr(cli, "get_settings", lambda: object())
        monkeypatch.setattr(cli, "configure_logging", lambda _settings: None)
        monkeypatch.setattr(cli, "build_record_facts_job", lambda _stack, _settings: job)

        code = cli.main(["--only", "problem_nature"])

        assert code == cli.EXIT_NOTHING_TO_RUN
        assert "problem_nature is not configured here" in capsys.readouterr().err
