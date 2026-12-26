"""One way to say where a request body ends (`one-frame-v1`, 0.5.256).

Code audit, hundred-and-forty-ninth pass, after `strict-body-v1` (0.5.254, the JSON body)
and `one-value-v1` (0.5.255, the query string and headers). Same question, asked of the
request's edges: do two readers of the same bytes agree where one request ends and the
next begins?

HTTP/1.1 gives a body's length in one of two ways: `Content-Length: 43`, or
`Transfer-Encoding: chunked` (pieces, each with its own length, then a zero-length piece).
A request with both is the classic "request smuggling" shape: a proxy in front trusting
`Content-Length` and a server behind it trusting `Transfer-Encoding` cut the same bytes
into different requests, so bytes the proxy passed on as body become a request it never
checked. Shown on 0.5.255 with a real uvicorn server:

  * h11 parser: `Content-Length: 4` plus `Transfer-Encoding: chunked` got 200 (read as
    chunked) and the connection stayed open, so a request pipelined after it was answered;
  * httptools parser (uvicorn's default when installed): `Transfer-Encoding: gzip, chunked`
    got 200 and the bytes were read as plain JSON, never unzipped.

`problem(scope)` names what is wrong, or returns None. app/main.py checks it first, before
the browser guard, the rate limiter, any route or token check, and answers 400 with
`Connection: close`, so nothing after the refused request on that connection is read.

Refused:
  * `Content-Length` and `Transfer-Encoding` together (RFC 9112 6.1 lets a server refuse
    this, and says it must close the connection after it either way);
  * any `Transfer-Encoding` but plain `chunked` (no client of ours sends one, and the
    coordinator applies no other coding);
  * `Transfer-Encoding` sent twice;
  * `Transfer-Encoding` on an HTTP/1.0 request (RFC 9112 6.1: the framing is faulty).

Honest use is unchanged: a `Content-Length` alone (every client of ours), `chunked` alone in
any case, or no body at all. Standard library only, like app/one_value.py.
"""
from __future__ import annotations

from typing import Any

from app.one_value import shown

RULE = "one-frame-v1"

# Spaces and tabs a parser may leave around a header value (HTTP's "optional whitespace").
_OWS = b" \t"


def problem(scope: dict[str, Any]) -> str | None:
    """Why this request's body length can be read more than one way, or None."""
    encodings: list[bytes] = []
    has_length = False
    for raw_name, raw_value in scope.get("headers") or ():
        name = bytes(raw_name).lower()
        if name == b"transfer-encoding":
            encodings.append(bytes(raw_value))
        elif name == b"content-length":
            has_length = True
    if not encodings:
        return None
    if len(encodings) > 1:
        return "header 'transfer-encoding' appears twice; send it once"
    if has_length:
        return ("both Content-Length and Transfer-Encoding are set; "
                "send only one of them")
    if scope.get("http_version") == "1.0":
        return "Transfer-Encoding is not allowed in HTTP/1.0; send a Content-Length"
    value = encodings[0].strip(_OWS)
    if value.lower() != b"chunked":
        return (f"Transfer-Encoding {shown(value.decode('latin-1'))!r} is not supported; "
                f"send 'chunked' or a Content-Length")
    return None
