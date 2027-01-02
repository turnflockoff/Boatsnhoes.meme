"""A request head both of uvicorn's parsers read the same way (`plain-head-v1`, 0.5.259).

Code audit, hundred-and-fifty-second pass. The last six passes asked "do two readers of
the same request see the same request?" of the JSON body (`strict-body-v1`), the query
string and headers named twice (`one-value-v1`), where the body ends (`one-frame-v1`),
the path (`plain-path-v1`) and what comes after the body (`length-only-v1`). 0.5.258 left
a note: h11 takes control characters in header values and both parsers take odd HTTP
versions. A probe of 31 request shapes against a real uvicorn server, with each parser,
showed on 0.5.258 where the two disagree and what reaches the coordinator:

  * HTTP version: `HTTP/0.9`, `HTTP/2.0` reached the app with both parsers (200, job
    queued), `HTTP/1.2` and `HTTP/3.0` with h11. An HTTP/0.9 request has no headers at
    all, so a reader that takes the version at its word sees the token, length and body
    as something else; `HTTP/2.0` is not HTTP/1 framing at all;
  * no `Host` header: httptools queued a job (200); h11 answered 400. HTTP/1.1 requires
    one (RFC 9112 3.2), and the browser guard only checked a Host that was there;
  * control characters in a header value (`\\x01`, `\\x7f`): h11 passed them on (200),
    httptools refused them (400). Characters like these are where readers disagree on
    where a value ends;
  * `Content-Length: 042` was taken by both (200), though a reader may read a leading
    zero another way. (`42, 42` and ` 42 ` were taken by h11 and refused by httptools,
    but h11 tidies them to a plain `42` before the app sees them, so every reader that
    takes them agrees on the length; nothing to fix there.)

`problem(scope)` returns `(status, reason)` or None. app/main.py checks it right after
`length-only-v1`, before `plain-path-v1`, the browser guard, the rate limiter, any route,
token check or ledger write, and answers with `Connection: close`:

  * 505 (HTTP Version Not Supported) for any version but 1.0 and 1.1;
  * 400 for a request with no `Host` or two of them, a header name that isn't an HTTP
    token, a header value with a control character other than tab, or a
    `Content-Length` that isn't plain digits written one way (no sign, list, space or
    leading zero).

Honest use is unchanged: the worker, the operator tools, the test client, browsers and
curl all send HTTP/1.1 with one Host and a plain Content-Length.

What the app can't see (left for a later pass, written down in prototype/README.md): h11
takes bare line feeds and folded header lines (a line starting with a space, joined to
the one before) and httptools takes two spaces in the request line. Each parser hands the
app a tidy result, so nothing here can tell those from honest requests.
(0.5.277, `plain-lines-v1`: `python -m app.serve`'s connection now reads the raw head
and refuses h11's bare line feeds and folded lines; see app/plain_lines.py.)

Standard library only, like app/length_only.py.
"""
from __future__ import annotations

import re
from typing import Any

from app.one_value import shown

RULE = "plain-head-v1"

VERSIONS = frozenset({"1.0", "1.1"})

# RFC 9110 5.6.2: a header name is a "token".
_TOKEN = re.compile(rb"[!#$%&'*+\-.^_`|~0-9A-Za-z]+\Z")
# Control characters other than tab (RFC 9110 5.5: they are not field content).
_CONTROL = re.compile(rb"[\x00-\x08\x0a-\x1f\x7f]")
# One plain length: "0", or digits with no leading zero. 18 digits is far past any body
# app/input_limits.py lets through, and keeps the number exact in every reader.
_LENGTH = re.compile(rb"(?:0|[1-9][0-9]{0,17})\Z")
_OWS = b" \t"


def problem(scope: dict[str, Any]) -> tuple[int, str] | None:
    """(status, why) if this request's head can be read more than one way, or None."""
    version = scope.get("http_version")
    if version not in VERSIONS:
        return 505, (f"HTTP version {shown(str(version))!r} is not supported; "
                     f"send HTTP/1.1")
    hosts = 0
    for raw_name, raw_value in scope.get("headers") or ():
        name, value = bytes(raw_name), bytes(raw_value)
        if not _TOKEN.match(name):
            return 400, (f"header name {shown(name.decode('latin-1'))!r} is not a plain "
                         f"name; use letters, digits and -")
        lower = name.lower()
        if _CONTROL.search(value):
            return 400, (f"header {shown(lower.decode('latin-1'))!r} holds a control "
                         f"character; send printable text only")
        if lower == b"host":
            hosts += 1
        elif lower == b"content-length" and not _LENGTH.match(value.strip(_OWS)):
            return 400, (f"Content-Length {shown(value.decode('latin-1'))!r} is not one "
                         f"plain number; send digits only, with no leading zero")
    if hosts != 1:
        return 400, ("no Host header; send exactly one" if hosts == 0
                     else "header 'host' appears twice; send it once")
    return None
