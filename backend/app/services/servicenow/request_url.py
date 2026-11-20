"""The address a ServiceNow request left for - as it was sent, and as a person reads it.

The path of a Table API read says only which table was asked. What tells two requests of one
table apart is the rest of the address: the window of ``sys_updated_on`` it covers, the fields it
asks for, the page size. So the address is the one thing worth keeping of a request, and it has to
be kept **exactly**: a query that is nearly the one that was sent proves nothing when someone runs
it by hand to see whether the instance answers ``{"result": []}``.

Two forms, from one source:

* :func:`exact_url` - what the HTTP client put on the wire, percent-encoded, with anything that
  authenticates removed. This is what is stored.
* :func:`readable_url` - the same request written the way the instance's own transaction log shows
  it (``>=``, ``^`` and a space between the date and the time instead of ``%3E%3D``, ``%5E`` and
  ``+``). This is what a person reads and copies; a browser, Postman or ``curl`` takes it as it is.

The readable form decodes everything *except* the four characters that would change what the
address means if they appeared bare in a value - ``%``, ``&``, ``#`` and ``+`` stay escaped - so
reading it back cannot split one parameter in two or turn a plus into a space. Credentials never
reach this module's output: they are an ``Authorization`` header, not a part of the address, and a
``user:password@`` in the address (which the configuration refuses anyway) is dropped here as well.
"""

from __future__ import annotations

import re
from urllib.parse import unquote_plus, urlsplit, urlunsplit

#: The escapes that stay escaped in the readable form (``%`` ``&`` ``#`` ``+``), case-insensitive.
_STAYS_ESCAPED = re.compile(r"(%(?:25|26|23|2[Bb]))")


def exact_url(url: object) -> str:
    """The address as sent: scheme, host, path and encoded query - no credentials, no fragment."""
    text = str(url)
    parts = urlsplit(text)
    host = parts.hostname
    if not host:
        return text
    if ":" in host:
        host = f"[{host}]"
    try:
        port = parts.port
    except ValueError:
        port = None
    netloc = f"{host}:{port}" if port else host
    return urlunsplit((parts.scheme, netloc, parts.path, parts.query, ""))


def _decode(piece: str) -> str:
    """One name or value, decoded - except the escapes that must stay escaped."""
    return "".join(
        part.upper() if _STAYS_ESCAPED.fullmatch(part) else unquote_plus(part)
        for part in _STAYS_ESCAPED.split(piece)
    )


def readable_url(exact: str) -> str:
    """The address as the instance's transaction log writes it: decoded, parameter by parameter."""
    parts = urlsplit(exact)
    base = urlunsplit((parts.scheme, parts.netloc, parts.path, "", ""))
    if not parts.query:
        return base
    pairs: list[str] = []
    for pair in parts.query.split("&"):
        name, separator, value = pair.partition("=")
        pairs.append(f"{_decode(name)}{separator}{_decode(value)}")
    return f"{base}?{'&'.join(pairs)}"


__all__ = ["exact_url", "readable_url"]
