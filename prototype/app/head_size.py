"""A request head no bigger than any client of ours sends (`head-size-v1`, 0.5.276).

Code audit, hundred-and-sixty-ninth pass. 0.5.275 limited the request LINE (method, path,
query). This one asks about the rest of the request head: the header lines. Shown on 0.5.275
with the real `python -m app.serve` and raw sockets, no token:

  * whether a big head was taken depended on how the network cut it into pieces, not on what
    it said. The same `GET /health` with 2,000 header lines (21 KB) got **200** sent in one
    piece and **400** sent in 4 KB pieces; one 100,000-byte header line got 200 in one piece.
    uvicorn's h11 reader only refuses a head that is still *unfinished* past 16 KB
    (`h11_max_incomplete_event_size`), so anything that arrives in one read (up to about
    64 KB here) goes through whole, however big;
  * so thousands of header lines reached the app, and every guard before the rate limiter
    reads the header list (each request with 5,000 of them took about three times as long);
  * the refusal, when it came, was uvicorn's plain-text `400 Invalid HTTP request received.`
    with no `Date`, though h11 itself marks this case `431 Request Header Fields Too Large`
    (RFC 6585 5), the answer that tells a client what to fix.

Now, two parts:

  * **in the app** (every reader, h11 and httptools alike), checked first in app/main.py,
    before every other guard, the rate limiter, any route or token check, with the
    connection closed: more than `MAX_HEADER_FIELDS` (100) header lines, or a head (request
    line and header lines, as the reader hands them over) over `MAX_HEAD_BYTES` (8,192),
    gets **431**. Both limits are what Apache uses by default (`LimitRequestFields 100`,
    8 KB a line); nginx's default is 8 KB a line too;
  * **in `python -m app.serve`'s connection** (app/slow_client.py): a head still unfinished
    past h11's 16 KB also gets 431 (with a short body saying so) instead of uvicorn's 400.

So every head over 8 KB is refused the same way, however it arrives: 8-16 KB by the app,
more than that by whichever sees it first.

Honest use is unchanged: the worker sends 7 header lines, and its longest head (an
80-character id, 16 pinned models and its key) is about 1,430 bytes; the operator tools,
curl, the test client and browsers send well under 30 lines. A proxy in front adds a few
(`X-Forwarded-For`, `Via`).

Standard library only, like app/request_line.py.
"""
from __future__ import annotations

import sys
from collections.abc import Iterable
from typing import Any

RULE = "head-size-v1"

MAX_HEADER_FIELDS = 100
MAX_HEAD_BYTES = 8192

# uvicorn leaves h11's own limit at its default: a head still unfinished past this many
# bytes is refused by the connection (`python -m app.serve`) before the app sees it.
H11_INCOMPLETE_LIMIT = 16384


def head_bytes(scope: dict[str, Any]) -> int:
    """The size of the request head as the reader handed it over: `METHOD target HTTP/x.y`,
    each `name: value` line and the blank line, each with its CRLF. A reader trims spaces
    around values, so this is never more than what was sent."""
    method = bytes(str(scope.get("method") or ""), "latin-1", "replace")
    raw = scope.get("raw_path")
    if raw is None:
        raw = str(scope.get("path") or "").encode("utf-8", "surrogateescape")
    query = bytes(scope.get("query_string") or b"")
    version = str(scope.get("http_version") or "1.1")
    size = len(method) + 1 + len(raw) + (1 + len(query) if query else 0)
    size += len(" HTTP/") + len(version) + 2
    for name, value in _headers(scope):
        size += len(name) + 2 + len(value) + 2
    return size + 2


def _headers(scope: dict[str, Any]) -> Iterable[tuple[bytes, bytes]]:
    return scope.get("headers") or ()


def problem(scope: dict[str, Any]) -> tuple[int, str] | None:
    """(431, reason) when the head has more header lines or bytes than any client of ours
    sends, or None. The reason gives only counts, never anything the client sent."""
    fields = len(list(_headers(scope)))
    if fields > MAX_HEADER_FIELDS:
        return (431, f"the request has {fields} header lines; at most {MAX_HEADER_FIELDS} "
                     "are accepted")
    size = head_bytes(scope)
    if size > MAX_HEAD_BYTES:
        return (431, f"the request head is {size} bytes; at most {MAX_HEAD_BYTES} are "
                     "accepted")
    return None


def main(argv: list[str] | None = None) -> int:
    """Print the rule's limits; a reference for the operator, no server needed."""
    args = sys.argv[1:] if argv is None else argv
    if args and args[0] in ("-h", "--help"):
        print("usage: python -m app.head_size\n\n"
              "Prints the most header lines and the biggest request head the coordinator\n"
              "accepts (431 Request Header Fields Too Large for more).\n"
              "Needs no server and none of the project's packages.")
        return 0
    if args:
        print(f"unknown argument: {args[0]!r} (try --help)", file=sys.stderr)
        return 2
    print(f"{RULE}:")
    print(f"  most header lines: {MAX_HEADER_FIELDS}; biggest head: {MAX_HEAD_BYTES} bytes "
          "(more gets 431, with the connection closed)")
    print(f"  python -m app.serve also answers 431 for a head still unfinished past "
          f"{H11_INCOMPLETE_LIMIT} bytes")
    return 0


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())
