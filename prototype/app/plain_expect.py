"""One expectation the coordinator knows, sent one plain way (`plain-expect-v1`, 0.5.279).

Code audit, hundred-and-seventy-second pass. `expect-close-v1` (0.5.269) and `expect-auth-v1`
(0.5.272) looked at what the coordinator does with `Expect: 100-continue`, the one
expectation HTTP/1.1 defines (RFC 9110 10.1.1): the client sends the head, waits for
`100 Continue`, then sends the body. Both passes took for granted that the header says
`100-continue`. Nothing checked what else it could say.

Shown on 0.5.278 with raw sockets against the real coordinator (`python -m app.serve`, whose
connection is uvicorn's h11 reader, and uvicorn's httptools reader), `POST /v1/jobs` with a
valid submitter token and a plain JSON body held back until the server answered or 0.6 s
had passed:

  * an expectation nobody knows (`Expect: foo`, an empty value, `100-continue;x=1`) **queued
    a job** with both readers: the coordinator ignored the header. RFC 9110 10.1.1 lets a
    server answer an expectation it can't meet with 417 Expectation Failed, and Apache httpd
    does exactly that, so behind such a proxy the same request is refused while straight
    to the coordinator it is taken: two readers, two answers;
  * a list (`100-continue, foo` and `foo, 100-continue`) got `100 Continue` from h11 and
    **nothing** from httptools, which only knows a header whose whole value is
    `100-continue`; both then queued the job. Whether the client was told to send its body
    depended on which reader was running, and the unknown `foo` was ignored by both;
  * two `Expect` headers (`foo` then `100-continue`) got `100 Continue` from both readers,
    though a reader in front that keeps only the first saw nothing but `foo`.

`problem(scope)` returns a reason unless the request carries no `Expect` header, or exactly
one whose value is `100-continue` (letters in any case, spaces and tabs around it ignored, as
RFC 9110 5.5 asks). app/main.py checks it right after `whole-body-v1` and answers
**417 Expectation Failed** with `Connection: close`, before the browser guard, rate limiter,
any route, token check or ledger write. The body is never read and no `100 Continue` goes
out, so nothing the client sends next can be read as a second request. It never counts as a
failed login.

Left alone on purpose: `Expect: 100-continue` on a request with no body (a GET, or a POST
with `Content-Length: 0`) is still taken. RFC 9110 says a client must not send it there, but
nothing waits for a body that isn't coming, so both readers answer it the same way. `Expect`
on a reply is not a thing; this is about requests only.

Honest use is unchanged: httpx and requests (the worker, the operator tools, `submit`,
`challenge_pool`, the rehearsal) never send `Expect`; curl sends exactly
`Expect: 100-continue` by itself for a big body, and that is still taken. Standard library
only, like app/whole_body.py.
"""
from __future__ import annotations

import sys
from typing import Any

RULE = "plain-expect-v1"

# The only expectation HTTP/1.1 defines (RFC 9110 10.1.1), compared in lower case.
KNOWN = b"100-continue"

UNKNOWN = ("the only expectation met here is 'Expect: 100-continue', written on its own; "
           "send that or no Expect header at all (RFC 9110 10.1.1)")

REPEATED = ("send at most one Expect header; readers disagree on which of two they act on "
            "(RFC 9110 10.1.1)")

# Optional whitespace around a field value (RFC 9110 5.6.3): spaces and tabs.
_OWS = b" \t"


def problem(scope: dict[str, Any]) -> str | None:
    """Why some reader may act on this request's `Expect` differently from us, or None."""
    values = [bytes(value) for name, value in scope.get("headers") or ()
              if bytes(name).lower() == b"expect"]
    if not values:
        return None
    if len(values) > 1:
        return REPEATED
    if values[0].strip(_OWS).lower() != KNOWN:
        return UNKNOWN
    return None


def main(argv: list[str] | None = None) -> int:
    """Print the rule; a reference for the operator, no server needed."""
    args = sys.argv[1:] if argv is None else argv
    if args and args[0] in ("-h", "--help"):
        print("usage: python -m app.plain_expect\n\n"
              "Prints the one Expect header the coordinator takes; any other value, a list or\n"
              "the header sent twice gets 417. Needs no server and none of the project's packages.")
        return 0
    if args:
        print(f"unknown argument: {args[0]!r} (try --help)", file=sys.stderr)
        return 2
    print(f"{RULE}: a request may carry no Expect header, or exactly one saying "
          f"'{KNOWN.decode()}' (any letter case).")
    print("  anything else (another value, an empty one, a list, parameters, the header twice)")
    print("  gets 417 Expectation Failed with the connection closed and the body unread.")
    return 0


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())
