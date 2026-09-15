"""Where `input-export` is, and why the answer must not depend on the caller.

The defect this pins: the scheduler resolved the configured export directory
against the *process working directory*. Started from the repository root the
WhatsApp monitor ran; started from `backend/` it logged
`whatsapp_monitor_disabled | reason=no_export_directory` and silently did
nothing, because `backend/input-export` does not exist.

That failure is invisible in every test that runs from one directory, so these
tests change the working directory on purpose.
"""

from __future__ import annotations

import os
from pathlib import Path

import pytest

from app.core.paths import (
    BACKEND_DIR,
    REPO_ROOT,
    export_file_candidates,
    resolve_export_directory,
    resolve_export_request,
    resolve_repo_path,
)
from app.services.whatsapp import selector
from app.services.whatsapp.exceptions import ExportPathError, NoEligibleExportError


@pytest.fixture
def in_directory(tmp_path: Path):
    """Run a block from somewhere else, and always come back."""

    original = Path.cwd()

    def _chdir(target: Path) -> None:
        os.chdir(target)

    yield _chdir
    os.chdir(original)


class TestTheRootIsDerivedFromTheCode:
    def test_repo_root_contains_the_backend_package(self) -> None:
        assert (REPO_ROOT / "backend").is_dir()
        assert BACKEND_DIR == REPO_ROOT / "backend"

    def test_repo_root_is_the_repository(self) -> None:
        """Markers that only the repository root has."""
        assert (REPO_ROOT / "docker-compose.yml").is_file()
        assert (REPO_ROOT / "docs").is_dir()

    def test_the_root_is_absolute_and_resolved(self) -> None:
        assert REPO_ROOT.is_absolute()
        assert REPO_ROOT.resolve() == REPO_ROOT


class TestTheAnswerDoesNotDependOnTheCaller:
    """The whole point. Three working directories, one answer."""

    @pytest.mark.parametrize("where", ["repo_root", "backend", "elsewhere"])
    def test_the_export_directory_is_the_same_from_anywhere(
        self, where: str, tmp_path: Path, in_directory
    ) -> None:
        target = {
            "repo_root": REPO_ROOT,
            "backend": BACKEND_DIR,
            "elsewhere": tmp_path,
        }[where]
        in_directory(target)

        assert resolve_export_directory("input-export") == REPO_ROOT / "input-export"

    def test_the_backend_directory_no_longer_invents_its_own(self, in_directory) -> None:
        """The exact regression: `backend/input-export` is not the answer."""
        in_directory(BACKEND_DIR)

        resolved = resolve_export_directory("input-export")

        assert resolved != BACKEND_DIR / "input-export"
        assert resolved == REPO_ROOT / "input-export"


class TestAbsoluteConfigurationIsHonoured:
    def test_an_absolute_directory_is_taken_literally(self, tmp_path: Path) -> None:
        assert resolve_export_directory(tmp_path) == tmp_path.resolve()

    def test_an_absolute_directory_survives_a_working_directory_change(
        self, tmp_path: Path, in_directory
    ) -> None:
        in_directory(BACKEND_DIR)
        assert resolve_export_directory(tmp_path) == tmp_path.resolve()

    def test_relative_and_absolute_are_distinguished(self, tmp_path: Path) -> None:
        assert resolve_repo_path("docs") == REPO_ROOT / "docs"
        assert resolve_repo_path(tmp_path) == tmp_path.resolve()


class TestTheTwoSpellingsOperatorsActuallyUse:
    """`_chat.txt` and `input-export/_chat.txt`, from any directory."""

    @pytest.fixture
    def export(self, tmp_path: Path) -> tuple[Path, Path]:
        directory = tmp_path / "input-export"
        directory.mkdir()
        chat = directory / "_chat.txt"
        chat.write_text("07/09/2026, 10:00 - Dana: hello\n", encoding="utf-8")
        return directory, chat

    def test_the_bare_filename_resolves_into_the_export_directory(
        self, export: tuple[Path, Path]
    ) -> None:
        directory, chat = export
        assert resolve_export_request("_chat.txt", directory) == chat

    def test_the_bare_filename_works_from_an_unrelated_directory(
        self, export: tuple[Path, Path], in_directory, tmp_path: Path
    ) -> None:
        directory, chat = export
        other = tmp_path / "somewhere-else"
        other.mkdir()
        in_directory(other)

        assert resolve_export_request("_chat.txt", directory) == chat

    def test_an_absolute_path_is_its_own_candidate(self, export: tuple[Path, Path]) -> None:
        directory, chat = export
        assert export_file_candidates(chat, directory) == [chat.resolve()]

    def test_a_missing_file_still_names_the_canonical_directory(
        self, export: tuple[Path, Path]
    ) -> None:
        """The error an operator reads should point at the right place."""
        directory, _ = export
        assert resolve_export_request("absent.txt", directory) == directory / "absent.txt"


class TestContainmentSurvivesTheConvenience:
    """Widening the spellings must not widen the reach."""

    @pytest.fixture
    def export(self, tmp_path: Path) -> tuple[Path, Path]:
        directory = tmp_path / "input-export"
        directory.mkdir()
        chat = directory / "_chat.txt"
        chat.write_text("07/09/2026, 10:00 - Dana: hello\n", encoding="utf-8")
        return directory, chat

    def test_traversal_out_of_the_directory_is_refused(
        self, export: tuple[Path, Path], tmp_path: Path
    ) -> None:
        directory, _ = export
        outside = tmp_path / "outside.txt"
        outside.write_text("not an export\n", encoding="utf-8")

        with pytest.raises(ExportPathError):
            selector.resolve_explicit(Path("../outside.txt"), directory)

    def test_an_absolute_path_outside_is_refused(
        self, export: tuple[Path, Path], tmp_path: Path
    ) -> None:
        directory, _ = export
        outside = tmp_path / "outside.txt"
        outside.write_text("not an export\n", encoding="utf-8")

        with pytest.raises(ExportPathError):
            selector.resolve_explicit(outside, directory)

    def test_a_symlink_pointing_outside_is_refused(
        self, export: tuple[Path, Path], tmp_path: Path
    ) -> None:
        directory, _ = export
        outside = tmp_path / "outside.txt"
        outside.write_text("not an export\n", encoding="utf-8")
        link = directory / "link.txt"
        try:
            link.symlink_to(outside)
        except (OSError, NotImplementedError):  # pragma: no cover - needs privilege
            pytest.skip("symlink creation is not permitted in this environment")

        # Containment is checked after resolution, so the link's *target*
        # decides - which is the only check that cannot be walked around.
        with pytest.raises(ExportPathError):
            selector.resolve_explicit(link, directory)

    def test_the_real_file_inside_is_accepted(self, export: tuple[Path, Path]) -> None:
        directory, chat = export
        assert selector.resolve_explicit(Path("_chat.txt"), directory) == chat

    def test_a_missing_file_inside_is_a_selection_error_not_a_path_error(
        self, export: tuple[Path, Path]
    ) -> None:
        directory, _ = export
        with pytest.raises(NoEligibleExportError):
            selector.resolve_explicit(Path("absent.txt"), directory)


class TestTheDefaultExportDirectory:
    def test_the_selector_default_is_repository_anchored(self) -> None:
        assert selector.DEFAULT_EXPORT_DIR == REPO_ROOT / "input-export"

    def test_the_selector_default_is_absolute(self) -> None:
        """A relative default is the bug; an absolute one cannot drift."""
        assert selector.DEFAULT_EXPORT_DIR.is_absolute()

    def test_a_missing_directory_lists_no_candidates_rather_than_raising(
        self, tmp_path: Path
    ) -> None:
        assert selector.list_candidates(tmp_path / "nope") == []
