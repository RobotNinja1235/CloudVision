"""Names, roles and editorial identity in a knowledge pack.

An article is found by exact identity before any similarity ranking, so the names it answers
to are part of what a pack *says*, and a pack that says two different things with one name
is refused whole - silently picking one is exactly how a question about one product ends up
answered by an article about another.

No test here touches a database or a network.
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from app.services.knowledge.exceptions import KnowledgePackError
from app.services.knowledge.pack import read_pack


def pack_of(directory: Path, documents: list[dict], bodies: dict[str, str] | None = None) -> Path:
    directory.mkdir(parents=True, exist_ok=True)
    for entry in documents:
        body = (bodies or {}).get(entry["path"], f"# {entry['title']}\n\nטקסט.\n")
        file = directory / entry["path"]
        file.parent.mkdir(parents=True, exist_ok=True)
        file.write_text(body, encoding="utf-8")
    (directory / "manifest.json").write_text(
        json.dumps(
            {
                "pack_id": "p",
                "pack_version": "1",
                "documents": [{"license": "CC0-1.0", **entry} for entry in documents],
            },
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )
    return directory


def doc(key: str, technology: str, **extra: object) -> dict:
    return {
        "key": key,
        "path": f"{key}.md",
        "title": extra.pop("title", technology),
        "technology": technology,
        **extra,
    }


class TestAliases:
    def test_aliases_and_roles_are_read(self, tmp_path: Path) -> None:
        pack = read_pack(
            pack_of(
                tmp_path / "p",
                [
                    doc(
                        "redis/overview",
                        "Redis",
                        role="overview",
                        technology_aliases=["רדיס", "Redis OSS"],
                        aliases=["redis-cli"],
                    ),
                    doc("redis/persistence", "Redis", title="Redis: התמדה", aliases=["RDB", "AOF"]),
                ],
            )
        )
        overview, persistence = pack.documents
        assert overview.role == "overview"
        assert overview.technology_aliases == ("רדיס", "Redis OSS")
        assert overview.aliases == ("redis-cli",)
        assert persistence.role == "detail"
        assert persistence.aliases == ("RDB", "AOF")
        assert persistence.technology_aliases == ()

    def test_an_alias_list_is_cleaned_and_deduplicated_by_name(self, tmp_path: Path) -> None:
        pack = read_pack(
            pack_of(
                tmp_path / "p",
                [doc("a/b", "Alpha", aliases=[" RDB ", "rdb", "R-D-B", "   ", "AOF"])],
            )
        )
        # "RDB", "rdb" and "R-D-B" are one name once folded; the first spelling is kept.
        assert pack.documents[0].aliases == ("RDB", "AOF")

    def test_a_non_list_alias_field_is_refused(self, tmp_path: Path) -> None:
        with pytest.raises(KnowledgePackError, match="list of strings"):
            read_pack(pack_of(tmp_path / "p", [doc("a/b", "Alpha", aliases="RDB")]))

    def test_an_alias_without_letters_or_digits_is_refused(self, tmp_path: Path) -> None:
        with pytest.raises(KnowledgePackError, match="no letters or digits"):
            read_pack(pack_of(tmp_path / "p", [doc("a/b", "Alpha", aliases=["---"])]))

    def test_an_alias_that_is_too_long_is_refused(self, tmp_path: Path) -> None:
        with pytest.raises(KnowledgePackError, match="longer than"):
            read_pack(pack_of(tmp_path / "p", [doc("a/b", "Alpha", aliases=["x" * 80])]))

    def test_too_many_aliases_are_refused(self, tmp_path: Path) -> None:
        names = [f"name{index}" for index in range(61)]
        with pytest.raises(KnowledgePackError, match="more than"):
            read_pack(pack_of(tmp_path / "p", [doc("a/b", "Alpha", aliases=names)]))


class TestOneNameOneMeaning:
    def test_two_technologies_may_not_claim_one_name(self, tmp_path: Path) -> None:
        documents = [
            doc("mongo/overview", "MongoDB", role="overview", aliases=["replica set"]),
            doc("k8s/overview", "Kubernetes", role="overview", aliases=["ReplicaSet"]),
        ]
        # "replica set" and "ReplicaSet" fold to one name; whichever article was read last
        # would silently win, so the pack is refused instead.
        with pytest.raises(KnowledgePackError, match="claimed by different technologies"):
            read_pack(pack_of(tmp_path / "p", documents))

    def test_two_articles_of_one_technology_may_share_a_name(self, tmp_path: Path) -> None:
        documents = [
            doc("redis/overview", "Redis", role="overview", aliases=["TTL"]),
            doc("redis/eviction", "Redis", title="Redis: eviction", aliases=["TTL"]),
        ]
        assert len(read_pack(pack_of(tmp_path / "p", documents)).documents) == 2

    def test_a_technology_alias_counts_as_a_name(self, tmp_path: Path) -> None:
        documents = [
            doc("a/overview", "Alpha", role="overview", technology_aliases=["Shared"]),
            doc("b/overview", "Beta", role="overview", aliases=["shared"]),
        ]
        with pytest.raises(KnowledgePackError, match="claimed by different technologies"):
            read_pack(pack_of(tmp_path / "p", documents))

    def test_a_technology_has_one_overview(self, tmp_path: Path) -> None:
        documents = [
            doc("redis/overview", "Redis", role="overview"),
            doc("redis/other", "Redis", title="Redis other", role="overview"),
        ]
        with pytest.raises(KnowledgePackError, match="two overviews"):
            read_pack(pack_of(tmp_path / "p", documents))

    def test_an_unknown_role_is_refused(self, tmp_path: Path) -> None:
        with pytest.raises(KnowledgePackError, match="role must be one of"):
            read_pack(pack_of(tmp_path / "p", [doc("a/b", "Alpha", role="appendix")]))


class TestNamesThatBelongToTheOverview:
    def test_technology_aliases_belong_on_an_overview(self, tmp_path: Path) -> None:
        with pytest.raises(KnowledgePackError, match="belong on an overview"):
            read_pack(pack_of(tmp_path / "p", [doc("a/b", "Alpha", technology_aliases=["Al"])]))

    def test_definition_aliases_belong_on_an_overview(self, tmp_path: Path) -> None:
        with pytest.raises(KnowledgePackError, match="belong on an overview"):
            read_pack(pack_of(tmp_path / "p", [doc("a/b", "Alpha", definition_aliases=["Al"])]))

    def test_definition_aliases_are_read(self, tmp_path: Path) -> None:
        pack = read_pack(
            pack_of(
                tmp_path / "p",
                [doc("cv/terms", "Terms", role="overview", definition_aliases=["פעילות"])],
            )
        )
        assert pack.documents[0].definition_aliases == ("פעילות",)


class TestEditorialIdentity:
    def test_a_new_alias_is_a_new_editorial_hash_with_the_same_body_hash(
        self, tmp_path: Path
    ) -> None:
        plain = read_pack(pack_of(tmp_path / "a", [doc("a/b", "Alpha")])).documents[0]
        named = read_pack(pack_of(tmp_path / "b", [doc("a/b", "Alpha", aliases=["Al"])])).documents[
            0
        ]
        assert plain.content_hash == named.content_hash
        assert plain.editorial_hash != named.editorial_hash

    def test_the_order_and_case_of_aliases_do_not_matter(self, tmp_path: Path) -> None:
        first = read_pack(
            pack_of(tmp_path / "a", [doc("a/b", "Alpha", aliases=["Rdb", "Aof"])])
        ).documents[0]
        second = read_pack(
            pack_of(tmp_path / "b", [doc("a/b", "Alpha", aliases=["AOF", "rdb"])])
        ).documents[0]
        assert first.editorial_hash == second.editorial_hash

    def test_a_technology_alias_changes_the_editorial_hash(self, tmp_path: Path) -> None:
        plain = read_pack(
            pack_of(tmp_path / "a", [doc("a/b", "Alpha", role="overview")])
        ).documents[0]
        named = read_pack(
            pack_of(
                tmp_path / "b",
                [doc("a/b", "Alpha", role="overview", technology_aliases=["Al"])],
            )
        ).documents[0]
        assert plain.editorial_hash != named.editorial_hash

    def test_a_document_without_the_new_fields_keeps_the_hash_it_had(self, tmp_path: Path) -> None:
        """Adding the field to the format must not make every stored document look edited."""
        from app.services.knowledge.pack import editorial_hash

        document = read_pack(pack_of(tmp_path / "a", [doc("a/b", "Alpha")])).documents[0]
        assert document.editorial_hash == editorial_hash(
            title=document.title,
            topic=document.topic,
            technology=document.technology,
            source_title=document.source_title,
            source_reference=document.source_reference,
            author=document.author,
            organization=document.organization,
            license=document.license,
            license_note=document.license_note,
            aliases=(),
            role=None,
        )
