"""Canonical text, and the digest that identifies a whole export file.

Normalisation here is deliberately *conservative*. Two messages that differ only
in an emoji, a change number or a full stop are different messages, and
collapsing them would silently merge distinct operational events.

So: Unicode composition and line-ending shape are normalised, because those
are export artefacts. Nothing else is. No lowercasing, no punctuation
stripping, no whitespace squeezing inside the body.

**Message identity does not live here.** `message_fingerprint` did - a SHA-256
over (version, timestamp, kind, sender, body) that decided whether two exports
contained the same message - and it is gone with the `fingerprint` column
migration `0027` removed. Identity is `source_key`, which is structural rather
than hashed; see `app.services.whatsapp.source_key`. Normalisation is now what it
says: canonical text, applied at comparison time, deciding nothing on its own.
"""

from __future__ import annotations

import hashlib
import unicodedata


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
    "normalize_body",
    "normalize_sender",
]
