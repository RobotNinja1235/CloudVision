"""WhatsApp ingestion errors.

Every message here identifies the *file* and the *position*. None of them
carries chat content: an export is customer conversation, and an exception
message ends up in logs, terminals and tickets.
"""

from __future__ import annotations


class WhatsAppIngestionError(RuntimeError):
    """Base class for every WhatsApp ingestion failure."""


class NoEligibleExportError(WhatsAppIngestionError):
    """The canonical directory holds nothing importable."""


class UnsupportedExportError(WhatsAppIngestionError):
    """The supplied file is not a supported WhatsApp text export.

    Raised for a zip, a media bundle or an unexpected extension. Phase 08
    handles exported ``.txt`` chat history only, and quietly unpacking an
    archive would be a much larger feature wearing a small one's clothes.
    """


class ExportPathError(WhatsAppIngestionError):
    """An explicit ``--file`` resolved outside the canonical directory.

    Containment is checked on the *resolved* path, so ``../../etc/passwd``
    cannot be reached through a relative argument.
    """


class ExportDecodeError(WhatsAppIngestionError):
    """The file is not valid UTF-8.

    Never repaired with replacement characters: a mangled Hebrew message
    would be indistinguishable from a correctly imported one, and its
    fingerprint would be wrong forever.
    """


class ExportChangedError(WhatsAppIngestionError):
    """The file was modified while it was being read.

    Usually a copy still in flight. The import fails rather than storing half
    a conversation and marking it successful.
    """


class FingerprintVersionMismatchError(WhatsAppIngestionError):
    """Stored messages use a different canonical fingerprint scheme.

    Two fingerprint versions in one table means the same real-world message
    can exist twice - once under each scheme - and every count of operational
    events silently doubles. The import stops rather than adding to the
    mixture, because a reconciliation is a deliberate migration decision, not
    something an ingestion run should make on an operator's behalf.
    """


class WhatsAppParseError(WhatsAppIngestionError):
    """A line could not be interpreted under the configured format."""


__all__ = [
    "ExportChangedError",
    "FingerprintVersionMismatchError",
    "ExportDecodeError",
    "ExportPathError",
    "NoEligibleExportError",
    "UnsupportedExportError",
    "WhatsAppIngestionError",
    "WhatsAppParseError",
]
