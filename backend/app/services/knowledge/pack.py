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
    }
)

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
    WhatsApp fingerprint uses, and for the same reason. Anything removed here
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
            )
        )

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
            (document.canonical_key, document.content_hash) for document in documents
        ),
        "retired": sorted(retired),
    }
    encoded = json.dumps(payload, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(encoded.encode("utf-8")).hexdigest()


__all__ = [
    "DOCUMENT_KEYS",
    "MANIFEST_NAME",
    "SUPPORTED_SUFFIXES",
    "KnowledgePack",
    "PackDocument",
    "content_hash",
    "normalize_body",
    "read_pack",
]
