"""Request heads whose lines end one way only (`plain-lines-v1`, 0.5.277).

Code audit, hundred-and-seventieth pass. 0.5.259 (`plain-head-v1`) left a note: h11 takes
bare line feeds (`\\n` without `\\r`) and folded header lines (a line starting with a space or
tab, joined to the one before), and "a fix would have to read the raw bytes before the parser
does". `python -m app.serve`'s own connection (app/slow_client.py) now sits right in front of
h11, so it can. Shown on 0.5.276 with the real `python -m app.serve`, raw sockets:

  * `GET /health` with every line ended by a bare `\\n`: **200**; a head ended by `\\n\\n` or
    `\\n\\r\\n`: 200; a job queued (`POST /v1/jobs`) with every line ended by `\\n`: **200**;
  * `X-Note: hi\\nX-Operator-Token: <token>` sent as ONE CRLF line: h11 split it at the `\\n`
    and **opened operator health (200)**. A proxy in front that splits lines at CRLF only
    (or refuses the `\\n`, as RFC 9112 2.2 allows) sees one `X-Note` header and no token, so
    a proxy rule like "strip X-Operator-Token from outside requests" never fires;
  * `X-Note: hi\\r\\n X-Operator-Token: wrong\\r\\nX-Operator-Token: <token>`: h11 folded the
    wrong token into `X-Note` and opened operator health (200), while a reader that doesn't
    fold (most today: RFC 9112 5.2 deprecates folding) sees two tokens;
  * `Host: 127.0.0.1\\r\\n evil.example`: h11 made the Host `127.0.0.1 evil.example` and
    answered 200.

Each shape is read one way by h11 and another way by readers that follow today's rules, the
same "two readers, two requests" problem the 0.5.253-0.5.276 passes closed one by one. The
app only ever sees h11's tidied result, so `plain-head-v1` couldn't tell.

The rule: in the raw bytes of a request head (and of chunked trailers, which h11 reads the
same way), every `\\r` is followed by `\\n`, every `\\n` follows a `\\r`, and no line starts with
a space or tab. `problem(raw)` returns a short plain reason or None. `python -m app.serve`'s
connection checks each head as h11 takes it from its buffer and answers a head that breaks
the rule with **400** (a short text body naming which part, never what was sent), the
connection closed, counted in operator health as `slow_clients.cut.lines_not_plain`. A head
bigger than `SCAN_LIMIT` arriving in one piece gets 431 there (`head-size-v1` refuses any head
over 8,192 bytes anyway), so every head h11 accepts is checked whole.

Already refused by h11 and kept as standing tests: a `\\r` inside a line, two spaces in the
request line, a space before a header's colon, an empty line before the request line.

Honest use is unchanged: the worker (httpx), the operator tools, curl, browsers and every
proxy write CRLF and never fold.

Started with plain `uvicorn app.main:app ...` instead, none of this is in place (that command
already warns it lacks `python -m app.serve`'s limits); uvicorn's httptools reader also takes
bare line feeds and is not covered either.

Standard library only, like app/head_size.py.
"""
from __future__ import annotations

import re
import sys

RULE = "plain-lines-v1"

# The most of a head that is copied out and checked. Equal to h11's own limit for a head
# still unfinished (head_size.H11_INCOMPLETE_LIMIT); a whole head bigger than this arriving in
# one read is refused 431 instead of being checked.
SCAN_LIMIT = 16384

_BARE_LF = re.compile(rb"(?<!\r)\n")
_BARE_CR = re.compile(rb"\r(?!\n)")
_FOLDED = re.compile(rb"\n[ \t]")


def problem(raw: bytes) -> str | None:
    """Why this raw head (everything up to and including its blank line) can be read more
    than one way, or None. Never repeats what was sent."""
    if raw[:1] in (b" ", b"\t") or _FOLDED.search(raw):
        return "a header line starts with a space or tab (a folded line)"
    if _BARE_LF.search(raw):
        return "a line ends with a bare LF; end every line with CRLF"
    if _BARE_CR.search(raw):
        return "a CR not followed by LF"
    return None


def main(argv: list[str] | None = None) -> int:
    """Print the rule; a reference for the operator, no server needed."""
    args = sys.argv[1:] if argv is None else argv
    if args and args[0] in ("-h", "--help"):
        print("usage: python -m app.plain_lines\n\n"
              "Prints how python -m app.serve wants request lines to end (400 Bad Request\n"
              "for a bare LF, a lone CR or a folded header line).\n"
              "Needs no server and none of the project's packages.")
        return 0
    if args:
        print(f"unknown argument: {args[0]!r} (try --help)", file=sys.stderr)
        return 2
    print(f"{RULE}:")
    print("  every line of a request head ends with CRLF; a bare LF, a lone CR or a line")
    print("  starting with a space or tab (a folded line) gets 400, with the connection closed")
    print(f"  a whole head over {SCAN_LIMIT} bytes in one piece gets 431")
    print("  checked by python -m app.serve's connection only (not plain uvicorn, not httptools)")
    return 0


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())
