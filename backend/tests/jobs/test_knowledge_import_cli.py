"""The knowledge-import CLI: what it refuses, what it writes, and what it prints.

No database and no embedding backend here. What these prove is the part an
operator meets first - that a mistyped command is inert, that a bad pack never
reaches a transaction, that a dry run cannot write, and that the output is safe
to paste into a ticket.

The no-network assertion is the one worth stating plainly. Packs exist because
production runs disconnected; a job that quietly reached for the network would
work perfectly on the machine that prepared the pack and fail in the only
environment that matters. So the test severs sockets and runs the command.
"""

from __future__ import annotations

import json
import socket
from pathlib import Path

import pytest

from app.jobs import knowledge_import
from app.services.knowledge.importer import ImportOutcome


def build_pack(directory: Path, *, version: str = "1") -> Path:
    directory.mkdir(parents=True, exist_ok=True)
    (directory / "pg.md").write_text("# PostgreSQL\n\nA relational database.\n", encoding="utf-8")
    (directory / "manifest.json").write_text(
        json.dumps(
            {
                "pack_id": "cloud-technologies",
                "pack_version": version,
                "prepared_at": "2026-09-09",
                "documents": [
                    {
                        "key": "postgresql/overview",
                        "path": "pg.md",
                        "title": "PostgreSQL",
                        "license": "CC0-1.0",
                    }
                ],
            }
        ),
        encoding="utf-8",
    )
    return directory


class FakeSession:
    """Records the transaction boundary and nothing else."""

    def __init__(self, journal: list[str]) -> None:
        self.journal = journal

    def __enter__(self) -> FakeSession:
        return self

    def __exit__(self, *_exc: object) -> bool:
        return False

    def commit(self) -> None:
        self.journal.append("commit")

    def rollback(self) -> None:
        self.journal.append("rollback")


def fake_factory(journal: list[str]):
    def factory() -> FakeSession:
        return FakeSession(journal)

    return factory


def outcome(**overrides: object) -> ImportOutcome:
    values: dict = {
        "pack_id": "cloud-technologies",
        "pack_version": "1",
        "manifest_hash": "a" * 64,
        "import_id": 7,
        "seen": 1,
        "added": 1,
    }
    values.update(overrides)
    return ImportOutcome(**values)  # type: ignore[arg-type]


def explode(*_args: object, **_kwargs: object):
    raise AssertionError("this path must not run")


class TestTheConfirmationGate:
    def test_an_unconfirmed_run_does_not_even_read_the_pack(
        self, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
    ) -> None:
        """A mistyped command must be inert, not half-done."""
        monkeypatch.setattr(knowledge_import, "read_pack", explode)
        monkeypatch.setattr(knowledge_import, "get_session_factory", explode)

        code = knowledge_import.main(["some/pack"])

        assert code == knowledge_import.EXIT_NOT_CONFIRMED
        assert "--confirm" in capsys.readouterr().err

    def test_the_refusal_says_how_to_look_without_writing(
        self, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
    ) -> None:
        monkeypatch.setattr(knowledge_import, "read_pack", explode)
        monkeypatch.setattr(knowledge_import, "get_session_factory", explode)

        knowledge_import.main(["some/pack"])

        assert "--dry-run" in capsys.readouterr().err

    def test_the_exit_codes_are_documented(self) -> None:
        assert "Exit codes" in (knowledge_import.__doc__ or "")


class TestABadPackNeverReachesATransaction:
    def test_a_broken_manifest_fails_before_a_session_opens(
        self, monkeypatch: pytest.MonkeyPatch, tmp_path: Path, capsys: pytest.CaptureFixture[str]
    ) -> None:
        (tmp_path / "manifest.json").write_text("{ not json", encoding="utf-8")
        monkeypatch.setattr(knowledge_import, "get_session_factory", explode)

        code = knowledge_import.main([str(tmp_path), "--confirm"])

        assert code == knowledge_import.EXIT_FAILED
        assert "Pack rejected" in capsys.readouterr().err

    def test_a_missing_directory_is_rejected_not_crashed(
        self, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
    ) -> None:
        monkeypatch.setattr(knowledge_import, "get_session_factory", explode)

        code = knowledge_import.main([str(tmp_path / "absent"), "--confirm"])

        assert code == knowledge_import.EXIT_FAILED


class TestADryRunWritesNothing:
    def test_it_rolls_back_the_transaction(
        self, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
    ) -> None:
        journal: list[str] = []
        monkeypatch.setattr(knowledge_import, "get_session_factory", lambda: fake_factory(journal))
        monkeypatch.setattr(knowledge_import, "import_pack", lambda _s, _p: outcome())

        code = knowledge_import.main([str(build_pack(tmp_path / "pack")), "--dry-run"])

        assert code == knowledge_import.EXIT_OK
        assert journal == ["rollback"]

    def test_it_reports_what_a_real_run_would_do(
        self, monkeypatch: pytest.MonkeyPatch, tmp_path: Path, capsys: pytest.CaptureFixture[str]
    ) -> None:
        """Applied and rolled back, so the numbers are measured rather than guessed."""
        journal: list[str] = []
        monkeypatch.setattr(knowledge_import, "get_session_factory", lambda: fake_factory(journal))
        monkeypatch.setattr(
            knowledge_import, "import_pack", lambda _s, _p: outcome(added=3, superseded=2)
        )

        knowledge_import.main([str(build_pack(tmp_path / "pack")), "--dry-run"])
        out = capsys.readouterr().out

        assert "Would apply:" in out
        assert "added:       3" in out
        assert "superseded:  2" in out
        assert "Nothing was written." in out


class TestAConfirmedRunCommitsOnce:
    def test_the_import_is_committed(self, monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
        journal: list[str] = []
        monkeypatch.setattr(knowledge_import, "get_session_factory", lambda: fake_factory(journal))
        monkeypatch.setattr(knowledge_import, "import_pack", lambda _s, _p: outcome())

        code = knowledge_import.main([str(build_pack(tmp_path / "pack")), "--confirm"])

        assert code == knowledge_import.EXIT_OK
        assert journal == ["commit"]

    def test_a_failure_is_recorded_and_the_exit_code_says_so(
        self, monkeypatch: pytest.MonkeyPatch, tmp_path: Path, capsys: pytest.CaptureFixture[str]
    ) -> None:
        """The absence of documents has to be explainable afterwards."""
        journal: list[str] = []
        recorded: list[str] = []
        monkeypatch.setattr(knowledge_import, "get_session_factory", lambda: fake_factory(journal))
        monkeypatch.setattr(
            knowledge_import,
            "import_pack",
            lambda _s, _p: (_ for _ in ()).throw(RuntimeError("disk full")),
        )
        monkeypatch.setattr(
            knowledge_import,
            "record_failure",
            lambda _s, _i, _v, reason: recorded.append(reason),
        )

        code = knowledge_import.main([str(build_pack(tmp_path / "pack")), "--confirm"])

        assert code == knowledge_import.EXIT_FAILED
        assert recorded == ["disk full"]
        assert journal == ["commit"]  # the failure record, not the import
        assert "nothing was stored" in capsys.readouterr().err

    def test_an_already_imported_pack_says_so_plainly(
        self, monkeypatch: pytest.MonkeyPatch, tmp_path: Path, capsys: pytest.CaptureFixture[str]
    ) -> None:
        monkeypatch.setattr(knowledge_import, "get_session_factory", lambda: fake_factory([]))
        monkeypatch.setattr(
            knowledge_import,
            "import_pack",
            lambda _s, _p: outcome(added=0, already_imported=True),
        )

        knowledge_import.main([str(build_pack(tmp_path / "pack")), "--confirm"])

        assert "already imported" in capsys.readouterr().out


class TestTheOutputIsSafeToPaste:
    def test_no_local_path_is_printed(
        self, monkeypatch: pytest.MonkeyPatch, tmp_path: Path, capsys: pytest.CaptureFixture[str]
    ) -> None:
        """Operators paste this into tickets. The pack lives somewhere private."""
        monkeypatch.setattr(knowledge_import, "get_session_factory", lambda: fake_factory([]))
        monkeypatch.setattr(knowledge_import, "import_pack", lambda _s, _p: outcome())

        directory = build_pack(tmp_path / "pack")
        knowledge_import.main([str(directory), "--dry-run"])
        captured = capsys.readouterr()

        assert str(directory) not in captured.out
        assert str(tmp_path) not in captured.out

    def test_a_rejection_names_the_file_inside_the_pack_not_its_location(
        self, tmp_path: Path, capsys: pytest.CaptureFixture[str]
    ) -> None:
        (tmp_path / "manifest.json").write_text("{ not json", encoding="utf-8")

        knowledge_import.main([str(tmp_path), "--confirm"])
        err = capsys.readouterr().err

        assert "manifest.json" in err
        assert str(tmp_path) not in err

    def test_only_a_hash_prefix_is_shown(
        self, monkeypatch: pytest.MonkeyPatch, tmp_path: Path, capsys: pytest.CaptureFixture[str]
    ) -> None:
        """Enough to compare two runs, not enough to be mistaken for content."""
        monkeypatch.setattr(knowledge_import, "get_session_factory", lambda: fake_factory([]))
        monkeypatch.setattr(knowledge_import, "import_pack", lambda _s, _p: outcome())

        pack_dir = build_pack(tmp_path / "pack")
        from app.services.knowledge.pack import read_pack

        full = read_pack(pack_dir).manifest_hash

        knowledge_import.main([str(pack_dir), "--dry-run"])
        out = capsys.readouterr().out

        assert full not in out
        assert full[:12] in out

    def test_the_document_bodies_are_not_dumped(
        self, monkeypatch: pytest.MonkeyPatch, tmp_path: Path, capsys: pytest.CaptureFixture[str]
    ) -> None:
        monkeypatch.setattr(knowledge_import, "get_session_factory", lambda: fake_factory([]))
        monkeypatch.setattr(knowledge_import, "import_pack", lambda _s, _p: outcome())

        knowledge_import.main([str(build_pack(tmp_path / "pack")), "--dry-run"])

        assert "A relational database" not in capsys.readouterr().out


class TestItNeverReachesTheNetwork:
    def test_a_full_run_with_sockets_severed(
        self, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
    ) -> None:
        """The whole reason packs exist.

        Production is disconnected. If this command could fetch anything, it
        would pass on the machine that built the pack and fail in the only
        environment that matters.
        """

        def refuse(*_args: object, **_kwargs: object):
            raise AssertionError("the knowledge import must not use the network")

        monkeypatch.setattr(socket.socket, "connect", refuse)
        monkeypatch.setattr(socket, "create_connection", refuse)
        monkeypatch.setattr(socket, "getaddrinfo", refuse)

        journal: list[str] = []
        monkeypatch.setattr(knowledge_import, "get_session_factory", lambda: fake_factory(journal))
        monkeypatch.setattr(knowledge_import, "import_pack", lambda _s, _p: outcome())

        code = knowledge_import.main([str(build_pack(tmp_path / "pack")), "--confirm"])

        assert code == knowledge_import.EXIT_OK
        assert journal == ["commit"]

    def test_the_module_imports_no_http_client(self) -> None:
        source = Path(knowledge_import.__file__).read_text(encoding="utf-8")

        for client in ("httpx", "requests", "urllib", "aiohttp"):
            assert f"import {client}" not in source

    def test_a_successful_run_states_the_count(
        self, monkeypatch: pytest.MonkeyPatch, tmp_path: Path, capsys: pytest.CaptureFixture[str]
    ) -> None:
        monkeypatch.setattr(knowledge_import, "get_session_factory", lambda: fake_factory([]))
        monkeypatch.setattr(knowledge_import, "import_pack", lambda _s, _p: outcome())

        knowledge_import.main([str(build_pack(tmp_path / "pack")), "--confirm"])

        assert "Network requests: 0" in capsys.readouterr().out
