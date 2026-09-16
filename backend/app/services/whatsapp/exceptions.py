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
    would be indistinguishable from a correctly imported one, and its text
    would be wrong for as long as the corpus holds it.
    """


class ExportChangedError(WhatsAppIngestionError):
    """The file was modified while it was being read.

    Usually a copy still in flight. The import fails rather than storing half
    a conversation and marking it successful.
    """


# `FingerprintVersionMismatchError` was here: stored messages using a different
# canonical fingerprint scheme meant the same real-world message could exist
# twice, once under each scheme, and every count of operational events silently
# doubled. Migration 0027 made identity structural (`source_key`), so a message
# yields one row whatever the fingerprint version, and the mixture the error
# announced cannot occur. Removed rather than kept unraised.


class SemanticsDriftError(WhatsAppIngestionError):
    """The stored rows were produced under a different interpretation.

    Raised by the importer **before it writes anything**, so every entrypoint -
    the upload, the CLI, the monitor's recovery, the bootstrap - refuses
    identically. An independent review found this living only in the upload
    route, which left three other doors into the same rows.

    Not a retry. Under a corrected ``date_order`` or timezone the same lines
    denote different instants, so every message takes a different ``source_key``
    and would be stored *beside* the old reading rather than replacing it -
    silently doubling the corpus. Resolving it is a migration an operator
    performs deliberately with ``ingest_whatsapp_export --confirm --reinterpret``.
    """

    def __init__(
        self,
        *,
        recorded: str | None,
        current: str,
        differences: dict[str, tuple[str, str]],
    ) -> None:
        self.recorded = recorded
        self.current = current
        self.differences = differences
        changed = ", ".join(
            f"{field}: {was} then, {now} now" for field, (was, now) in sorted(differences.items())
        )
        super().__init__(
            "The stored messages were produced under a different interpretation "
            f"({changed}). Importing now would store the new reading beside the old "
            "one rather than replacing it, so nothing was written and the recorded "
            "interpretation was left as it was. Reconcile deliberately with "
            "`ingest_whatsapp_export --confirm --reinterpret`."
        )


class WhatsAppParseError(WhatsAppIngestionError):
    """A line could not be interpreted under the configured format."""


__all__ = [
    "ExportChangedError",
    "ExportDecodeError",
    "ExportPathError",
    "NoEligibleExportError",
    "UnsupportedExportError",
    "WhatsAppIngestionError",
    "WhatsAppParseError",
]
