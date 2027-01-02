"""No protocol switching: every connection stays an HTTP/1 connection (`no-upgrade-v1`, 0.5.267).

Code audit, hundred-and-sixtieth pass. 0.5.265 and 0.5.266 put limits on every connection
`python -m app.serve` accepts (`GuardedH11Protocol` in app/slow_client.py). This pass asks
whether a client can take its connection *out* of that class. HTTP/1.1 lets a request ask
to switch protocols (`Connection: Upgrade` plus `Upgrade: websocket` or `h2c`, RFC 9110
7.8). The coordinator has no WebSocket route and speaks only HTTP/1, but uvicorn[standard]
installs the `websockets` library and uvicorn's default (`ws="auto"`) uses it.

Shown on 0.5.266 with the real `python -m app.serve` (request deadline 3 s, at most 4
connections per address) and raw sockets from one address, no token:

  * a WebSocket upgrade request is handed to uvicorn's WebSocket class before any of the
    coordinator's code runs: none of the request checks, the browser guard or the rate
    limiter ever saw it, and its 403 reply had no `Cache-Control: no-store`;
  * uvicorn's WebSocket class logs a line for each one with the **client's address and
    port** and the **whole path and query** as sent, at info level, with the access log
    off. 200 attempts with an 8 KB query wrote **1.6 MB** to the log in a few seconds
    (the rate limiter never counted them); the coordinator's own log lines carry the path
    only and never an address;
  * upgraded connections drop out of the per-address count: **20** held open from one
    address with the cap at 4, and a 21st ordinary request from it still got 200. They
    were only closed by the request deadline's leftover timer, which then wrote a 408 into
    what had become a WebSocket connection;
  * `Upgrade: h2c` (no such class) was passed to the app as a normal request, after uvicorn
    logged `Unsupported upgrade request.` for each one, before the rate limiter.

Now:

  * `python -m app.serve` starts uvicorn with `ws="none"` and `GuardedH11Protocol` never
    switches protocols (and logs nothing about the request), so every request on every
    connection reaches the coordinator's own checks, under the connection limits;
  * `problem(scope)` (checked by app/main.py right after `plain-head-v1`, before the body,
    path and query checks, the browser guard, the rate limiter, any route or token check)
    refuses any request that carries an `Upgrade` header or names `upgrade` in a
    `Connection` header: **400** with `Connection: close`. A reader in front that thinks
    the connection switched would otherwise pass on what follows unread, while the
    coordinator reads it as HTTP.

Honest use is unchanged: the worker, the operator tools, the test client and every command
in the docs send plain HTTP/1.1 and never ask to switch. Started with uvicorn's own command
instead (no `ws="none"`), WebSocket requests still go to uvicorn's WebSocket class and are
rejected there (403, logged with the address), as the start-up warning for that command
says about its other missing limits.

Standard library only, like app/plain_head.py.
"""
from __future__ import annotations

from typing import Any

RULE = "no-upgrade-v1"


def problem(scope: dict[str, Any]) -> str | None:
    """Why this request asks to leave HTTP/1, or None."""
    for raw_name, raw_value in scope.get("headers") or ():
        name = bytes(raw_name).lower()
        if name == b"upgrade":
            return ("this coordinator speaks only HTTP/1.1 and never switches protocols; "
                    "send the request without an Upgrade header")
        if name == b"connection":
            tokens = {t.strip(b" \t").lower() for t in bytes(raw_value).split(b",")}
            if b"upgrade" in tokens:
                return ("this coordinator speaks only HTTP/1.1 and never switches protocols; "
                        "send the request without 'upgrade' in its Connection header")
    return None
