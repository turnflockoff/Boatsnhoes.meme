"""Every page you can GET you can also HEAD (`head-v1`, code audit hundred-and-sixty-sixth
pass, 0.5.273).

A `HEAD` request asks for a page's head only: the status and headers a `GET` would get,
with no body. RFC 9110 9.1 says a general-purpose server MUST support `GET` and `HEAD`, and
9.3.2 that the head must be the one `GET` would send. It's how `curl -I`, link checkers and
many uptime monitors look at a page without downloading it.

Shown on 0.5.272 with raw sockets and real curl against the real coordinator, with all three
of uvicorn's readers (`GuardedH11Protocol` as `python -m app.serve` runs it, plain h11,
httptools): every one of the ten `GET` routes, `/health` included, answered `HEAD` with
**405 Method Not Allowed** and `Allow: GET`. `curl -I http://127.0.0.1:8000/health` said
405, so a monitor that checks with `HEAD` reports a healthy coordinator as broken. FastAPI's
routes (unlike plain Starlette ones) don't add `HEAD` by themselves.

`add_head(app)` adds `HEAD` to every route that answers `GET`, and only those: a `HEAD` runs
the same code as the `GET` (same guards, rate limit, token check and failed-login count, the
same status and headers) and uvicorn sends the head without the body, under all three
readers. `POST` routes (claiming a job, answering one, queuing, pausing) never answer `HEAD`:
those change things, and `HEAD` must not. `app/no_framework_pages.py` lists the `HEAD` routes
beside the `GET` ones, so a `HEAD` on any other route stops the app from starting.

Standard library only (works on any object with `routes` carrying `methods` sets).
"""
from __future__ import annotations

from typing import Any

RULE = "head-v1"


def add_head(app: Any) -> list[str]:
    """Let every route of `app` that answers GET answer HEAD too. Returns the paths changed
    (empty when every GET route already had HEAD). Routes without GET are left alone."""
    changed: list[str] = []
    for route in getattr(app, "routes", []):
        methods = getattr(route, "methods", None)
        if not methods or "GET" not in methods or "HEAD" in methods:
            continue
        methods.add("HEAD")
        changed.append(getattr(route, "path", repr(route)))
    return changed
