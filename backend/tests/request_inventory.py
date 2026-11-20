"""The inventory of request templates a test session exercised (brief #2, section 31).

Every URL the suite sent through the transport, grouped by what it asks: the table, the exact set of
fields, the display mode and the *shape* of the query (timestamps and identities masked). The
file is evidence of coverage, not a test: a template that the suite never sends is not covered by
the wire rules in :mod:`app.services.servicenow.request_rules` either.
"""

from __future__ import annotations

import json
from collections import Counter
from urllib.parse import parse_qsl, urlsplit

from app.core.paths import REPO_ROOT
from app.services.servicenow.client import query_shape

OUTPUT = REPO_ROOT / ".runtime" / "evidence" / "request_inventory_from_tests.json"


def templates(urls: list[str]) -> list[dict[str, object]]:
    counts: Counter[tuple[str, str, str, str, str]] = Counter()
    for url in urls:
        parts = urlsplit(url)
        values = dict(parse_qsl(parts.query, keep_blank_values=True))
        counts[
            (
                parts.path.rsplit("/", 1)[-1] if "/table/" in parts.path else parts.path,
                values.get("sysparm_fields", ""),
                values.get("sysparm_display_value", ""),
                query_shape(values.get("sysparm_query")) or "",
                values.get("sysparm_limit", ""),
            )
        ] += 1
    return [
        {
            "table": table,
            "fields": fields.split(",") if fields else [],
            "display_value": display,
            "query_shape": shape,
            "limit": limit,
            "sent_times_in_session": count,
        }
        for (table, fields, display, shape, limit), count in sorted(counts.items())
    ]


def write_inventory(urls: list[str]) -> None:
    OUTPUT.parent.mkdir(parents=True, exist_ok=True)
    payload = {"requests_seen": len(urls), "templates": templates(urls)}
    OUTPUT.write_text(json.dumps(payload, ensure_ascii=False, indent=1), encoding="utf-8")
