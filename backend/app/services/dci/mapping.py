"""Rows to a candidate DCI inventory - or a reason it cannot be published.

Pure: no database, no network, no clock. Everything a publication decision
depends on is decided here, so it can be tested row by row.

What is rejected, and why rejection rather than repair:

* **An unknown line type.** Guessing DATA would put an OOB circuit into the
  family that decides whether production traffic is at risk.
* **A row without a site, a peer or a line.** A circuit that cannot be named
  cannot be tracked; skipping it would make it vanish and, after the grace
  period, deactivate.
* **A line reported with two families.** One circuit, two meanings.
* **A site count other than the deployment's.** Missing sites are not invented
  and extra sites are not dropped to make the number fit.
* **An unparseable or far-future sample time.**

What is *not* rejected: an unrecognised status value. The line exists and its
family is known; only its state is not, and that is exactly what ``UNKNOWN`` is
for. The run is still published and the value is counted in diagnostics.
"""

from __future__ import annotations

import hashlib
import json
from collections import defaultdict
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from typing import Any

from app.services.dci import contract, identity
from app.services.dci.config import DciSourceConfig
from app.services.dci.source import SourceInventory

#: How far ahead of our own clock a source sample may be stamped before it is
#: treated as invalid rather than as clock skew.
MAX_FUTURE_SKEW = timedelta(minutes=5)


@dataclass(frozen=True)
class CandidateLink:
    key: str
    #: Canonical order: `site_a <= site_b`.
    site_a: str
    site_b: str
    line: str
    family: str
    status: str
    observed_at: datetime
    #: Safe source labels, for diagnosing how the identity was formed.
    labels: dict[str, Any]
    payload_hash: str

    @property
    def pair(self) -> tuple[str, str]:
        return (self.site_a, self.site_b)


@dataclass(frozen=True)
class Candidate:
    queried_at: datetime
    sites: tuple[str, ...]
    links: tuple[CandidateLink, ...]
    rows_seen: int
    diagnostics: dict[str, int] = field(default_factory=dict)

    @property
    def pairs(self) -> dict[tuple[str, str], list[CandidateLink]]:
        grouped: dict[tuple[str, str], list[CandidateLink]] = defaultdict(list)
        for link in self.links:
            grouped[link.pair].append(link)
        return dict(grouped)


@dataclass(frozen=True)
class Rejection:
    kind: str
    detail: str
    rows_seen: int
    diagnostics: dict[str, int] = field(default_factory=dict)


def build_candidate(inventory: SourceInventory, config: DciSourceConfig) -> Candidate | Rejection:
    fields = config.fields
    rows_seen = len(inventory.rows)
    diagnostics: dict[str, int] = defaultdict(int)

    def reject(kind: str, detail: str) -> Rejection:
        return Rejection(kind, detail, rows_seen, dict(diagnostics))

    needed = [fields[role] for role in ("site", "peer", "line", "type", "status")]
    if "time" in fields:
        needed.append(fields["time"])
    missing_fields = [name for name in needed if name not in inventory.field_names]
    if missing_fields:
        return reject(
            contract.ERROR_RESPONSE_MALFORMED,
            "the source returned no field named " + ", ".join(repr(n) for n in missing_fields),
        )

    by_key: dict[str, list[tuple[datetime, str, str, dict[str, Any]]]] = defaultdict(list)
    endpoints: dict[str, tuple[str, str, str]] = {}
    for row in inventory.rows:
        site = identity.clean_label(row.get(fields["site"]))
        peer = identity.clean_label(row.get(fields["peer"]))
        line = identity.clean_label(row.get(fields["line"]))
        if not site or not peer or not line:
            return reject(
                contract.ERROR_LINE_IDENTITY_INVALID, "a row has no site, peer or line value"
            )
        if site == peer:
            return reject(
                contract.ERROR_LINE_IDENTITY_INVALID,
                "a row names the same site at both ends of a line",
            )
        if max(len(site), len(peer)) > identity.SITE_KEY_MAX or len(line) > identity.LINE_LABEL_MAX:
            return reject(contract.ERROR_LINE_IDENTITY_INVALID, "a site or line label is too long")

        raw_type = identity.clean_label(row.get(fields["type"]))
        family = config.family_values.get(raw_type.casefold())
        if family is None:
            return reject(
                contract.ERROR_LINE_TYPE_UNRECOGNIZED,
                f"line type {raw_type!r} is not a configured DATA or OOB value",
            )

        raw_status = identity.clean_label(row.get(fields["status"]))
        status = config.status_values.get(raw_status.casefold())
        if status is None:
            status = contract.STATUS_UNKNOWN
            diagnostics["status_unrecognized"] += 1

        if "time" in fields:
            observed_at = _parse_time(row.get(fields["time"]))
            if observed_at is None or observed_at > inventory.queried_at + MAX_FUTURE_SKEW:
                return reject(contract.ERROR_TIMESTAMP_INVALID, "a row has an invalid sample time")
        else:
            observed_at = inventory.queried_at

        first, second = identity.canonical_pair(site, peer)
        key = identity.link_key(first, second, line)
        endpoints[key] = (first, second, line)
        by_key[key].append((observed_at, status, family, {"site": site, "peer": peer}))

    links: list[CandidateLink] = []
    for key, reports in sorted(by_key.items()):
        families = {family for _, _, family, _ in reports}
        if len(families) > 1:
            return reject(
                contract.ERROR_MAPPING_AMBIGUOUS,
                f"line {endpoints[key][2]!r} is reported as both DATA and OOB",
            )
        diagnostics["duplicate_rows"] += len(reports) - 1
        latest = max(observed for observed, *_ in reports)
        statuses = {status for observed, status, _, _ in reports if observed == latest}
        if len(statuses) > 1:
            # The same circuit reported UP and DOWN at the same instant (the
            # demo lists every line once per direction). Neither is chosen.
            status = contract.STATUS_UNKNOWN
            diagnostics["status_conflicts"] += 1
        else:
            status = statuses.pop()

        first, second, line = endpoints[key]
        family = families.pop()
        orientations = sorted({(r["site"], r["peer"]) for *_, r in reports})
        labels = {"line": line, "reported_as": [list(pair) for pair in orientations]}
        payload = json.dumps(
            [key, family, status, latest.isoformat()], ensure_ascii=False, separators=(",", ":")
        )
        links.append(
            CandidateLink(
                key=key,
                site_a=first,
                site_b=second,
                line=line,
                family=family,
                status=status,
                observed_at=latest,
                labels=labels,
                payload_hash=hashlib.sha256(payload.encode("utf-8")).hexdigest(),
            )
        )

    sites = {site for link in links for site in link.pair}
    for value in inventory.site_values:
        site = identity.clean_label(value)
        if not site or len(site) > identity.SITE_KEY_MAX:
            return reject(contract.ERROR_LINE_IDENTITY_INVALID, "a site variable value is invalid")
        sites.add(site)
    if len(sites) != config.expected_site_count:
        return reject(
            contract.ERROR_SITE_COUNT_INVALID,
            f"expected {config.expected_site_count} sites, the source defines {len(sites)}",
        )

    return Candidate(
        queried_at=inventory.queried_at,
        sites=tuple(sorted(sites)),
        links=tuple(links),
        rows_seen=rows_seen,
        diagnostics=dict(diagnostics),
    )


def _parse_time(value: Any) -> datetime | None:
    """Grafana time fields are epoch milliseconds; strings are ISO-8601 with an offset."""
    if isinstance(value, bool):
        return None
    if isinstance(value, int | float):
        try:
            return datetime.fromtimestamp(value / 1000, tz=UTC)
        except (OverflowError, OSError, ValueError):
            return None
    if isinstance(value, str) and value.strip():
        try:
            parsed = datetime.fromisoformat(value.strip())
        except ValueError:
            return None
        if parsed.tzinfo is None or parsed.utcoffset() is None:
            return None
        return parsed.astimezone(UTC)
    return None


__all__ = ["MAX_FUTURE_SKEW", "Candidate", "CandidateLink", "Rejection", "build_candidate"]
