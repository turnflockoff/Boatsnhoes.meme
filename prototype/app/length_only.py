"""A request body only with a Content-Length (`length-only-v1`, 0.5.258).

Code audit, hundred-and-fifty-first pass. The last five passes asked "do two readers of
the same request see the same request?" of the JSON body (`strict-body-v1`), the query
string and headers (`one-value-v1`), where the body ends (`one-frame-v1`) and the path
(`plain-path-v1`). This pass asks it of what can come AFTER the body.

A chunked body (`Transfer-Encoding: chunked`) may end with a "trailer": more header lines
sent after the last piece. Shown on 0.5.257 with a real uvicorn server:

  * httptools parser (uvicorn's default when installed): the trailer lines were added to
    the request's own headers. `POST /v1/jobs` with no submitter token in its headers and
    `X-Submitter-Token` sent after the body got 200 and queued a job, while a proxy in
    front checking or stripping that header among the headers never saw it;
  * h11 parser: the same request got 403 (h11 drops trailer lines).

httptools reads the whole packet, trailer included, before any coordinator code runs, so
the trailer lines reach the app looking exactly like ordinary headers. Nothing inside the
app can tell them apart, so the only sure fix is to take no chunked body at all.

`problem(scope)` names a request that sends its body with any `Transfer-Encoding`, or
returns None. app/main.py checks it right after `one-frame-v1` (which still answers 400 to
the ambiguous shapes first) and answers 411 Length Required with `Connection: close`
(RFC 9110 15.5.12 lets a server require a Content-Length), before the browser guard, rate
limiter, any route, token check or ledger write.

Honest use is unchanged: the worker, the operator tools, the test client, browsers'
ordinary `fetch` and `curl -d` all send a `Content-Length`. A request with no body needs
neither header. Standard library only, like app/body_framing.py.
"""
from __future__ import annotations

from typing import Any

RULE = "length-only-v1"

REASON = ("send the body with a Content-Length header; chunked bodies are not accepted "
          "here (lines sent after a chunked body are read as headers by some servers "
          "and dropped by others)")


def problem(scope: dict[str, Any]) -> str | None:
    """Why this request's body must be sent another way, or None."""
    for raw_name, _ in scope.get("headers") or ():
        if bytes(raw_name).lower() == b"transfer-encoding":
            return REASON
    return None
