"""What the imported reference library is about, by name, before any ranking happens.

Similarity cannot decide which product a question names. "מה זה Memcached?" embeds
close to a Redis article, because both are caches, and an assistant that let the
nearest vector decide would describe the wrong product with a perfectly good
citation. So the subject of a technical question is settled here, by **exact
identity**: the names, titles and aliases of the *current* imported documents,
compared after the same folding every name goes through.

An alias belongs to a document, not to the code. The pack author who writes an
article knows that the home of "TTL" is the article on expiry and eviction, that
"רדיס" is how Redis is spelt in Hebrew letters and that "k8s" is Kubernetes - and
records it next to the article, where it is reviewed with it and versioned with it.
Nothing in this module knows a single product name.

What it finds, for a question:

* **mentions** - which documents' names appear in the text, longest name first, as
  whole tokens, tolerant of the Hebrew prefix attached to a Latin word ("ב־Redis",
  "בRedis", "לקפקא"), each tagged with whether it named a *technology* (the whole
  family of its articles) or a *term* (one article that is its home);
* **near misses** - for a name that matched nothing, the closest known names, to be
  offered as a question and never silently substituted.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models.offline_knowledge import KnowledgeDocument
from app.services.textnorm import name_key, normalize_question, strip_hebrew_prefix

#: Words in a question: letters and digits, with a dot kept inside a version-like token
#: ("2.0") so "OAuth 2.0" is two tokens and not three.
_HEBREW_BLOCK = chr(0x0590) + "-" + chr(0x05FF)
_TOKEN = re.compile("[0-9A-Za-z" + _HEBREW_BLOCK + r"]+(?:\.[0-9]+)*")
_HEBREW_PREFIX_BEFORE_LATIN = re.compile(r"^[א-ת]{1,2}(?=[A-Za-z0-9])")
_MAX_NGRAM = 5

#: Latin acronyms and words so common in technical Hebrew that meeting one proves
#: nothing about which product a question names.
GENERIC_TERMS = frozenset(
    {
        "api", "http", "https", "tcp", "udp", "ip", "dns", "tls", "ssl", "ssh", "vpn", "url",
        "json", "xml", "yaml", "sql", "cpu", "ram", "gpu", "vm", "os", "cli", "ui", "ttl",
        "rest", "html", "css", "ci", "cd", "id", "ok", "vs", "or", "and", "the", "of", "in",
        "on", "to", "is", "are", "what", "how", "why", "when", "does", "do", "not", "no",
        "pod", "node", "job", "route", "hash", "list", "set", "string", "stream", "queue",
        "cache", "topic", "broker", "cluster", "replica", "primary", "standby", "backup",
        "restore", "snapshot", "service", "ingress", "secret", "token", "lag", "log", "logs",
        "metric", "metrics", "trace", "traces", "alert", "alerts", "rpo", "rto", "sla", "slo",
        "sli", "lb", "dr", "ha", "iops", "nat", "mtu", "cdn", "oob", "dci", "tps", "qps",
    }
)  # fmt: skip


@dataclass(frozen=True)
class KnowledgeEntry:
    """One current imported document, reduced to what identifies it."""

    key: str
    title: str
    technology: str
    aliases: tuple[str, ...]
    role: str
    topic: str | None = None
    #: Other names of the technology itself, carried by its overview.
    technology_aliases: tuple[str, ...] = ()
    #: Names that mean this overview only when they are the whole subject of a bare
    #: definition question. They are not names a question can mention in passing.
    definition_aliases: tuple[str, ...] = ()

    @property
    def names(self) -> tuple[str, ...]:
        """Every name this document answers to, the technology first."""
        seen: dict[str, str] = {}
        for name in (self.technology, *self.technology_aliases, self.title, *self.aliases):
            folded = name_key(name)
            if folded and folded not in seen:
                seen[folded] = name
        return tuple(seen.values())


@dataclass(frozen=True)
class Mention:
    """A name found in a question, and what it denotes."""

    text: str
    start: int
    end: int
    technology: str
    #: The documents this mention points at. A technology name points at all of the
    #: technology's documents; a term points at the one article that is its home.
    keys: tuple[str, ...]
    #: True when the name is the technology's own (or its title), not an alias bound
    #: to a single article.
    names_technology: bool
    #: More than one technology claims this name. Never silently resolved.
    ambiguous_with: tuple[str, ...] = ()


@dataclass
class KnowledgeRegistry:
    entries: tuple[KnowledgeEntry, ...] = ()
    _by_name: dict[str, list[KnowledgeEntry]] = field(default_factory=dict, repr=False)

    def __post_init__(self) -> None:
        for entry in self.entries:
            for name in entry.names:
                self._by_name.setdefault(name_key(name), []).append(entry)

    # -- loading --------------------------------------------------------------------

    @classmethod
    def load(cls, session: Session) -> KnowledgeRegistry:
        """The registry of the documents that are current right now."""
        rows = session.execute(
            select(
                KnowledgeDocument.canonical_key,
                KnowledgeDocument.title,
                KnowledgeDocument.technology,
                KnowledgeDocument.topic,
                KnowledgeDocument.extra,
            )
            .where(KnowledgeDocument.is_current.is_(True))
            .order_by(KnowledgeDocument.canonical_key)
        ).all()
        entries = []
        for key, title, technology, topic, extra in rows:
            extra = extra or {}
            entries.append(
                KnowledgeEntry(
                    key=key,
                    title=title,
                    technology=(technology or title),
                    aliases=tuple(str(alias) for alias in extra.get("aliases", [])),
                    role=str(extra.get("role") or "detail"),
                    topic=topic,
                    technology_aliases=tuple(
                        str(alias) for alias in extra.get("technology_aliases", [])
                    ),
                    definition_aliases=tuple(
                        str(alias) for alias in extra.get("definition_aliases", [])
                    ),
                )
            )
        return cls(entries=tuple(entries))

    # -- identity --------------------------------------------------------------------

    @property
    def technologies(self) -> tuple[str, ...]:
        return tuple(dict.fromkeys(entry.technology for entry in self.entries))

    def keys_of(self, technology: str) -> tuple[str, ...]:
        wanted = technology.casefold()
        return tuple(entry.key for entry in self.entries if entry.technology.casefold() == wanted)

    def overview_of(self, technology: str) -> KnowledgeEntry | None:
        wanted = technology.casefold()
        return next(
            (
                entry
                for entry in self.entries
                if entry.technology.casefold() == wanted and entry.role == "overview"
            ),
            None,
        )

    def related_overviews(self, keys: tuple[str, ...], *, limit: int = 3) -> tuple[str, ...]:
        """The overviews of the other technologies that share a topic with ``keys``.

        A question that sets terms of two technologies side by side ("metrics, logs and
        traces") is often answered best by the article that compares them, which is the
        overview of the topic and belongs to neither term. The topic is the author's own
        grouping, so this adds only what the author put beside the articles already found.
        """
        topics = {
            entry.topic
            for entry in self.entries
            if entry.key in keys and entry.topic and entry.topic != "cloud-platform"
        }
        found = [
            entry.key
            for entry in self.entries
            if entry.role == "overview" and entry.topic in topics and entry.key not in keys
        ]
        return tuple(found[:limit])

    def entry(self, key: str) -> KnowledgeEntry | None:
        return next((entry for entry in self.entries if entry.key == key), None)

    def lookup(self, name: str) -> list[KnowledgeEntry]:
        """The documents a bare name denotes, or none. Exact identity only."""
        folded = name_key(normalize_question(name))
        if not folded:
            return []
        hits = self._by_name.get(folded)
        if hits:
            return list(hits)
        # An attached Hebrew prefix: "ברדיס", "הקפקא", "בRedis".
        stripped = name_key(strip_hebrew_prefix(normalize_question(name)))
        if stripped and stripped != folded:
            return list(self._by_name.get(stripped, []))
        return []

    def definition_entry(self, name: str) -> KnowledgeEntry | None:
        """The overview a bare "what is <name>?" is answered by, for a definition-only name."""
        wanted = {
            key
            for key in (
                name_key(normalize_question(name)),
                name_key(strip_hebrew_prefix(normalize_question(name))),
            )
            if key
        }
        if not wanted:
            return None
        return next(
            (
                entry
                for entry in self.entries
                if wanted & {name_key(alias) for alias in entry.definition_aliases}
            ),
            None,
        )

    def resolve(self, name: str) -> Mention | None:
        """One name to one mention, or None when it denotes nothing here."""
        hits = self.lookup(name)
        if not hits:
            return None
        return self._mention(name, 0, len(name), hits)

    # -- finding names in running text -----------------------------------------------

    def mentions(self, text: str) -> list[Mention]:
        """Every known name in ``text``, longest first, without overlaps."""
        normalized = normalize_question(text)
        tokens = [(m.group(0), m.start(), m.end()) for m in _TOKEN.finditer(normalized)]
        found: list[Mention] = []
        taken: set[int] = set()
        for width in range(min(_MAX_NGRAM, len(tokens)), 0, -1):
            for index in range(len(tokens) - width + 1):
                span = range(index, index + width)
                if any(position in taken for position in span):
                    continue
                words = [token for token, _, _ in tokens[index : index + width]]
                hits = self._match(words)
                if not hits:
                    continue
                start, end = tokens[index][1], tokens[index + width - 1][2]
                found.append(self._mention(normalized[start:end], start, end, hits))
                taken.update(span)
        return sorted(found, key=lambda mention: mention.start)

    def _match(self, words: list[str]) -> list[KnowledgeEntry]:
        joined = name_key(" ".join(words))
        if joined in self._by_name:
            return self._by_name[joined]
        # An English plural: "hash slots" for the term "hash slot".
        last = words[-1]
        if len(last) > 3 and last.lower().endswith("s") and not last.lower().endswith("ss"):
            singular = name_key(" ".join([*words[:-1], last[:-1]]))
            if singular in self._by_name:
                return self._by_name[singular]
        first = words[0]
        # "בRedis": a Hebrew prefix glued to a Latin name.
        glued = _HEBREW_PREFIX_BEFORE_LATIN.sub("", first)
        if glued != first:
            candidate = name_key(" ".join([glued, *words[1:]]))
            if candidate in self._by_name:
                return self._by_name[candidate]
        # "ברדיס": a Hebrew prefix on a Hebrew name. Skipped for stop-word-sized tokens.
        if re.fullmatch(r"[א-ת]+", first):
            stripped = strip_hebrew_prefix(first)
            if stripped != first:
                candidate = name_key(" ".join([stripped, *words[1:]]))
                if candidate in self._by_name:
                    return self._by_name[candidate]
        return []

    def _mention(self, text: str, start: int, end: int, hits: list[KnowledgeEntry]) -> Mention:
        technologies = list(dict.fromkeys(entry.technology for entry in hits))
        primary = technologies[0]
        in_primary = [entry for entry in hits if entry.technology == primary]
        folded = name_key(text) or name_key(strip_hebrew_prefix(text))
        stripped = name_key(strip_hebrew_prefix(text))
        wanted = {name for name in (folded, stripped) if name}
        # A name belongs to the technology when it is the technology's own name, a title,
        # or one of the technology's declared aliases ("רדיס", "k8s"). An ordinary alias
        # names a term, and a term points at the one article that is its home.
        owns_name = any(
            wanted
            & {
                name_key(entry.technology),
                name_key(entry.title),
                *(name_key(alias) for alias in entry.technology_aliases),
            }
            for entry in in_primary
        )
        if owns_name:
            keys = self.keys_of(primary)
        else:
            keys = tuple(dict.fromkeys(entry.key for entry in in_primary))
        return Mention(
            text=text,
            start=start,
            end=end,
            technology=primary,
            keys=keys,
            names_technology=owns_name,
            ambiguous_with=tuple(technologies[1:]),
        )

    # -- near misses -------------------------------------------------------------------

    def near_misses(self, name: str, *, limit: int = 3) -> list[str]:
        """Known technology names within a small edit distance of ``name``.

        Offered as a question ("האם התכוונת ל־Redis?"). A typo is not permission to
        answer about the product it resembles: "Reddis" is probably Redis, and
        "Valkey" is not.
        """
        target = name_key(strip_hebrew_prefix(normalize_question(name)))
        if len(target) < 4:
            return []
        scored: list[tuple[int, str]] = []
        for technology in self.technologies:
            candidate = name_key(technology)
            if abs(len(candidate) - len(target)) > 2 or len(candidate) < 4:
                continue
            distance = _edit_distance(target, candidate, limit=2)
            if distance is not None and distance <= (1 if len(target) <= 5 else 2):
                scored.append((distance, technology))
        return [technology for _, technology in sorted(scored)[:limit]]


def _edit_distance(a: str, b: str, *, limit: int) -> int | None:
    """Levenshtein distance, or None once it is certain to exceed ``limit``."""
    if abs(len(a) - len(b)) > limit:
        return None
    previous = list(range(len(b) + 1))
    for i, char_a in enumerate(a, start=1):
        current = [i]
        for j, char_b in enumerate(b, start=1):
            current.append(
                min(
                    previous[j] + 1,
                    current[j - 1] + 1,
                    previous[j - 1] + (char_a != char_b),
                )
            )
        if min(current) > limit:
            return None
        previous = current
    return previous[-1] if previous[-1] <= limit else None


def unknown_names(text: str, registry: KnowledgeRegistry) -> list[str]:
    """Product-looking Latin names in ``text`` that the library knows nothing about.

    Conservative on purpose: only a capitalised or camel-cased Latin word of four
    letters or more, not inside a name the registry recognised, and not one of the
    generic technical terms every article uses. Used to refuse "how does Memcached
    evict keys?" rather than answer it from the nearest article about something else.
    """
    normalized = normalize_question(text)
    covered = [(m.start, m.end) for m in registry.mentions(normalized)]
    unknown: list[str] = []
    for match in re.finditer(
        r"(?<![A-Za-z0-9])([A-Za-z][A-Za-z0-9]{3,})(?![A-Za-z0-9])", normalized
    ):
        word = match.group(1)
        if word.casefold() in GENERIC_TERMS:
            continue
        if any(start <= match.start() and match.end() <= end for start, end in covered):
            continue
        if not (word[0].isupper() or any(char.isupper() for char in word[1:])):
            continue
        unknown.append(word)
    return list(dict.fromkeys(unknown))


__all__ = [
    "GENERIC_TERMS",
    "KnowledgeEntry",
    "KnowledgeRegistry",
    "Mention",
    "unknown_names",
]
