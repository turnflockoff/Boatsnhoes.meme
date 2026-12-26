"""Hostile-input limits for the coordinator API (`input-limits-v1`, code audit first pass).

Before this, the coordinator trusted the web framework to cope with any request body:
  * there was no size limit, so anyone (no login needed) could send a 1 GB body and the
    coordinator read all of it into memory before the field checks refused it;
  * a body of a few thousand nested brackets (`[[[[...`) made Python's JSON reader run out
    of recursion depth: a 500 error and a stack trace in the log, on any route;
  * a refused body was echoed back inside the 422 error ("input": ...), which could be a
    secret typed into the wrong field or a 4 MB string, and a number like 1e999 (infinity)
    in that echo couldn't be turned into JSON at all, so the 422 itself crashed into a 500.

This module adds three small guards:
  BodyLimit           ASGI middleware: refuses a body over `max_bytes` with 413, both when
                      the Content-Length header says so (nothing is read) and when a body
                      without a length streams past the limit (reading stops there); then
                      refuses JSON nested deeper than MAX_JSON_DEPTH with 400.
                      Since 0.5.253 (`utf8-body-v1`) it first refuses, with 400, a body
                      Python's JSON reader would read as UTF-16 or UTF-32: no client of
                      ours sends one, and in those encodings the bracket count was fooled.
                      Since 0.5.254 (`strict-body-v1`) it also refuses, with 400, a body
                      with a key written twice in one object or a `NaN`/`Infinity`:
                      Python's reader kept the last copy, so the same bytes could mean
                      one job to the coordinator and another to anything reading the first.
                      Since 0.5.255 (`one-value-v1`, app/one_value.py) it first refuses,
                      with 400, a query parameter named twice or a credential or body
                      header (`Authorization`, `X-Operator-Token`, `X-Submitter-Token`,
                      `Content-Type`, `Content-Length`) sent twice: the framework kept the
                      last query copy and the first header copy.
  json_depth          how deeply brackets nest outside strings, without parsing the JSON.
  validation_error    422 handler that sends back only type, location and message for each
                      problem, never the value that was sent. Since 0.5.262
                      (`plain-fields-v1`, app/models.py) an unknown key is named only when
                      it is plain (lowercase ASCII letters, digits, `_`, at most 64), with
                      the field it is closest to as a `hint`; any other key is shown as
                      `(not a plain field name)`, so a stranger's text never comes back.

The middleware sits inside the request logger and rate limiter (see app/main.py), so
refused requests are still logged (path and status only, never the body) and counted.
"""
from __future__ import annotations

import difflib
import re
from typing import Any, Awaitable, Callable

from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from starlette.requests import Request

# bare-python-v1: the bracket counter lives in a standard-library-only module so file
# readers can use it on a plain `python3`; re-exported here for existing callers.
from app import one_value
from app.json_limits import (MAX_JSON_DEPTH, json_depth, parser_encoding,  # noqa: F401
                             strict_problem)

INPUT_LIMITS_VERSION = "input-limits-v1"

DEFAULT_MAX_BODY_BYTES = 256 * 1024
# Bounds for MAX_BODY_BYTES. The largest honest body (a hidden test at every field's
# maximum, every character an escaped emoji) is about 150 KB, so 16 KiB is only for tests.
MIN_BODY_BYTES = 16 * 1024
MAX_BODY_BYTES = 4 * 1024 * 1024
# Biggest timestamp or period bound accepted from a client: 2^53, far past any real date,
# and well inside what SQLite can store (2^63), so a huge number is a 422, not a crash.
MAX_TIMESTAMP = 2 ** 53


Scope = dict[str, Any]
Receive = Callable[[], Awaitable[dict[str, Any]]]
Send = Callable[[dict[str, Any]], Awaitable[None]]


def _refuse(status: int, detail: str) -> JSONResponse:
    return JSONResponse(status_code=status, content={"detail": detail})


class BodyLimit:
    def __init__(self, app: Callable[..., Awaitable[None]], max_bytes: int,
                 max_depth: int = MAX_JSON_DEPTH) -> None:
        self.app = app
        self.max_bytes = max_bytes
        self.max_depth = max_depth

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        ambiguous = one_value.problem(scope)
        if ambiguous is not None:
            # `one-value-v1`: the framework keeps the last copy of a query parameter and the
            # first copy of a header, so a proxy or log reading the other copy saw another
            # rig, token, period or page than the coordinator acted on.
            await _refuse(400, f"ambiguous request: {ambiguous}")(scope, receive, send)
            return
        too_large = _refuse(413, f"request body too large (limit {self.max_bytes} bytes)")
        length = dict(scope.get("headers") or []).get(b"content-length")
        if length is not None:
            if not length.isdigit():
                await _refuse(400, "invalid Content-Length header")(scope, receive, send)
                return
            if int(length) > self.max_bytes:
                await too_large(scope, receive, send)
                return
        body = bytearray()
        while True:
            message = await receive()
            if message["type"] != "http.request":  # client went away
                await self.app(scope, _replay(bytes(body), message, receive), send)
                return
            body += message.get("body", b"")
            if len(body) > self.max_bytes:
                await too_large(scope, receive, send)
                return
            if not message.get("more_body", False):
                break
        encoding = parser_encoding(bytes(body)) if body else "utf-8"
        if encoding not in ("utf-8", "utf-8-sig"):
            # `utf8-body-v1`: every client of ours sends UTF-8. Python's JSON reader would
            # also take UTF-16/32, which hid deep nesting from the guard below and read
            # the same bytes differently from anything treating them as UTF-8.
            await _refuse(400, f"request body must be UTF-8 JSON (this one reads as "
                               f"{encoding})")(scope, receive, send)
            return
        if body and json_depth(bytes(body)) > self.max_depth:
            await _refuse(400, f"request body is nested too deeply "
                               f"(limit {self.max_depth} levels)")(scope, receive, send)
            return
        problem = strict_problem(bytes(body)) if body.strip() else None
        if problem is not None:
            # `strict-body-v1`: Python's reader keeps the last copy of a key written twice
            # (many other readers keep the first), so the coordinator signed a payload that
            # a proxy, log reader or reviewer of the same bytes would read differently.
            await _refuse(400, f"request body is not strict JSON: {problem}")(
                scope, receive, send)
            return
        await self.app(scope, _replay(bytes(body), None, receive), send)


def _replay(body: bytes, pending: dict[str, Any] | None, receive: Receive) -> Receive:
    """A `receive` that hands the already-read body over once, then any message that
    interrupted reading (a disconnect), then whatever the client sends next."""
    queue: list[dict[str, Any]] = [{"type": "http.request", "body": body, "more_body": False}]
    if pending is not None:
        queue.append(pending)

    async def replay() -> dict[str, Any]:
        if queue:
            return queue.pop(0)
        return await receive()
    return replay


# `plain-fields-v1`: a key name the 422 may repeat, and what it says instead of any other.
PLAIN_KEY = re.compile(r"[a-z][a-z0-9_]{0,63}\Z")
NOT_PLAIN_KEY = "(not a plain field name)"
# Error types `plain-fields-v1` added (a key nobody reads, a value of another JSON type).
PLAIN_FIELDS_ERRORS = {"extra_forbidden", "int_type", "bool_type", "string_type", "list_type"}


def _body_fields() -> list[str]:
    """Every field name any request body has, for the "did you mean" hint."""
    from app import models  # here, not at the top: models is only needed on a 422
    names: set[str] = set()
    todo = list(models.PlainBody.__subclasses__())
    while todo:
        cls = todo.pop()
        names.update(cls.model_fields)
        todo.extend(cls.__subclasses__())
    return sorted(names)


def _problem(e: dict[str, Any]) -> dict[str, Any]:
    loc = list(e.get("loc", ()))
    out: dict[str, Any] = {"type": e.get("type"), "loc": loc, "msg": e.get("msg")}
    if e.get("type") in PLAIN_FIELDS_ERRORS:
        from app.models import PLAIN_FIELDS_RULE
        out["rule"] = PLAIN_FIELDS_RULE
    if e.get("type") == "extra_forbidden" and loc and isinstance(loc[-1], str):
        if PLAIN_KEY.match(loc[-1]):
            close = difflib.get_close_matches(loc[-1], _body_fields(), n=1, cutoff=0.75)
            if close:
                out["hint"] = f"did you mean {close[0]}?"
        else:
            loc[-1] = NOT_PLAIN_KEY
    return out


async def validation_error(request: Request, exc: RequestValidationError) -> JSONResponse:
    """422 with what was wrong and where, never what was sent."""
    errors = [_problem(e) for e in exc.errors()]
    return JSONResponse(status_code=422, content={"detail": errors})
