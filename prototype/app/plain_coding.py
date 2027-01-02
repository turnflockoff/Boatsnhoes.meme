"""A request body sent as it is, never coded (`plain-coding-v1`, 0.5.270).

Code audit, hundred-and-sixty-third pass. `plain-type-v1` (0.5.260) made sure every body is
declared as plain JSON in one spelling. This pass asks the same question of the other header
that tells a reader HOW to read the body: `Content-Encoding`, which says the bytes are
compressed (`gzip`, `br`, `deflate`, ...) and must be unpacked before they mean anything.

Shown on 0.5.269 (FastAPI 0.163.1, `POST /v1/jobs` with a valid submitter token,
`Content-Type: application/json` and the same plain JSON body each time), all of these
queued a job, because the coordinator never looks at `Content-Encoding`:

  * `Content-Encoding: gzip`, `br`, `deflate`: the body says it is compressed, but the
    coordinator read the raw bytes as JSON. A filter in front that honours the header tries
    to unzip them, fails, and may pass the request on unchecked;
  * `Content-Encoding: x-evil` (a coding nobody knows), `gzip, identity` (two codings) and
    an empty value: the same, with even less agreement between readers;
  * `Content-Encoding: identity` ("not coded"), which RFC 9110 8.4.1 says a sender should
    not use in this header at all.

And the reverse: a body that really is gzip-compressed got a vague 400 "There was an error
parsing the body", which a reader in front that unzips it saw as valid JSON.

`problem(scope)` returns a reason when the request carries a `Content-Encoding` header at all
(any value, with or without a body): the coordinator applies no coding, so there is no honest
reason to send one. app/main.py checks it right after `plain-type-v1` and answers
415 Unsupported Media Type with `Connection: close` and `Accept-Encoding: identity` (RFC 9110
15.5.16: a 415 caused by a coding ought to say which codings would be accepted; "identity"
means none). That happens before the browser guard, rate limiter, any route, token check or
ledger write, and the body is never read.

Honest use is unchanged: httpx and requests (the worker, the operator tools, `submit`,
`challenge_pool`, the rehearsal), the test client and the docs' curl lines never send
`Content-Encoding` on a request. Standard library only, like app/plain_type.py.
"""
from __future__ import annotations

from typing import Any

RULE = "plain-coding-v1"

REASON = ("send the body as it is, with no Content-Encoding header; compressed or otherwise "
          "coded bodies are not accepted here (readers in front may decode them differently)")

# What the 415 says would have been accepted: no coding at all (RFC 9110 12.5.3, 15.5.16).
ACCEPTED = "identity"


def problem(scope: dict[str, Any]) -> str | None:
    """Why this request's body may be read as coded by some readers, or None (no header)."""
    for raw_name, _ in scope.get("headers") or ():
        if bytes(raw_name).lower() == b"content-encoding":
            return REASON
    return None
