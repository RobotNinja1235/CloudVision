"""Canonical text, and the fingerprint derived from it.

Normalisation here is deliberately *conservative*. The fingerprint decides
whether two exports contain the same message, so anything this function
removes becomes invisible to deduplication forever. Two messages that differ
only in an emoji, a change number or a full stop are different messages, and
collapsing them would silently merge distinct operational events.

So: Unicode composition and line-ending shape are normalised, because those
are export artefacts. Nothing else is. No lowercasing, no punctuation
stripping, no whitespace squeezing inside the body.
"""

from __future__ import annotations

import hashlib
import json
import unicodedata
from datetime import UTC

from app.services.whatsapp.types import (
    FINGERPRINT_VERSION,
    WhatsAppMessageKind,
)


def normalize_body(value: str) -> str:
    """Canonical message body.

    Only three things happen:

    * NFC composition, so a Hebrew word typed with combining marks hashes
      identically to the same word in composed form;
    * CRLF/CR become LF, because that varies with the exporting platform
      rather than with what anybody wrote;
    * leading and trailing whitespace on the whole body is trimmed, which is
      a line-joining artefact.

    Internal spacing, blank lines, punctuation, emoji, URLs and record
    numbers survive exactly.
    """
    text = unicodedata.normalize("NFC", value)
    text = text.replace("\r\n", "\n").replace("\r", "\n")
    return text.strip()


def normalize_sender(value: str | None) -> str | None:
    """Canonical sender text.

    NFC and edge trimming, nothing more. No phone normalisation and no
    identity resolution: "Dana" and "Dana Levi" and "+972 50-000-0000" may
    well be one person, but deciding that is not ingestion's job, and a wrong
    guess would merge two colleagues permanently.
    """
    if value is None:
        return None
    cleaned = unicodedata.normalize("NFC", value).strip()
    return cleaned or None


def message_fingerprint(
    *,
    timestamp,  # noqa: ANN001 - datetime, kept loose so tests can pass any tz
    kind: WhatsAppMessageKind,
    sender_normalized: str | None,
    body_normalized: str,
) -> str:
    """SHA-256 over the canonical semantic payload.

    The payload contains only what makes a message *itself*. Nothing about
    where it was seen - no file name, no file hash, no import id, no message
    index, no line number, no ingestion time. Including any of those would
    give the same message a different identity in every export, which is
    precisely the deduplication this exists to provide.

    The timestamp is normalised to UTC first, so an export read under one
    configured timezone and re-read under another still resolves to the same
    instant when it genuinely is one.
    """
    payload = {
        "version": FINGERPRINT_VERSION,
        "timestamp": timestamp.astimezone(UTC).isoformat(),
        "kind": kind.value,
        "sender": sender_normalized,
        "body": body_normalized,
    }
    # sort_keys and fixed separators make the serialisation reproducible;
    # ensure_ascii=False keeps Hebrew and emoji as themselves rather than as
    # escape sequences, so the digest is over the real text.
    serialized = json.dumps(payload, sort_keys=True, ensure_ascii=False, separators=(",", ":"))
    return hashlib.sha256(serialized.encode("utf-8")).hexdigest()


def file_sha256(path, *, chunk_size: int = 1024 * 1024) -> str:  # noqa: ANN001
    """SHA-256 of the exact file bytes, read in bounded chunks.

    This answers "have we imported this exact export content before", which
    the filename cannot: exports are routinely re-downloaded under a new
    name, and a rename does not make the conversation new.
    """
    digest = hashlib.sha256()
    with open(path, "rb") as handle:  # noqa: PTH123 - streaming read
        while chunk := handle.read(chunk_size):
            digest.update(chunk)
    return digest.hexdigest()


__all__ = [
    "file_sha256",
    "message_fingerprint",
    "normalize_body",
    "normalize_sender",
]
