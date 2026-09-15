"""Remove stored WhatsApp messages the current noise policy would have refused.

    python -m app.jobs.whatsapp_reconcile_noise --dry-run
    python -m app.jobs.whatsapp_reconcile_noise --confirm

Local PostgreSQL only. No ServiceNow call, no export re-read, no embedding.

The importer's noise filter protects everything imported after it shipped. This
is the one pass that can do anything about what was already stored - an
encryption banner or a membership notice that became a canonical message before
the policy existed, and that consequently sits in the conversation groups, the
per-person counts, and the search index as retrievable text.

Run it after any change to `NOISE_VERSION`, and then run
`reconcile_search_index --confirm`: removing the row is what makes the indexed
representation ineligible, and that job's reverse pass is what retires it.

Exit codes:

==  ============================================================
0   the pass ran; nothing remains that can be removed
1   the pass failed
2   confirmation missing - nothing was read or written
3   rows were found that must not be removed automatically
==  ============================================================

Exit 3 is not a failure of the run. It means at least one message the classifier
calls noise also carries a correlation link, and destroying that judgement is
not a cleanup pass's decision to make.
"""

from __future__ import annotations

import argparse

from app.core.config import get_settings
from app.core.logging import configure_logging, get_logger
from app.db.session import get_session_factory
from app.services.whatsapp import noise
from app.services.whatsapp.reconcile import ReconcileOutcome, reconcile

logger = get_logger(__name__)

COMPONENT = "whatsapp_noise_reconcile"

EXIT_OK = 0
EXIT_FAILED = 1
EXIT_NOT_CONFIRMED = 2
EXIT_BLOCKED = 3

NOT_CONFIRMED_MESSAGE = """\
This deletes canonical WhatsApp messages that the current noise policy would
have refused at import, together with their occurrence and conversation-group
rows. It never reads or writes ServiceNow, and it never deletes a message that
carries a correlation link.

Re-run with --dry-run to see what would go, or --confirm to remove it.\
"""


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="python -m app.jobs.whatsapp_reconcile_noise",
        description="Reconcile stored WhatsApp messages with the current noise policy.",
    )
    parser.add_argument("--confirm", action="store_true", help="Required to delete.")
    parser.add_argument(
        "--dry-run", action="store_true", help="Report what would be removed, change nothing."
    )
    return parser


def print_outcome(outcome: ReconcileOutcome) -> None:
    heading = (
        "WhatsApp noise reconciliation - DRY RUN (nothing changed)"
        if outcome.dry_run
        else "WhatsApp noise reconciliation completed"
    )
    print(heading)
    print()
    print(f"  policy             {noise.NOISE_VERSION}")
    print(f"  scanned            {outcome.scanned} canonical message(s)")
    print(f"  found              {len(outcome.found)}")
    for category, count in sorted(outcome.by_category.items()):
        print(f"    {category:<22} {count}")
    print()

    if not outcome.found:
        print("  Nothing stored matches any noise rule; the corpus already agrees")
        print("  with the policy and there is nothing to remove.")
        return

    for row in outcome.found:
        state = "BLOCKED" if row.blocked else ("would remove" if outcome.dry_run else "removed")
        print(
            f"  message {row.message_id:<8} {row.category:<22} {state:<14}"
            f" occurrences={row.occurrences} groups={row.group_memberships}"
            f" links={row.record_links}"
        )

    if not outcome.dry_run:
        print()
        print(f"  removed messages           {outcome.removed_messages}")
        print(f"  removed occurrences        {outcome.removed_occurrences}")
        print(f"  removed group memberships  {outcome.removed_group_memberships}")

    if outcome.blocked:
        print()
        print(f"{len(outcome.blocked)} message(s) were left in place because they carry")
        print("correlation links. Resolve or reject those links first; this pass will")
        print("not destroy a judgement about what a message referred to.")

    if not outcome.dry_run and outcome.removed_messages:
        print()
        print("Their vectors are still in the search index. Run:")
        print("    python -m app.jobs.reconcile_search_index --confirm")
        print("to retire representations that are no longer eligible.")


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    settings = get_settings()
    configure_logging(settings)

    if not args.confirm and not args.dry_run:
        print(NOT_CONFIRMED_MESSAGE)
        return EXIT_NOT_CONFIRMED

    dry_run = not args.confirm
    try:
        with get_session_factory()() as session:
            outcome = reconcile(session, dry_run=dry_run)
            if not dry_run:
                session.commit()
    except Exception as exc:  # noqa: BLE001 - the CLI boundary reports, never raises
        print(f"Reconciliation failed: {exc}")
        logger.exception("whatsapp_noise_reconcile_failed", extra={"component": COMPONENT})
        return EXIT_FAILED

    print_outcome(outcome)
    logger.info(
        "whatsapp_noise_reconcile_finished",
        extra={"component": COMPONENT, **outcome.as_dict()},
    )
    return EXIT_BLOCKED if outcome.blocked else EXIT_OK


if __name__ == "__main__":
    raise SystemExit(main())
