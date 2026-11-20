"""Which ServiceNow instance this database belongs to.

    python -m app.jobs.servicenow_instance --status
    python -m app.jobs.servicenow_instance --adopt <host> --confirm

``--status`` reads PostgreSQL only and says which instance the database remembers, which one the
application is configured for, and whether the dispatch gate will let requests through. ``--adopt``
says, deliberately, that this database now belongs to another instance: it replaces what was
remembered. It changes nothing else - no position, no mirrored row - so adopting an instance
whose data differs from what the database holds mixes the two. Starting from an empty database
is the clean way to move from the demonstration to the company; adopting is for the operator
who has decided to keep the database and accept that.

Exit codes: 0 done / the instance matches, 1 the database belongs to another instance, 2 usage.
"""

from __future__ import annotations

import argparse
import sys

from app.core.config import get_settings
from app.core.logging import configure_logging
from app.db.session import get_session_factory
from app.services.servicenow.config import configured_instance
from app.services.sync import instance_identity

EXIT_OK = 0
EXIT_OTHER_INSTANCE = 1
EXIT_USAGE = 2


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="python -m app.jobs.servicenow_instance")
    parser.add_argument("--status", action="store_true", help="Say which instance this belongs to.")
    parser.add_argument("--adopt", metavar="HOST", help="This database now belongs to HOST.")
    parser.add_argument(
        "--confirm",
        action="store_true",
        help="Required with --adopt: it replaces what is on record.",
    )
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    settings = get_settings()
    configure_logging(settings)
    factory = get_session_factory()
    configured = configured_instance(settings)

    if args.adopt:
        if not args.confirm:
            print(
                "--adopt replaces the instance this database belongs to; add --confirm.",
                file=sys.stderr,
            )
            return EXIT_USAGE
        replaced = instance_identity.adopt(factory, args.adopt.strip().lower())
        print(
            f"adopted: {args.adopt.strip().lower()} (replaced: {', '.join(replaced) or 'nothing'})"
        )
        return EXIT_OK

    with factory() as session:
        stored = instance_identity.stored_instances(session)
    print(f"configured instance     {configured or '(not configured)'}")
    print(
        f"database belongs to     {', '.join(stored) if stored else '(no instance on record yet)'}"
    )
    if not stored:
        print("the first request on the schedule records the instance it is addressed to")
        return EXIT_OK
    if stored == (configured,):
        print("match: requests to the configured instance are allowed")
        return EXIT_OK
    print(
        "MISMATCH: the dispatch gate refuses requests to the configured instance. Start from an "
        "empty database, or adopt it deliberately: --adopt <host> --confirm",
        file=sys.stderr,
    )
    return EXIT_OTHER_INSTANCE


if __name__ == "__main__":
    raise SystemExit(main())
