"""A request path two readers can't route differently (`plain-path-v1`, 0.5.257).

Code audit, hundred-and-fiftieth pass. The last four passes asked "do two readers of the
same request see the same request?" of the body (`strict-body-v1`), the query string and
headers (`one-value-v1`) and where the body ends (`one-frame-v1`). This one asks it of the
first line: the request target, the path a request is for.

Shown on 0.5.256 with a real uvicorn server and the real coordinator:

  * both of uvicorn's parsers: `GET /v1%2Foperator%2Fhealth` reached the operator route,
    because uvicorn decodes `%2F` to `/` before the app sees the path. A proxy in front
    that matches the raw path (Envoy keeps `%2F` as it is by default; any "don't pass
    /v1/operator/ on from the internet" rule written against the raw path) saw a different
    path from the one the coordinator served. `/v1/%6Fperator/...` (`%6F` is `o`) and
    `/heal%74h` the same;
  * httptools (uvicorn's default when it is installed): `POST http://evil.example/v1/jobs`
    with `Host: 127.0.0.1` queued a job. RFC 9112 3.2.2 says that when the target names a
    host, that host is the one meant and the Host header is ignored; uvicorn dropped the
    `http://evil.example` part, so the browser guard checked `127.0.0.1` while a proxy
    following the RFC saw `evil.example`. `/v1/jobs#frag` was taken as `/v1/jobs`. h11
    answered 404 to both: the same coordinator behaved differently depending on a library
    the operator never chose.

`problem(scope)` names what is wrong with the path, or returns None. app/main.py checks it
right after `one-frame-v1`, before the browser guard, the rate limiter, any route or token
check, and answers 400. Every path the coordinator serves is plain: `/`-separated names of
letters, digits and `-._~:` (worker and job ids are drawn from those characters), so no
client of ours ever needs anything else. Refused:

  * a target that isn't a path starting with `/` (`http://host/...`, `*`, `host:port`);
  * any `%` escape (paths here never need one, and readers disagree on which to decode);
  * a `#` fragment (clients never send one; some parsers drop it, some keep it);
  * any other character outside the plain set (`;`, `\\`, spaces, non-ASCII, ...);
  * an empty name (`//`) or a `.` or `..` name (proxies merge or resolve these; uvicorn
    doesn't). One trailing `/` passes this check; since 0.5.264 the router answers it
    404 instead of redirecting (`no-get-body-v1`).

httptools drops the `http://host` part and the fragment before the app sees anything, so
under httptools those two can't be caught here. The quick start therefore starts uvicorn
with `--http h11`, and `parser_note()` gives the coordinator a start-up warning when it was
started from the uvicorn command without it while httptools is installed.

Standard library only, like app/body_framing.py.
"""
from __future__ import annotations

import os
from typing import Any

RULE = "plain-path-v1"

# Every character a path served here can hold: RFC 3986 unreserved characters plus `:`
# (worker ids may carry one) and the `/` between names.
PLAIN = frozenset(b"ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789-._~:/")

# How much of a strange target the refusal shows, and in what characters.
SHOWN_CHARS = 60


def shown(raw: bytes) -> str:
    """A target cut short and reduced to printable ASCII, safe to send back and print."""
    text = raw[:SHOWN_CHARS].decode("latin-1")
    cut = "..." if len(raw) > SHOWN_CHARS else ""
    return "".join(c if " " < c <= "~" else "?" for c in text) + cut


def problem(scope: dict[str, Any]) -> str | None:
    """Why this request's path could be read two ways, in plain words, or None if it can't."""
    raw = scope.get("raw_path")
    if raw is None:
        # Some servers leave `raw_path` out; the decoded path is all there is then.
        raw = str(scope.get("path") or "").encode("utf-8", "surrogateescape")
    raw = bytes(raw)
    if not raw.startswith(b"/"):
        return (f"the request target {shown(raw)!r} is not a path starting with '/'; "
                f"send only the path, never 'http://host/...'")
    for byte in raw:
        if byte in PLAIN:
            continue
        if byte == ord("%"):
            return (f"the path {shown(raw)!r} has a %-escape; paths here never need one, "
                    f"so send it unescaped")
        if byte == ord("#"):
            return f"the path {shown(raw)!r} has a '#' fragment; send the path without it"
        return (f"the path {shown(raw)!r} has a character no path here uses; use letters, "
                f"digits and -._~: only")
    if raw == b"/":
        return None
    names = raw[1:].split(b"/")
    if len(names) > 1 and names[-1] == b"":
        names = names[:-1]  # one trailing slash: the router answers 404 (no-get-body-v1)
    for name in names:
        if name in (b"", b".", b".."):
            return (f"the path {shown(raw)!r} has an empty, '.' or '..' segment; "
                    f"send the plain path")
    return None


def parser_note(argv: list[str], httptools_present: bool) -> str | None:
    """A start-up warning when uvicorn's own command started the coordinator without
    `--http h11` while httptools is installed, or None. Anything else (tests, a program
    that runs uvicorn itself) gets no note: its choice of parser can't be seen from here."""
    if not httptools_present or not argv:
        return None
    first = argv[0].replace("\\", "/")
    from_uvicorn = (os.path.basename(first) in ("uvicorn", "uvicorn.exe")
                    or first.endswith("uvicorn/__main__.py"))
    if not from_uvicorn:
        return None
    args = argv[1:]
    for i, arg in enumerate(args):
        if arg == "--http=h11" or (arg == "--http" and args[i + 1:i + 2] == ["h11"]):
            return None
    return ("uvicorn was started without --http h11 and httptools is installed: httptools "
            "drops an 'http://host' part and a '#' fragment from the request target before "
            "the coordinator can see them (plain-path-v1). Start it with --http h11, as the "
            "quick start does.")


def httptools_installed() -> bool:
    try:
        import importlib.util
        return importlib.util.find_spec("httptools") is not None
    except (ImportError, ValueError):
        return False
