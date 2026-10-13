"""Reading a knowledge pack off local disk, and refusing a bad one whole.

A pack is a directory:

.. code-block:: text

    cloud-technologies/
        manifest.json
        postgresql-overview.md
        kafka-basics.md

``manifest.json`` names the pack and describes each document. Everything about
this format is chosen so the same directory produces the same rows every time
it is read: paths are resolved relative to the pack, bodies are normalised
before hashing, and the pack hash covers the manifest and every body, so two
directories with identical content are the same pack even if one was copied
through a different machine.

**Validation is whole-pack and happens before anything is written.** A manifest
that names a missing file, a path that climbs out of the directory, a duplicate
canonical key, an unreadable body - each aborts the read with an error naming
what is wrong. Importing eight documents and failing on the ninth would leave a
reference library nobody can reason about, so the reader either produces the
whole pack or raises.

**Nothing here touches the network.** The functions in this module open files
and hash bytes. ``source_reference`` may well contain a URL, because citing
where a summary came from is the honest thing to do, but it is stored as text
and never resolved - not at import, not at query time, not ever.
"""

from __future__ import annotations

import hashlib
import json
import unicodedata
from dataclasses import dataclass, field
from datetime import date
from pathlib import Path
from typing import Any

from app.services.knowledge.exceptions import KnowledgePackError
from app.services.textnorm import name_key

#: What a pack may contain. Markdown keeps its heading structure through
#: chunking; plain text is for notes that never had any.
SUPPORTED_SUFFIXES: frozenset[str] = frozenset({".md", ".txt"})

MANIFEST_NAME = "manifest.json"

#: The manifest keys a document entry may carry. Anything else is refused
#: rather than ignored: a typo in `licence` should not silently drop the
#: licence, and a field nobody implemented should not look as though it worked.
DOCUMENT_KEYS: frozenset[str] = frozenset(
    {
        "key",
        "path",
        "title",
        "topic",
        "technology",
        "source_title",
        "source_reference",
        "author",
        "organization",
        "license",
        "license_note",
        "aliases",
        "technology_aliases",
        "definition_aliases",
        "role",
    }
)

#: What a document is for. An ``overview`` is the one article a bare "what is X?"
#: is answered from; a ``detail`` article goes deep on one aspect and is found by
#: its own terms. A technology has at most one overview.
ROLES: frozenset[str] = frozenset({"overview", "detail"})
DEFAULT_ROLE = "detail"

#: Limits on the alias list, so a typo cannot turn one article into a catch-all.
MAX_ALIASES = 60
MAX_ALIAS_LENGTH = 64

MANIFEST_KEYS: frozenset[str] = frozenset(
    {"pack_id", "pack_version", "prepared_at", "documents", "retired", "defaults"}
)


@dataclass(frozen=True)
class PackDocument:
    """One document, read and ready to be compared with what is stored."""

    canonical_key: str
    title: str
    body: str
    content_hash: str
    topic: str | None = None
    technology: str | None = None
    source_title: str | None = None
    source_reference: str | None = None
    author: str | None = None
    organization: str | None = None
    license: str | None = None
    license_note: str | None = None
    #: Other names the same subject goes by: spellings, transliterations, product
    #: families, and the terms an article is the home of ("TTL", "PKCE"). They are
    #: how a question finds the article before any similarity ranking happens.
    aliases: tuple[str, ...] = ()
    #: Other names of the *technology itself* - spellings, transliterations, the product
    #: family ("רדיס", "k8s"). Only an overview carries them, because only an overview
    #: speaks for the whole technology; an ``aliases`` entry on any article is a term
    #: whose home is that one article.
    technology_aliases: tuple[str, ...] = ()
    #: Names that identify this overview as the answer to a *bare definition* only
    #: ("מה זה פעילות?"). Everyday words of the product - the names of its records - are
    #: asked about all day in the company's own questions, so they must never route a
    #: question to an article; asked "what is it?", they should.
    definition_aliases: tuple[str, ...] = ()
    role: str = DEFAULT_ROLE

    @property
    def editorial_hash(self) -> str:
        """A hash of everything about the document that is not its body.

        A correction to a source reference, a licence or an alias list changes what
        a reader is told even though the text did not move, so it has to be able to
        produce a new version. The body hash alone could not.
        """
        return editorial_hash(
            title=self.title,
            topic=self.topic,
            technology=self.technology,
            source_title=self.source_title,
            source_reference=self.source_reference,
            author=self.author,
            organization=self.organization,
            license=self.license,
            license_note=self.license_note,
            aliases=self.aliases,
            technology_aliases=self.technology_aliases,
            definition_aliases=self.definition_aliases,
            role=self.role,
        )


def editorial_hash(
    *,
    title: str | None,
    topic: str | None,
    technology: str | None,
    source_title: str | None,
    source_reference: str | None,
    author: str | None,
    organization: str | None,
    license: str | None,  # noqa: A002 - the manifest key
    license_note: str | None,
    aliases: tuple[str, ...] | list[str],
    role: str | None,
    technology_aliases: tuple[str, ...] | list[str] = (),
    definition_aliases: tuple[str, ...] | list[str] = (),
) -> str:
    payload = {
        "title": title or "",
        "topic": topic or "",
        "technology": technology or "",
        "source_title": source_title or "",
        "source_reference": source_reference or "",
        "author": author or "",
        "organization": organization or "",
        "license": license or "",
        "license_note": license_note or "",
        "aliases": sorted({alias.casefold() for alias in aliases}),
        "role": role or DEFAULT_ROLE,
    }
    if technology_aliases:
        # Only present when there are some, so a document without them keeps the hash it
        # had before the field existed and does not read as edited.
        payload["technology_aliases"] = sorted({alias.casefold() for alias in technology_aliases})
    if definition_aliases:
        payload["definition_aliases"] = sorted({alias.casefold() for alias in definition_aliases})
    encoded = json.dumps(payload, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(encoded.encode("utf-8")).hexdigest()


@dataclass(frozen=True)
class KnowledgePack:
    """A validated pack. Every document in it is importable."""

    pack_id: str
    pack_version: str
    manifest_hash: str
    documents: tuple[PackDocument, ...]
    #: Keys the pack withdraws deliberately. Absence is never enough - a
    #: document can vanish from a manifest because somebody forgot it.
    retired_keys: tuple[str, ...] = ()
    prepared_at: date | None = None
    warnings: tuple[str, ...] = field(default_factory=tuple)


def normalize_body(text: str) -> str:
    """Canonical body text.

    Unicode composition and line endings only - the same conservatism the
    WhatsApp normaliser uses, and for the same reason. Anything removed here
    becomes invisible to change detection forever, so a document that differs
    only in trailing whitespace is still a different document.
    """
    return unicodedata.normalize("NFC", text.replace("\r\n", "\n").replace("\r", "\n")).strip()


def content_hash(body: str) -> str:
    return hashlib.sha256(normalize_body(body).encode("utf-8")).hexdigest()


def _read_manifest(directory: Path) -> dict[str, Any]:
    path = directory / MANIFEST_NAME
    if not path.is_file():
        raise KnowledgePackError(f"{MANIFEST_NAME} is missing from the pack")
    try:
        loaded = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError) as exc:
        raise KnowledgePackError(f"{MANIFEST_NAME} could not be read") from exc
    except json.JSONDecodeError as exc:
        raise KnowledgePackError(f"{MANIFEST_NAME} is not valid JSON: {exc.msg}") from exc
    if not isinstance(loaded, dict):
        raise KnowledgePackError(f"{MANIFEST_NAME} must contain a JSON object")

    unknown = set(loaded) - MANIFEST_KEYS
    if unknown:
        raise KnowledgePackError(f"{MANIFEST_NAME} has unknown keys: {sorted(unknown)}")
    return loaded


def _resolve(directory: Path, relative: str) -> Path:
    """Resolve a document path *inside* the pack, and nowhere else.

    A manifest is a file somebody hands you, so ``../../etc/passwd`` is a thing
    it can say. The resolved path has to still be under the pack directory.
    """
    candidate = (directory / relative).resolve()
    root = directory.resolve()
    if root != candidate and root not in candidate.parents:
        raise KnowledgePackError(f"document path escapes the pack: {relative!r}")
    if candidate.suffix.lower() not in SUPPORTED_SUFFIXES:
        raise KnowledgePackError(
            f"unsupported document type {candidate.suffix!r} for {relative!r}; "
            f"expected one of {sorted(SUPPORTED_SUFFIXES)}"
        )
    if not candidate.is_file():
        raise KnowledgePackError(f"document file is missing: {relative!r}")
    return candidate


def _text_or_none(entry: dict[str, Any], key: str) -> str | None:
    value = entry.get(key)
    if value is None:
        return None
    if not isinstance(value, str):
        raise KnowledgePackError(f"{key!r} must be a string")
    cleaned = value.strip()
    return cleaned or None


def _aliases(entry: dict[str, Any], key: str, field_name: str = "aliases") -> tuple[str, ...]:
    """An alias list of one document: strings, short, de-duplicated, in order."""
    raw = entry.get(field_name)
    if raw is None:
        return ()
    if not isinstance(raw, list) or any(not isinstance(item, str) for item in raw):
        raise KnowledgePackError(f"document {key!r}: {field_name!r} must be a list of strings")
    cleaned: list[str] = []
    seen: set[str] = set()
    for item in raw:
        alias = " ".join(item.split())
        if not alias:
            continue
        if len(alias) > MAX_ALIAS_LENGTH:
            raise KnowledgePackError(
                f"document {key!r}: alias {alias[:20]!r}... is longer than {MAX_ALIAS_LENGTH}"
            )
        folded = name_key(alias)
        if not folded:
            raise KnowledgePackError(
                f"document {key!r}: alias {alias!r} in {field_name!r} has no letters or digits"
            )
        if folded in seen:
            continue
        seen.add(folded)
        cleaned.append(alias)
    if len(cleaned) > MAX_ALIASES:
        raise KnowledgePackError(f"document {key!r}: more than {MAX_ALIASES} in {field_name!r}")
    return tuple(cleaned)


def _check_identities(documents: list[PackDocument]) -> None:
    """Names must mean one thing, and a technology has one overview.

    An alias that two *different* technologies claim would send a question to
    whichever article was read last, which is the silent behaviour this pipeline
    exists to avoid. The same alias on two articles of one technology is the normal
    case - "Redis" names the whole family - and is allowed.
    """
    owners: dict[str, dict[str, str]] = {}
    for document in documents:
        technology = (document.technology or document.title).casefold()
        names = [
            document.technology,
            document.title,
            *document.aliases,
            *document.technology_aliases,
            *document.definition_aliases,
        ]
        for name in names:
            folded = name_key(name)
            if folded:
                owners.setdefault(folded, {}).setdefault(technology, document.canonical_key)
    for folded, by_technology in owners.items():
        if len(by_technology) > 1:
            keys = sorted(by_technology.values())
            raise KnowledgePackError(
                f"the name {folded!r} is claimed by different technologies: {keys}"
            )

    overviews: dict[str, str] = {}
    for document in documents:
        if document.role != "overview":
            continue
        technology = (document.technology or document.title).casefold()
        if technology in overviews:
            raise KnowledgePackError(
                f"technology {document.technology!r} has two overviews: "
                f"{overviews[technology]!r} and {document.canonical_key!r}"
            )
        overviews[technology] = document.canonical_key


def _parse_date(value: Any, label: str) -> date | None:
    if value is None:
        return None
    if not isinstance(value, str):
        raise KnowledgePackError(f"{label} must be an ISO date string")
    try:
        return date.fromisoformat(value)
    except ValueError as exc:
        raise KnowledgePackError(f"{label} is not an ISO date: {value!r}") from exc


def read_pack(directory: Path) -> KnowledgePack:
    """Read and validate a pack. Raises rather than returning a partial one."""
    if not directory.is_dir():
        raise KnowledgePackError("the pack path is not a directory")

    manifest = _read_manifest(directory)

    pack_id = _text_or_none(manifest, "pack_id")
    pack_version = _text_or_none(manifest, "pack_version")
    if not pack_id or not pack_version:
        raise KnowledgePackError(f"{MANIFEST_NAME} must declare pack_id and pack_version")

    prepared_at = _parse_date(manifest.get("prepared_at"), "prepared_at")

    defaults = manifest.get("defaults") or {}
    if not isinstance(defaults, dict):
        raise KnowledgePackError("'defaults' must be an object")
    unknown_defaults = set(defaults) - DOCUMENT_KEYS
    if unknown_defaults:
        raise KnowledgePackError(f"'defaults' has unknown keys: {sorted(unknown_defaults)}")

    entries = manifest.get("documents")
    if not isinstance(entries, list) or not entries:
        raise KnowledgePackError(f"{MANIFEST_NAME} must list at least one document")

    documents: list[PackDocument] = []
    seen: set[str] = set()
    warnings: list[str] = []

    for position, raw in enumerate(entries, start=1):
        if not isinstance(raw, dict):
            raise KnowledgePackError(f"document {position} is not an object")
        unknown = set(raw) - DOCUMENT_KEYS
        if unknown:
            raise KnowledgePackError(f"document {position} has unknown keys: {sorted(unknown)}")

        entry: dict[str, Any] = {**defaults, **raw}
        key = _text_or_none(entry, "key")
        relative = _text_or_none(entry, "path")
        if not key or not relative:
            raise KnowledgePackError(f"document {position} must declare 'key' and 'path'")
        if key in seen:
            # Two entries claiming one identity have no resolution order that
            # is not arbitrary, and last-write-wins would be exactly the silent
            # behaviour this pipeline exists to avoid.
            raise KnowledgePackError(f"duplicate canonical key in the manifest: {key!r}")
        seen.add(key)

        path = _resolve(directory, relative)
        try:
            body = normalize_body(path.read_text(encoding="utf-8"))
        except (OSError, UnicodeDecodeError) as exc:
            raise KnowledgePackError(f"document {key!r} could not be read as UTF-8") from exc
        if not body:
            raise KnowledgePackError(f"document {key!r} is empty")

        title = _text_or_none(entry, "title") or _title_from(body, fallback=path.stem)
        licence = _text_or_none(entry, "license")
        if licence is None:
            # Not fatal - internal notes often have no licence to state - but
            # worth saying out loud, because "nobody recorded it" and "it is
            # unrestricted" look identical once it is stored.
            warnings.append(f"{key}: no licence recorded")

        role = _text_or_none(entry, "role") or DEFAULT_ROLE
        if role not in ROLES:
            raise KnowledgePackError(f"document {key!r}: role must be one of {sorted(ROLES)}")

        documents.append(
            PackDocument(
                canonical_key=key,
                title=title,
                body=body,
                content_hash=content_hash(body),
                topic=_text_or_none(entry, "topic"),
                technology=_text_or_none(entry, "technology"),
                source_title=_text_or_none(entry, "source_title"),
                source_reference=_text_or_none(entry, "source_reference"),
                author=_text_or_none(entry, "author"),
                organization=_text_or_none(entry, "organization"),
                license=licence,
                license_note=_text_or_none(entry, "license_note"),
                aliases=_aliases(entry, key),
                technology_aliases=_aliases(entry, key, "technology_aliases"),
                definition_aliases=_aliases(entry, key, "definition_aliases"),
                role=role,
            )
        )

    for document in documents:
        if (document.technology_aliases or document.definition_aliases) and (
            document.role != "overview"
        ):
            raise KnowledgePackError(
                f"document {document.canonical_key!r}: 'technology_aliases' and "
                "'definition_aliases' belong on an overview; an article that is not one "
                "names terms through 'aliases'"
            )

    _check_identities(documents)

    retired = manifest.get("retired") or []
    if not isinstance(retired, list) or any(not isinstance(item, str) for item in retired):
        raise KnowledgePackError("'retired' must be a list of canonical keys")
    retired_keys = tuple(dict.fromkeys(item.strip() for item in retired if item.strip()))

    overlap = sorted(set(retired_keys) & seen)
    if overlap:
        raise KnowledgePackError(
            f"these keys are both imported and retired by the same pack: {overlap}"
        )

    return KnowledgePack(
        pack_id=pack_id,
        pack_version=pack_version,
        manifest_hash=_pack_hash(manifest, documents, retired_keys),
        documents=tuple(documents),
        retired_keys=retired_keys,
        prepared_at=prepared_at,
        warnings=tuple(warnings),
    )


def _title_from(body: str, *, fallback: str) -> str:
    """The first Markdown heading, or the filename.

    A document with no title is still worth importing; giving it the filename
    is better than refusing it, and better than an empty string that renders as
    a blank row in every list.
    """
    for line in body.splitlines():
        stripped = line.strip()
        if stripped.startswith("#"):
            heading = stripped.lstrip("#").strip()
            if heading:
                return heading[:512]
        if stripped:
            break
    return fallback[:512]


def _pack_hash(
    manifest: dict[str, Any],
    documents: list[PackDocument],
    retired: tuple[str, ...],
) -> str:
    """One hash over the pack's identity, its bodies and its retirements.

    Content, not file metadata: copying a pack between machines changes every
    modification time and none of what it says. Two directories that mean the
    same thing hash the same, which is what makes a re-import recognisable.
    """
    payload = {
        "pack_id": manifest.get("pack_id"),
        "pack_version": manifest.get("pack_version"),
        "prepared_at": manifest.get("prepared_at"),
        "documents": sorted(
            (document.canonical_key, document.content_hash, document.editorial_hash)
            for document in documents
        ),
        "retired": sorted(retired),
    }
    encoded = json.dumps(payload, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(encoded.encode("utf-8")).hexdigest()


__all__ = [
    "DEFAULT_ROLE",
    "DOCUMENT_KEYS",
    "MANIFEST_NAME",
    "ROLES",
    "SUPPORTED_SUFFIXES",
    "KnowledgePack",
    "PackDocument",
    "content_hash",
    "editorial_hash",
    "normalize_body",
    "read_pack",
]
