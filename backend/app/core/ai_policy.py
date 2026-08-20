"""Where CloudVision is allowed to send text for inference.

This is a security boundary expressed as configuration, not a convenience
flag. The same codebase runs on a laptop with internet access and inside a
closed company network, and the difference between them decides whether a
customer's change description may leave the building.

Two profiles, two different questions:

``development``
    May an external gateway be used at all? Only on explicit opt-in, and only
    under a synthetic-only data policy. Setting a URL is never enough.

``company``
    Is this host one of the approved internal ones? Answered from a
    configured allowlist and nothing else.

``AI_DATA_POLICY`` is a separate question - *what* may be sent, not *where* -
and the two are never used as proxies for each other. A company deployment
running a synthetic smoke test is an ordinary thing to want.

Three things this module deliberately does **not** do:

* **No DNS.** An endpoint is not trusted because a name happens to resolve
  to a private address today. That is a rebinding hole and it makes
  validation depend on where the process happens to be running. Approval is
  configured identity; routing and firewalling are separate layers.
* **No substring matching.** ``"company-name" in hostname`` accepts
  ``models.ai-services.company-name.attacker.example``. Host comparison is
  normalised equality, or a suffix rule with an explicit dot boundary.
* **No network at all.** Validation runs while settings load, so it must be
  pure. Nothing here opens a socket.
"""

from __future__ import annotations

from enum import StrEnum
from urllib.parse import urlparse

#: Hosts that are unambiguously this machine.
LOOPBACK_HOSTS: frozenset[str] = frozenset({"localhost", "127.0.0.1", "::1", "[::1]"})


class DeploymentProfile(StrEnum):
    """Which environment this process believes it is running in.

    Never inferred from a hostname, from whether the internet answers, or
    from whether a secret happens to be set. Inference would make the
    security boundary depend on the weather.
    """

    DEVELOPMENT = "development"
    COMPANY = "company"


class AIDataPolicy(StrEnum):
    """What kind of content may be sent to whichever gateway is configured.

    Orthogonal to :class:`DeploymentProfile`, which answers *where* CloudVision
    runs and which endpoints are permitted. Conflating the two would be a
    mistake in both directions: it would stop a company deployment running a
    synthetic smoke test, and it would turn a data declaration into a
    guess about which ``.env`` file somebody copied.

    The two combine, they do not substitute. Real operational content may be
    sent only when this says ``company_internal_allowed`` *and* the profile is
    ``company`` *and* the endpoint passed the company host policy.
    """

    #: Test fixtures and invented records only. Always valid, in either
    #: profile - a company deployment may legitimately run a synthetic
    #: smoke test against its internal gateway.
    SYNTHETIC_ONLY = "synthetic_only"
    #: Real company operational content is permitted. Necessary but not
    #: sufficient: the profile and the endpoint decide the rest.
    COMPANY_INTERNAL_ALLOWED = "company_internal_allowed"


class AIPolicyError(ValueError):
    """The configured AI endpoint is not permitted under this profile.

    A ``ValueError`` so pydantic surfaces it as ordinary settings validation:
    the process refuses to start rather than starting with an endpoint nobody
    approved.
    """


def normalise_host(host: str) -> str:
    """Lower-case, strip a trailing root dot and any IPv6 brackets.

    ``Models.AI.Example.`` and ``models.ai.example`` are the same host, and
    an allowlist that disagreed with DNS on that point would fail open or
    fail shut for no reason a reader could predict.
    """
    return host.strip().strip("[]").rstrip(".").lower()


def host_matches(host: str, allowlist: tuple[str, ...]) -> bool:
    """Whether a host is approved by an explicit allowlist.

    An entry is either an exact host, or a suffix rule written with a leading
    dot (``.ai-services.example``) which matches only at a label boundary.
    ``.example.com`` therefore matches ``a.example.com`` and never
    ``notexample.com`` - the dot is what makes the rule safe.
    """
    candidate = normalise_host(host)
    if not candidate:
        return False
    for raw_entry in allowlist:
        entry = normalise_host(raw_entry)
        if not entry:
            continue
        if entry.startswith("."):
            if candidate.endswith(entry):
                return True
            continue
        if candidate == entry:
            return True
    return False


def is_loopback(host: str) -> bool:
    return normalise_host(host) in {normalise_host(h) for h in LOOPBACK_HOSTS}


def _require_no_userinfo(parsed: object, url: str) -> None:
    """Refuse ``https://user:token@host/``.

    A credential in a URL ends up in logs, exception text, metrics labels and
    error pages. Credentials belong in a `SecretStr` and a header.
    """
    if getattr(parsed, "username", None) or getattr(parsed, "password", None):
        raise AIPolicyError(
            "AI_LLM_BASE_URL must not embed credentials. Put the key in "
            "AI_LLM_API_KEY instead - a URL with userinfo leaks into every log "
            "line and error message that mentions it."
        )
    if "@" in url.split("//", 1)[-1].split("/", 1)[0]:
        raise AIPolicyError("AI_LLM_BASE_URL must not embed credentials before the host.")


def validate_llm_endpoint(
    base_url: str,
    *,
    profile: DeploymentProfile,
    allow_external_dev: bool,
    data_policy: AIDataPolicy,
    internal_allowlist: tuple[str, ...],
) -> None:
    """Decide whether this endpoint may be configured at all.

    Raises :class:`AIPolicyError` with a message that says what to change.
    Returns ``None`` when the endpoint is permitted; it does not contact it.
    """
    parsed = urlparse(base_url)
    if parsed.scheme not in {"http", "https"}:
        raise AIPolicyError(
            f"AI_LLM_BASE_URL must be http or https, got {parsed.scheme or 'nothing'!r}."
        )
    _require_no_userinfo(parsed, base_url)

    host = normalise_host(parsed.hostname or "")
    if not host:
        raise AIPolicyError("AI_LLM_BASE_URL has no host.")

    if profile is DeploymentProfile.COMPANY:
        _validate_company(host, parsed.scheme, internal_allowlist)
        return
    _validate_development(host, allow_external_dev, data_policy, internal_allowlist)


def _validate_company(
    host: str,
    scheme: str,
    internal_allowlist: tuple[str, ...],
) -> None:
    # The data policy is deliberately not consulted here. Either value is
    # valid in company mode: `synthetic_only` is exactly what a smoke test
    # inside the company network should declare, and refusing it would be
    # using a data declaration to guess where an `.env` file came from. The
    # endpoint policy below is what actually catches a misplaced config.
    if not internal_allowlist:
        # No permissive fallback. An empty allowlist in company mode means
        # nobody has said which endpoint is approved, and "allow everything"
        # is the one answer that must never be the default.
        raise AIPolicyError(
            "DEPLOYMENT_PROFILE=company requires AI_INTERNAL_HOST_ALLOWLIST to "
            "name the approved internal AI host(s). There is no allow-all "
            "fallback in company mode."
        )
    if scheme != "https" and not is_loopback(host):
        raise AIPolicyError(
            f"AI_LLM_BASE_URL must use https in company mode; {host!r} was configured over http."
        )
    if not host_matches(host, internal_allowlist):
        raise AIPolicyError(
            f"AI_LLM_BASE_URL host {host!r} is not in AI_INTERNAL_HOST_ALLOWLIST. "
            "Company mode sends operational content only to approved internal "
            "endpoints, and approval is configured identity - never a guess "
            "from DNS."
        )


def _validate_development(
    host: str,
    allow_external_dev: bool,
    data_policy: AIDataPolicy,
    internal_allowlist: tuple[str, ...],
) -> None:
    if is_loopback(host) or host_matches(host, internal_allowlist):
        # A model on this machine, or an explicitly approved host. Nothing
        # leaves the network, so no opt-in is required.
        return

    if not allow_external_dev:
        raise AIPolicyError(
            f"AI_LLM_BASE_URL host {host!r} is external. Setting the URL is not "
            "consent: set AI_ALLOW_EXTERNAL_DEV=true to use an external "
            "development gateway, or point the URL at a local endpoint."
        )
    if data_policy is not AIDataPolicy.SYNTHETIC_ONLY:
        raise AIPolicyError(
            f"An external development gateway requires "
            f"AI_DATA_POLICY={AIDataPolicy.SYNTHETIC_ONLY.value}, not "
            f"{data_policy.value!r}. The external gateway exists to exercise "
            "CloudVision's API contract, never to process company data."
        )


def sanitise_endpoint(base_url: str | None) -> str | None:
    """Scheme and host only, for diagnostics.

    Path, query and any userinfo are dropped: a gateway URL can carry a
    deployment key in its path, and a sanitised summary that leaked one would
    defeat its own purpose.
    """
    if not base_url:
        return None
    parsed = urlparse(base_url)
    host = normalise_host(parsed.hostname or "")
    if not host:
        return None
    port = f":{parsed.port}" if parsed.port else ""
    return f"{parsed.scheme}://{host}{port}"


__all__ = [
    "LOOPBACK_HOSTS",
    "AIDataPolicy",
    "AIPolicyError",
    "DeploymentProfile",
    "host_matches",
    "is_loopback",
    "normalise_host",
    "sanitise_endpoint",
    "validate_llm_endpoint",
]
