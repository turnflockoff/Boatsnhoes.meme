"""A body only where a body means something; no redirects (`no-get-body-v1`, 0.5.264).

Code audit, hundred-and-fifty-seventh pass. The last eleven passes asked whether a reader in
front of the coordinator sees the same request, and then (`no-store-v1`) what it does with
the reply. This pass asks what happens to the part of a request the coordinator *answers
without reading*: the body of a request refused early (a bad path or query, the browser
guard, the rate limiter, an unknown route) or sent to a route that takes none (every GET).

Shown on 0.5.263 with a real uvicorn server, each of its two parsers, raw bytes on one
connection, the body of each request being a whole second `POST /v1/jobs` with a valid
submitter token:

  * no smuggling (a good result, now a standing test): after a 400, 403, 404, 405 or 422
    that never read the body, and after a GET that ignored one, both parsers threw the body
    away and queued nothing. The coordinator agrees with itself on where a request ends;
  * but `GET /health` and `GET /v1/ledger` *with* a body were answered 200, body ignored.
    RFC 9110 9.3.1: content in a GET "has no generally defined semantics" and "might lead
    some implementations to reject the request and close the connection because of its
    potential as a request smuggling attack". A reader in front that takes a GET to end at
    its head passes the body on as the next request, while the coordinator, which honours
    Content-Length, reads the start of the *next* request (someone else's, maybe with their
    token) as this one's body. No client of ours sends a body with a GET;
  * `POST /v1/jobs/` (one trailing slash) got `307` to `http://<the Host it was sent>/v1/
    jobs`, built from the request's Host and, from 127.0.0.1, its `X-Forwarded-Proto`.
    `curl -L` followed it and **sent the `X-Submitter-Token` again** (curl resends custom
    headers on every redirect). Behind an https proxy that doesn't set `X-Forwarded-Proto`
    the address is plain `http://`, so a token sent over https is sent again over http. No
    client of ours ever asks for a path with a trailing slash.

Now, right after `plain-head-v1` (which has made sure any Content-Length is plain digits),
before the path and query checks, the browser guard, the rate limiter, any route, token
check or ledger write: a request whose method carries no body (anything but POST, PUT and
PATCH) and still declares one (a Content-Length other than 0, or any Transfer-Encoding) is
refused 400 with `Connection: close`, so nothing after it on that connection is read. And
the app is built with `redirect_slashes=False`: a trailing slash is a plain 404, so no
reply from the coordinator ever sends a client (and its token) somewhere else.

Standard library only, like app/plain_head.py.
"""
from __future__ import annotations

from typing import Any

RULE = "no-get-body-v1"

# Methods whose request body has a meaning (RFC 9110 9.3). The coordinator routes POST only;
# PUT and PATCH get the router's 405 as before, never this rule's 400.
BODY_METHODS = frozenset({"POST", "PUT", "PATCH"})


def problem(scope: dict[str, Any]) -> str | None:
    """Why this request's body can't be trusted to mean the same to every reader, or None."""
    method = str(scope.get("method") or "")
    if method in BODY_METHODS:
        return None
    for raw_name, raw_value in scope.get("headers") or ():
        name = bytes(raw_name).lower()
        if name == b"transfer-encoding" or (name == b"content-length"
                                            and bytes(raw_value).strip() != b"0"):
            shown = method if method.isascii() and method.isalpha() and len(method) <= 10 \
                else "this method"
            return (f"a {shown} request carries no body here, but this one declares one; "
                    f"send it without a body (or with Content-Length: 0)")
    return None
