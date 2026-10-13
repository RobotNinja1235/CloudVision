"""Which technology a question names, decided by exact identity and never by similarity.

The registry is built here from hand-made entries, so nothing below needs a database: what is
under test is the matching rule itself - names, aliases, the Hebrew prefix, the difference
between a technology and a term, and what happens to a name nobody has heard of.
"""

from __future__ import annotations

import pytest

from app.services.assistant.knowledge_registry import (
    KnowledgeEntry,
    KnowledgeRegistry,
    unknown_names,
)


def entry(
    key: str,
    technology: str,
    *,
    title: str | None = None,
    role: str = "detail",
    aliases: tuple[str, ...] = (),
    technology_aliases: tuple[str, ...] = (),
    definition_aliases: tuple[str, ...] = (),
) -> KnowledgeEntry:
    return KnowledgeEntry(
        key=key,
        title=title or technology,
        technology=technology,
        aliases=aliases,
        role=role,
        technology_aliases=technology_aliases,
        definition_aliases=definition_aliases,
    )


@pytest.fixture
def registry() -> KnowledgeRegistry:
    return KnowledgeRegistry(
        entries=(
            entry(
                "redis/overview",
                "Redis",
                role="overview",
                technology_aliases=("רדיס", "Redis OSS"),
            ),
            entry(
                "redis/persistence",
                "Redis",
                title="Redis: התמדה",
                aliases=("RDB", "AOF", "Redis persistence"),
            ),
            entry("redis/eviction", "Redis", title="Redis: פינוי", aliases=("maxmemory",)),
            entry("kafka/overview", "Kafka", role="overview", technology_aliases=("קפקא",)),
            entry("caching/overview", "Caching", role="overview", aliases=("TTL",)),
            entry(
                "cv/terms",
                "CloudVision Terminology",
                role="overview",
                definition_aliases=("פעילות", "טיקט"),
            ),
        )
    )


class TestExactIdentity:
    def test_a_technology_name_denotes_all_of_its_articles(
        self, registry: KnowledgeRegistry
    ) -> None:
        (mention,) = registry.mentions("מה זה Redis?")
        assert mention.technology == "Redis"
        assert mention.names_technology
        assert set(mention.keys) == {"redis/overview", "redis/persistence", "redis/eviction"}

    def test_a_technology_alias_is_the_technology(self, registry: KnowledgeRegistry) -> None:
        (mention,) = registry.mentions("מה זה רדיס?")
        assert mention.technology == "Redis"
        assert mention.names_technology
        assert len(mention.keys) == 3

    def test_a_term_is_the_home_of_one_article(self, registry: KnowledgeRegistry) -> None:
        (mention,) = registry.mentions("מה ההבדל בין RDB לבין זה?")
        assert mention.technology == "Redis"
        assert not mention.names_technology
        assert mention.keys == ("redis/persistence",)

    def test_a_term_may_belong_to_a_different_family_than_the_question_names(
        self, registry: KnowledgeRegistry
    ) -> None:
        mentions = registry.mentions("איך TTL עובד ב-Redis?")
        assert [m.technology for m in mentions] == ["Caching", "Redis"]

    def test_spelling_variants_are_one_name(self, registry: KnowledgeRegistry) -> None:
        for spelling in ("redis", "REDIS", "Re-dis", "Redis OSS", "redis oss"):
            assert registry.mentions(spelling), spelling

    def test_the_longest_name_wins(self, registry: KnowledgeRegistry) -> None:
        (mention,) = registry.mentions("מה זה Redis persistence?")
        assert mention.text == "Redis persistence"
        assert mention.keys == ("redis/persistence",)

    def test_a_question_naming_nothing_known_has_no_mention(
        self, registry: KnowledgeRegistry
    ) -> None:
        assert registry.mentions("מה זה Memcached?") == []


class TestTheHebrewPrefix:
    @pytest.mark.parametrize(
        "question",
        ["מה זה ברדיס", "למה להשתמש ברדיס?", "מהו הרדיס", "מה זה בRedis", "מה זה ב-Redis"],
    )
    def test_a_prefix_attached_to_a_name_does_not_hide_it(
        self, registry: KnowledgeRegistry, question: str
    ) -> None:
        assert [m.technology for m in registry.mentions(question)] == ["Redis"]

    def test_a_prefix_attached_to_a_hebrew_alias_of_another_technology(
        self, registry: KnowledgeRegistry
    ) -> None:
        assert [m.technology for m in registry.mentions("איך עובד לקפקא")] == ["Kafka"]


class TestDefinitionOnlyNames:
    def test_a_definition_alias_is_not_a_mention(self, registry: KnowledgeRegistry) -> None:
        assert registry.mentions("כמה פעילויות היו בשבוע האחרון?") == []
        assert registry.mentions("מה קרה עם הטיקט?") == []

    def test_a_definition_alias_resolves_to_its_overview(self, registry: KnowledgeRegistry) -> None:
        found = registry.definition_entry("פעילות")
        assert found is not None
        assert found.key == "cv/terms"

    def test_a_prefix_is_tolerated_for_a_definition_alias(
        self, registry: KnowledgeRegistry
    ) -> None:
        found = registry.definition_entry("הטיקט")
        assert found is not None and found.key == "cv/terms"

    def test_an_ordinary_name_is_not_a_definition_alias(self, registry: KnowledgeRegistry) -> None:
        assert registry.definition_entry("Redis") is None
        assert registry.definition_entry("") is None


class TestNearMisses:
    def test_a_one_letter_slip_is_offered_and_not_substituted(
        self, registry: KnowledgeRegistry
    ) -> None:
        assert registry.mentions("Reddis") == []
        assert registry.near_misses("Reddis") == ["Redis"]

    def test_a_different_product_is_not_a_near_miss(self, registry: KnowledgeRegistry) -> None:
        assert registry.near_misses("Valkey") == []
        assert registry.near_misses("Memcached") == []

    def test_a_short_name_gets_no_suggestions(self, registry: KnowledgeRegistry) -> None:
        assert registry.near_misses("Rds") == []


class TestLookupHelpers:
    def test_keys_and_overview_of_a_technology(self, registry: KnowledgeRegistry) -> None:
        assert set(registry.keys_of("redis")) == {
            "redis/overview",
            "redis/persistence",
            "redis/eviction",
        }
        overview = registry.overview_of("Redis")
        assert overview is not None and overview.key == "redis/overview"
        assert registry.overview_of("Nothing") is None

    def test_resolve_returns_one_mention_or_none(self, registry: KnowledgeRegistry) -> None:
        resolved = registry.resolve("ברדיס")
        assert resolved is not None and resolved.technology == "Redis"
        assert registry.resolve("Memcached") is None


class TestUnknownNames:
    def test_a_product_the_library_never_heard_of_is_reported(
        self, registry: KnowledgeRegistry
    ) -> None:
        assert unknown_names("איך Memcached מפנה מפתחות?", registry) == ["Memcached"]

    def test_a_known_name_is_not_unknown(self, registry: KnowledgeRegistry) -> None:
        assert unknown_names("איך Redis מפנה מפתחות?", registry) == []

    def test_everyday_technical_words_are_not_products(self, registry: KnowledgeRegistry) -> None:
        assert unknown_names("מה זה Cache ו-Cluster ו-Backup?", registry) == []

    def test_a_lowercase_word_is_not_taken_for_a_product(self, registry: KnowledgeRegistry) -> None:
        assert unknown_names("how does memcached evict keys", registry) == []
