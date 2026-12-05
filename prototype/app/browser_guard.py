"""`browser-guard-v1`: web pages in someone's browser can't use the coordinator.

Nothing about the coordinator is meant for a web browser: workers, the operator tools and
`curl` talk to it directly. But a browser is often open on the same machine (the rig, or the
operator's own computer), and any web page open in it can send requests to
`http://127.0.0.1:8000`. Two ways that hurt, both shown with a real Chromium against a real
uvicorn coordinator before this rule (0.5.85):

1. **Address tricks ("DNS rebinding").** A page on `evil.example` makes its own name point
   to 127.0.0.1. The browser then treats the coordinator as part of `evil.example`, so the
   page can send any header and read every reply. Ten wrong operator tokens later, the
   address 127.0.0.1 was locked out for 10 minutes: the operator's own tools on that machine
   got `429` with the right token.
2. **Plain cross-site requests.** Even without that trick a page can *send* simple requests
   to another site (it just can't read the replies). 400 of them used up 127.0.0.1's request
   allowance, so the next request from a worker on the same machine got `429`.

The rule, checked before a request is counted for limits or lock-outs:

- **Host name.** Every browser request carries the name the page used (the `Host` header).
  It must be an IP address (`127.0.0.1`, `[::1]`, `192.168.1.20`), `localhost` (or a name
  ending in `.localhost`, which browsers keep on the machine itself), or a name listed in
  `ALLOWED_HOSTS`. An address trick always arrives with the attacker's own name, so it is
  refused (`421`). A worker or tool that reaches the coordinator by a real name (say
  `coord.example.org` behind https) needs that name in `ALLOWED_HOSTS`.
- **Requests from other sites.** Browsers mark where a request came from (`Sec-Fetch-Site`,
  and `Origin` on most non-GET requests). A request marked `cross-site` or `same-site`, or
  whose `Origin` is not this coordinator's own address (or is `null`), is refused (`403`).
  Typing an address into the address bar (`none`) or a page served by the coordinator itself
  (`same-origin`) still works. Workers, the operator tools and `curl` send none of these
  headers and are not affected.
- Refused requests are **not counted** against the address they came from, so a web page
  can't use up the machine's allowance or lock it out. They are logged and counted on the
  operator health page.
- `/health` is exempt, like it is from limits: it says only "up" and load balancers may
  call it by an internal name.

Limits: this protects the coordinator from pages in a browser. It does not stop a program
already running on the machine (that can send anything a worker can), and it does not
replace the operator token or worker keys. Browsers that send neither `Sec-Fetch-Site` nor
`Origin` (very old ones) can still fire plain GET requests at the coordinator; the address
trick is refused for them too.
"""
from __future__ import annotations

import ipaddress
import re
import threading
from typing import Any
from urllib.parse import urlsplit

from starlette.datastructures import Headers
from starlette.responses import JSONResponse

RULE = "browser-guard-v1"

# Paths that answer whatever the Host or origin (liveness checks for monitors).
EXEMPT_PATHS = frozenset({"/health"})

# The two values a browser uses when the request did not come from another site.
SAFE_FETCH_SITES = frozenset({"none", "same-origin"})

MAX_ALLOWED_HOSTS = 100

UNKNOWN_HOST = "unknown_host"
CROSS_SITE = "cross_site"
FOREIGN_ORIGIN = "foreign_origin"
BAD_HEADERS = "bad_headers"
REASONS = (UNKNOWN_HOST, CROSS_SITE, FOREIGN_ORIGIN, BAD_HEADERS)

DETAIL = {
    UNKNOWN_HOST: ("this coordinator doesn't answer to that host name. If it is really this "
                   "coordinator's address, add the name to ALLOWED_HOSTS (" + RULE + ")"),
    CROSS_SITE: "requests sent by web pages on other sites are refused (" + RULE + ")",
    FOREIGN_ORIGIN: "requests sent by web pages on other sites are refused (" + RULE + ")",
    BAD_HEADERS: "Host, Origin and Sec-Fetch-Site may each be sent only once (" + RULE + ")",
}
STATUS = {UNKNOWN_HOST: 421, CROSS_SITE: 403, FOREIGN_ORIGIN: 403, BAD_HEADERS: 400}

_LABEL = r"[a-z0-9_](?:[a-z0-9_-]{0,61}[a-z0-9_])?"
_HOSTNAME = re.compile(rf"(?=.{{1,253}}\Z){_LABEL}(?:\.{_LABEL})*\Z")
_NAME_PORT = re.compile(r"([^:\[\]]+)(?::(\d{1,5}))?\Z")
_V6_PORT = re.compile(r"\[([0-9A-Fa-f:.]+)\](?::(\d{1,5}))?\Z")


def _name(raw: str) -> str | None:
    """A lower-case host name with one trailing dot dropped, or None if it isn't one."""
    name = raw.lower()
    if name.endswith("."):
        name = name[:-1]
    return name if _HOSTNAME.match(name) else None


def split_host(value: str) -> tuple[str, int | None, bool] | None:
    """Parse a Host header (or the host part of an Origin): (host, port, is_ip_address).
    None if it isn't a plain host name or IP address with an optional port."""
    if not value or not value.isascii():  # also keeps `\d` to the digits 0-9
        return None
    port: str | None
    m = _V6_PORT.match(value)
    if m:
        inner, port = m.group(1), m.group(2)
        try:
            host = "[" + str(ipaddress.IPv6Address(inner)) + "]"
        except ValueError:
            return None
        is_ip = True
    else:
        m = _NAME_PORT.match(value)
        if not m:
            return None
        raw, port = m.group(1), m.group(2)
        try:
            host, is_ip = str(ipaddress.IPv4Address(raw)), True
        except ValueError:
            name = _name(raw)
            if name is None:
                return None
            host, is_ip = name, False
    number = int(port) if port is not None else None
    if number is not None and not 0 < number < 65536:
        return None
    return host, number, is_ip


def host_allowed(host: str, is_ip: bool, allowed: tuple[str, ...]) -> bool:
    return (is_ip or host == "localhost" or host.endswith(".localhost")
            or host in allowed)


def parse_allowed_hosts(raw: str | None) -> tuple[str, ...]:
    """Parse ALLOWED_HOSTS: host names separated by commas or spaces. Raises ValueError."""
    if raw is None:
        return ()
    names: list[str] = []
    for item in re.split(r"[\s,]+", raw):
        if not item:
            continue
        if item == "*" or "*" in item:
            raise ValueError("ALLOWED_HOSTS: '*' would let any web page's address through, "
                             "which is what this setting protects against; list each name")
        if "/" in item or (":" in item and not _is_ip(item)):
            raise ValueError("ALLOWED_HOSTS: write each name on its own, without http:// "
                             "or a port, e.g. coord.example.org")
        if _is_ip(item):
            continue  # IP addresses are always allowed
        name = _name(item) if item.isascii() else None
        if name is None:
            raise ValueError("ALLOWED_HOSTS: an entry is not a host name (letters, digits, "
                             "dots, dashes and underscores only)")
        if name not in names:
            names.append(name)
    if len(names) > MAX_ALLOWED_HOSTS:
        raise ValueError(f"ALLOWED_HOSTS: at most {MAX_ALLOWED_HOSTS} names")
    return tuple(sorted(names))


def _is_ip(item: str) -> bool:
    try:
        ipaddress.ip_address(item.strip("[]"))
    except ValueError:
        return False
    return True


def _origin_matches(origin: str, host: tuple[str, int | None, bool]) -> bool:
    """True if `origin` (scheme://host[:port]) is this coordinator's own address as the
    request's Host header names it."""
    try:
        parts = urlsplit(origin)
    except ValueError:
        return False
    if parts.scheme not in ("http", "https") or parts.path or parts.query or parts.fragment:
        return False
    own = split_host(parts.netloc)
    return own is not None and own[0] == host[0] and own[1] == host[1]


def check(headers: Headers, path: str, allowed: tuple[str, ...]) -> str | None:
    """Why this request must be refused (one of REASONS), or None to let it through."""
    if path in EXEMPT_PATHS:
        return None
    hosts = headers.getlist("host")
    origins = headers.getlist("origin")
    sites = headers.getlist("sec-fetch-site")
    if len(hosts) > 1 or len(origins) > 1 or len(sites) > 1:
        return BAD_HEADERS
    host = split_host(hosts[0]) if hosts else None
    if hosts and (host is None or not host_allowed(host[0], host[2], allowed)):
        return UNKNOWN_HOST
    if sites and sites[0].strip().lower() not in SAFE_FETCH_SITES:
        return CROSS_SITE
    if origins:
        if host is None or not _origin_matches(origins[0].strip(), host):
            return FOREIGN_ORIGIN
    return None


def refusal(reason: str) -> JSONResponse:
    return JSONResponse(status_code=STATUS[reason], content={"detail": DETAIL[reason]})


def shown_host(headers: Headers) -> str:
    """The Host header as it may appear in a log line: printable ASCII, at most 80
    characters (anything else becomes '?')."""
    raw = headers.get("host") or ""
    return "".join(c if " " <= c <= "~" else "?" for c in raw[:80])


class Refusals:
    """How many requests were refused since start, per reason (thread-safe)."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._counts = dict.fromkeys(REASONS, 0)

    def record(self, reason: str) -> None:
        with self._lock:
            self._counts[reason] += 1

    def snapshot(self) -> dict[str, int]:
        with self._lock:
            return dict(self._counts)


def describe(allowed: tuple[str, ...], refusals: Refusals) -> dict[str, Any]:
    counts = refusals.snapshot()
    return {"rule": RULE, "allowed_hosts": list(allowed),
            "refused_since_start": counts, "refused_total": sum(counts.values())}


def warnings(refusals: Refusals) -> list[str]:
    counts = refusals.snapshot()
    out: list[str] = []
    pages = counts[CROSS_SITE] + counts[FOREIGN_ORIGIN]
    if pages:
        out.append(f"{pages} request(s) sent by web pages on other sites were refused since "
                   "start: a page open in a browser that can reach the coordinator tried to "
                   "use it. Nothing got through; if it wasn't you testing in a browser, "
                   "close tabs you don't know on the machines that can reach it")
    if counts[UNKNOWN_HOST] or counts[BAD_HEADERS]:
        out.append(f"{counts[UNKNOWN_HOST] + counts[BAD_HEADERS]} request(s) used a host name "
                   "this coordinator doesn't answer to and were refused since start. If a "
                   "rig or tool reaches it by a name (not an IP address), add that name to "
                   "ALLOWED_HOSTS; otherwise it may be a web page trying an address trick "
                   "(DNS rebinding). See browser_guard")
    return out
