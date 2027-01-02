"""A request body sent whole, with no checksum we would ignore (`whole-body-v1`, 0.5.271).

Code audit, hundred-and-sixty-fourth pass. `plain-type-v1` (0.5.260) checked the header that
says WHAT a body is and `plain-coding-v1` (0.5.270) the one that says HOW it was packed. Its
honest limits named the rest of the headers that describe a request body and that the
coordinator still ignored. This pass asks the same question of them.

Shown on 0.5.270 (FastAPI 0.163.1, `POST /v1/jobs` with a valid submitter token,
`Content-Type: application/json` and the same plain JSON body each time), all of these
got 200 and queued a job:

  * `Content-Range: bytes 0-43/100` and `bytes 10-53/*`: the sender says this body is only
    a PART of something bigger (RFC 9110 14.4). The coordinator read the part as the whole
    request. RFC 9110 14.5 says a server that is sent a partial body it does not support
    must answer 400, because acting on part of a request as if it were all of it is wrong;
    a reader in front that does join parts together sees a different body;
  * `Content-MD5` (RFC 1864, removed by RFC 7231), `Digest` (RFC 3230), `Content-Digest`
    and `Repr-Digest` (RFC 9530), each carrying the checksum of a DIFFERENT body, and a
    `Content-Digest` that was not a checksum at all. The sender asked for the body to be
    checked against a fingerprint; the coordinator never checked, so a body changed on the
    way was taken as if it matched. A reader in front that does check would have refused it.

`problem(scope)` returns a reason when the request carries any of those headers (any value,
with or without a body): the coordinator takes no partial bodies and checks no body
checksums, so there is no honest reason to send one, and taking the request anyway means
some readers and the coordinator disagree about what was sent. app/main.py checks it right
after `plain-coding-v1` and answers 400 with `Connection: close`, before the browser guard,
rate limiter, any route, token check or ledger write. The body is never read.

Left alone on purpose: `Want-Content-Digest` and `Want-Repr-Digest` (RFC 9530 4) ask for a
checksum on the REPLY, and a server may ignore that; `Range` asks for part of a reply, and
the coordinator always sends the whole reply.

Honest use is unchanged: httpx and requests (the worker, the operator tools, `submit`,
`challenge_pool`, the rehearsal), the test client and the docs' curl lines never send any of
these on a request. Standard library only, like app/plain_coding.py.
"""
from __future__ import annotations

import sys
from typing import Any

RULE = "whole-body-v1"

PARTIAL = ("send the whole body in one request, with no Content-Range header; partial "
           "bodies are not accepted here (RFC 9110 14.5)")

CHECKSUM = ("send the body with no Content-MD5, Digest, Content-Digest or Repr-Digest "
            "header; body checksums are not checked here, so a changed body would pass")

# Header name (lower case) -> why a request carrying it is refused.
REFUSED: dict[bytes, str] = {
    b"content-range": PARTIAL,
    b"content-md5": CHECKSUM,
    b"digest": CHECKSUM,
    b"content-digest": CHECKSUM,
    b"repr-digest": CHECKSUM,
}


def problem(scope: dict[str, Any]) -> str | None:
    """Why some reader may see this body as partial or checked when we don't, or None."""
    for raw_name, _ in scope.get("headers") or ():
        reason = REFUSED.get(bytes(raw_name).lower())
        if reason is not None:
            return reason
    return None


def main(argv: list[str] | None = None) -> int:
    """Print the refused headers and why; a reference for the operator, no server needed."""
    args = sys.argv[1:] if argv is None else argv
    if args and args[0] in ("-h", "--help"):
        print("usage: python -m app.whole_body\n\n"
              "Prints the request headers the coordinator refuses with 400 (a partial body or a\n"
              "body checksum it never checks). Needs no server and none of the project's packages.")
        return 0
    if args:
        print(f"unknown argument: {args[0]!r} (try --help)", file=sys.stderr)
        return 2
    print(f"{RULE}: requests carrying these headers are refused with 400:")
    for name, why in REFUSED.items():
        print(f"  {name.decode():16s} {'partial body' if why is PARTIAL else 'body checksum'}")
    return 0


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())
