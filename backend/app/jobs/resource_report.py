"""Read-only resource and corpus diagnostics.

    python -m app.jobs.resource_report
    python -m app.jobs.resource_report --json

Repeatable, and safe to paste into a ticket. It runs SELECTs against the local
database and reads the process's own configuration; it starts nothing, changes
nothing, and reaches no source system. There is no ServiceNow call, no embedding
call and no Ollama call - a diagnostic that wakes a service in order to describe
it is measuring itself.

**Secret-safe by construction.** Nothing here prints a DSN, a password, a token
or a message body. Where a connection string matters, only its *shape* is
reported - backend, host, port and database name - because that is the part an
operator is diagnosing and the credential is the part that leaks. Where a model
or corpus matters, only identifiers and counters are reported.

What it is for: answering "what is actually deployed, how big is the corpus, and
where is the disk going" without anybody having to improvise a psql session and
without a screenshot of that session carrying a password into a chat log.
"""

from __future__ import annotations

import argparse
import json
from typing import Any
from urllib.parse import urlsplit

from sqlalchemy import text
from sqlalchemy.orm import Session

from app.core.config import Settings, get_settings
from app.db.session import get_session_factory

EXIT_OK = 0
EXIT_FAILED = 1

#: Tables worth counting for a corpus question: the mirrors, the WhatsApp
#: projection and the derived index. Ordered as an operator reads them - source,
#: projection, derived - rather than alphabetically.
CORPUS_TABLES: tuple[str, ...] = (
    "change_request",
    "incident",
    "problem",
    "sc_req_item",
    "sys_user_group",
    "whatsapp_messages",
    "whatsapp_message_occurrences",
    "conversation_groups",
    "conversation_group_messages",
    "message_record_links",
    "search_documents",
    "search_chunks",
)


def dsn_shape(url: str | None) -> dict[str, Any]:
    """The parts of a connection string that describe deployment, never identity.

    Credentials are dropped rather than masked. A masked password still reports
    its length and its presence in a document that may be pasted anywhere; the
    thing being diagnosed is which database on which port, and that survives.
    """
    if not url:
        return {"configured": False}
    split = urlsplit(url)
    return {
        "configured": True,
        "backend": split.scheme,
        "host": split.hostname,
        "port": split.port,
        "database": (split.path or "").lstrip("/") or None,
    }


def service_shape(url: str | None) -> dict[str, Any]:
    """Where a service lives, without whatever authenticates to it."""
    if not url:
        return {"configured": False}
    split = urlsplit(url)
    return {
        "configured": True,
        "scheme": split.scheme,
        "host": split.hostname,
        "port": split.port,
    }


def topology(settings: Settings) -> dict[str, Any]:
    """The processes this deployment actually runs, as configured.

    Reported from configuration rather than probed. A probe would describe
    whatever happened to be up at the moment the report ran, which is how a
    diagnostic comes to say a component is absent when it is merely restarting.
    """
    return {
        "app_env": settings.app_env,
        "deployment_profile": getattr(settings, "deployment_profile", None),
        "timezone": getattr(settings, "app_timezone", None),
        "api": {
            "host": getattr(settings, "app_host", None),
            "port": getattr(settings, "app_port", None),
        },
        "database": dsn_shape(
            settings.database_url.get_secret_value()
            if hasattr(settings.database_url, "get_secret_value")
            else str(settings.database_url)
        ),
        "embedding": {
            "backend": getattr(settings, "embedding_backend", None),
            "model": getattr(settings, "embedding_model", None),
            "dimension": getattr(settings, "embedding_dimension", None),
            "endpoint": service_shape(getattr(settings, "embedding_base_url", None)),
        },
        "llm": {
            "gateway": getattr(settings, "ai_llm_gateway_type", None),
            "local_model": getattr(settings, "local_llm_model", None),
            "local_endpoint": service_shape(getattr(settings, "local_llm_base_url", None)),
        },
        "servicenow": {
            "configured": settings.servicenow_is_configured,
            "endpoint": service_shape(settings.servicenow_url),
            "access": "read-only (GET)",
        },
    }


def corpus(session: Session) -> dict[str, Any]:
    """Row counts for the tables an operator asks about by name."""
    counts: dict[str, Any] = {}
    for table in CORPUS_TABLES:
        try:
            counts[table] = int(
                session.execute(text(f"SELECT count(*) FROM {table}")).scalar_one()  # noqa: S608
            )
        except Exception:  # noqa: BLE001 - a table that is not there is a fact
            session.rollback()
            counts[table] = None
    return counts


def storage(session: Session) -> dict[str, Any]:
    """Where the database's disk is going, largest first."""
    rows = session.execute(
        text(
            """
            SELECT relname AS table_name,
                   pg_total_relation_size(c.oid) AS total_bytes,
                   pg_relation_size(c.oid) AS heap_bytes,
                   pg_indexes_size(c.oid) AS index_bytes
            FROM pg_class c
            JOIN pg_namespace n ON n.oid = c.relnamespace
            WHERE n.nspname = 'public' AND c.relkind = 'r'
            ORDER BY pg_total_relation_size(c.oid) DESC
            LIMIT 15
            """
        )
    ).all()
    return {
        "database_bytes": int(
            session.execute(text("SELECT pg_database_size(current_database())")).scalar_one()
        ),
        "largest_tables": [
            {
                "table": row.table_name,
                "total_bytes": int(row.total_bytes),
                "heap_bytes": int(row.heap_bytes),
                "index_bytes": int(row.index_bytes),
            }
            for row in rows
        ],
    }


def connections(session: Session) -> dict[str, Any]:
    """Backend connections to this database, by state.

    Counters only. `query` text is deliberately not read: a statement can carry
    a literal from any table in the system, which is exactly the kind of content
    this report promises never to print.
    """
    rows = session.execute(
        text(
            "SELECT state, count(*) AS n FROM pg_stat_activity "
            "WHERE datname = current_database() GROUP BY state"
        )
    ).all()
    settings_rows = session.execute(
        text(
            "SELECT name, setting, unit FROM pg_settings "
            "WHERE name IN ('shared_buffers','max_connections','work_mem',"
            "'effective_cache_size','maintenance_work_mem')"
        )
    ).all()
    return {
        "by_state": {(row.state or "unknown"): int(row.n) for row in rows},
        "server_settings": {row.name: f"{row.setting}{row.unit or ''}" for row in settings_rows},
    }


def collect() -> dict[str, Any]:
    settings = get_settings()
    with get_session_factory()() as session:
        return {
            "topology": topology(settings),
            "corpus": corpus(session),
            "storage": storage(session),
            "connections": connections(session),
            "alembic_head": session.execute(
                text("SELECT version_num FROM alembic_version")
            ).scalar_one_or_none(),
        }


def human(report: dict[str, Any]) -> None:
    def mib(value: int) -> str:
        return f"{value / (1024 * 1024):.1f} MiB"

    topo = report["topology"]
    print("CloudVision resource report (read-only)")
    print()
    print(f"  environment        {topo['app_env']}  profile={topo['deployment_profile']}")
    print(f"  timezone           {topo['timezone']}")
    print(f"  alembic head       {report['alembic_head']}")
    print()
    print("  topology")
    db = topo["database"]
    print(f"    api              {topo['api']['host']}:{topo['api']['port']}")
    print(f"    database         {db['backend']} {db['host']}:{db['port']}/{db['database']}")
    emb = topo["embedding"]
    print(
        f"    embedding        {emb['backend']} {emb['model']} dim={emb['dimension']}"
        f" at {emb['endpoint'].get('host')}:{emb['endpoint'].get('port')}"
    )
    llm = topo["llm"]
    print(
        f"    llm              {llm['gateway']} {llm['local_model']}"
        f" at {llm['local_endpoint'].get('host')}:{llm['local_endpoint'].get('port')}"
    )
    sn = topo["servicenow"]
    print(
        f"    servicenow       configured={sn['configured']} {sn['access']}"
        f" host={sn['endpoint'].get('host')}"
    )
    print()
    print("  corpus")
    for table, count in report["corpus"].items():
        print(f"    {table:<32} {'-' if count is None else count}")
    print()
    print("  storage")
    print(f"    database total                   {mib(report['storage']['database_bytes'])}")
    for row in report["storage"]["largest_tables"][:8]:
        print(
            f"    {row['table']:<32} {mib(row['total_bytes'])}"
            f"  (heap {mib(row['heap_bytes'])}, idx {mib(row['index_bytes'])})"
        )
    print()
    print("  connections")
    for state, n in sorted(report["connections"]["by_state"].items()):
        print(f"    {state:<32} {n}")
    for name, value in sorted(report["connections"]["server_settings"].items()):
        print(f"    {name:<32} {value}")
    print()
    print("  No credentials, message bodies or record contents are included above.")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="python -m app.jobs.resource_report",
        description="Read-only resource, topology and corpus diagnostics.",
    )
    parser.add_argument("--json", action="store_true", help="Machine-readable output.")
    args = parser.parse_args(argv)

    try:
        report = collect()
    except Exception as exc:  # noqa: BLE001 - the CLI boundary reports, never raises
        print(f"Resource report failed: {type(exc).__name__}")
        return EXIT_FAILED

    if args.json:
        print(json.dumps(report, indent=2, sort_keys=True, default=str))
    else:
        human(report)
    return EXIT_OK


if __name__ == "__main__":
    raise SystemExit(main())
