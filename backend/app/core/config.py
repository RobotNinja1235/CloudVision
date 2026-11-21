"""Central application configuration.

Every environment variable used by the backend flows through :class:`Settings`.
Modules must not read ``os.environ`` directly.
"""

from __future__ import annotations

from decimal import Decimal
from functools import lru_cache
from typing import Literal
from urllib.parse import quote, urlparse
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from pydantic import Field, SecretStr, ValidationInfo, field_validator, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

from app.core.ai_policy import (
    ASSISTANT_ENDPOINT_SETTING,
    CLASSIFIER_ENDPOINT_SETTING,
    LLM_ENDPOINT_SETTING,
    AIDataPolicy,
    AIPolicyError,
    DeploymentProfile,
    sanitise_endpoint,
    validate_ai_endpoint,
    validate_embedding_endpoint,
)

# Re-exported, not recomputed. `app.core.paths` is the one module that decides
# where the repository is; several others used to derive it independently, which
# is how the same constant comes to mean two things after a directory moves.
from app.core.paths import BACKEND_DIR, REPO_ROOT
from app.services.ai.embedding_types import BACKEND_DISABLED
from app.services.search.embedding import FAKE_BACKEND

AppEnv = Literal["development", "test", "production"]

#: Environment variable names whose values must never be logged or serialised.
SECRET_ENV_KEYS: frozenset[str] = frozenset(
    {
        "DATABASE_URL",
        "TEST_DATABASE_URL",
        "SERVICENOW_PASSWORD",
        "SERVICENOW_USERNAME",
        "GRAFANA_SERVICE_ACCOUNT_TOKEN",
        "AI_LLM_API_KEY",
    }
)


def _parse_parent_overrides(value: str) -> dict[str, str]:
    """``table=field`` pairs. A malformed pair is a configuration error."""
    pairs: dict[str, str] = {}
    for part in value.split(","):
        cleaned = part.strip()
        if not cleaned:
            continue
        table, separator, column = cleaned.partition("=")
        if not separator or not table.strip() or not column.strip():
            raise ValueError("ACTIVITY_CHILDREN_PARENT_OVERRIDES must be table=field pairs")
        pairs[table.strip()] = column.strip()
    return pairs


class Settings(BaseSettings):
    """Typed view over the CloudVision environment configuration."""

    model_config = SettingsConfigDict(
        # Repo-root `.env` first, backend-local `.env` may override it.
        # Real OS environment variables always win over both.
        env_file=(REPO_ROOT / ".env", BACKEND_DIR / ".env"),
        env_file_encoding="utf-8",
        case_sensitive=False,
        extra="ignore",
        # A rejected value is never echoed back. Pydantic otherwise appends a
        # length-truncated copy of the input to every ValidationError, so
        # whether a credential-bearing value leaked into start-up output
        # depended on how long it happened to be - luck, not a property.
        # `SecretStr` masks the fields that are secrets by definition; this
        # covers the ones that are merely capable of carrying one.
        hide_input_in_errors=True,
    )

    # --- Application -------------------------------------------------------
    app_name: str = "CloudVision"
    app_env: AppEnv = "development"
    #: Which environment's AI rules apply. Deliberately explicit: inferring
    #: it from a hostname or from whether the internet answers would make a
    #: security boundary depend on the weather.
    deployment_profile: DeploymentProfile = DeploymentProfile.DEVELOPMENT
    app_host: str = "0.0.0.0"
    app_port: int = 8000
    app_log_level: str = "INFO"
    #: The zone every shared date boundary is computed in - dashboard presets,
    #: the assistant's per-turn default, WhatsApp import interpretation.
    #: Validated below, because a typo here has no local symptom: it reaches
    #: the browser through `/api/ui-config` and only fails there.
    app_timezone: str = "Asia/Jerusalem"
    #: The instance's own display zone (its system property): what a user of the ServiceNow UI sees.
    #: Since 2026-11-02 the instance shows Israel time, the same zone this application shows - so
    #: the hour a person reads in ServiceNow is the hour they read here. Used only to *show* an
    #: instant the way that UI shows it (the request time trace, the doctor); it never decides
    #: what is stored, queried or counted - stored instants are UTC.
    servicenow_timezone: str = "Asia/Jerusalem"
    #: The zone of the API account CloudVision reads with, when it differs from the instance's.
    #: Empty means "the same as SERVICENOW_TIMEZONE". Informational for the same reason.
    servicenow_api_account_timezone: str = ""
    #: The zone the *time written in the address* of every request is in (the owner, 2026-11-06:
    #: Israel's clock is the only one, so the address says the hour on the wall). The instance reads
    #: plain text as UTC whatever zone the account shows (a stored ``12:30:56`` UTC matched
    #: ``>=12:30:55`` and not ``>=12:30:57``), so any zone but ``UTC`` is written with
    #: ``javascript:gs.dateGenerate('2026-11-06','17:03:42')``, which the instance reads in the
    #: *account's* zone - the zone named here must be the API account's own. ``UTC`` sends plain
    #: text and depends on no setting. A wrong pairing is caught from the answers
    #: (:mod:`app.services.servicenow.zone_guard`), not trusted.
    servicenow_query_literal_zone: str = "Asia/Jerusalem"
    app_version: str = "0.2.1"
    service_name: str = "cloudvision-api"

    # --- Database ----------------------------------------------------------
    # Required for normal backend operation. Held as a secret because the DSN
    # embeds credentials and must never reach logs or API responses.
    database_url: SecretStr
    database_echo: bool = False
    # How long a single TCP/startup handshake may take. Bounded so an
    # unreachable or hung database degrades `/api/health` to 503 rather than
    # blocking the request until the OS TCP timeout.
    #
    # This is per resolved address: a host name that resolves to both IPv6 and
    # IPv4 is tried twice, so the worst case is a multiple of this value. The
    # shipped DSN uses an IPv4 literal to keep it to a single attempt.
    database_connect_timeout_seconds: int = 3
    # How long a request may wait for a free connection from the pool. Kept
    # separate from - and larger than - the connect timeout: pool exhaustion
    # under load is a queueing delay, not a sign that the database is down.
    database_pool_timeout_seconds: int = 10
    test_database_url: SecretStr | None = None

    # --- Frontend / CORS ---------------------------------------------------
    frontend_origin: str = "http://localhost:5173"
    #: The folder of the built web page (``frontend/dist``). Set, and holding an ``index.html``, the
    #: API serves the page itself at ``/`` (the Docker image: one process for the page and the API).
    #: Unset - a development machine, or a server whose web server serves the page - it serves none.
    frontend_dist_dir: str | None = None

    # --- ServiceNow (read-only source; discovery lands in Phase 02) --------
    servicenow_url: str | None = None
    servicenow_username: SecretStr | None = None
    servicenow_password: SecretStr | None = None
    # HTTPX still needs a write timeout to transmit GET request bytes.
    servicenow_connect_timeout_seconds: float = 10.0
    servicenow_read_timeout_seconds: float = 30.0
    # Total additional attempts after the first for retryable GET failures.
    servicenow_max_retries: int = 2
    servicenow_retry_backoff_seconds: float = 0.5
    # Page size used by the pagination helper. Later import phases tune this;
    # discovery itself never fetches a full page.
    servicenow_page_size: int = 100
    # Records pulled per table during discovery. Keep tiny: discovery inspects
    # structure, it does not ingest data.
    servicenow_discovery_limit: int = 1
    servicenow_verify_tls: bool = True
    # Page size for the historical import. Large enough to be efficient,
    # small enough that one page stays comfortably in memory.
    servicenow_import_page_size: int = 500
    #: How much of the instance's answer to the last request of each table is kept, for the
    #: "ServiceNow queries" window's output view: the whole body when it fits, else its first
    #: records as valid JSON. One row per table, replaced by the next request, so the most this can
    #: hold is this many bytes per table. ``0`` keeps no answer at all (the address and the count
    #: of the rows still are).
    servicenow_last_answer_bytes: int = 200_000
    # How far back the one-time historical import reaches.
    servicenow_import_years: int = 1
    #: The general sync - the system's first sync (the owner, 2026-11-10): every record created in
    #: the last ``months`` calendar months of every table the system reads, read once in pages, and
    #: then the hourly sync carries on from where the pass read up to.
    servicenow_general_sync_months: int = 12
    #: Rows asked for in one request of the general sync. The rows of a page are written in one
    #: transaction. At most 10 000 (the instance's own ceiling).
    servicenow_general_sync_page_size: int = 1000
    #: A pause between two requests of the general sync, in seconds: a first sync is many requests
    #: to an instance other people are using, and is asked of it gently.
    servicenow_general_sync_pause_seconds: float = 1.0
    #: The most pages one table's read may take. A guard against a read that never ends (an instance
    #: that ignores the position and answers the same page); far above what a real table needs.
    servicenow_general_sync_max_pages: int = 5000
    # Applied by the incremental sync when it READS, never baked into the
    # stored watermark - applying it in both places would compound. It covers
    # boundary precision and query-timing tolerance, not missed records.
    servicenow_sync_overlap_seconds: int = 300
    # How far this machine's clock may run ahead of the instance's.
    #
    # It decides when a source second is old enough to be called closed, and
    # therefore when the sync may commit an exact `(sys_updated_on, sys_id)`
    # position inside it. Too small and a row written late into a second the
    # sync already read can end up behind the cursor; too large only means the
    # newest second or two is re-read, which an idempotent upsert absorbs.
    #
    # One second on top of the source's own one-second resolution: both hosts
    # here run against the same clock discipline, and the cost of the extra
    # second is one replayed second per cycle.
    servicenow_sync_clock_skew_seconds: int = 1
    #: Production cadence: one round an hour. Every table the round reads is asked for once,
    #: so the instance sees one request per table per hour. Tests and development may override it.
    servicenow_sync_interval_minutes: int = 60
    #: One request per source table per round (STRICT_SINGLE_REQUEST). A table's answer that may
    #: be cut off - it fills the page limit, or the instance says more rows match - is not
    #: written and does not move the table's position: the table is reported as blocked, and
    #: nothing is skipped. Off, the older walk (page after page, a position per page) runs, which
    #: is what an operator catching up a long gap sets for that one run.
    servicenow_sync_strict_single_request: bool = True
    #: Where the hourly budget is enforced: at the transport, for every GET. ``enforce`` admits a
    #: request only against the claim of its table in the slot it leaves in, once, and refuses the
    #: rest before they leave; ``record`` admits everything and writes down what it admitted as
    #: unbudgeted (an operator who has chosen to run unbudgeted, or a deployment with the
    #: single-request mode off, looks like this); ``off`` writes nothing and enforces nothing. Only
    #: the schedule's own executions are enforced, and only while the single-request mode is on.
    servicenow_dispatch_gate: Literal["enforce", "record", "off"] = "enforce"
    #: The database remembers the one ServiceNow instance it belongs to, and the gate refuses a
    #: request to another until an operator adopts it on purpose (``servicenow_instance
    #: --adopt``). Off, a changed ``SERVICENOW_URL`` is read into the old instance's
    #: positions and rows without a word.
    servicenow_instance_guard: bool = True
    #: A new installation on an instance another database's readers already ask: read
    #: nothing - not at start-up, not by hand - until a handoff is declared
    #: (``servicenow_handoff --declare``) and its slot boundary has passed. An empty budget
    #: ledger is not evidence that the slot was not already spent elsewhere.
    servicenow_handoff_required: bool = False
    #: How many rows one answer may hold before the hourly pull takes it for cut off. The hourly
    #: requests send NO ``sysparm_limit`` (the owner's rule, 2026-11-06): the instance answers with
    #: its own default page (10,000 rows), so this is the number an answer is *judged* against, not
    #: a parameter sent. A round whose window holds that many rows is blocked_capacity, never a
    #: partial success. Lowering it makes the pull stricter; raising it past 10,000 changes nothing.
    servicenow_sync_strict_page_limit: int = 10000
    #: A table's one answer is taken for the whole window only when the instance *says so*: its
    #: ``X-Total-Count`` equals the rows received, they are fewer than the limit, and no next page
    #: is named. An answer with no count is not "nothing more" - it proves nothing - so it blocks
    #: the table (``incomplete_response``). Turn this off only for an instance that cannot send a
    #: count (a proxy that strips the header); a short answer is then accepted without one, and
    #: what it may have left out (a limit applied before access rules) is not detected.
    servicenow_sync_require_total_count: bool = True
    #: Which profile of ``config/servicenow_schema.toml`` is live. Empty follows
    #: ``DEPLOYMENT_PROFILE`` (``company`` reads the company's profile, anything else the
    #: development PDI's); set it only to force one, for a test or a deliberate comparison.
    servicenow_schema_profile: str | None = None
    #: Whether the interval synchronisations of ServiceNow run only while a browser has CloudVision
    #: open (it says so once a minute) and for this long after the last one was seen. The nightly
    #: comparison and the run at start-up do not look at it. Unset follows the deployment: the
    #: company deployment is **unattended** (the hourly round runs whether or not anybody is
    #: looking - a start-up catch-up followed by hours of silence is not an hourly sync), anything
    #: else is demand-based, which spares a development instance. Read it through
    #: :attr:`servicenow_polling_needs_browser`.
    servicenow_sync_requires_browser: bool | None = None
    servicenow_sync_browser_grace_seconds: int = 180

    @property
    def servicenow_polling_needs_browser(self) -> bool:
        """Whether the interval rounds wait for an open browser (see the setting above)."""
        if self.servicenow_sync_requires_browser is not None:
            return self.servicenow_sync_requires_browser
        return self.deployment_profile is not DeploymentProfile.COMPANY

    @property
    def servicenow_polling_policy(self) -> str:
        """``unattended`` or ``while_a_browser_is_open``: how the hourly rounds are triggered."""
        return "while_a_browser_is_open" if self.servicenow_polling_needs_browser else "unattended"

    @property
    def servicenow_public_base_url(self) -> str | None:
        """The instance address a person can open, or None.

        Derived from the configured URL rather than stored separately, so it
        cannot drift from the instance CloudVision actually reads. Only the
        scheme and host survive: any path, query or embedded credential in the
        configured value is discarded here, because a URL that reaches a
        browser must carry nothing but the address.
        """
        raw = (self.servicenow_url or "").strip()
        if not raw:
            return None
        parsed = urlparse(raw if "://" in raw else f"https://{raw}")
        if not parsed.hostname:
            return None
        return f"{parsed.scheme}://{parsed.hostname}"

    @property
    def grafana_dashboard_url(self) -> str | None:
        """The DCI dashboard address a person can open, or None.

        The one place a Grafana address is allowed to reach a browser, and it is
        a *link*: the page offers it to the person to click, and the browser
        never requests it on its own. Built from the configured instance URL and
        dashboard uid, so it cannot drift from what CloudVision actually reads.

        Only the scheme, host, port and path survive. Anything else in the
        configured value - an embedded credential, a query string, a fragment -
        is discarded, because a URL that reaches a browser must carry nothing but
        the address. The path is kept because Grafana is commonly served under
        one (`https://host/grafana`). Without a dashboard uid there is nothing
        to link to, and a link to the instance's front page under the name of a
        dashboard would be a link to the wrong place.
        """
        uid = (self.grafana_dci_dashboard_uid or "").strip()
        raw = (self.grafana_url or "").strip()
        if not uid or not raw:
            return None
        parsed = urlparse(raw if "://" in raw else f"https://{raw}")
        if parsed.scheme not in {"http", "https"} or not parsed.hostname:
            return None
        host = f"[{parsed.hostname}]" if ":" in parsed.hostname else parsed.hostname
        try:
            port = f":{parsed.port}" if parsed.port else ""
        except ValueError:
            return None
        base = f"{parsed.scheme}://{host}{port}{parsed.path.rstrip('/')}"
        return f"{base}/d/{quote(uid, safe='')}"

    #: The "Sights" link in the header, after DCI: an address for a person to open in a new tab, and
    #: nothing the application requests. The owner chose it as a placeholder and will change it
    #: later (``SIGHTS_URL`` in the environment, no rebuild); empty hides the link.
    sights_url: str | None = "https://www.youtube.com"

    @property
    def sights_link(self) -> str | None:
        """The Sights address a person can open, or None.

        Only an absolute http(s) address with a host survives, and an embedded credential
        (``user:pass@``) is dropped: a URL that reaches a browser carries an address and nothing
        that authenticates. The path, query and fragment are kept - unlike the dashboards'
        addresses this one is the owner's own choice of page, and may be a playlist or a search.
        """
        raw = (self.sights_url or "").strip()
        if not raw:
            return None
        parsed = urlparse(raw if "://" in raw else f"https://{raw}")
        if parsed.scheme not in {"http", "https"} or not parsed.hostname:
            return None
        host = f"[{parsed.hostname}]" if ":" in parsed.hostname else parsed.hostname
        try:
            port = f":{parsed.port}" if parsed.port else ""
        except ValueError:
            return None
        query = f"?{parsed.query}" if parsed.query else ""
        fragment = f"#{parsed.fragment}" if parsed.fragment else ""
        return f"{parsed.scheme}://{host}{port}{parsed.path}{query}{fragment}"

    #: Run one catch-up sync when the scheduler starts, so downtime is not
    #: carried for a whole interval.
    servicenow_sync_run_on_start: bool = True
    #: What keeps the pull alive through a sleep, a lost network and a database that is not back
    #: (:mod:`app.jobs.resilience`). A ServiceNow round first waits up to ``ready_wait`` seconds for
    #: the database to answer and the instance's host to accept a connection; a round that gets
    #: neither does not start - and so spends nothing of the slot's budget - and is tried again
    #: ``not_ready_retry`` seconds later, at most ``not_ready_max_attempts`` times in a row. The
    #: resume watch beats every ``resume_beat`` seconds on the wall clock and calls a gap longer
    #: than the beat by ``resume_gap`` seconds a sleep.
    scheduler_ready_wait_seconds: int = 120
    scheduler_not_ready_retry_seconds: int = 120
    scheduler_not_ready_max_attempts: int = 30
    scheduler_resume_beat_seconds: int = 15
    scheduler_resume_gap_seconds: int = 60
    #: A table whose watermark is older than this is reported as stale.
    servicenow_sync_stale_after_minutes: int = 180
    #: Below this a table is fresh; between the two it is delayed.
    servicenow_sync_delayed_after_minutes: int = 90

    @field_validator(
        "scheduler_ready_wait_seconds",
        "scheduler_not_ready_retry_seconds",
        "scheduler_not_ready_max_attempts",
        "scheduler_resume_beat_seconds",
        "scheduler_resume_gap_seconds",
    )
    @classmethod
    def _scheduler_resilience_positive(cls, value: int) -> int:
        if value < 1:
            raise ValueError("must be at least 1")
        return value

    @field_validator(
        "servicenow_sync_interval_minutes",
        "servicenow_sync_stale_after_minutes",
        "servicenow_sync_delayed_after_minutes",
        "servicenow_sync_strict_page_limit",
    )
    @classmethod
    def _must_be_positive(cls, value: int) -> int:
        if value < 1:
            raise ValueError("must be at least 1 minute")
        return value

    @field_validator("app_timezone")
    @classmethod
    def _must_be_a_known_timezone(cls, value: str) -> str:
        """Reject a zone the platform does not know, at construction.

        The failure this prevents is remote from its cause. An unrecognised
        zone is accepted here, travels to the browser through
        `/api/ui-config`, reaches `Intl.DateTimeFormat`, and throws a
        `RangeError` that takes the shared shell down - so a typo in an
        environment variable presents as a broken web application.

        Checked against the platform's own IANA database rather than a list
        kept here: a hard-coded set would be wrong the first time a zone was
        renamed, and would reject perfectly valid configuration.

        The rejected value is not echoed. Phase 01 established that settings
        errors must not repeat their input, and a zone string is no exception.
        """
        cleaned = value.strip()
        if not cleaned:
            raise ValueError("APP_TIMEZONE must be set to an IANA timezone name")
        try:
            ZoneInfo(cleaned)
        except (ZoneInfoNotFoundError, ValueError) as exc:
            raise ValueError(
                "APP_TIMEZONE is not a timezone this system knows; "
                "use an IANA name such as 'Asia/Jerusalem'"
            ) from exc
        return cleaned

    @field_validator(
        "servicenow_timezone",
        "servicenow_api_account_timezone",
        "servicenow_query_literal_zone",
    )
    @classmethod
    def _servicenow_zones_must_be_known(cls, value: str, info: ValidationInfo) -> str:
        """An IANA name the platform knows (tzdata is bundled, so this needs no network).

        ``servicenow_api_account_timezone`` may be empty: the account then has the instance's zone.
        The rejected value is not echoed.
        """
        cleaned = value.strip()
        if not cleaned:
            if info.field_name == "servicenow_api_account_timezone":
                return ""
            raise ValueError(f"{str(info.field_name).upper()} must be an IANA timezone name")
        try:
            ZoneInfo(cleaned)
        except (ZoneInfoNotFoundError, ValueError) as exc:
            raise ValueError(
                f"{str(info.field_name).upper()} is not a timezone this system knows; "
                "use an IANA name such as 'Asia/Jerusalem' (never an abbreviation like IST)"
            ) from exc
        return cleaned

    @field_validator("servicenow_sync_clock_skew_seconds")
    @classmethod
    def _skew_must_not_be_negative(cls, value: int) -> int:
        if value < 0:
            raise ValueError("must not be negative")
        return value

    @field_validator("servicenow_sync_overlap_seconds")
    @classmethod
    def _must_not_be_negative(cls, value: int) -> int:
        if value < 0:
            raise ValueError("must not be negative")
        return value

    @model_validator(mode="after")
    def _freshness_thresholds_are_ordered(self) -> Settings:
        """Reject the inversion at start-up, not on the first status request.

        A stale threshold earlier than the delayed one describes no coherent
        classification, and discovering that from a 500 on a monitoring
        endpoint is the worst possible moment.
        """
        if self.servicenow_sync_stale_after_minutes < self.servicenow_sync_delayed_after_minutes:
            raise ValueError(
                "SERVICENOW_SYNC_STALE_AFTER_MINUTES must not be earlier than "
                "SERVICENOW_SYNC_DELAYED_AFTER_MINUTES"
            )
        return self

    # --- WhatsApp export ingestion ------------------------------------------
    #: Canonical directory, relative to the repository root. Exports are
    #: git-ignored; only this directory is ever read.
    #:
    #: "Relative to the repository root" is enforced by `app.core.paths`, not
    #: merely documented here: resolving it against the process working
    #: directory made the same configuration mean `backend/input-export` when a
    #: scheduler was started from `backend/`, and a missing directory silently
    #: disables ingestion.
    whatsapp_export_dir: str = "input-export"
    #: How often the scheduler asks whether any WhatsApp stage is owed.
    #:
    #: Defaults to the ServiceNow cadence because that is the frequency the
    #: monitor effectively had when it ran inside the ServiceNow cycle; giving
    #: it a job of its own should not also change how often it runs. It reaches
    #: no external system - a local file, the database and a local embedding
    #: endpoint - so this is not an external request-rate decision.
    whatsapp_monitor_interval_minutes: int = 10
    #: Explicit, never inferred. `05/06/2026` is the fifth of June or the
    #: sixth of May depending on who exported it, and guessing would shift a
    #: whole conversation by months.
    whatsapp_export_date_order: str = "DMY"
    #: Export timestamps carry no offset. Interpreting them in the *machine's*
    #: timezone would make the same file import differently on a laptop and on
    #: the server, so the zone is configuration. Empty means APP_TIMEZONE.
    whatsapp_export_timezone: str = ""

    @field_validator("servicenow_general_sync_months", "servicenow_general_sync_max_pages")
    @classmethod
    def _general_sync_positive(cls, value: int) -> int:
        if value < 1:
            raise ValueError("must be at least 1")
        return value

    @field_validator("servicenow_general_sync_page_size")
    @classmethod
    def _general_sync_page_bounded(cls, value: int) -> int:
        if not 1 <= value <= 10_000:
            raise ValueError("must be between 1 and 10000 (the instance's own ceiling)")
        return value

    @field_validator("servicenow_general_sync_pause_seconds")
    @classmethod
    def _general_sync_pause_not_negative(cls, value: float) -> float:
        if value < 0:
            raise ValueError("must not be negative")
        return value

    @field_validator("false_urgent_sla_sys_id", "resolved_incident_sla_sys_id", mode="before")
    @classmethod
    def _sla_sys_id_is_an_id_or_nothing(cls, value: object) -> object:
        """A ``sys_id`` is 32 lower-case hex characters, or it is not set.

        A typo here would not fail anywhere else: the ``task_sla`` request would ask for a
        definition
        that does not exist and come back empty every hour. Blank is no value; capitals are read as
        the instance writes them.
        """
        if value is None:
            return None
        text = str(value).strip().lower()
        if not text:
            return None
        if len(text) != 32 or any(char not in "0123456789abcdef" for char in text):
            raise ValueError(
                "an SLA definition's sys_id is 32 hexadecimal characters "
                "(copy it from the definition's record on the instance)"
            )
        return text

    @field_validator("first_response_sla_sys_ids", mode="before")
    @classmethod
    def _first_response_ids_are_ids(cls, value: object) -> str:
        """A comma separated list of ``sys_id``s: 32 lower-case hex each, none twice, at most ten.

        Written back normalised (lower case, one comma, no blanks) so the property reads it
        without guessing. A typo would not fail anywhere else - the request would come back empty
        every hour - so it stops the start, naming the entry.
        """
        if value is None:
            return ""
        entries = [part.strip().lower() for part in str(value).split(",") if part.strip()]
        for entry in entries:
            if len(entry) != 32 or any(char not in "0123456789abcdef" for char in entry):
                raise ValueError(
                    f"{entry!r} is not an SLA definition's sys_id: 32 hexadecimal characters "
                    "(copy it from the definition's record on the instance)"
                )
        if len(entries) != len(set(entries)):
            raise ValueError("an SLA definition's sys_id is written once")
        if len(entries) > 10:
            raise ValueError("at most ten SLA definitions")
        return ",".join(entries)

    @property
    def first_response_sla_ids(self) -> tuple[str, ...]:
        """The first-response SLA definitions' ids, in the order they were written."""
        return tuple(part for part in self.first_response_sla_sys_ids.split(",") if part)

    @field_validator("false_urgent_sla_name", "resolved_incident_sla_name")
    @classmethod
    def _sla_name_can_be_written_in_a_query(cls, value: str) -> str:
        """A definition's name goes into an encoded query: ``^`` would end the condition."""
        text = value.strip()
        if not text or "^" in text:
            raise ValueError("an SLA definition's name is not empty and holds no '^'")
        return text

    @model_validator(mode="after")
    def _the_two_sla_definitions_are_two(self) -> Settings:
        ids = (self.false_urgent_sla_sys_id, self.resolved_incident_sla_sys_id)
        if ids[0] is not None and ids[0] == ids[1]:
            raise ValueError(
                "FALSE_URGENT_SLA_SYS_ID and RESOLVED_INCIDENT_SLA_SYS_ID are the same id; "
                "they are two definitions"
            )
        if self.false_urgent_sla_name == self.resolved_incident_sla_name:
            raise ValueError(
                "FALSE_URGENT_SLA_NAME and RESOLVED_INCIDENT_SLA_NAME are the same name; "
                "they are two definitions"
            )
        return self

    @field_validator("whatsapp_export_date_order")
    @classmethod
    def _known_date_order(cls, value: str) -> str:
        allowed = ("DMY", "MDY", "YMD")
        normalised = value.strip().upper()
        if normalised not in allowed:
            raise ValueError(f"must be one of {', '.join(allowed)}")
        return normalised

    @property
    def whatsapp_timezone(self) -> str:
        """Configured export timezone, defaulting explicitly to APP_TIMEZONE."""
        return self.whatsapp_export_timezone.strip() or self.app_timezone

    # --- WhatsApp conversation grouping (Phase 09) --------------------------
    #: Silence long enough to end a conversation. A deterministic temporal
    #: rule, not topic detection: an operational thread is a burst of
    #: messages, and the next burst hours later is a different discussion.
    #: Changing it changes grouping identity, so it is part of the group key.
    whatsapp_conversation_gap_minutes: int = 30

    @field_validator("whatsapp_conversation_gap_minutes")
    @classmethod
    def _gap_must_be_positive(cls, value: int) -> int:
        # Zero would put every message in its own conversation, which is not
        # a grouping at all; a negative gap has no meaning.
        if value < 1:
            raise ValueError("must be at least 1 minute")
        return value

    # --- Big Project membership (Phase 17) ---------------------------------
    #: An **override** for the phrase that makes a record part of the Big
    #: Project. Comma separated, following `ai_internal_host_allowlist` above
    #: rather than inventing a second list syntax.
    #:
    #: Blank is the default and means the canonical product phrase,
    #: `big_project.terms.CANONICAL_PHRASE` - `הפרויקט הגדול`. The phrase is a
    #: product decision rather than a deployment detail, so a checkout with no
    #: `.env` entry works correctly and the page never reports that it does not
    #: know what the project is called. Setting this replaces the phrase for
    #: one deployment; it does not add aliases to the canonical one, and
    #: approving a new alias is a product decision made next to that constant.
    #:
    #: **Still never inference.** Whatever the effective term set is, it is
    #: matched literally. Reading whichever phrase happens to recur in
    #: DEVELOPMENT and treating that as the project name would make the page's
    #: population a guess that changes silently when the data does, and an
    #: empty term set is refused outright rather than read as "match
    #: everything".
    #:
    #: Not a secret. This is ordinary application configuration - a project
    #: name an operator would say out loud - so it is logged and reported like
    #: any other setting. It is still not published through `/api/ui-config`,
    #: because the browser has no use for it: membership is decided in SQL, and
    #: the page receives the resulting records.
    big_project_terms: str = ""

    # --- Activity coordination (Phase 18) ----------------------------------
    #: The `change_request.u_state` values the coordination board leaves out.
    #:
    #: Comma separated integers, like the other list settings here. The default
    #: is the company's Canceled state (`u_state = 4`): a called-off activity is
    #: not something a planning meeting coordinates. It is configuration rather
    #: than a constant because the project asked for cancellation to be a
    #: configurable state rule, not a hard-coded one - and it is `u_state`, never
    #: ServiceNow's built-in `state`, whose ladder merely looks similar.
    #:
    #: An empty value excludes nothing. A NULL `u_state` is never excluded by
    #: this rule: an activity whose lifecycle is unknown is not a cancelled one.
    activity_coordination_excluded_states: str = "4"
    #: How long discovered ServiceNow metadata - the Change form layout, a
    #: related table's columns and parent reference - is reused before being
    #: read again. Metadata changes when an administrator edits a form, not
    #: between two clicks, and re-reading it on every modal would multiply the
    #: GETs each open costs.
    activity_coordination_metadata_ttl_seconds: int = 600

    # --- The activity record's source (Phase 18, fourth revision) ------------
    #: Where the coordination record - the form fields, the six tables and the files,
    #: bytes included - is read from. There is one answer: PostgreSQL.
    #:
    #: Opening a record, changing a filter, the browser's background load, opening a
    #: section and previewing or downloading a file make no request to ServiceNow; the
    #: ServiceNow client refuses to be used while an HTTP request is being served
    #: (``app.services.servicenow.access``). ServiceNow is read by the scheduled
    #: synchronisation, the nightly comparison and explicit manual tools only.
    #:
    #: ``live`` and ``shadow`` existed while the copy was being built; both read
    #: ServiceNow on a user's behalf and are no longer accepted. A configuration that
    #: still names one is rejected at start-up with the reason, rather than quietly
    #: reinstating live reads.
    activity_record_source: Literal["db"] = "db"

    @field_validator("activity_record_source", mode="before")
    @classmethod
    def _record_source_is_the_database(cls, value: object) -> object:
        if isinstance(value, str) and value.strip().lower() in {"live", "shadow"}:
            raise ValueError(
                f"ACTIVITY_RECORD_SOURCE={value.strip()} is no longer supported: the activity "
                "record, its related tables and its files are served from PostgreSQL and a "
                "user's request never reads ServiceNow. Remove the setting or use `db`."
            )
        return value.strip().lower() if isinstance(value, str) else value

    #: Whether the record-facts job runs: the first response of a ticket and the form of a
    #: request, read from ServiceNow, and the nature of a problem, chosen by a model. Each step
    #: reads only what is missing or has changed, so a quiet cycle asks ServiceNow for nothing.
    record_facts_enabled: bool = True
    #: How far back from now a record's opening can be and still have its facts kept current.
    #: Older records keep whatever was read for them and are not asked about again.
    record_facts_lookback_days: int = 400
    #: Records asked about in one ServiceNow request. The query names every one of them, so this
    #: is bounded by what a URL carries as much as by what the instance prefers.
    record_facts_batch_size: int = 50
    #: Problems sent to the model at once. Each is one small request to the classifier endpoint.
    record_facts_classifier_concurrency: int = 4
    #: Below this a model's choice of a problem's nature is recorded and not used: a problem in
    #: the wrong bar is worse than a problem in none.
    problem_nature_min_confidence: Decimal = Decimal("0.70")
    #: The name of the group whose children are the *supporters* on the Requests dashboard. A
    #: request is a supporter's when its assignment group's parent is this group, and a customer's
    #: when it has a group whose parent is something else. Compared by name, case-sensitively.
    support_parent_group_name: str = "Compute-Switch-CTS"
    #: The stored value of "Urgent" in ``incident.impact``, when the instance has such a choice.
    #: The standard choices are 1 High, 2 Medium, 3 Low and nothing is Urgent, so unset means no
    #: ticket is Urgent. Read the instance's own choice list (``sys_choice`` for ``task.impact``)
    #: before setting it; it is never guessed.
    incident_impact_urgent_value: int | None = None
    #: The SLA definition the False Urgent card is about, by name. The card counts the tickets
    #: that carry it and whose Impact is not Urgent; there is no date condition.
    false_urgent_sla_name: str = "Priority Critical - Iron Swords"
    #: The exact ``sys_id`` of that definition on *this* instance (NP, PREP and PROD each have their
    #: own). When set it is the identity, and the name is only what the card calls it: a name can be
    #: shared by two definitions or edited, an id cannot.
    false_urgent_sla_sys_id: str | None = None
    #: The other definition an incident gets when it is opened (the owner, 2026-11-10): an incident
    #: opened as Urgent carries ``false_urgent_sla_name``, any other (High, Normal, Low) carries
    #: this
    #: one. Together they are the only SLA rows the ``task_sla`` request asks for
    #: (:mod:`app.services.sync.sla_scope`).
    resolved_incident_sla_name: str = "Resolved Incident"
    #: The exact ``sys_id`` of that definition on *this* instance - the global variable the owner
    #: writes, like ``FALSE_URGENT_SLA_SYS_ID``. Unset, the request names the definition by its name
    #: (a dot-walked condition) instead.
    resolved_incident_sla_sys_id: str | None = None
    #: The SLA definitions whose first completed cycle says when a ticket was first answered (the
    #: owner, 2026-11-19): ``Priority Low``, ``Priority Moderate``, ``Priority High - Iron Swords``
    #: and ``Priority Critical - Iron Swords`` on the company instance. Comma separated ``sys_id``s,
    #: any order; each is per instance. Unset, the first-response read of ``task_sla`` is not built
    #: at all - a read with no definition named would ask for the whole table
    #: (:mod:`app.services.sync.sla_response`).
    first_response_sla_sys_ids: str = ""
    #: What the False Urgent card does with a ticket that carries the SLA, is not Urgent, and has
    #: no readable environment. ``apart`` (the company's rule): counted apart and said, never in
    #: the bars. ``count``: counted as a false urgent, because an instance that carries no
    #: environment on its tickets would otherwise show none at all. ``auto`` (default): ``count``
    #: for the demonstration profile, ``apart`` for the company's.
    false_urgent_unknown_environment: Literal["auto", "count", "apart"] = "auto"

    #: Whether the activity children synchronisation (the six tables and the
    #: files' metadata) runs on the ServiceNow cycle's own schedule.
    activity_children_sync_enabled: bool = True
    #: The nightly comparison that looks for activities that lost rows or files (a deletion
    #: detector: a complete inventory read of the children, once a night). Off by default: the
    #: business process deletes nothing in ServiceNow, so nothing is read to find deletions and
    #: no local row is retired because a delta did not mention it. A refresh of an activity that
    #: is read for another reason still replaces that activity's whole child set, as before.
    activity_children_nightly_reconcile_enabled: bool = False
    #: Rows of one page of a related-table read. A starting point to measure from.
    activity_children_page_size: int = 200
    #: Activities refreshed together: every ServiceNow request in a batch asks for
    #: all of them at once, and the batch is written in one transaction.
    activity_children_batch_size: int = 20
    #: ServiceNow requests in flight at once during a refresh.
    activity_children_concurrency: int = 2
    #: How long one cycle may keep refreshing activities before it stops and lets
    #: the next cycle continue. The first fill is many batches; this is what keeps
    #: it from becoming one run that never ends.
    activity_children_cycle_budget_seconds: int = 480
    #: A record whose last successful synchronisation is older than this is
    #: shown with a warning that its data may be out of date.
    activity_children_stale_after_minutes: int = 90
    #: The nightly comparison refuses to retire rows when more than this share of
    #: the stored activities appear to have lost rows at once: that looks like a
    #: read problem, not a thousand deletions.
    activity_children_max_removal_fraction: float = 0.2
    #: The files' bytes. Downloads happen only inside a synchronisation execution; these
    #: bound one execution so a backfill of many files is several cycles, not one that
    #: never ends, and so a large changed file cannot starve the rest.
    #:
    #: Whether the bytes of the files are downloaded at all. On is what the system has always
    #: done (the metadata of every file is kept either way); off keeps the metadata only and makes
    #: no download request - the choice between keeping the bytes and not is the owner's, so it is
    #: a setting and not an edit. Every download is a request recorded as a ``binary`` dispatch.
    activity_attachments_download_enabled: bool = True
    #: Downloads in flight at once. Modest on purpose: each is a long GET against an
    #: instance other people are using.
    activity_attachments_concurrency: int = 2
    #: Files downloaded, then revalidated against the source in one batched read, then
    #: published - per round. Bounds what is staged on disk at once.
    activity_attachments_round_files: int = 8
    #: How long one cycle may keep downloading files before the next continues.
    activity_attachments_cycle_budget_seconds: int = 300
    #: The most bytes one cycle downloads. A first backfill of large files is several
    #: cycles. (The nightly comparison has four times this.)
    activity_attachments_cycle_max_bytes: int = 256 * 1024 * 1024
    #: A failed download is retried after 2^failures minutes, never later than this.
    activity_attachments_retry_cap_minutes: int = 60
    #: How many times one file is tried within a single execution (a source change
    #: during the download is retried once at once; further tries wait for the next run).
    activity_attachments_attempts_per_run: int = 2

    @field_validator(
        "activity_attachments_concurrency",
        "activity_attachments_round_files",
        "activity_attachments_cycle_budget_seconds",
        "activity_attachments_cycle_max_bytes",
        "activity_attachments_retry_cap_minutes",
        "activity_attachments_attempts_per_run",
    )
    @classmethod
    def _attachments_positive(cls, value: int) -> int:
        if value < 1:
            raise ValueError("must be at least 1")
        return value

    #: The files window: the files of the activities from ``past_days`` days ago to
    #: ``future_months`` months ahead - widened to whole weeks, so a week the reader reaches is
    #: complete - are listed in ONE request per cycle (the cycle's cadence, an hour), and new,
    #: changed and deleted files are applied from that one complete answer. Nothing a person does
    #: on the page asks ServiceNow for anything.
    activity_files_window_enabled: bool = True
    #: How far back the window starts (a week) and how far ahead it reaches (a month).
    activity_files_window_past_days: int = 7
    activity_files_window_future_months: int = 1
    #: The most activities one list request names. The list is *one* request that names them
    #: all, so this bounds its address; a window with more is read in as few requests as fit.
    activity_files_window_max_activities: int = 100

    @field_validator("activity_files_window_past_days", "activity_files_window_future_months")
    @classmethod
    def _files_window_not_negative(cls, value: int) -> int:
        if value < 0:
            raise ValueError("must not be negative")
        return value

    @field_validator("activity_files_window_max_activities")
    @classmethod
    def _files_window_positive(cls, value: int) -> int:
        if value < 1:
            raise ValueError("must be at least 1")
        return value

    #: A read that hangs on another table - the six related ``u_*`` tables and the files list on
    #: the Change mirror, the journal on the incident mirror - is not sent while its parent table
    #: gave no output (the owner's rule, 2026-11-07; see :mod:`app.services.sync.quiet`). There
    #: is no longest age and no exception: skipping only waits, and the next read that is sent
    #: asks for the whole gap from the stored position. ``False`` asks every dependent every hour.
    dependent_quiet_enabled: bool = True

    #: A removal that looks like a read problem - a section that was populated and now
    #: reads empty, or a large share of a batch's rows vanishing at once - is not
    #: applied when first seen. It is applied once a later complete read, at least
    #: this many minutes after the first, still reports it. A real deletion is only
    #: delayed; a read problem (permission loss, a filtered result) usually has gone
    #: by then, and the rows were never hidden.
    activity_children_removal_confirm_minutes: int = 360
    #: ``table=field`` pairs, comma separated, that name the column linking a
    #: related table to its Change when the instance's metadata cannot say. Never
    #: guessed: a table with several candidates stays unmapped until named here.
    activity_children_parent_overrides: str = ""

    @field_validator(
        "activity_children_page_size",
        "activity_children_batch_size",
        "activity_children_concurrency",
        "activity_children_cycle_budget_seconds",
        "activity_children_stale_after_minutes",
        "activity_children_removal_confirm_minutes",
    )
    @classmethod
    def _children_positive(cls, value: int) -> int:
        if value < 1:
            raise ValueError("must be at least 1")
        return value

    @field_validator("activity_children_batch_size")
    @classmethod
    def _children_batch_bounded(cls, value: int) -> int:
        if value > 20:
            raise ValueError("ACTIVITY_CHILDREN_BATCH_SIZE must be at most 20")
        return value

    @field_validator("activity_children_max_removal_fraction")
    @classmethod
    def _children_fraction(cls, value: float) -> float:
        if not 0 < value <= 1:
            raise ValueError("must be greater than 0 and at most 1")
        return value

    @field_validator("activity_children_parent_overrides")
    @classmethod
    def _children_overrides_well_formed(cls, value: str) -> str:
        _parse_parent_overrides(value)
        return value

    @property
    def activity_children_parent_override_map(self) -> dict[str, str]:
        """The configured parent columns, parsed."""
        return _parse_parent_overrides(self.activity_children_parent_overrides)

    @field_validator("activity_coordination_excluded_states")
    @classmethod
    def _integer_list(cls, value: str) -> str:
        for part in value.split(","):
            cleaned = part.strip()
            if cleaned and not cleaned.lstrip("-").isdigit():
                raise ValueError(
                    "ACTIVITY_COORDINATION_EXCLUDED_STATES must be comma-separated integers"
                )
        return value

    @property
    def activity_coordination_excluded_u_states(self) -> frozenset[int]:
        """The configured exclusion set, parsed."""
        return frozenset(
            int(part.strip())
            for part in self.activity_coordination_excluded_states.split(",")
            if part.strip()
        )

    # --- AI gateway and embedding backend (Phase 01 amendment) -------------
    # Two separate capabilities. A local embedding model must not be forced
    # through LiteLLM merely because the LLMs are.
    ai_llm_gateway_type: Literal["litellm"] = "litellm"
    #: Where chat/classification requests go. Empty means no gateway is
    #: configured, which is the default and is not an error - CloudVision's
    #: deterministic ingestion and dashboards never need one.
    #: Kept out of every generic rendering: `repr`, `str` and `model_dump`.
    #: The path can carry a deployment key - `sanitise_endpoint()` drops it
    #: for exactly that reason - so leaving the raw value in a traceback, a
    #: debugger or a serialised config snapshot would have undone that.
    #:
    #: Not a `SecretStr`: it is a URL, and the policy rejects userinfo
    #: outright. It is merely *capable* of carrying a secret, which is a
    #: weaker claim needing a narrower answer. `safe_summary()` is the
    #: supported way to export or display it, and the value stays readable to
    #: the code that has to connect with it.
    ai_llm_base_url: str | None = Field(default=None, repr=False, exclude=True)
    ai_llm_api_key: SecretStr | None = None
    #: Per-capability endpoints. The assistant and the classifier are two
    #: different jobs with different latency and cost profiles, and in a local
    #: deployment they are routinely two different processes - a chat model
    #: beside a smaller classification model, or one of them remote while the
    #: other runs on the machine. One shared URL forced them together.
    #:
    #: Each falls back to ``AI_LLM_BASE_URL`` when unset, so an existing
    #: configuration keeps working unchanged and a deployment that genuinely
    #: has one gateway still configures one variable.
    #:
    #: Excluded from repr and dumps for the same reason the shared one is: the
    #: path can carry a deployment key.
    ai_assistant_base_url: str | None = Field(default=None, repr=False, exclude=True)
    ai_assistant_api_key: SecretStr | None = None
    ai_classifier_base_url: str | None = Field(default=None, repr=False, exclude=True)
    ai_classifier_api_key: SecretStr | None = None
    #: Model aliases stay configuration. Business logic must never branch on
    #: a vendor or an alias; Phase 25 validates the real ones.
    ai_classifier_model: str | None = None
    ai_assistant_model: str | None = None
    #: Setting a URL is not consent. An external development gateway is
    #: unusable until this is switched on deliberately.
    ai_allow_external_dev: bool = False
    #: **Declarative only since Phase 15.1.** It records what a deployment
    #: believes it holds, and it no longer blocks anything: the AI runtime is
    #: governed by which endpoints are configured, not by a claim about the
    #: records. Kept so existing `.env` files keep loading and so a reader can
    #: still see what a deployment declared.
    ai_data_policy: AIDataPolicy = AIDataPolicy.SYNTHETIC_ONLY
    #: **Declarative only since Phase 15.1**, for the same reason.
    #:
    #: It briefly gated the classifier - development plus `synthetic_only` plus
    #: this flag plus a loopback endpoint. That rule blocked the configured
    #: runtime on this machine, where every record is deliberate demo data, and
    #: made the classifier the one capability that refused content the
    #: assistant and the embedder were already sending to the same service.
    ai_development_data_is_synthetic: bool = False
    #: Comma separated. An entry is an exact host, or a suffix rule written
    #: with a leading dot so it can only match at a label boundary.
    ai_internal_host_allowlist: str = ""
    #: How long one gateway call may take. Bounded so an unresponsive model
    #: cannot stall a synchronisation page: classification is enrichment, and
    #: a mirror that is correct and late beats one that is blocked.
    ai_llm_timeout_seconds: float = 60.0
    #: Ceiling on the tokens one answer may generate.
    #:
    #: A timeout alone is not a bound: it decides how long CloudVision waits,
    #: not how long the model runs. With no ceiling, a reasoning model that
    #: fails to emit a stop token generates until the client disconnects - and
    #: on a server whose context is smaller than prompt-plus-answer, the context
    #: shift that follows discards the instructions, so it *cannot* stop. That
    #: was measured here: 1,325 prompt tokens, 15,675 generated, 120 seconds,
    #: and a degraded answer where a grounded one was available in eight.
    #:
    #: 2048 is chosen to fit inside a 4096-token server context alongside a
    #: normal CloudVision prompt, so the ceiling is reached before any context
    #: shift is. Raise it only alongside the model server's own context.
    #:
    #: **The server's context is the other half of this setting**, and it is set
    #: where the server runs rather than here: on this deployment Ollama is a
    #: host process and takes ``OLLAMA_CONTEXT_LENGTH``, which defaults to 4096.
    #: 2048 out of 4096 leaves a normal prompt barely enough room, so the
    #: environment variable is set to 8192 - measured, and the value at which a
    #: full answer stops being marginal. The ceiling here stays at 2048 either
    #: way: it is what makes a runaway generation impossible, and a larger
    #: server context is headroom rather than permission to remove the bound.
    ai_llm_max_output_tokens: int = 2048
    #: How much the *assistant's* model may think before answering ("none", "minimal", "low",
    #: "medium", "high"); empty sends no such field. Thinking is paid for out of the output
    #: ceiling above, and for choosing sentences or phrasing a record it buys nothing: on the
    #: development server a three-number choice cost 700 tokens of thinking, and a harder one
    #: spent the whole ceiling and returned nothing. The classifier is not affected.
    ai_assistant_reasoning_effort: str | None = None

    #: Bounded assistant behaviour. Each of these is a cost an operator should
    #: be able to tune without a code change, and each has a hard ceiling
    #: because the failure mode is an unbounded prompt or an unbounded query.
    #:
    #: How many earlier turns a follow-up may see. Measured in turns rather
    #: than characters: a conversation's tenth turn rarely needs its first,
    #: and a budget in messages is one a reader can reason about.
    ai_assistant_max_conversation_turns: int = Field(default=6, ge=1, le=50)
    #: What "לאחרונה" means when a question uses a phrase with no defined
    #: boundary. The resolved range is always surfaced in the answer, so this
    #: is a stated assumption rather than a hidden one.
    ai_assistant_default_recent_days: int = Field(default=30, ge=1, le=365)
    #: How many chunks one semantic question may retrieve.
    ai_assistant_retrieval_top_k: int = Field(default=8, ge=1, le=50)
    #: The most tokens the assistant puts into one prompt, evidence included. It has to
    #: leave room, inside the model server's context window, for the model's own reasoning
    #: and its answer: a longer prompt is not rejected by the server, it is silently cut
    #: from the front, and the instructions go first. The default fits a 4,096-token
    #: window; a deployment with a longer one raises it.
    ai_assistant_prompt_budget_tokens: int = Field(default=2600, ge=800, le=120_000)
    #: Whether a question about a technology the reference library does not hold may be
    #: answered from the model's own general knowledge, under a label the code writes and
    #: apart from the company's records. Off: such a question gets the refusal that stood
    #: (no verified document, plus what the company's records say). **On by default since
    #: 2026-11-03, at the product owner's request**: the assistant tells a question about the
    #: company's records (a table, a count, one record) from a general question by itself. The
    #: deployment's model has not been evaluated on its Hebrew, its abstention and its tables;
    #: until it is, a reply that fails the checks is not shown and the refusal stands.
    ai_assistant_general_explanations_enabled: bool = True

    #: Which embedding implementation to build, or "disabled" - the default,
    #: and never an error. Ingestion, synchronisation and the dashboards do
    #: not need vectors.
    embedding_backend: str = BACKEND_DISABLED
    embedding_model: str | None = None
    #: Excluded from repr and dumps for the same reason the gateway URL is: a
    #: base URL can carry a deployment key in its path.
    embedding_base_url: str | None = Field(default=None, repr=False, exclude=True)
    #: The vector width, when a deployment already knows it. Never a guess and
    #: never a default: the company model's width is settled in Phase 25, and
    #: a wrong constant here would silently define an incomparable space.
    #:
    #: For the HTTP backend this is a *cross-check*, not a substitute for
    #: asking. The service is the authority on how wide its vectors are; a
    #: configured value that disagrees is a configuration error worth failing
    #: on rather than a value to prefer.
    embedding_dimension: int | None = None
    #: The embedding service's credential, when it needs one. Separate from
    #: ``AI_LLM_API_KEY`` because the two are separate capabilities that may be
    #: separate deployments - a local embedding model beside a company gateway
    #: is the expected shape, and sharing one key setting would force them
    #: together.
    embedding_api_key: SecretStr | None = None
    #: How many texts go in one embedding request.
    embedding_batch_size: int = Field(default=16, ge=1, le=256)
    #: How long one embedding request may take. Separate from the gateway's:
    #: an indexing batch and a chat completion have different shapes, and a
    #: query embedding sits in the latency path of every semantic question.
    embedding_timeout_seconds: float = Field(default=60.0, gt=0, le=600)

    @property
    def ai_internal_host_list(self) -> tuple[str, ...]:
        return tuple(
            host.strip() for host in self.ai_internal_host_allowlist.split(",") if host.strip()
        )

    @property
    def assistant_gateway_base_url(self) -> str | None:
        """Where assistant completions go: its own endpoint, else the shared one."""
        return self.ai_assistant_base_url or self.ai_llm_base_url

    @property
    def assistant_gateway_api_key(self) -> SecretStr | None:
        """The assistant's own key, else the shared one.

        Resolved beside the URL rather than independently. A per-capability
        endpoint with the shared endpoint's key would send one service's
        credential to another, which is worse than sending none.
        """
        return self.ai_assistant_api_key or (
            self.ai_llm_api_key if self.ai_assistant_base_url is None else None
        )

    @property
    def classifier_gateway_base_url(self) -> str | None:
        """The same question for the classifier."""
        return self.ai_classifier_base_url or self.ai_llm_base_url

    @property
    def classifier_gateway_api_key(self) -> SecretStr | None:
        return self.ai_classifier_api_key or (
            self.ai_llm_api_key if self.ai_classifier_base_url is None else None
        )

    @property
    def ai_llm_is_configured(self) -> bool:
        """Whether *any* gateway endpoint exists. Says nothing about reachability.

        Any, not the shared one: since the assistant and the classifier may
        each name their own, a deployment can be fully configured with
        ``AI_LLM_BASE_URL`` empty. Reading this as "the shared variable is
        set" would report such a deployment as having no AI at all.
        """
        return bool(
            self.ai_llm_base_url or self.ai_assistant_base_url or self.ai_classifier_base_url
        )

    @property
    def ai_assistant_is_configured(self) -> bool:
        """Whether the assistant has both an endpoint and a model to call.

        Both, because either alone is unusable: the factory returns ``None``
        without a model alias, and a UI that reported "configured" from the
        URL alone would send an operator looking for a network fault that is
        really an empty variable.
        """
        return bool(self.assistant_gateway_base_url) and bool(self.ai_assistant_model)

    @property
    def ai_classifier_is_configured(self) -> bool:
        """The same question for the classifier's own endpoint and alias."""
        return bool(self.classifier_gateway_base_url) and bool(self.ai_classifier_model)

    @property
    def embedding_is_configured(self) -> bool:
        """Whether any embedding backend is selected. Quality is a separate question."""
        return self.embedding_backend != BACKEND_DISABLED

    @property
    def embedding_is_semantic(self) -> bool:
        """Whether the selected backend produces vectors that mean anything.

        The deterministic backend is a real backend and a perfectly good one
        for testing the index plumbing. It ranks nothing, so a deployment
        running it has search that returns rows in an order no reader would
        call relevance - and an operator deserves to be told that in those
        terms rather than seeing a green light.
        """
        return self.embedding_is_configured and self.embedding_backend != FAKE_BACKEND

    @property
    def ai_declares_company_data(self) -> bool:
        """What this deployment says it holds. Governs nothing.

        Retained as a readable declaration - a company profile that has
        declared real content permitted is worth seeing in a startup summary -
        and deliberately consulted by no runtime path. Phase 15.1 removed the
        content gate it used to feed; whether a capability may run is decided
        by whether its endpoint and model are configured.
        """
        return (
            self.ai_data_policy is AIDataPolicy.COMPANY_INTERNAL_ALLOWED
            and self.deployment_profile is DeploymentProfile.COMPANY
        )

    @field_validator(
        "ai_llm_api_key",
        "ai_assistant_api_key",
        "ai_classifier_api_key",
        "embedding_api_key",
        mode="after",
    )
    @classmethod
    def _blank_secret_is_no_secret(cls, value: SecretStr | None) -> SecretStr | None:
        """An empty key setting means no key, not an empty one.

        `.env` files are written from a template, so `EMBEDDING_API_KEY=` with
        nothing after it is the *normal* shape for a service that needs no
        credential - and pydantic reads it as `SecretStr("")`, which is not
        `None`. Every consumer then built the header `Authorization: Bearer `,
        with a trailing space and no value.

        That is not merely useless: it is an illegal header value, and h11
        rejects the request before it leaves the process. The failure surfaces
        as `LocalProtocolError` - a transport error naming nothing an operator
        could connect to an empty line in their configuration.

        Normalised here rather than in each client, so the four call sites
        cannot disagree about what an empty string means.
        """
        if value is None:
            return None
        return value if value.get_secret_value().strip() else None

    @field_validator("embedding_dimension", mode="before")
    @classmethod
    def _a_blank_dimension_is_no_dimension(cls, value: object) -> object:
        """``EMBEDDING_DIMENSION=`` with nothing after it is "not written", not a number to parse.

        The company's settings template ships the embedding lines empty (search by meaning is off
        until the company has a service), and an empty value is what an operator leaves in a line
        they have no answer for. Left to the integer parser it stopped the first start of every
        container - the migration included - with a message about an integer.
        """
        if isinstance(value, str) and not value.strip():
            return None
        return value

    @field_validator("embedding_dimension")
    @classmethod
    def _dimension_must_be_positive(cls, value: int | None) -> int | None:
        if value is not None and value <= 0:
            raise ValueError("must be greater than zero")
        return value

    @model_validator(mode="after")
    def _embedding_endpoint_is_permitted(self) -> Settings:
        """Hold the embedding backend to the same host policy as the gateway.

        Separate capability, separate transport, same question: embedding
        inputs are the searchable text of real changes and conversations, so
        an endpoint that may not receive a classification prompt may not
        receive them either. Checked at start-up, because discovering it on
        the first indexing pass would mean discovering it after the first
        batch had already been sent.
        """
        if not self.embedding_base_url:
            return self
        try:
            validate_embedding_endpoint(
                self.embedding_base_url,
                profile=self.deployment_profile,
                allow_external_dev=self.ai_allow_external_dev,
                data_policy=self.ai_data_policy,
                internal_allowlist=self.ai_internal_host_list,
            )
        except AIPolicyError as exc:
            raise ValueError(str(exc)) from None
        return self

    @model_validator(mode="after")
    def _ai_endpoint_is_permitted(self) -> Settings:
        """Refuse an endpoint this profile does not allow, at start-up.

        Every configured endpoint, not only the shared one: a per-capability
        URL that skipped this would be an approval bypass with a new name.

        Pure: no DNS, no socket, no model listing. Discovering that an
        endpoint was never approved on the first classification request would
        mean discovering it after the first record had already been sent.
        """
        for base_url, setting_name in (
            (self.ai_llm_base_url, LLM_ENDPOINT_SETTING),
            (self.ai_assistant_base_url, ASSISTANT_ENDPOINT_SETTING),
            (self.ai_classifier_base_url, CLASSIFIER_ENDPOINT_SETTING),
        ):
            if not base_url:
                continue
            try:
                validate_ai_endpoint(
                    base_url,
                    profile=self.deployment_profile,
                    allow_external_dev=self.ai_allow_external_dev,
                    data_policy=self.ai_data_policy,
                    internal_allowlist=self.ai_internal_host_list,
                    setting_name=setting_name,
                )
            except AIPolicyError as exc:
                # Re-raised as ValueError so pydantic reports it as ordinary
                # settings validation - and the message never carries the URL's
                # credentials, because the policy strips them. It does name the
                # variable to fix, which is why each is validated separately.
                raise ValueError(str(exc)) from None
        return self

    # --- Grafana DCI ingestion (Phase 19) ---------------------------------
    # Grafana is read through two calls only: the dashboard definition (GET)
    # and Grafana's datasource query API (POST /api/ds/query), which executes a
    # query without changing any Grafana resource. See `app.services.dci`.
    grafana_url: str | None = None
    grafana_service_account_token: SecretStr | None = None
    #: How often the DCI inventory and line status are read. Five minutes, not
    #: the hour this setting carried while the job was a placeholder: a line's
    #: status is only as current as the last poll, and an hour-old UP is not a
    #: statement about now.
    grafana_sync_interval_minutes: int = 5
    #: Per-request timeout for Grafana calls, in seconds.
    grafana_request_timeout_seconds: float = 20.0
    #: The dashboard whose panel queries define the DCI source contract. The
    #: dashboard is where operators maintain the queries; CloudVision executes
    #: them server-side rather than keeping a second copy.
    grafana_dci_dashboard_uid: str | None = None
    #: Comma-separated panel ids whose queries return the DCI line inventory.
    #: Each must be parsed by Grafana's backend - a panel whose data is shaped
    #: only in the browser returns no fields to an API client.
    grafana_dci_panel_ids: str = ""
    #: Optional dashboard variable that lists the sites. Without it a site with
    #: no DCI line at all would be invisible, because lines are what name sites.
    grafana_dci_site_variable: str | None = None
    #: Which returned field carries which DCI fact, as `role=field` pairs.
    #: Required roles: site, peer, line, type, status. Optional: time.
    grafana_dci_fields: str = "site=dc,peer=peer,line=line,type=type,status=status"
    #: Source line-type values and the DCI family each one means, matched
    #: without regard to case. A value not listed rejects the run: an unknown
    #: family must never be guessed into DATA.
    grafana_dci_family_values: str = "data=DATA,oob=OOB"
    #: Source status values and the line state each one means, matched without
    #: regard to case. A value not listed is recorded as UNKNOWN.
    grafana_dci_status_values: str = "up=UP,down=DOWN"
    #: The deployment has exactly this many DCI sites. A run that resolves a
    #: different number is rejected rather than published.
    dci_expected_site_count: int = 4
    #: How old a line's latest observation may be and still describe the line
    #: now. Older, and the line's effective state is UNKNOWN.
    dci_freshness_seconds: int = 900
    #: Accepted runs a line may be missing from before it is deactivated. One
    #: absence from a complete inventory is not yet proof of decommissioning.
    dci_link_absence_grace_runs: int = 3
    #: How much of Grafana's answer to each request is kept, as text, so that the window beside the
    #: sources can show what Grafana returned (the owner, 2026-11-21): the whole answer when it
    #: fits, otherwise its first part. 0 keeps only the shape of the answer - its fields, their
    #: types and a few rows - and no text.
    grafana_last_answer_bytes: int = 262_144
    #: How often the scheduler reads the whole dashboard once, panel by panel, to show what Grafana
    #: holds beyond the panels the DCI source names. 0: never from the scheduler (the command
    #: ``python -m app.jobs.grafana_inspect`` still can).
    grafana_inspection_interval_hours: int = 24
    #: The most panels one such reading asks for. A dashboard with more is read in its own order and
    #: the rest are named, not asked for.
    grafana_inspection_max_panels: int = 30

    @field_validator("grafana_last_answer_bytes")
    @classmethod
    def _grafana_answer_bytes_bounded(cls, value: int) -> int:
        if not 0 <= value <= 4_194_304:
            raise ValueError("must be between 0 and 4194304 bytes")
        return value

    @field_validator("grafana_inspection_interval_hours")
    @classmethod
    def _grafana_inspection_interval_bounded(cls, value: int) -> int:
        if not 0 <= value <= 168:
            raise ValueError("must be between 0 and 168 hours")
        return value

    @field_validator("grafana_inspection_max_panels")
    @classmethod
    def _grafana_inspection_panels_bounded(cls, value: int) -> int:
        if not 1 <= value <= 100:
            raise ValueError("must be between 1 and 100 panels")
        return value

    @field_validator("grafana_dci_panel_ids")
    @classmethod
    def _panel_id_list(cls, value: str) -> str:
        for part in value.split(","):
            cleaned = part.strip()
            if cleaned and not cleaned.isdigit():
                raise ValueError("GRAFANA_DCI_PANEL_IDS must be comma-separated panel ids")
        return value

    @field_validator(
        "grafana_sync_interval_minutes",
        "dci_expected_site_count",
        "dci_freshness_seconds",
        "dci_link_absence_grace_runs",
    )
    @classmethod
    def _positive(cls, value: int) -> int:
        if value < 1:
            raise ValueError("must be a positive integer")
        return value

    #: Below this the model's answer is recorded but not accepted. A wrongly
    #: categorised change silently corrupts every dashboard that groups by
    #: type; an uncategorised one is visibly absent. Domain policy, not
    #: transport - it survived the move to the shared gateway untouched.
    change_classification_min_confidence: Decimal = Decimal("0.70")

    local_llm_base_url: str | None = None
    local_llm_model: str | None = None
    local_embedding_model: str | None = None

    @field_validator("record_facts_lookback_days", "record_facts_classifier_concurrency")
    @classmethod
    def _record_facts_positive(cls, value: int) -> int:
        if value < 1:
            raise ValueError("must be a positive integer")
        return value

    @field_validator("record_facts_batch_size")
    @classmethod
    def _record_facts_batch_bounded(cls, value: int) -> int:
        if not 1 <= value <= 100:
            raise ValueError("must be between 1 and 100")
        return value

    @field_validator("change_classification_min_confidence", "problem_nature_min_confidence")
    @classmethod
    def _confidence_within_unit_interval(cls, value: Decimal) -> Decimal:
        if not (Decimal(0) <= value <= Decimal(1)):
            raise ValueError("must be between 0 and 1")
        return value

    @field_validator("ai_llm_timeout_seconds")
    @classmethod
    def _timeout_must_be_positive(cls, value: float) -> float:
        if value <= 0:
            raise ValueError("must be greater than zero")
        return value

    @field_validator("ai_assistant_reasoning_effort")
    @classmethod
    def _reasoning_effort_must_be_known(cls, value: str | None) -> str | None:
        if value is None or not value.strip():
            return None
        cleaned = value.strip().lower()
        if cleaned not in {"none", "minimal", "low", "medium", "high"}:
            raise ValueError("must be one of none, minimal, low, medium, high")
        return cleaned

    @field_validator("ai_llm_max_output_tokens")
    @classmethod
    def _output_ceiling_must_be_positive(cls, value: int) -> int:
        # Zero would mean "generate nothing", which is not a bound anyone wants
        # and would read as "unlimited" to the person who set it.
        if value <= 0:
            raise ValueError("must be greater than zero")
        return value

    @field_validator("app_log_level", mode="before")
    @classmethod
    def _normalise_log_level(cls, value: object) -> object:
        if isinstance(value, str):
            return value.strip().upper()
        return value

    @property
    def is_production(self) -> bool:
        return self.app_env == "production"

    @property
    def allowed_origins(self) -> list[str]:
        """Explicit CORS origin allow-list.

        A wildcard origin is never produced. Production must configure at least
        one concrete origin.
        """
        origins = [origin.strip() for origin in self.frontend_origin.split(",")]
        return [origin for origin in origins if origin and origin != "*"]

    @property
    def database_name(self) -> str:
        """The database the DSN names (no credentials)."""
        return urlparse(self.database_url.get_secret_value()).path.lstrip("/")

    @property
    def database_host(self) -> str:
        """``host:port`` of the DSN (no credentials)."""
        parsed = urlparse(self.database_url.get_secret_value())
        return f"{parsed.hostname or ''}:{parsed.port or ''}"

    @property
    def servicenow_host(self) -> str:
        """The bare host of ``SERVICENOW_URL``, or an empty string."""
        return (urlparse(str(self.servicenow_url)).hostname or "") if self.servicenow_url else ""

    @property
    def servicenow_is_configured(self) -> bool:
        """True when every value required to reach ServiceNow is present."""
        return bool(
            self.servicenow_url
            and self.servicenow_username
            and self.servicenow_username.get_secret_value()
            and self.servicenow_password
            and self.servicenow_password.get_secret_value()
        )

    def safe_summary(self) -> dict[str, str | int | bool]:
        """Non-secret configuration snapshot that is safe to log.

        The full settings object is deliberately never serialised: it carries
        database and source-system credentials.
        """
        return {
            "app_name": self.app_name,
            "app_env": self.app_env,
            "app_version": self.app_version,
            "app_log_level": self.app_log_level,
            "app_timezone": self.app_timezone,
            "service_name": self.service_name,
            "database_configured": bool(self.database_url.get_secret_value()),
            # Which database and which instance this process is bound to - the proof that a
            # second installation on the same machine is not reading the first one's data. Name
            # and host only; the DSN's credentials are never part of it.
            "database_name": self.database_name,
            "database_host": self.database_host,
            "servicenow_instance": self.servicenow_host or "",
            "servicenow_handoff_required": self.servicenow_handoff_required,
            "servicenow_query_literal_zone": self.servicenow_query_literal_zone,
            "allowed_origin_count": len(self.allowed_origins),
            "servicenow_configured": self.servicenow_is_configured,
            # Where the activity record is read from, and whether the synchronisation that
            # fills it runs: what an operator checks first when a record looks old.
            "activity_record_source": self.activity_record_source,
            "activity_children_sync_enabled": self.activity_children_sync_enabled,
            "record_facts_enabled": self.record_facts_enabled,
            # AI diagnostics: profile, capability and a scheme+host only.
            # Never the key, never a path that might carry one.
            "deployment_profile": self.deployment_profile.value,
            "ai_llm_gateway_type": self.ai_llm_gateway_type,
            "ai_llm_configured": self.ai_llm_is_configured,
            "ai_llm_endpoint": sanitise_endpoint(self.ai_llm_base_url) or "",
            # Reported separately because they can differ, and an operator
            # reading one endpoint would otherwise assume it was both.
            "ai_assistant_endpoint": sanitise_endpoint(self.assistant_gateway_base_url) or "",
            "ai_classifier_endpoint": sanitise_endpoint(self.classifier_gateway_base_url) or "",
            "ai_allow_external_dev": self.ai_allow_external_dev,
            "ai_data_policy": self.ai_data_policy.value,
            # Declarations, not controls. Worth showing so an operator can
            # see what the deployment believes it holds; neither decides
            # whether any AI capability runs.
            "ai_development_data_is_synthetic": self.ai_development_data_is_synthetic,
            "embedding_backend": self.embedding_backend,
        }


@lru_cache
def get_settings() -> Settings:
    """Return the cached application settings instance."""
    return Settings()  # type: ignore[call-arg]  # values come from the environment


def reset_settings_cache() -> None:
    """Clear the cached settings. Intended for tests only."""
    get_settings.cache_clear()


__all__ = [
    "BACKEND_DIR",
    "REPO_ROOT",
    "SECRET_ENV_KEYS",
    "AppEnv",
    "Settings",
    "get_settings",
    "reset_settings_cache",
]
