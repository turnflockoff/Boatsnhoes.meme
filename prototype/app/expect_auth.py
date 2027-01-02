"""No `100 Continue` for a request that has no credential at all (`expect-auth-v1`, 0.5.272).

Code audit, hundred-and-sixty-fifth pass. `expect-close-v1` (0.5.269) wrote down an honest
limit: the coordinator still says `100 Continue` to a stranger before checking for a token on
a route that reads its body. `Expect: 100-continue` (RFC 9110 10.1.1) exists so a server can
look at the head first and refuse *before* the client sends the body; saying "continue" to a
request that is certain to be refused throws that away.

Shown on 0.5.271 with raw sockets against the real coordinator (`GuardedH11Protocol`, as
`python -m app.serve` runs it, and uvicorn's httptools reader), one address, no token, a
4 KB job body held back behind `Expect: 100-continue`: all seven routes that need a header
credential (`POST /v1/jobs`, `/v1/operator/pause`, `/v1/enrollments`, `/v1/challenges`,
`/v1/workers/{id}/revoke`, `/v1/jobs/next`, `/v1/jobs/{id}/submit`) answered
**`100 Continue`**. The client then sent the whole body (up to `MAX_BODY_BYTES`, 64 KiB by
default), the coordinator read it, checked its size, parsed and validated it, and only then
answered 401 or 403 "token required". The same happened with `Authorization: Basic ...`,
which the worker routes always refuse as "worker key required".

Now, for a POST carrying any `Expect` header to one of those seven routes, the coordinator
looks for the credential the route needs *before* anything asks for the body:

    operator routes                 X-Operator-Token (any non-empty value)
    POST /v1/jobs                   X-Operator-Token or X-Submitter-Token
    worker routes                   Authorization: Bearer <something>

If it is missing, the reply is exactly what the route itself would answer for a missing
credential (same status, words and `WWW-Authenticate`), produced by the route's own check, so
the two can't drift apart. Nothing asked for the body, so no `100 Continue` goes out and
`expect-close-v1` closes the connection after the reply. A missing credential was never
counted as a failed login and still isn't.

What it does not do: a request that *carries* a credential still gets `100 Continue` and is
checked after the body, as before, so a wrong token is counted toward the lock-out exactly as
today (checking it early would mean a second, earlier place that counts failures).
`POST /v1/workers/register` carries its enrollment code in the body, so it is left alone. A
request without `Expect` is untouched: its client sends the body anyway.

Standard library only.
"""
from __future__ import annotations

import re
import sys
from collections.abc import MutableMapping
from typing import Any

RULE = "expect-auth-v1"

OPERATOR = "operator"
JOB_CREATOR = "job_creator"
WORKER = "worker"

# POST path -> which credential the route needs. Must match the routes in app/main.py; a test
# checks every POST route is either listed here or in BODY_CREDENTIAL.
ROUTES: tuple[tuple[re.Pattern[str], str], ...] = (
    (re.compile(r"/v1/operator/pause\Z"), OPERATOR),
    (re.compile(r"/v1/enrollments\Z"), OPERATOR),
    (re.compile(r"/v1/challenges\Z"), OPERATOR),
    (re.compile(r"/v1/workers/[^/]+/revoke\Z"), OPERATOR),
    (re.compile(r"/v1/jobs\Z"), JOB_CREATOR),
    (re.compile(r"/v1/jobs/next\Z"), WORKER),
    (re.compile(r"/v1/jobs/[^/]+/submit\Z"), WORKER),
)

# POST routes whose credential (if any) is in the body, so it can't be seen from the head.
BODY_CREDENTIAL = frozenset({"/v1/workers/register"})

# Which headers carry each kind of credential, as the routes read them.
HEADERS: dict[str, tuple[bytes, ...]] = {
    OPERATOR: (b"x-operator-token",),
    JOB_CREATOR: (b"x-operator-token", b"x-submitter-token"),
    WORKER: (b"authorization",),
}

Scope = MutableMapping[str, Any]


def expects(scope: Scope) -> bool:
    """True if the request carries any `Expect` header (as `expect-close-v1` counts them)."""
    return any(bytes(name).lower() == b"expect" for name, _ in scope.get("headers") or ())


def needed(scope: Scope) -> str | None:
    """The credential a POST to this path needs in its head, or None."""
    if scope.get("method") != "POST":
        return None
    path = str(scope.get("path") or "")
    for pattern, kind in ROUTES:
        if pattern.match(path):
            return kind
    return None


def _first(scope: Scope, name: bytes) -> str | None:
    """The first value of header `name`, as Starlette's `Headers.get` returns it."""
    for raw_name, raw_value in scope.get("headers") or ():
        if bytes(raw_name).lower() == name:
            return bytes(raw_value).decode("latin-1")
    return None


def has_credential(scope: Scope, kind: str) -> bool:
    """True if the head carries something the route would go on to check (right or wrong).
    Mirrors the routes: an operator or submitter token counts if it isn't empty; a worker
    key only as `Bearer <non-blank>`, scheme in any case (`authenticate_worker`)."""
    if kind == WORKER:
        value = _first(scope, b"authorization") or ""
        scheme, _, key = value.partition(" ")
        return scheme.lower() == "bearer" and bool(key.strip())
    return any(_first(scope, name) for name in HEADERS[kind])


def problem(scope: Scope) -> str | None:
    """The missing credential's kind if this request holds its body back (`Expect`) for a
    route that is certain to refuse it, or None."""
    if scope.get("type") != "http" or not expects(scope):
        return None
    kind = needed(scope)
    if kind is None or has_credential(scope, kind):
        return None
    return kind


def main(argv: list[str] | None = None) -> int:
    """Print which routes are checked and for what; a reference, no server needed."""
    args = sys.argv[1:] if argv is None else argv
    if args and args[0] in ("-h", "--help"):
        print("usage: python -m app.expect_auth\n\n"
              "Prints the routes where a request sent with `Expect: 100-continue` and no\n"
              "credential is refused before its body is sent. Needs no server and none of the\n"
              "project's packages.")
        return 0
    if args:
        print(f"unknown argument: {args[0]!r} (try --help)", file=sys.stderr)
        return 2
    print(f"{RULE}: with Expect and none of these headers, refused before the body:")
    for pattern, kind in ROUTES:
        path = pattern.pattern.removesuffix(r"\Z").replace("[^/]+", "{id}")
        names = " or ".join(h.decode() for h in HEADERS[kind])
        print(f"  POST {path:28s} {names}")
    for path in sorted(BODY_CREDENTIAL):
        print(f"  POST {path:28s} (credential in the body; not checked early)")
    return 0


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())
