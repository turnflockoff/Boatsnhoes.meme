"""A request body said to be JSON in one plain way (`plain-type-v1`, 0.5.260).

Code audit, hundred-and-fifty-third pass. The last seven passes asked "do two readers of the
same request see the same request?" of the JSON body (`strict-body-v1`), the query string
and headers named twice (`one-value-v1`), where the body ends (`one-frame-v1`), the path
(`plain-path-v1`), what comes after the body (`length-only-v1`) and the rest of the head
(`plain-head-v1`). This pass asks it of the one header that tells a reader HOW to read the
body: `Content-Type`.

Shown on 0.5.259 (FastAPI 0.163.1, `POST /v1/jobs` with a valid submitter token and the
same plain UTF-8 JSON body each time), all queued a job:

  * `application/json; charset=latin-1` and `application/json; charset=utf-16`: the
    coordinator read the bytes as UTF-8 whatever the header said, while a filter in front
    that follows the charset reads other text (`\\xc3\\xa9` is one `e` with an accent in
    UTF-8 and two other letters in Latin-1; as UTF-16 the whole body is CJK-looking
    noise a JSON-checking filter can't parse and may pass unchecked);
  * `application/vnd.evil+json`: FastAPI reads any `+json` type as JSON, while a filter
    that only inspects `application/json` bodies lets it through unread;
  * `application/json; foo=bar`, `application/json;` and `Application/JSON`: other
    spellings of the same thing, each a chance for an exact-match rule in front to miss.

Already refused (422, FastAPI 0.163): no Content-Type at all, `text/plain`, form types,
`text/json`, `application/jsonx`, two types in one value.

`problem(scope)` names a request that carries a body (a `Content-Length` other than 0; since
`length-only-v1` there is no other way to send one) whose `Content-Type` isn't exactly
`application/json`, optionally followed by `;charset=utf-8` (no space or one; `UTF-8` in any
case, the one part the media-type rules and common clients spell both ways). app/main.py
checks it right after `plain-path-v1` and answers 415 Unsupported Media Type with
`Connection: close`, before the browser guard, rate limiter, any route, token check or
ledger write. The body is never read.

Honest use is unchanged: httpx and requests with `json=` (the worker, the operator tools,
`submit`, `challenge_pool`, the rehearsal) and the test client send `application/json`; the
docs' curl lines say `-H "Content-Type: application/json"`. A request with no body is never
asked for a type. Standard library only, like app/plain_head.py.
"""
from __future__ import annotations

import re
from typing import Any

RULE = "plain-type-v1"

# `application/json`, then optionally `;charset=utf-8` with no space or one before
# `charset`. Lower-case type, any case for `utf-8`; nothing before, after or between.
_JSON = re.compile(rb"application/json(?:; ?charset=(?i:utf-8))?\Z")

REASON = ("send the body as JSON with Content-Type: application/json (optionally "
          "'; charset=utf-8'); other types, charsets and spellings are not accepted here "
          "(readers in front may decode them differently)")


def has_body(headers: Any) -> bool:
    """True when the request says it carries body bytes (a Content-Length other than 0).
    `plain-head-v1` has already made sure any Content-Length is one, in plain digits."""
    for raw_name, raw_value in headers or ():
        if bytes(raw_name).lower() == b"content-length":
            return bytes(raw_value).strip(b" \t") not in (b"", b"0")
    return False


def problem(scope: dict[str, Any]) -> str | None:
    """Why this request's body isn't declared as plain JSON, or None (fine, or no body)."""
    headers = scope.get("headers") or ()
    if not has_body(headers):
        return None
    types = [bytes(v) for n, v in headers if bytes(n).lower() == b"content-type"]
    if len(types) > 1:
        # Two or more: `one-value-v1` (app/input_limits.py, before every route) answers 400
        # "'content-type' appears twice", the more useful reason. Its tests cover this.
        return None
    if not types or _JSON.match(types[0].strip(b" \t")) is None:
        return REASON
    return None
