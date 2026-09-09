"""Reading a knowledge pack: what is accepted, and what is refused whole.

A pack is a directory somebody hands CloudVision, so every test here is about a
way that directory can be wrong. The reader either produces the whole pack or
raises - importing eight documents and failing on the ninth would leave a
reference library nobody can reason about, and "which half landed" is not a
question an operator should have to answer.

No test in this file touches a database or a network. The reader opens files
and hashes bytes; that is the whole of it, and the last class proves it.
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from app.services.knowledge.exceptions import KnowledgePackError
from app.services.knowledge.pack import content_hash, normalize_body, read_pack


def write_pack(
    directory: Path,
    *,
    documents: dict[str, str] | None = None,
    manifest: dict | None = None,
) -> Path:
    """A minimal valid pack, with whatever the test wants to change."""
    directory.mkdir(parents=True, exist_ok=True)
    bodies = (
        documents if documents is not None else {"postgresql.md": "# PostgreSQL\n\nA database.\n"}
    )
    for name, body in bodies.items():
        (directory / name).write_text(body, encoding="utf-8")

    payload = (
        manifest
        if manifest is not None
        else {
            "pack_id": "cloud-technologies",
            "pack_version": "2026.09",
            "prepared_at": "2026-09-09",
            "documents": [
                {
                    "key": "postgresql/overview",
                    "path": "postgresql.md",
                    "title": "PostgreSQL",
                    "technology": "PostgreSQL",
                    "license": "CC0-1.0",
                }
            ],
        }
    )
    (directory / "manifest.json").write_text(
        json.dumps(payload, ensure_ascii=False), encoding="utf-8"
    )
    return directory


class TestAValidPack:
    def test_it_reads(self, tmp_path: Path) -> None:
        pack = read_pack(write_pack(tmp_path / "pack"))

        assert pack.pack_id == "cloud-technologies"
        assert pack.pack_version == "2026.09"
        assert len(pack.documents) == 1

    def test_the_document_carries_its_provenance(self, tmp_path: Path) -> None:
        """Licence and source are the difference between a curated pack and a
        copied website, and they are recorded here or nowhere."""
        document = read_pack(write_pack(tmp_path / "pack")).documents[0]

        assert document.canonical_key == "postgresql/overview"
        assert document.title == "PostgreSQL"
        assert document.technology == "PostgreSQL"
        assert document.license == "CC0-1.0"

    def test_the_body_is_hashed(self, tmp_path: Path) -> None:
        document = read_pack(write_pack(tmp_path / "pack")).documents[0]

        assert document.content_hash == content_hash("# PostgreSQL\n\nA database.\n")

    def test_a_missing_title_falls_back_to_the_heading(self, tmp_path: Path) -> None:
        directory = write_pack(
            tmp_path / "pack",
            documents={"redis.md": "# Redis\n\nA cache.\n"},
            manifest={
                "pack_id": "p",
                "pack_version": "1",
                "documents": [{"key": "redis", "path": "redis.md"}],
            },
        )

        assert read_pack(directory).documents[0].title == "Redis"

    def test_a_pack_without_a_licence_warns_rather_than_failing(self, tmp_path: Path) -> None:
        """Internal notes often have no licence to state.

        Refusing them would be wrong; saying nothing would make "nobody
        recorded it" look identical to "it is unrestricted".
        """
        directory = write_pack(
            tmp_path / "pack",
            documents={"notes.md": "# Notes\n\nSomething.\n"},
            manifest={
                "pack_id": "p",
                "pack_version": "1",
                "documents": [{"key": "notes", "path": "notes.md"}],
            },
        )

        pack = read_pack(directory)

        assert len(pack.documents) == 1
        assert any("licence" in warning for warning in pack.warnings)

    def test_defaults_apply_to_every_document(self, tmp_path: Path) -> None:
        directory = write_pack(
            tmp_path / "pack",
            documents={"a.md": "# A\n\nOne.\n", "b.md": "# B\n\nTwo.\n"},
            manifest={
                "pack_id": "p",
                "pack_version": "1",
                "defaults": {"license": "CC BY-SA 4.0", "organization": "CloudVision"},
                "documents": [
                    {"key": "a", "path": "a.md"},
                    {"key": "b", "path": "b.md", "license": "CC0-1.0"},
                ],
            },
        )

        documents = {item.canonical_key: item for item in read_pack(directory).documents}

        assert documents["a"].license == "CC BY-SA 4.0"
        assert documents["a"].organization == "CloudVision"
        # A document may override a default rather than inherit it.
        assert documents["b"].license == "CC0-1.0"


class TestTheSamePackHashesTheSame:
    def test_two_identical_directories_agree(self, tmp_path: Path) -> None:
        """Content, not file metadata.

        Copying a pack between machines rewrites every modification time and
        none of what it says; a hash that noticed would make every carried pack
        look new.
        """
        first = read_pack(write_pack(tmp_path / "one"))
        second = read_pack(write_pack(tmp_path / "two"))

        assert first.manifest_hash == second.manifest_hash

    def test_changed_content_changes_the_hash(self, tmp_path: Path) -> None:
        first = read_pack(write_pack(tmp_path / "one"))
        second = read_pack(
            write_pack(tmp_path / "two", documents={"postgresql.md": "# PostgreSQL\n\nEdited.\n"})
        )

        assert first.manifest_hash != second.manifest_hash

    def test_retiring_a_key_changes_the_hash(self, tmp_path: Path) -> None:
        """A pack that withdraws something is a different pack."""
        base = write_pack(tmp_path / "one")
        first = read_pack(base)

        manifest = json.loads((base / "manifest.json").read_text(encoding="utf-8"))
        manifest["retired"] = ["redis/overview"]
        (base / "manifest.json").write_text(json.dumps(manifest), encoding="utf-8")

        assert read_pack(base).manifest_hash != first.manifest_hash


class TestAMalformedPackIsRefused:
    def test_a_missing_manifest(self, tmp_path: Path) -> None:
        directory = tmp_path / "pack"
        directory.mkdir()
        (directory / "a.md").write_text("# A\n", encoding="utf-8")

        with pytest.raises(KnowledgePackError, match="manifest.json"):
            read_pack(directory)

    def test_a_manifest_that_is_not_json(self, tmp_path: Path) -> None:
        directory = tmp_path / "pack"
        directory.mkdir()
        (directory / "manifest.json").write_text("{not json", encoding="utf-8")

        with pytest.raises(KnowledgePackError, match="not valid JSON"):
            read_pack(directory)

    def test_a_manifest_with_no_documents(self, tmp_path: Path) -> None:
        directory = write_pack(
            tmp_path / "pack",
            manifest={"pack_id": "p", "pack_version": "1", "documents": []},
        )

        with pytest.raises(KnowledgePackError, match="at least one document"):
            read_pack(directory)

    def test_a_document_file_that_is_missing(self, tmp_path: Path) -> None:
        directory = write_pack(
            tmp_path / "pack",
            manifest={
                "pack_id": "p",
                "pack_version": "1",
                "documents": [{"key": "gone", "path": "nowhere.md"}],
            },
        )

        with pytest.raises(KnowledgePackError, match="missing"):
            read_pack(directory)

    def test_a_path_that_escapes_the_pack(self, tmp_path: Path) -> None:
        """A manifest is a file somebody hands you, so it can say `../`."""
        (tmp_path / "outside.md").write_text("# Outside\n", encoding="utf-8")
        directory = write_pack(
            tmp_path / "pack",
            manifest={
                "pack_id": "p",
                "pack_version": "1",
                "documents": [{"key": "escape", "path": "../outside.md"}],
            },
        )

        with pytest.raises(KnowledgePackError, match="escapes the pack"):
            read_pack(directory)

    def test_an_unsupported_file_type(self, tmp_path: Path) -> None:
        directory = write_pack(
            tmp_path / "pack",
            documents={"thing.pdf": "not really a pdf"},
            manifest={
                "pack_id": "p",
                "pack_version": "1",
                "documents": [{"key": "thing", "path": "thing.pdf"}],
            },
        )

        with pytest.raises(KnowledgePackError, match="unsupported document type"):
            read_pack(directory)

    def test_a_duplicate_canonical_key(self, tmp_path: Path) -> None:
        """Two entries claiming one identity have no non-arbitrary winner."""
        directory = write_pack(
            tmp_path / "pack",
            documents={"a.md": "# A\n\nOne.\n", "b.md": "# B\n\nTwo.\n"},
            manifest={
                "pack_id": "p",
                "pack_version": "1",
                "documents": [
                    {"key": "same", "path": "a.md"},
                    {"key": "same", "path": "b.md"},
                ],
            },
        )

        with pytest.raises(KnowledgePackError, match="duplicate canonical key"):
            read_pack(directory)

    def test_an_empty_document(self, tmp_path: Path) -> None:
        directory = write_pack(
            tmp_path / "pack",
            documents={"empty.md": "   \n"},
            manifest={
                "pack_id": "p",
                "pack_version": "1",
                "documents": [{"key": "empty", "path": "empty.md"}],
            },
        )

        with pytest.raises(KnowledgePackError, match="is empty"):
            read_pack(directory)

    def test_an_unknown_manifest_key(self, tmp_path: Path) -> None:
        """A typo should not silently drop what it was meant to say."""
        directory = write_pack(
            tmp_path / "pack",
            manifest={
                "pack_id": "p",
                "pack_version": "1",
                "documents": [{"key": "a", "path": "postgresql.md", "licence": "CC0"}],
            },
        )

        with pytest.raises(KnowledgePackError, match="unknown keys"):
            read_pack(directory)

    def test_a_key_both_imported_and_retired(self, tmp_path: Path) -> None:
        directory = write_pack(
            tmp_path / "pack",
            manifest={
                "pack_id": "p",
                "pack_version": "1",
                "documents": [{"key": "postgresql/overview", "path": "postgresql.md"}],
                "retired": ["postgresql/overview"],
            },
        )

        with pytest.raises(KnowledgePackError, match="both imported and retired"):
            read_pack(directory)

    def test_a_pack_without_an_identity(self, tmp_path: Path) -> None:
        directory = write_pack(
            tmp_path / "pack",
            manifest={"documents": [{"key": "a", "path": "postgresql.md"}]},
        )

        with pytest.raises(KnowledgePackError, match="pack_id and pack_version"):
            read_pack(directory)


class TestNormalisationIsConservative:
    def test_line_endings_are_normalised(self, tmp_path: Path) -> None:
        assert normalize_body("a\r\nb") == "a\nb"

    def test_inner_whitespace_survives(self, tmp_path: Path) -> None:
        """Anything removed here is invisible to change detection forever."""
        assert normalize_body("a  b") == "a  b"

    def test_two_bodies_differing_only_in_line_endings_hash_the_same(self) -> None:
        assert content_hash("a\r\nb\r\n") == content_hash("a\nb\n")


class TestItReadsFilesAndNothingElse:
    def test_no_network_client_is_reachable_from_the_reader(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """The whole reason packs exist.

        Production is disconnected, so a reader that quietly fetched anything
        would work perfectly on the machine that prepared the pack and fail in
        the only environment that matters. Every socket-opening entry point is
        replaced with something that fails loudly, and the pack still reads.
        """
        import socket

        def refuse(*args: object, **kwargs: object) -> None:
            raise AssertionError("the pack reader attempted a network connection")

        monkeypatch.setattr(socket.socket, "connect", refuse)
        monkeypatch.setattr(socket, "create_connection", refuse)
        monkeypatch.setattr(socket, "getaddrinfo", refuse)

        pack = read_pack(write_pack(tmp_path / "pack"))

        assert len(pack.documents) == 1

    def test_a_source_reference_is_never_resolved(self, tmp_path: Path) -> None:
        """A citation records where content came from. It is not a fetch."""
        directory = write_pack(
            tmp_path / "pack",
            manifest={
                "pack_id": "p",
                "pack_version": "1",
                "documents": [
                    {
                        "key": "a",
                        "path": "postgresql.md",
                        "source_reference": "https://example.invalid/postgres",
                    }
                ],
            },
        )

        document = read_pack(directory).documents[0]

        # Stored verbatim as text, and the body is the local file's - not
        # anything from that address.
        assert document.source_reference == "https://example.invalid/postgres"
        assert document.body.startswith("# PostgreSQL")
