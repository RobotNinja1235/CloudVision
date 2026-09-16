"""Ingestion of exported WhatsApp chat history.

The design rests on one distinction, made in Phase 03 and enforced here:

``whatsapp_messages``
    One row per *logical message*, identified by its ``source_key``.
``whatsapp_message_occurrences``
    One row per *appearance* of that message in a specific imported export.

Exports overlap heavily - each one is the whole conversation up to its export
time. Re-importing therefore must add provenance and nothing else, or every
count of operational events inflates. Two independent identities make that
work:

* the **file** digest answers "have we seen this exact export before";
* the **message** ``source_key`` answers "have we seen this exact message
  before", regardless of which file carried it.

``source_key`` is ``(epoch_seconds << 20) | ordinal_within_second``, a single
ordered ``BIGINT``. It replaced a SHA-256 content fingerprint in migration
``0027``, and being ordered it is also the chronological sort and the ingestion
watermark - which is what makes a successor export skip its historical portion
without reading it.

Nothing in this package contacts ServiceNow, Grafana, a model, or the network.
"""

from app.services.whatsapp.exceptions import (
    ExportChangedError,
    ExportDecodeError,
    ExportPathError,
    NoEligibleExportError,
    UnsupportedExportError,
    WhatsAppIngestionError,
)
from app.services.whatsapp.importer import ImportResult, WhatsAppExportImporter
from app.services.whatsapp.normalization import (
    file_sha256,
    normalize_body,
    normalize_sender,
)
from app.services.whatsapp.parser import WhatsAppExportParser
from app.services.whatsapp.types import (
    MESSAGE_VERSION,
    PARSER_VERSION,
    ExportFile,
    ImportStats,
    ParsedWhatsAppMessage,
    ParseStats,
    WhatsAppMessageKind,
)

__all__ = [
    "MESSAGE_VERSION",
    "PARSER_VERSION",
    "ExportChangedError",
    "ExportDecodeError",
    "ExportFile",
    "ExportPathError",
    "ImportResult",
    "ImportStats",
    "NoEligibleExportError",
    "ParseStats",
    "ParsedWhatsAppMessage",
    "UnsupportedExportError",
    "WhatsAppExportImporter",
    "WhatsAppExportParser",
    "WhatsAppIngestionError",
    "WhatsAppMessageKind",
    "file_sha256",
    "normalize_body",
    "normalize_sender",
]
