"""One value per name in a request's query and credential headers (`one-value-v1`, 0.5.255).

Code audit, hundred-and-forty-eighth pass, after `strict-body-v1` (0.5.254) refused a JSON
key written twice. The rest of a request had the same gap, the other way round in places:

  * the web framework (Starlette) keeps the LAST copy of a query parameter written twice:
    `POST /v1/jobs/next?worker_id=wk-a&worker_id=wk-b` with wk-b's key leased a job to
    wk-b, while anything keeping the first copy (a proxy, a log reader, a limiter, Go's
    `Query().Get`) saw a request from wk-a;
  * it keeps the FIRST copy of a header sent twice: two `X-Operator-Token` headers, right
    one first, were let in, while anything keeping the last copy saw a wrong token.

`problem(scope)` names the first such repeat, so app/input_limits.py can refuse the request
with 400 before any route, token check or ledger write. Query names are read exactly as
Starlette reads them (`parse_qsl` on the Latin-1 text, blanks kept), so `p%69ns` counts as
`pins` and `a+b` as `a b`. Header names are compared in lower case.

Only headers the coordinator reads as ONE value are covered (SINGLE_HEADERS). Headers that
may honestly arrive more than once are left alone: `X-Forwarded-For` from a chain of
proxies (read in full by app/client_address.py), `X-Request-ID` that a proxy adds beside
the client's own (only used to tag log lines), `Accept` and the like. `Host`, `Origin` and
`Sec-Fetch-Site` already had this rule in app/browser_guard.py (`browser-guard-v1`).

Standard library only, like app/json_limits.py.
"""
from __future__ import annotations

from typing import Any
from urllib.parse import parse_qsl

RULE = "one-value-v1"

# Headers read as a single value: worker keys, the operator and submitter tokens, and the
# two that say how to read the body.
SINGLE_HEADERS = frozenset({b"authorization", b"x-operator-token", b"x-submitter-token",
                            b"content-type", b"content-length"})

# How much of a strange name the refusal shows, and in what characters.
SHOWN_NAME_CHARS = 40


def shown(name: str) -> str:
    """A name cut short and reduced to printable ASCII, safe to send back and print."""
    return "".join(c if " " <= c <= "~" else "?" for c in name[:SHOWN_NAME_CHARS])


def problem(scope: dict[str, Any]) -> str | None:
    """Why this request names something twice, in plain words, or None if it doesn't."""
    seen: set[bytes] = set()
    for raw_name, _ in scope.get("headers") or ():
        name = bytes(raw_name).lower()
        if name in SINGLE_HEADERS:
            if name in seen:
                return f"header {name.decode('latin-1')!r} appears twice; send it once"
            seen.add(name)
    query = bytes(scope.get("query_string") or b"")
    names: set[str] = set()
    for key, _ in parse_qsl(query.decode("latin-1"), keep_blank_values=True):
        if key in names:
            return (f"query parameter {shown(key)!r} appears twice; "
                    f"send each parameter once")
        names.add(key)
    return None
