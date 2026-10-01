"""Stable identities for sites, circuits and pairs.

**A site** is its source key, as the source spells it (Unicode-normalised and
trimmed). The configured source has no separate display label, so the key is
also what is shown.

**A pair** is unordered: ``A <-> B`` and ``B <-> A`` are one pair. Its public id
is a short hash of the two site keys in canonical order, so it survives a
database rebuild and needs no escaping in a URL.

**A circuit** is its line label *within its pair*. The demo's labels happen to
be unique across the whole inventory, but a source that numbers lines per pair
(``DATA-01`` on every pair, as the Phase 20 references show) would collide on a
global key and collapse real circuits into one. Scoping by pair is correct for
both, and the price is explicit: a label that moves to another pair is a
different circuit, which physically it is.
"""

from __future__ import annotations

import hashlib
import json
import unicodedata

#: `dci_sites.site_key` and `dci_links.link_key` column widths.
SITE_KEY_MAX = 64
LINK_KEY_MAX = 128
LINE_LABEL_MAX = 128


def clean_label(value: object) -> str:
    """Source text as an identity: NFC, trimmed. Numbers keep their integer form."""
    if isinstance(value, float) and value.is_integer():
        value = int(value)
    return unicodedata.normalize("NFC", str(value)).strip() if value is not None else ""


def canonical_pair(site_x: str, site_y: str) -> tuple[str, str]:
    return (site_x, site_y) if site_x <= site_y else (site_y, site_x)


def pair_id(site_a: str, site_b: str) -> str:
    first, second = canonical_pair(site_a, site_b)
    digest = hashlib.sha256(json.dumps([first, second], ensure_ascii=False).encode("utf-8"))
    return digest.hexdigest()[:16]


def link_key(site_a: str, site_b: str, line: str) -> str:
    first, second = canonical_pair(site_a, site_b)
    key = json.dumps([first, second, line], ensure_ascii=False, separators=(",", ":"))
    if len(key) <= LINK_KEY_MAX:
        return key
    # Deterministic and still unique; the readable labels stay in metadata.
    return "sha256:" + hashlib.sha256(key.encode("utf-8")).hexdigest()


__all__ = [
    "LINE_LABEL_MAX",
    "LINK_KEY_MAX",
    "SITE_KEY_MAX",
    "canonical_pair",
    "clean_label",
    "link_key",
    "pair_id",
]
