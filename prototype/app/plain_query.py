"""A query string written one plain way (`plain-query-v1`, 0.5.261).

Code audit, hundred-and-fifty-fourth pass. The last eight passes asked "do two readers of
the same request see the same request?" of the body, headers named twice, where the body
ends, the path, what comes after the body, the rest of the head and `Content-Type`. This one
asks it of the query string, the part after `?` that carries `sign`, `until`, `limit`,
`worker_id` and `pins`.

Shown on 0.5.260 (FastAPI 0.163.1, Pydantic 2.14.3) with the operator token, each of these
got 200 and did what the plain spelling does:

  * `GET /v1/rewards/report?until=10&sign=1` SIGNED the report, and so did `sign=on`,
    `sign=yes`, `sign=YES`, `sign=y`, `sign=t`, `sign=True` and `sign=TRUE`. Pydantic reads
    all of them as true. A rule in front written as "never pass `sign=true` from outside"
    (or a log search for signed reports) misses every one;
  * `?until=10&si%67n=true` and `?sign=%74rue` signed it too: the framework decodes `%`
    escapes in names and values (`%67` is `g`, `%74` is `t`), a reader matching the raw
    text sees a parameter called `si%67n`;
  * `until=1_0`, `until=+10`, `until=010`, `until=10.0`, `until=%2010` (a leading space)
    and `until=10%20` all signed a period ending at 10. A reader in front that parses the
    number its own way sees 1, a parse error, 8 (octal) or nothing; the signed period isn't
    the one it logged;
  * `/v1/ledger?limit=5.0` and `limit=%35` and `?order=newes%74`, and
    `/v1/operator/review?needs_person_only=on`, the same kind of thing.

`problem(scope)` names what is wrong with the query, or returns None. app/main.py checks it
right after `plain-path-v1`, before any token check: 400 for a shape or character that could be
read two ways, 422 for a number or switch not written the one plain way (the code FastAPI gave
`limit=lots` before). The reason never repeats a value. Every query our own clients send (the worker,
the rehearsal, the operator tools, every documented command) is already plain:

  * pieces split by `&` only, none empty, each exactly `name=value`;
  * names of lowercase letters and `_` only (no `%`, no `+`);
  * values of letters, digits and `-._~:,` only, where `,` and `:` may also come as `%2C`
    and `%3A` (any case), because httpx escapes them in `pins` and `after`. No other `%`
    escape, no `+` (a space to the framework, a plus to others), no `;` (a separator to
    some readers, not to Python's), nothing outside ASCII;
  * the numbers `since`, `until` and `limit` in plain decimal (`0`, or no leading zero);
  * the switches `sign` and `needs_person_only` exactly `true` or `false`.

A name the coordinator doesn't read is still held to the character rules but otherwise left
alone: it changes nothing here. A name written twice is left to `one-value-v1`, which says
so more clearly. The test `test_every_typed_query_parameter_is_listed` reads the routes, so
a new number or switch can't be added without being listed here.

Standard library only, like app/plain_path.py.
"""
from __future__ import annotations

import re
from typing import Any

RULE = "plain-query-v1"

# Query names the coordinator reads as a number or a switch. Anything else it reads as text.
INT_NAMES = frozenset({"since", "until", "limit"})
BOOL_NAMES = frozenset({"sign", "needs_person_only"})

_NAME = re.compile(rb"[a-z_]{1,40}")
# Plain characters, and the two escapes httpx writes for `,` and `:`.
_VALUE = re.compile(rb"(?:[A-Za-z0-9\-._~:,]|%2[Cc]|%3[Aa])*")
_INT = re.compile(rb"0|[1-9][0-9]{0,18}")
_BOOL = frozenset({b"true", b"false"})

AMBIGUOUS = 400  # the query's shape or characters could be read two ways
INVALID = 422    # a number or a switch not written the one plain way


def problem(scope: dict[str, Any]) -> tuple[int, str] | None:
    """Why this request's query string could be read two ways, as (status, plain words), or
    None. The words never repeat a value from the query (`ledger-pages-v1` never echoed a
    bad parameter either) and name a parameter only when its name is itself plain."""
    raw = bytes(scope.get("query_string") or b"")
    if raw == b"":
        return None
    for piece in raw.split(b"&"):
        if piece == b"":
            return (AMBIGUOUS, "the query has an empty part ('&&', or '&' at the start or "
                               "end); send name=value pairs joined by single '&'s")
        if piece.count(b"=") != 1:
            return (AMBIGUOUS, "a query part is not one name=value pair; send name=value "
                               "pairs joined by '&'")
        name, value = piece.split(b"=")
        if not _NAME.fullmatch(name):
            return (AMBIGUOUS, "a query name isn't written plainly; names here are lowercase "
                               "letters and '_' only, never %-escaped")
        label = name.decode("ascii")
        if not _VALUE.fullmatch(value):
            return (AMBIGUOUS, f"the value of {label!r} isn't written plainly; use letters, "
                               f"digits and -._~:, only, no '+', ';' or %-escape")
        if label in INT_NAMES and not _INT.fullmatch(value):
            return (INVALID, f"{label!r} must be a plain whole number: digits only, no "
                             f"leading zero, sign, space, '_' or decimal point")
        if label in BOOL_NAMES and value not in _BOOL:
            return (INVALID, f"{label!r} must be exactly 'true' or 'false'")
    return None
