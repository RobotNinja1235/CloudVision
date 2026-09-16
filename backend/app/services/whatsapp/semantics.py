"""The one interpretation identity, and the one rule for comparing two of them.

**Every path that ingests must agree about what interpretation it is ingesting
under**, and until an independent review looked, they did not. There were two
definitions:

* the monitor's, with seven fields - parser, message, grouping, noise,
  date order, timezone and conversation gap;
* the importer's, with three - parser, message and noise.

The importer's was the one written next to the watermark, so the boundary that
decides what has been ingested was stamped with an identity that could not see a
timezone change or a date-order correction. An operator fixing
``WHATSAPP_EXPORT_DATE_ORDER`` from ``MDY`` to ``DMY`` - the difference between
the fifth of June and the sixth of May - changed every message's timestamp, and
therefore every message's ``source_key``, while the stored identity stayed
byte-identical. The watermark would have been compared across two incompatible
numbering schemes.

The upload path made it worse by *overwriting* the recorded identity with the
current settings whenever a file arrived, which turns the drift detector into a
drift eraser: the one record that could have said "these rows were produced
under different rules" was replaced by the new rules.

So there is one definition, here, and every entrypoint - upload, CLI, monitor,
bootstrap and recovery - builds it from settings through
:func:`semantics_from_settings`. Comparison is field-wise
(:func:`semantics_drifted`) so an identity recorded in an older, shorter format
is recognised as *less specific* rather than as *different*.
"""

from __future__ import annotations

from typing import Any, Protocol

from app.services.whatsapp import noise
from app.services.whatsapp.types import MESSAGE_VERSION, PARSER_VERSION
from app.services.whatsapp_correlation.types import GROUPING_VERSION


class _HasWhatsAppSettings(Protocol):
    whatsapp_export_date_order: str
    whatsapp_timezone: str
    whatsapp_conversation_gap_minutes: int


def current_semantics(
    *,
    date_order: str | None = None,
    timezone: str | None = None,
    conversation_gap_minutes: int | None = None,
    parser_version: str | None = None,
    message_version: str | None = None,
    grouping_version: str | None = None,
    noise_version: str | None = None,
) -> str:
    """Everything that decides how bytes become messages and groups.

    One comparable string, so a change to *any* input defeats the no-op. Written
    as ``name=value`` pairs rather than positionally, because a bare tuple would
    silently change meaning the moment another input were inserted.

    Every field is identity-bearing:

    * ``parser`` - what a message is: which lines are headers, how a multiline
      body is joined, what the sender and timestamp are;
    * ``message`` - which rules turn one parsed line into one stored message,
      including whether the export's own "this message was edited" marker is
      stripped. Recorded as ``fingerprint`` until the fingerprint architecture
      was retired; the name pointed at a SHA-256 scheme that no longer exists,
      while the field itself is still needed. Bumping it makes an
      already-imported file eligible for deliberate reprocessing;
    * ``noise`` - which lines an export yields at all, so a change to the
      ingestion filter means an already-processed export must be processed
      again;
    * ``date_order`` - whether ``05/06/2026`` is June or May, which moves a
      whole conversation by months and every ``source_key`` with it;
    * ``timezone`` - what instant a wall-clock timestamp denotes, which changes
      every ``source_key``, every bucket and every rendered date;
    * ``grouping`` and ``gap_minutes`` - where one conversation ends and the
      next begins, which decides the groups the projection publishes and
      therefore what a published projection *is*.

    Omitted values render as ``-`` rather than being skipped, so a deployment
    that has not configured one cannot silently produce the same string as one
    that has.

    The four version constants are read **at call time**, not bound as default
    arguments. A default argument is evaluated once when the module is imported,
    so a version bump - the very thing this identity exists to notice - would
    have been invisible to anything that had already imported this module,
    including every test that raises a version to prove the drift is caught.
    """
    parser_version = parser_version or PARSER_VERSION
    message_version = message_version or MESSAGE_VERSION
    grouping_version = grouping_version or GROUPING_VERSION
    noise_version = noise_version or noise.NOISE_VERSION
    return (
        f"parser={parser_version};"
        # `message=`, not `fingerprint=`. The field is the same field and the
        # value is the same value; identities stored under the old name are
        # translated on the way in by `semantics_fields`, so the rename is
        # invisible to comparison and visible to a reader.
        f"message={message_version};"
        f"grouping={grouping_version};"
        f"noise={noise_version};"
        f"date_order={date_order or '-'};"
        f"timezone={timezone or '-'};"
        f"gap_minutes={conversation_gap_minutes if conversation_gap_minutes is not None else '-'}"
    )


def semantics_from_settings(settings: _HasWhatsAppSettings | Any) -> str:
    """The identity for this deployment's configuration.

    The single place any entrypoint turns settings into an identity. A caller
    that builds the string itself is a caller that can build a different one,
    which is the defect this function exists to make impossible.
    """
    return current_semantics(
        date_order=getattr(settings, "whatsapp_export_date_order", None),
        timezone=getattr(settings, "whatsapp_timezone", None),
        conversation_gap_minutes=getattr(settings, "whatsapp_conversation_gap_minutes", None),
    )


#: Identity field names this format has used, mapped to the current one.
#:
#: ``fingerprint`` is the only entry and it is a pure rename: the value it
#: carried is the same value ``message`` carries now, because what it always
#: meant was "which rules turned a line into a stored message" rather than
#: "which hash". Identities written before the rename are on disk in
#: `whatsapp_sync_state.semantics` and `whatsapp_monitor_state.semantics`, and
#: without this they would compare as *less specific* - the asymmetry below
#: ignores a recorded field the current identity does not carry - which would
#: quietly stop a genuine message-version drift from being detected.
LEGACY_FIELD_NAMES = {"fingerprint": "message"}


def semantics_fields(value: str | None) -> dict[str, str]:
    """An identity string as the mapping it encodes, under current field names.

    Tolerant of a malformed or truncated record: a fragment without ``=`` is
    skipped rather than raising, because a record this cannot read must lead to
    "I do not recognise this", never to a crash in the scheduler.

    A field recorded under a name this format has since renamed is returned
    under the current name, so a stored identity and a freshly built one are
    compared field for field rather than name for name.
    """
    if not value:
        return {}
    fields = dict(part.split("=", 1) for part in value.split(";") if "=" in part)
    for legacy, current in LEGACY_FIELD_NAMES.items():
        if legacy in fields:
            fields.setdefault(current, fields.pop(legacy))
            fields.pop(legacy, None)
    return fields


def semantics_drifted(recorded: str | None, current: str) -> bool:
    """Whether stored rows were produced under different rules from these.

    Field-wise, and deliberately asymmetric: only fields the *recorded* identity
    actually carries are compared. An identity written before a field existed is
    less specific, not different - treating it as drift would have every
    deployment report a false positive the first time a field was added, which
    is precisely what happened on the live system when the three settings fields
    were introduced.

    A field present in both and disagreeing is drift. That is the real case:
    the same seven names, one of them saying ``timezone=UTC`` where the
    deployment now says ``timezone=Asia/Jerusalem``.
    """
    if recorded is None:
        return False
    was = semantics_fields(recorded)
    now = semantics_fields(current)
    return any(key in now and was[key] != now[key] for key in was)


def semantics_difference(recorded: str | None, current: str) -> dict[str, tuple[str, str]]:
    """Which fields disagree, as ``{field: (recorded, current)}``.

    For the operator-facing message. "The stored projection used different
    rules" is not actionable; "``timezone``: ``UTC`` then, ``Asia/Jerusalem``
    now" is.
    """
    if recorded is None:
        return {}
    was = semantics_fields(recorded)
    now = semantics_fields(current)
    return {key: (was[key], now[key]) for key in was if key in now and was[key] != now[key]}


__all__ = [
    "LEGACY_FIELD_NAMES",
    "current_semantics",
    "semantics_difference",
    "semantics_drifted",
    "semantics_fields",
    "semantics_from_settings",
]
