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

One more rule, learned from an adversarial review: **no error message here
interpolates any part of the URL** - not the scheme, not the host, not the
netloc. A validation error is printed at start-up and lands in logs, and a
credential can be pasted into any component, not only userinfo. Messages name
the variable and the rule that rejected it; the operator already has the value
in front of them.
"""

from __future__ import annotations

from enum import StrEnum
from urllib.parse import ParseResult, urlparse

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


#: The settings this policy can be asked about. Named rather than free
#: text: the name is concatenated into operator-facing messages, and those
#: messages have to stay constants - a Codex review already caught one
#: interpolating a URL component into an error an operator would paste
#: somewhere. Two capabilities, one rule; not two rules.
LLM_ENDPOINT_SETTING = "AI_LLM_BASE_URL"
#: The assistant and the classifier may each name their own endpoint. They are
#: different capabilities with different cost and latency profiles, and in a
#: local development deployment they are routinely different processes - so the
#: shared ``AI_LLM_BASE_URL`` became the fallback rather than the only answer.
#: Same rule for all three: one question, "may this host receive company
#: operational content", answered in one place.
ASSISTANT_ENDPOINT_SETTING = "AI_ASSISTANT_BASE_URL"
CLASSIFIER_ENDPOINT_SETTING = "AI_CLASSIFIER_BASE_URL"
EMBEDDING_ENDPOINT_SETTING = "EMBEDDING_BASE_URL"
_ENDPOINT_SETTINGS = frozenset(
    {
        LLM_ENDPOINT_SETTING,
        ASSISTANT_ENDPOINT_SETTING,
        CLASSIFIER_ENDPOINT_SETTING,
        EMBEDDING_ENDPOINT_SETTING,
    }
)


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


def _parse_endpoint(base_url: str, setting_name: str) -> ParseResult:
    """Parse a URL without letting the parser describe what it choked on.

    ``urlparse`` can raise before any of this module's own checks run - a
    netloc that is invalid under NFKC normalisation produces a ``ValueError``
    containing the whole netloc verbatim. Since the userinfo guard has not
    executed yet, that is the one path where a credential in the URL reaches a
    log untouched by the protections designed to stop exactly that.
    """
    try:
        return urlparse(base_url)
    except (ValueError, UnicodeError):
        raise AIPolicyError(setting_name + _UNPARSEABLE_URL) from None


def _require_no_userinfo(parsed: object, url: str, setting_name: str) -> None:
    """Refuse ``https://user:token@host/``.

    A credential in a URL ends up in logs, exception text, metrics labels and
    error pages. Credentials belong in a `SecretStr` and a header.
    """
    if getattr(parsed, "username", None) or getattr(parsed, "password", None):
        raise AIPolicyError(
            f"{setting_name} must not embed credentials. Put the key in "
            "its own secret setting instead - a URL with userinfo leaks into "
            "every log "
            "line and error message that mentions it."
        )
    if "@" in url.split("//", 1)[-1].split("/", 1)[0]:
        raise AIPolicyError(f"{setting_name} must not embed credentials before the host.")


#: Deliberately constant. ``urlparse`` raises ``ValueError`` whose text
#: quotes the offending netloc - and a netloc can carry ``user:token@``. Any
#: message derived from the parser could therefore publish a credential into
#: startup logs, so the failure is described without ever echoing the input.
_UNPARSEABLE_URL = (
    " could not be parsed as a URL. Check the scheme, host, "
    "brackets around any IPv6 literal, and that the value contains no unusual "
    "characters."
)

_INVALID_PORT = (
    " has an invalid port. Use a number between 1 and 65535, or "
    "omit the port to use the scheme default."
)


def _require_valid_port(parsed: object, setting_name: str) -> None:
    """Reject a port that is not a number, or not a port.

    ``urlparse`` defers the parse: it keeps ``:not-a-port`` in the netloc and
    only raises when ``.port`` is read. Without this check the endpoint passes
    validation and then explodes much later inside ``safe_summary()`` - a
    diagnostics call, which is the worst possible place to discover a
    configuration error. Anything that survives validation must be safe to
    describe.
    """
    try:
        port = parsed.port
    except ValueError:
        raise AIPolicyError(setting_name + _INVALID_PORT) from None
    # `urlparse` counts 0 as in range, but port 0 means "allocate me one" to a
    # listener; there is nothing for a client to connect to.
    if port == 0:
        raise AIPolicyError(setting_name + _INVALID_PORT)


def validate_ai_endpoint(
    base_url: str,
    *,
    profile: DeploymentProfile,
    allow_external_dev: bool,
    data_policy: AIDataPolicy,
    internal_allowlist: tuple[str, ...],
    setting_name: str = LLM_ENDPOINT_SETTING,
) -> None:
    """Decide whether this endpoint may be configured at all.

    One rule for both AI capabilities. The LLM gateway and the embedding
    backend are separate transports with separate lifecycles, but "which hosts
    may receive company operational content" is the same question for both,
    and answering it twice is how the two answers eventually diverge.

    ``setting_name`` only decides which variable the message tells the operator
    to fix. It is restricted to names this module knows, because the value is
    concatenated into operator-facing text and nothing derived from a URL may
    ever reach one.

    Raises :class:`AIPolicyError` with a message that says what to change.
    Returns ``None`` when the endpoint is permitted; it does not contact it.
    """
    if setting_name not in _ENDPOINT_SETTINGS:
        raise AIPolicyError("Unknown AI endpoint setting.")

    parsed = _parse_endpoint(base_url, setting_name)
    if parsed.scheme not in {"http", "https"}:
        raise AIPolicyError(f"{setting_name} must use the http or https scheme.")
    _require_no_userinfo(parsed, base_url, setting_name)
    _require_valid_port(parsed, setting_name)

    host = normalise_host(parsed.hostname or "")
    if not host:
        raise AIPolicyError(f"{setting_name} has no host.")

    if profile is DeploymentProfile.COMPANY:
        _validate_company(host, parsed.scheme, internal_allowlist, setting_name)
        return
    _validate_development(host, allow_external_dev, data_policy, internal_allowlist, setting_name)


def validate_llm_endpoint(
    base_url: str,
    *,
    profile: DeploymentProfile,
    allow_external_dev: bool,
    data_policy: AIDataPolicy,
    internal_allowlist: tuple[str, ...],
) -> None:
    """The LLM gateway endpoint, under the shared rule above."""
    validate_ai_endpoint(
        base_url,
        profile=profile,
        allow_external_dev=allow_external_dev,
        data_policy=data_policy,
        internal_allowlist=internal_allowlist,
        setting_name=LLM_ENDPOINT_SETTING,
    )


def validate_embedding_endpoint(
    base_url: str,
    *,
    profile: DeploymentProfile,
    allow_external_dev: bool,
    data_policy: AIDataPolicy,
    internal_allowlist: tuple[str, ...],
) -> None:
    """The embedding backend endpoint, under the same rule.

    Embedding inputs are the searchable text of real changes, incidents and
    conversations - the same operational content the classifier sends, in
    larger volume. There is no reading under which it deserves a weaker host
    policy than the gateway.
    """
    validate_ai_endpoint(
        base_url,
        profile=profile,
        allow_external_dev=allow_external_dev,
        data_policy=data_policy,
        internal_allowlist=internal_allowlist,
        setting_name=EMBEDDING_ENDPOINT_SETTING,
    )


def _validate_company(
    host: str,
    scheme: str,
    internal_allowlist: tuple[str, ...],
    setting_name: str,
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
            f"{setting_name} is set, and DEPLOYMENT_PROFILE=company requires "
            "AI_INTERNAL_HOST_ALLOWLIST to "
            "name the approved internal AI host(s). There is no allow-all "
            "fallback in company mode."
        )
    if scheme != "https":
        # No loopback exemption. An allowlisted host is necessary but does not
        # waive the scheme: operational content and a bearer token travelling
        # in clear text are just as readable to anything sharing the host as
        # they would be on the wire. If an internal plaintext endpoint ever
        # has to be approved, that is a deliberate exception mechanism to
        # design - not a side effect of the address happening to be local.
        raise AIPolicyError(
            f"{setting_name} must use https in company mode. Loopback is not an implicit exception."
        )
    if not host_matches(host, internal_allowlist):
        raise AIPolicyError(
            f"{setting_name} host is not in AI_INTERNAL_HOST_ALLOWLIST. Company "
            "mode sends operational content only to approved internal "
            "endpoints, and approval is configured identity - never a guess "
            "from DNS."
        )


def _validate_development(
    host: str,
    allow_external_dev: bool,
    data_policy: AIDataPolicy,
    internal_allowlist: tuple[str, ...],
    setting_name: str,
) -> None:
    if is_loopback(host) or host_matches(host, internal_allowlist):
        # A model on this machine, or an explicitly approved host. Nothing
        # leaves the network, so no opt-in is required.
        return

    if not allow_external_dev:
        raise AIPolicyError(
            f"{setting_name} host is external. Setting the URL is not consent: "
            "set AI_ALLOW_EXTERNAL_DEV=true to use an external development "
            "gateway, or point the URL at a local endpoint."
        )
    if data_policy is not AIDataPolicy.SYNTHETIC_ONLY:
        raise AIPolicyError(
            f"An external development gateway requires "
            f"AI_DATA_POLICY={AIDataPolicy.SYNTHETIC_ONLY.value}, not "
            f"{data_policy.value!r}. The external gateway exists to exercise "
            "CloudVision's API contract, never to process company data."
        )


def endpoint_is_loopback(base_url: str | None) -> bool:
    """Whether this endpoint is unambiguously on this machine.

    Parsed, never pattern-matched: ``https://127.0.0.1.attacker.example`` is
    not loopback, and a substring test would say it was. An endpoint that
    cannot be parsed is not loopback either - the answer to "is this safe" is
    never "we could not tell".
    """
    if not base_url:
        return False
    try:
        parsed = _parse_endpoint(base_url, LLM_ENDPOINT_SETTING)
    except AIPolicyError:
        return False
    return is_loopback(parsed.hostname or "")


def may_send_synthetic_development_content(
    *,
    profile: DeploymentProfile,
    data_policy: AIDataPolicy,
    declared_synthetic: bool,
    base_url: str | None,
) -> bool:
    """Whether declared-synthetic development content may go to this endpoint.

    A narrow exception to one rule, and it is worth being precise about which.
    The endpoint policy above already decided *where* CloudVision may send
    text. This decides *what*, for the one case the two rules together made
    impossible: a development machine holding invented records, running a model
    on loopback, wanting to exercise the real classification path.

    Before this, that case was indistinguishable from a laptop holding real
    customer change descriptions - so it was refused, which was right, and it
    left the only way forward being to declare the data policy something it was
    not.

    Four conditions, and every one of them is required:

    ``profile is DEVELOPMENT``
        A company deployment holds company data. Nothing here may relax that,
        and no declaration in a file changes what a production mirror contains.

    ``data_policy is SYNTHETIC_ONLY``
        The deployment already says it sends invented content only. This
        exception *narrows* that statement to a specific endpoint; it cannot
        be reached from ``company_internal_allowed``, where the question does
        not arise.

    ``declared_synthetic``
        Someone stated it, in configuration, deliberately. It defaults to
        false, and inference is not available: no heuristic about row counts,
        record numbers or hostnames may stand in for a person saying so.

    ``base_url`` is loopback
        The content does not leave the machine. Not "an approved host", not
        "a private address" - loopback, parsed. Everything else is a network
        this rule was not written for.

    Fail-closed by construction: every argument must be affirmatively right,
    and the default value of the one that is configuration is ``False``.
    """
    return (
        profile is DeploymentProfile.DEVELOPMENT
        and data_policy is AIDataPolicy.SYNTHETIC_ONLY
        and declared_synthetic
        and endpoint_is_loopback(base_url)
    )


def sanitise_endpoint(base_url: str | None) -> str | None:
    """Scheme and host only, for diagnostics.

    Path, query and any userinfo are dropped: a gateway URL can carry a
    deployment key in its path, and a sanitised summary that leaked one would
    defeat its own purpose.
    """
    if not base_url:
        return None
    try:
        parsed = _parse_endpoint(base_url, LLM_ENDPOINT_SETTING)
    except AIPolicyError:
        # Diagnostics describe; they never raise. Unreachable for anything
        # that passed validation, and silent here by design.
        return None
    host = normalise_host(parsed.hostname or "")
    if not host:
        return None
    try:
        port = f":{parsed.port}" if parsed.port else ""
    except ValueError:
        # Unreachable for anything that passed validation, and deliberately
        # tolerated anyway: a diagnostics helper that can raise is a
        # diagnostics helper that hides the problem it was called to describe.
        port = ""
    return f"{parsed.scheme}://{host}{port}"


__all__ = [
    "ASSISTANT_ENDPOINT_SETTING",
    "CLASSIFIER_ENDPOINT_SETTING",
    "EMBEDDING_ENDPOINT_SETTING",
    "LLM_ENDPOINT_SETTING",
    "LOOPBACK_HOSTS",
    "AIDataPolicy",
    "AIPolicyError",
    "DeploymentProfile",
    "endpoint_is_loopback",
    "host_matches",
    "is_loopback",
    "may_send_synthetic_development_content",
    "normalise_host",
    "sanitise_endpoint",
    "validate_ai_endpoint",
    "validate_embedding_endpoint",
    "validate_llm_endpoint",
]
