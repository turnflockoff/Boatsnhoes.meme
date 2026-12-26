"""A request line the coordinator knows, short enough to log (`request-line-v1`, 0.5.275).

Code audit, hundred-and-sixty-eighth pass. The last passes asked what the coordinator reads
from a request and what each reply says about it. This one asks what a stranger's request
can make the coordinator WRITE: every request, refused or not, gets one line in the access
log (`bnh.access`), with its method and path.

Shown on 0.5.274 with the real `python -m app.serve` (raw sockets, no token):

  * the method went into the log exactly as sent, any length: a request whose method was
    14,000 `X`s got 405 and a **14,212-byte** log line. uvicorn's h11 reader takes any
    "token" characters as a method, with no length limit short of its 16 KB head limit;
  * the path the same: `GET /aaaa...` (14,000 letters, all of them characters a path may
    hold) got 404 and a 14,209-byte log line. The longest path the coordinator serves is
    under 100 bytes (`/v1/workers/<id up to 80>/revoke`);
  * methods are case-sensitive (RFC 9110 9.1), so `get /health` is not `GET /health`: it got
    405 with `Allow: GET, HEAD`, as if the coordinator knew the method and refused it, and
    so did made-up methods (`FOO`, `XXXX...`). RFC 9110 15.6.2: 501 Not Implemented is the
    answer for a method the server doesn't recognise; 405 is for one it knows but doesn't
    allow on that path.

Normal log lines are about 215 bytes, so each such request wrote what 65 honest ones do,
before the rate limit could even see it (refusals before the limiter aren't counted), and a
few thousand of them a minute fill a disk the ledger lives on (`storage-full-v1` then
refuses new work).

Now, checked in app/main.py right after `plain-head-v1`, before the browser guard, the rate
limiter, any route or token check, and with the connection closed:

  * a method that isn't one of the nine standard ones (RFC 9110 9.3 and PATCH, RFC 5789),
    written in capitals, gets **501**. GET, HEAD and POST are what the coordinator serves;
    PUT, DELETE, OPTIONS, TRACE, PATCH and CONNECT still get 405 with `Allow`, as before;
  * a path over `MAX_PATH_BYTES` (256) or a query string over `MAX_QUERY_BYTES` (2,048) gets
    **414 URI Too Long** (RFC 9110 15.5.15). The longest query our worker sends (an id and
    16 model hashes in `pins`) is about 1,200 bytes;
  * the access log never holds more than `LOGGED_CHARS` (60) characters of a method or path
    it doesn't know is short and plain (`logged_method`, `logged_path`); a cut one ends in
    "..." and says how long it was. This covers every log line, the refusals of the other
    guards included.

Honest use is unchanged: the worker, the operator tools, the rehearsal, the test client and
the docs' curl lines send only GET, HEAD and POST, with paths under 100 bytes.

Standard library only, like app/whole_body.py.
"""
from __future__ import annotations

import sys
from typing import Any

RULE = "request-line-v1"

# The methods RFC 9110 9.3 defines, and PATCH (RFC 5789). Case-sensitive: `get` isn't here.
KNOWN_METHODS = frozenset({"GET", "HEAD", "POST", "PUT", "DELETE", "CONNECT", "OPTIONS",
                           "TRACE", "PATCH"})

# The longest path served is `/v1/workers/<id>/revoke` with an id of up to 80 characters
# (99 bytes); the longest query, `/v1/jobs/next?worker_id=...&pins=...` (about 1,200).
MAX_PATH_BYTES = 256
MAX_QUERY_BYTES = 2048

# How much of an unknown method or an overlong path a log line or a refusal shows.
LOGGED_CHARS = 60


def _cut(text: str, limit: int = LOGGED_CHARS) -> str:
    """`text` reduced to printable ASCII and cut to `limit` characters, saying so if cut."""
    plain = "".join(c if " " < c <= "~" else "?" for c in text[:limit])
    return plain if len(text) <= limit else f"{plain}... ({len(text)} chars)"


def logged_method(method: str) -> str:
    """The method as the access log shows it: a known one as it is, any other cut short."""
    return method if method in KNOWN_METHODS else _cut(method, 20)


def logged_path(path: str) -> str:
    """The path as the access log shows it: whole if it could be one we serve, else cut."""
    return path if len(path) <= MAX_PATH_BYTES else _cut(path)


def _raw_path(scope: dict[str, Any]) -> bytes:
    raw = scope.get("raw_path")
    if raw is None:
        raw = str(scope.get("path") or "").encode("utf-8", "surrogateescape")
    return bytes(raw)


def problem(scope: dict[str, Any]) -> tuple[int, str] | None:
    """(status, reason) when the request line is one the coordinator won't serve or log in
    full, or None. The reason shows at most LOGGED_CHARS of anything the client sent."""
    method = str(scope.get("method") or "")
    if method not in KNOWN_METHODS:
        return (501, f"the method {_cut(method, 20)!r} is not one this server knows; "
                     f"methods are case-sensitive: use GET, HEAD or POST")
    path = _raw_path(scope)
    if len(path) > MAX_PATH_BYTES:
        return (414, f"the path is {len(path)} bytes; no path here is longer than "
                     f"{MAX_PATH_BYTES}")
    query = bytes(scope.get("query_string") or b"")
    if len(query) > MAX_QUERY_BYTES:
        return (414, f"the query string is {len(query)} bytes; no query here is longer than "
                     f"{MAX_QUERY_BYTES}")
    return None


def main(argv: list[str] | None = None) -> int:
    """Print the rule's limits; a reference for the operator, no server needed."""
    args = sys.argv[1:] if argv is None else argv
    if args and args[0] in ("-h", "--help"):
        print("usage: python -m app.request_line\n\n"
              "Prints the methods the coordinator knows and the longest path and query string\n"
              "it accepts (501 for an unknown method, 414 for a target that is too long).\n"
              "Needs no server and none of the project's packages.")
        return 0
    if args:
        print(f"unknown argument: {args[0]!r} (try --help)", file=sys.stderr)
        return 2
    print(f"{RULE}:")
    print(f"  known methods (others get 501): {', '.join(sorted(KNOWN_METHODS))}")
    print("  served: GET, HEAD, POST (the other known ones get 405 with Allow)")
    print(f"  longest path: {MAX_PATH_BYTES} bytes; longest query string: "
          f"{MAX_QUERY_BYTES} bytes (longer gets 414)")
    print(f"  the access log shows at most {LOGGED_CHARS} characters of anything longer")
    return 0


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())
