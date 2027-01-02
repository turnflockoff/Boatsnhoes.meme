"""A refusal sent before the body was asked for closes the connection (`expect-close-v1`, 0.5.269).

Code audit, hundred-and-sixty-second pass. The last passes asked where one request ends and
the next begins when a reader in front and the coordinator might disagree. This one asks
about the one header that lets the *client* decide whether a body follows at all:
`Expect: 100-continue` (RFC 9110 10.1.1). A client that sends it sends the head, then waits
for the server to say `100 Continue` before sending the body. If the server answers with a
final status instead, the client may leave the body out and send its next request on the
same connection. RFC 9110 10.1.1 asks a server that answers before reading the body to say
whether it will close the connection or keep reading the body; the coordinator said neither.

curl sends `Expect: 100-continue` by itself for a body over 1024 bytes (curl 7.x, as on
Ubuntu 22.04) or over 1 MB (curl 8), so an honest job submission can carry it, and so can a
proxy passing one on.

Shown on 0.5.268 with raw sockets against the real coordinator (`GuardedH11Protocol`, as
`python -m app.serve` runs it, and uvicorn's httptools reader), one address, no token:

  * the requests the coordinator refuses before anything reads the body (an ambiguous query,
    400; a request from a web page, 403; the same goes for every other early refusal that
    doesn't already close) got their final reply with no `100 Continue` and **no
    `Connection: close`**, and the connection stayed open waiting for the body;
  * the client then did what the RFC allows, left the body out and sent two `GET /health`
    on the same connection: **only one was answered**. The coordinator had read the first
    one as the refused request's body and thrown it away. Behind a proxy that keeps
    connections open and shares them between visitors, the next visitor's request is the
    one that disappears, or is cut in two.
  * Requests whose body was asked for first (a route that reads its body, a 404 or 405,
    since a guard reads every POST body to check its size) got `100 Continue`, so the client
    knew to send the body: no disagreement there.

Now `ExpectClose` (put outside the whole app by `wrap`, just inside `no-store-v1`) watches each
request that carries an `Expect` header: if the reply starts before anything has asked for
the body (so no `100 Continue` went out), the reply says `Connection: close` (replacing any
other Connection header) and uvicorn closes the connection after it, with either reader.
Nothing is left for anyone to read as the next request. A request without `Expect`, or one
whose body was asked for, is untouched: its client sends the body whatever the reply, and
the server already throws a refused body away correctly (`no-get-body-v1`, 0.5.264).

Honest use is unchanged: the worker and the operator tools (httpx) never send `Expect`;
curl with a long body still gets `100 Continue` from every route that reads the body, and
when it is refused it reads `Connection: close` and opens a new connection next time.

Standard library only.
"""
from __future__ import annotations

from collections.abc import Awaitable, Callable, MutableMapping
from typing import Any

RULE = "expect-close-v1"

Scope = MutableMapping[str, Any]
Message = MutableMapping[str, Any]
Receive = Callable[[], Awaitable[Message]]
Send = Callable[[Message], Awaitable[None]]
ASGIApp = Callable[[Scope, Receive, Send], Awaitable[None]]


def expects(scope: Scope) -> bool:
    """True if the request carries any `Expect` header (only `100-continue` is defined; a
    client sending another one may hold its body back too, so every value counts)."""
    return any(bytes(name).lower() == b"expect" for name, _ in scope.get("headers") or ())


def closing(headers: Any) -> list[tuple[bytes, bytes]]:
    """`headers` (an ASGI header list) with every Connection header replaced by one
    `connection: close`."""
    kept = [(bytes(name), bytes(value)) for name, value in (headers or [])
            if bytes(name).lower() != b"connection"]
    return kept + [(b"connection", b"close")]


class ExpectClose:
    """ASGI wrapper: a reply to a request carrying `Expect` that starts before the body was
    asked for (no `100 Continue` sent) says `Connection: close`."""

    def __init__(self, app: ASGIApp) -> None:
        self.app = app
        self.closed = 0  # replies this rule closed, for tests and operator health

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope.get("type") != "http" or not expects(scope):
            await self.app(scope, receive, send)
            return
        asked = False

        async def receive_watched() -> Message:
            # uvicorn sends `100 Continue` the first time the app asks for the body.
            nonlocal asked
            asked = True
            return await receive()

        async def send_watched(message: Message) -> None:
            if message.get("type") == "http.response.start" and not asked:
                message = dict(message)
                message["headers"] = closing(message.get("headers"))
                self.closed += 1
            await send(message)

        await self.app(scope, receive_watched, send_watched)


def wrap(app: Any) -> None:
    """Put ExpectClose outside the whole middleware stack of a Starlette/FastAPI `app`, like
    reply_headers.wrap, so even the framework's own error replies are covered. Call before
    the first request; composes with reply_headers.wrap in either order."""
    build = app.build_middleware_stack

    def build_wrapped() -> ASGIApp:
        wrapper = ExpectClose(build())
        app.state.expect_close = wrapper
        return wrapper

    app.build_middleware_stack = build_wrapped
    app.middleware_stack = None
