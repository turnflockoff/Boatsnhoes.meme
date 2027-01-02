"""Every coordinator reply says "don't keep a copy" (`no-store-v1`, code audit
hundred-and-fifty-sixth pass).

Found on 0.5.262 with a real nginx caching proxy in front of the real uvicorn coordinator
(both of uvicorn's HTTP parsers), set up with the common `proxy_cache_valid 200 1m;` line:
the operator's `GET /v1/operator/health` and the operator's live `GET /v1/ledger` were stored
under their address alone, and the next request for the same address *with no token at all*
got the operator's reply back from the cache (`X-Cache: HIT`, same bytes), while the
coordinator itself answers that stranger 403 (health) or with the delayed public view
(ledger). The operator's token travels in `X-Operator-Token`, a header no cache knows is a
password, and the coordinator's replies said nothing about caching, so a cache was free to
keep them. The same goes for every other operator view (the review queue shows held answers
side by side), a rig's own replies and the one-time replies (`worker_key`, enrollment codes).

Now every reply, whatever made it (a route, a refusal by one of the guards, a 404 for an
unknown path, a 422, a 429, a 503 while paused, even the framework's own 500), carries:

  Cache-Control: no-store        no cache, shared or private, may keep any of it
  X-Content-Type-Options: nosniff  a browser never guesses the JSON is a page

The wrapper sits outside everything else in the app (`wrap`), so no reply can leave without
these two headers, and a header of the same name set anywhere inside is replaced, never
doubled (two `Cache-Control` lines are read differently by different caches). Nothing else
about a reply changes; the worker, the operator tools and the site never needed a cached reply.

Honest limit: a cache told to ignore what the server says (nginx `proxy_ignore_headers
Cache-Control`, a CDN rule that caches everything for a fixed time) still can; don't set one
up in front of the coordinator.

Standard library only.
"""
from __future__ import annotations

from collections.abc import Awaitable, Callable, MutableMapping
from typing import Any

from . import no_framework_pages

RULE = "no-store-v1"

# (name, value) as sent; names lower-case, as ASGI carries them.
# Since 0.5.268 (`no-framework-pages-v1`) also a Content-Security-Policy that lets a browser
# load, run, frame or send nothing from a reply, and `Referrer-Policy: no-referrer`.
HEADERS: tuple[tuple[bytes, bytes], ...] = (
    (b"cache-control", b"no-store"),
    (b"x-content-type-options", b"nosniff"),
    *no_framework_pages.HEADERS,
)
_NAMES = frozenset(name for name, _ in HEADERS)

Scope = MutableMapping[str, Any]
Message = MutableMapping[str, Any]
Receive = Callable[[], Awaitable[Message]]
Send = Callable[[Message], Awaitable[None]]
ASGIApp = Callable[[Scope, Receive, Send], Awaitable[None]]


def with_headers(headers: Any) -> list[tuple[bytes, bytes]]:
    """`headers` (an ASGI header list) without any header of ours, then ours, once each."""
    kept = [(bytes(name), bytes(value)) for name, value in (headers or [])
            if bytes(name).lower() not in _NAMES]
    return kept + list(HEADERS)


class NoStore:
    """ASGI wrapper: adds HEADERS to the start of every HTTP reply (and to nothing else)."""

    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope.get("type") != "http":
            await self.app(scope, receive, send)
            return

        async def send_with_headers(message: Message) -> None:
            if message.get("type") == "http.response.start":
                message = dict(message)
                message["headers"] = with_headers(message.get("headers"))
            await send(message)

        await self.app(scope, receive, send_with_headers)


def wrap(app: Any) -> None:
    """Put NoStore outside the whole middleware stack of a Starlette/FastAPI `app`, including
    the framework's own error handler, so even its 500 replies carry the headers. Starlette
    builds the stack on the first request by calling `build_middleware_stack`; this wraps
    whatever that builds. Call before the first request."""
    build = app.build_middleware_stack

    def build_wrapped() -> ASGIApp:
        return NoStore(build())

    app.build_middleware_stack = build_wrapped
    app.middleware_stack = None
