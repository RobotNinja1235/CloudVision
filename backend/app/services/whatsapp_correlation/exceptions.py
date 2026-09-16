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

    Wrong source, unsuccessful, or written under a different parser or message
    version. An override chooses *which* valid snapshot to use;
    it is not a way past the validity checks.
    """


# `CorrelationDataError` was here, with one raiser: an occurrence whose
# `message_timestamp` was NULL could not take part in temporal grouping, and
# assigning it to whichever conversation happened to be open would have been an
# invented fact wearing a derived fact's clothes.
#
# Migration 0027 removed the state rather than the check. The instant is now the
# high bits of `whatsapp_messages.source_key`, which is NOT NULL and is the
# row's identity, so an occurrence without a timestamp is not representable. The
# class is gone rather than kept unraised: an exception nothing can raise is a
# claim that a failure mode still exists.


__all__ = [
    "ImportNotEligibleError",
    "NoEligibleImportError",
    "WhatsAppCorrelationError",
]
