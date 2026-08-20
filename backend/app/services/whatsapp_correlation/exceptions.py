"""Correlation errors.

Every message here names an import, an occurrence position or a table-scoped
record identity. None carries message text or a ServiceNow description: an
exception message ends up in logs, terminals and tickets.
"""

from __future__ import annotations


class WhatsAppCorrelationError(RuntimeError):
    """Base class for every correlation failure."""


class NoEligibleImportError(WhatsAppCorrelationError):
    """No successful WhatsApp import matches the active ingestion semantics.

    Correlating anyway would mean projecting messages whose identity was
    decided by rules this build no longer uses, so the run stops instead of
    guessing which snapshot was meant.
    """


class ImportNotEligibleError(WhatsAppCorrelationError):
    """The explicitly requested import cannot be correlated.

    Wrong source, unsuccessful, or written under different parser or
    fingerprint semantics. An override chooses *which* valid snapshot to use;
    it is not a way past the validity checks.
    """


class CorrelationDataError(WhatsAppCorrelationError):
    """Local data contradicts an invariant this phase depends on.

    Raised rather than worked around: an occurrence with no timestamp, for
    instance, cannot take part in temporal grouping, and silently assigning
    it to whichever conversation happened to be open would be an invented
    fact wearing a derived fact's clothes.
    """


__all__ = [
    "CorrelationDataError",
    "ImportNotEligibleError",
    "NoEligibleImportError",
    "WhatsAppCorrelationError",
]
