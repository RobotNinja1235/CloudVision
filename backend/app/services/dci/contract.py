"""The DCI vocabulary, stated once.

Three layers use different spellings for the same facts, and this module is the
only place that maps between them:

========  ===========================  ==========================
Concept   Stored (``dci_*`` tables)    API / domain
========  ===========================  ==========================
Family    ``data``, ``OOB``            ``DATA``, ``OOB``
Status    ``up``, ``down``, ``unknown``  ``UP``, ``DOWN``, ``UNKNOWN``
========  ===========================  ==========================

The stored spellings are the accepted schema's check constraints and are not
changed here. Everything above storage speaks the upper-case form.
"""

from __future__ import annotations

from typing import Final

SOURCE_NAME: Final = "grafana"
#: The `sync_state` / `sync_runs` table name the DCI publication is recorded
#: under. Not a mirrored table - a label for "the DCI inventory".
SOURCE_TABLE: Final = "dci"

FAMILY_DATA: Final = "DATA"
FAMILY_OOB: Final = "OOB"
FAMILIES: Final = (FAMILY_DATA, FAMILY_OOB)

STATUS_UP: Final = "UP"
STATUS_DOWN: Final = "DOWN"
STATUS_UNKNOWN: Final = "UNKNOWN"
STATUSES: Final = (STATUS_UP, STATUS_DOWN, STATUS_UNKNOWN)

#: API family -> stored `dci_links.link_type`.
FAMILY_TO_STORED: Final = {FAMILY_DATA: "data", FAMILY_OOB: "OOB"}
STORED_TO_FAMILY: Final = {stored: family for family, stored in FAMILY_TO_STORED.items()}

#: API status -> stored `dci_observations.status`.
STATUS_TO_STORED: Final = {STATUS_UP: "up", STATUS_DOWN: "down", STATUS_UNKNOWN: "unknown"}
STORED_TO_STATUS: Final = {stored: status for status, stored in STATUS_TO_STORED.items()}

# --- family state ------------------------------------------------------------
#: Every present line is fresh and UP.
FAMILY_UP: Final = "UP"
#: Every present line is fresh and DOWN.
FAMILY_DOWN: Final = "DOWN"
#: Fresh evidence, both UP and DOWN lines, and at least two still UP: the family
#: has lost lines and kept its redundancy.
FAMILY_PARTIAL: Final = "PARTIAL"
#: Fresh evidence, at least one line DOWN, and exactly one still UP: the next
#: failure takes the whole family down.
FAMILY_AT_RISK: Final = "AT_RISK"
#: At least one present line has no trustworthy current state.
FAMILY_UNKNOWN: Final = "UNKNOWN"
#: The pair has no line of this family. Not a failure.
FAMILY_ABSENT: Final = "ABSENT"

# --- pair state --------------------------------------------------------------
PAIR_HEALTHY: Final = "HEALTHY"
PAIR_PARTIAL: Final = "PARTIAL"
#: A confirmed family is one line away from being completely down. The product
#: shows ``CRITICAL`` as "השבתה" (an outage); this is the state that precedes it.
PAIR_AT_RISK: Final = "AT_RISK"
PAIR_CRITICAL: Final = "CRITICAL"
PAIR_UNKNOWN: Final = "UNKNOWN"

# --- why a pair is in its state ---------------------------------------------
REASON_DATA_FAMILY_DOWN: Final = "data_family_down"
REASON_OOB_FAMILY_DOWN: Final = "oob_family_down"
REASON_ALL_FAMILIES_DOWN: Final = "all_families_down"
REASON_DATA_FAMILY_LAST_LINE: Final = "data_family_last_line"
REASON_OOB_FAMILY_LAST_LINE: Final = "oob_family_last_line"
REASON_ALL_FAMILIES_LAST_LINE: Final = "all_families_last_line"
REASON_FAMILY_UNRESOLVED: Final = "family_unresolved"
REASON_FAMILY_PARTIAL: Final = "family_partial"
REASON_ALL_UP: Final = "all_lines_up"

# --- why a line's effective state is UNKNOWN --------------------------------
UNKNOWN_NO_OBSERVATION: Final = "no_observation"
UNKNOWN_STALE: Final = "stale"
UNKNOWN_REPORTED: Final = "reported_unknown"
#: The latest accepted inventory did not list the line. It is kept through the
#: absence grace period, but its last sample says nothing about now.
UNKNOWN_MISSING: Final = "missing_from_inventory"

# --- why a run failed or was rejected ---------------------------------------
# Source access.
ERROR_NOT_CONFIGURED: Final = "not_configured"
ERROR_AUTHENTICATION: Final = "authentication_failed"
ERROR_AUTHORIZATION: Final = "authorization_failed"
ERROR_TLS: Final = "tls_error"
ERROR_TIMEOUT: Final = "timeout"
ERROR_CONNECTION: Final = "connection_error"
ERROR_RATE_LIMITED: Final = "rate_limited"
ERROR_SOURCE_HTTP: Final = "source_http_error"
ERROR_DASHBOARD_NOT_FOUND: Final = "dashboard_not_found"
ERROR_DATASOURCE_NOT_FOUND: Final = "datasource_not_found"
ERROR_QUERY_INVALID: Final = "query_invalid"
ERROR_RESPONSE_MALFORMED: Final = "response_malformed"
ERROR_PARTIAL_SOURCE_FAILURE: Final = "partial_source_failure"
# Mapping and validation.
ERROR_MAPPING_AMBIGUOUS: Final = "mapping_ambiguous"
ERROR_SITE_COUNT_INVALID: Final = "site_count_invalid"
ERROR_LINE_IDENTITY_INVALID: Final = "line_identity_invalid"
ERROR_LINE_TYPE_UNRECOGNIZED: Final = "line_type_unrecognized"
ERROR_TIMESTAMP_INVALID: Final = "timestamp_invalid"
# Local.
ERROR_PERSISTENCE: Final = "persistence_failure"
#: Anything the pipeline did not anticipate. The run still ends as failed.
ERROR_INTERNAL: Final = "internal_error"
#: A run whose process ended before it could record an outcome.
ERROR_ABANDONED: Final = "abandoned"

#: Metrics Phase 20 can draw. None is source-backed by the configured source
#: yet; each is reported as unavailable rather than as zero.
METRIC_KEYS: Final = ("capacity", "throughput", "utilization", "latency")

__all__ = [name for name in dir() if name.isupper()]
