"""Which coordinator requests may go through a proxy from the environment (`proxy-env-v1`).

Code audit, ninety-fifth pass. httpx, like curl and most HTTP libraries, sends requests
through the proxy named in `http_proxy` / `https_proxy` / `all_proxy` (any case) unless
`no_proxy` lists the host. Many company, school and shared machines set `http_proxy` for
everyone, and few people add `127.0.0.1` to `no_proxy`. Shown on 0.5.169 with the real
worker and a recording "proxy" that answered like a coordinator:

    http_proxy=http://127.0.0.1:48123 (no no_proxy), worker --url http://127.0.0.1:8000,
    nothing listening on port 8000 on this machine:

    GET  http://127.0.0.1:8000/v1/coordinator/key       -> through the proxy
    "First contact: pinned coordinator key b83c-..."   -> the proxy's key, trusted because
                                                          127.0.0.1 counts as this machine
    POST .../v1/workers/register  {"enrollment_code": "bnhe_..."}   -> proxy read the code
    POST .../v1/jobs/next  Authorization: Bearer bnhw_...           -> and the worker key

Two promises broke at once. `first-contact-v1` trusts the first key served by a coordinator
on *this machine* (the Quick start), and plain http is allowed to this machine because the
bytes never leave it. Through a proxy, "127.0.0.1" is the proxy's own machine (or whatever
it decides to answer), and every byte crosses the network readable. The operator tools
(`challenge_pool`, `rehearsal --url`, `submit send`) had the same gap for the operator token
and hidden-test answers.

The rule now, for the worker and every tool built on `OperatorClient`:
  * a coordinator on this machine (127.0.0.1, ::1, localhost), and any coordinator over
    plain http (`--allow-plain-http`), is always reached directly: proxy settings from the
    environment are ignored for that one host;
  * https to another machine still uses your proxy settings as before (a proxy only sees an
    encrypted tunnel there, the certificate is checked, and jobs are signed).
Only proxies are affected here: certificate settings (`SSL_CERT_FILE`, `SSL_CERT_DIR`) are
checked by `ca-file-v1` (app/ca_file.py) since 0.5.171. When a proxy setting would have applied, one note names the variable, never its
value (a proxy address can hold a user name and password).
"""
from __future__ import annotations

import os
import urllib.request
from collections.abc import Mapping
from urllib.parse import urlsplit

from app.worker_guard import is_loopback

PROXY_RULE = "proxy-env-v1"


def goes_direct(url: str) -> bool:
    """True when `url` must never go through a proxy from the environment: a host on this
    machine (any scheme), or plain http to anywhere (the proxy would read every byte)."""
    parts = urlsplit(url)
    return parts.scheme == "http" or is_loopback(parts.hostname or "")


def direct_mounts(url: str) -> dict[str, None]:
    """httpx `mounts` that send requests for `url`'s host past any proxy from the
    environment (empty when proxies are allowed). A host pattern outranks the scheme-wide
    patterns httpx makes from `http_proxy`/`all_proxy`, and `None` means "no proxy, the
    client's own transport", which is httpx's documented way to bypass one host."""
    if not goes_direct(url):
        return {}
    host = (urlsplit(url).hostname or "").lower()
    if not host:
        return {}
    shown = f"[{host}]" if ":" in host else host
    return {f"all://{shown}": None}


def _proxy_variable(scheme: str, environ: Mapping[str, str]) -> str | None:
    """The environment variable a library would take `scheme`'s proxy from, like urllib's
    order (lower case first, then upper; the scheme's own variable before all_proxy)."""
    for base in (f"{scheme}_proxy", "all_proxy"):
        for name in (base, base.upper()):
            if environ.get(name, "").strip():
                return name
    return None


def ignored_proxy(url: str, environ: Mapping[str, str] | None = None) -> str | None:
    """Name of the variable whose proxy would have carried requests to `url` had
    `goes_direct` not stopped it, for a one-line note; None when no proxy applied (none
    set, or `no_proxy` already lists the host). Never the value."""
    if not goes_direct(url):
        return None
    env = os.environ if environ is None else environ
    parts = urlsplit(url)
    name = _proxy_variable(parts.scheme, env)
    if name is None:
        return None
    no_proxy = next((env[n] for n in ("no_proxy", "NO_PROXY") if env.get(n, "").strip()), "")
    host = parts.hostname or ""
    try:
        if no_proxy and urllib.request.proxy_bypass_environment(host, {"no": no_proxy}):
            return None
    except (TypeError, ValueError):  # an odd no_proxy value: say the proxy was ignored
        pass
    return name


def proxy_note(url: str, environ: Mapping[str, str] | None = None) -> str | None:
    """The note to print when a proxy setting was ignored for `url`, else None."""
    name = ignored_proxy(url, environ)
    if name is None:
        return None
    host = urlsplit(url).hostname or ""
    where = "this machine" if is_loopback(host) else "plain http"
    return (f"Note ({PROXY_RULE}): {name} is set, but {where} is reached directly, never "
            "through a proxy (it would read the code, key or token, and could answer as "
            "the coordinator). https to another machine still uses it.")
