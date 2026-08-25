"""The index CLIs: confirmation gates, exit codes, and what they refuse.

None of these tests touch a database or an embedding backend. What they prove
is the part an operator meets first: that running a command by mistake does
nothing, and that a dry run cannot spend model time.
"""

from __future__ import annotations

from contextlib import contextmanager

import pytest

from app.jobs import build_search_index, reconcile_search_index, refresh_search_index

CLIS = (build_search_index, refresh_search_index, reconcile_search_index)


class TestConfirmationGate:
    @pytest.mark.parametrize("module", CLIS, ids=lambda m: m.__name__)
    def test_running_with_no_arguments_changes_nothing(
        self, module: object, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
    ) -> None:
        """A mistyped command must be inert, not destructive."""

        def explode(*_args: object, **_kwargs: object) -> None:
            raise AssertionError("an unconfirmed run must not build a backend")

        monkeypatch.setattr(module, "require_embedding_backend", explode)  # type: ignore[arg-type]
        monkeypatch.setattr(module, "get_session_factory", lambda: _no_session)  # type: ignore[arg-type]

        code = module.main([])  # type: ignore[attr-defined]

        assert code == module.EXIT_NOT_CONFIRMED  # type: ignore[attr-defined]
        assert "--confirm" in capsys.readouterr().out

    @pytest.mark.parametrize("module", CLIS, ids=lambda m: m.__name__)
    def test_every_cli_documents_its_exit_codes(self, module: object) -> None:
        assert "Exit codes" in (module.__doc__ or "")


class TestDryRunCostsNothing:
    def test_the_refresh_dry_run_never_embeds(self, monkeypatch: pytest.MonkeyPatch) -> None:
        """A question about outstanding work must not pay for the model."""
        from app.services.search.embedding import DeterministicFakeEmbeddingBackend

        backend = DeterministicFakeEmbeddingBackend()
        monkeypatch.setattr(refresh_search_index, "require_embedding_backend", lambda _s: backend)

        class Recorder:
            def __init__(self, *_args: object, **_kwargs: object) -> None:
                pass

            def refresh(self, *, dry_run: bool):  # type: ignore[no-untyped-def]
                assert dry_run is True
                from app.services.search.service import RefreshOutcome

                return RefreshOutcome(generation_id=1, dry_run=True, pending_work={})

        monkeypatch.setattr(refresh_search_index, "SearchIndexService", Recorder)
        monkeypatch.setattr(refresh_search_index, "get_session_factory", lambda: _no_session)

        assert refresh_search_index.main(["--dry-run"]) == refresh_search_index.EXIT_OK
        assert backend.calls == 0

    def test_a_dry_run_takes_no_lock(self, monkeypatch: pytest.MonkeyPatch) -> None:
        """Refusing a diagnostic while a run is in flight would remove it
        exactly when an operator most wants it."""

        def explode(*_args: object, **_kwargs: object) -> None:
            raise AssertionError("a dry run must not take the write lock")

        monkeypatch.setattr(refresh_search_index, "advisory_lock", explode)
        monkeypatch.setattr(
            refresh_search_index,
            "require_embedding_backend",
            lambda _s: _StubBackend(),
        )
        monkeypatch.setattr(refresh_search_index, "SearchIndexService", _StubService)
        monkeypatch.setattr(refresh_search_index, "get_session_factory", lambda: _no_session)

        assert refresh_search_index.main(["--dry-run"]) == refresh_search_index.EXIT_OK


class TestUnavailableBackend:
    @pytest.mark.parametrize(
        ("module", "expected"),
        [
            (refresh_search_index, "EXIT_UNAVAILABLE"),
            (reconcile_search_index, "EXIT_UNAVAILABLE"),
            (build_search_index, "EXIT_NO_BACKEND"),
        ],
        ids=lambda value: getattr(value, "__name__", str(value)),
    )
    def test_no_configured_backend_is_reported_not_crashed(
        self, module: object, expected: str, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        from app.services.search.exceptions import EmbeddingBackendError

        def refuse(_settings: object) -> None:
            raise EmbeddingBackendError("No embedding backend is configured.")

        monkeypatch.setattr(module, "require_embedding_backend", refuse)  # type: ignore[arg-type]
        assert module.main(["--dry-run"]) == getattr(module, expected)  # type: ignore[attr-defined]


class TestActivationOutcomeReachesTheExitCode:
    def _run_build(self, monkeypatch: pytest.MonkeyPatch, outcome, argv: list[str]) -> int:  # type: ignore[no-untyped-def]
        from contextlib import contextmanager

        monkeypatch.setattr(
            build_search_index, "require_embedding_backend", lambda _s: _StubBackend()
        )
        monkeypatch.setattr(build_search_index, "get_engine", lambda: None)
        monkeypatch.setattr(build_search_index, "get_session_factory", lambda: _no_session)

        @contextmanager
        def held(*_args: object, **_kwargs: object):  # type: ignore[no-untyped-def]
            yield True

        monkeypatch.setattr(build_search_index, "advisory_lock", held)

        class Builder:
            def __init__(self, *_args: object, **_kwargs: object) -> None:
                pass

            def build(self, *, activate: bool = True):  # type: ignore[no-untyped-def]
                return outcome

        monkeypatch.setattr(build_search_index, "GenerationBuilder", Builder)
        return build_search_index.main(argv)

    def test_a_build_that_could_not_activate_does_not_report_success(
        self, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
    ) -> None:
        """Exit 0 would tell a deploy script the cutover happened.

        The generation is complete and perfectly good - it simply is not the
        one answering queries, which is the single outcome an operator most
        needs to hear about.
        """
        from app.services.search.generations import BuildOutcome

        outcome = BuildOutcome(
            generation_id=7,
            status="complete",
            activated=False,
            failure_reason="activation_lost_race",
        )

        code = self._run_build(monkeypatch, outcome, ["--confirm"])

        assert code == build_search_index.EXIT_LOCKED
        assert "NOT active" in capsys.readouterr().out

    def test_no_activate_still_exits_zero(self, monkeypatch: pytest.MonkeyPatch) -> None:
        """Not activating is the whole point of the flag, not a failure."""
        from app.services.search.generations import BuildOutcome

        outcome = BuildOutcome(generation_id=7, status="complete", activated=False)

        code = self._run_build(monkeypatch, outcome, ["--confirm", "--no-activate"])

        assert code == build_search_index.EXIT_OK

    def test_a_successful_activation_exits_zero(self, monkeypatch: pytest.MonkeyPatch) -> None:
        from app.services.search.generations import BuildOutcome

        outcome = BuildOutcome(generation_id=7, status="active", activated=True)

        assert self._run_build(monkeypatch, outcome, ["--confirm"]) == build_search_index.EXIT_OK


class TestRollbackRefusesAcrossSpaces:
    def test_the_help_text_states_the_compatibility_rule(self) -> None:
        """Rolling back into another model's vectors is the worst failure.

        The numbers still rank, so nothing looks broken - it is just wrong.
        """
        parser = build_search_index.build_parser()
        rollback = next(a for a in parser._actions if a.dest == "rollback")
        assert "compatible" in (rollback.help or "")


class TestPartialFailureIsNotSuccess:
    """A CLI that ran and left records unindexed must not exit zero.

    The distinction these tests draw is between two very different things that
    both used to be reported as success: a pass that finished its work, and a
    pass that persisted what it could and left the rest failed. Under a
    scheduler the exit code is often the only signal anyone looks at, so
    collapsing them means an index quietly falling behind looks exactly like
    one that is up to date.

    What must *not* change is what is committed. The successful records keep
    their vectors, the failed ones keep their retryable state, and the
    ServiceNow mirror was never in question - it committed long before any of
    this ran. Only the exit code moves.
    """

    @staticmethod
    def _service(monkeypatch: pytest.MonkeyPatch, module: object, **counters: int) -> None:
        from app.services.search.indexing import IndexCounters
        from app.services.search.service import RefreshOutcome

        method = "refresh" if module is refresh_search_index else "reconcile"

        class Service:
            def __init__(self, *_args: object, **_kwargs: object) -> None:
                pass

            def _run(self, *, dry_run: bool):  # type: ignore[no-untyped-def]
                return RefreshOutcome(
                    generation_id=7,
                    dry_run=dry_run,
                    counters=IndexCounters(**counters),
                )

        setattr(Service, method, Service._run)
        monkeypatch.setattr(module, "SearchIndexService", Service)  # type: ignore[arg-type]
        monkeypatch.setattr(module, "require_embedding_backend", lambda _s: _StubBackend())  # type: ignore[arg-type]
        monkeypatch.setattr(module, "get_session_factory", lambda: _no_session)  # type: ignore[arg-type]
        monkeypatch.setattr(module, "get_engine", lambda: None)  # type: ignore[arg-type]
        monkeypatch.setattr(module, "advisory_lock", _granted_lock)  # type: ignore[arg-type]

    @pytest.mark.parametrize(
        "module", (refresh_search_index, reconcile_search_index), ids=lambda m: m.__name__
    )
    def test_nothing_failed_exits_zero(
        self, module: object, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        self._service(monkeypatch, module, indexed=3, failed=0)
        assert module.main(["--confirm"]) == module.EXIT_OK  # type: ignore[attr-defined]

    @pytest.mark.parametrize(
        "module", (refresh_search_index, reconcile_search_index), ids=lambda m: m.__name__
    )
    def test_one_failure_exits_nonzero(
        self, module: object, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        self._service(monkeypatch, module, indexed=3, failed=1)
        code = module.main(["--confirm"])  # type: ignore[attr-defined]
        assert code == module.EXIT_PARTIAL  # type: ignore[attr-defined]
        assert code != 0

    @pytest.mark.parametrize(
        "module", (refresh_search_index, reconcile_search_index), ids=lambda m: m.__name__
    )
    def test_a_mixed_pass_still_reports_what_it_persisted(
        self, module: object, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
    ) -> None:
        """Nonzero, and the successful work is still described.

        An exit code that says "partial" without saying what succeeded would
        push an operator towards re-running from scratch.
        """
        self._service(monkeypatch, module, indexed=5, replaced=2, failed=3)
        assert module.main(["--confirm"]) == module.EXIT_PARTIAL  # type: ignore[attr-defined]
        out = capsys.readouterr().out
        assert "indexed" in out
        assert "3 record(s) could not be" in out

    @pytest.mark.parametrize(
        "module", (refresh_search_index, reconcile_search_index), ids=lambda m: m.__name__
    )
    def test_a_dry_run_reporting_outstanding_work_is_still_a_success(
        self, module: object, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """It was asked what is owed, and owed work is the answer.

        Failing here would make "is the index behind?" un-askable without the
        question itself looking like a fault.
        """
        self._service(monkeypatch, module, failed=0)
        assert module.main(["--dry-run"]) == module.EXIT_OK  # type: ignore[attr-defined]

    @pytest.mark.parametrize(
        "module", (refresh_search_index, reconcile_search_index), ids=lambda m: m.__name__
    )
    def test_the_partial_code_is_distinct_from_outright_failure(self, module: object) -> None:
        """Different causes, different codes.

        EXIT_FAILED means the pass did not run. EXIT_PARTIAL means it ran and
        committed. A runbook that cannot tell those apart cannot say whether
        re-running is safe.
        """
        assert module.EXIT_PARTIAL != module.EXIT_FAILED  # type: ignore[attr-defined]
        assert module.EXIT_PARTIAL != module.EXIT_OK  # type: ignore[attr-defined]
        assert "5" in (module.__doc__ or "")


@contextmanager
def _granted_lock(*_args: object, **_kwargs: object):  # type: ignore[no-untyped-def]
    yield True


class _StubBackend:
    backend_type = "stub"
    model_id = "stub"
    model_version = None
    dimension = 4

    def embed(self, texts: object):  # type: ignore[no-untyped-def]
        raise AssertionError("a dry run must not embed")


class _StubService:
    def __init__(self, *_args: object, **_kwargs: object) -> None:
        pass

    def refresh(self, *, dry_run: bool):  # type: ignore[no-untyped-def]
        from app.services.search.service import RefreshOutcome

        return RefreshOutcome(generation_id=1, dry_run=dry_run)


def _no_session():  # type: ignore[no-untyped-def]
    raise AssertionError("this path must not open a database session")
