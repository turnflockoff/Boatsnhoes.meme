"""No software name in replies (`no-banner-v1`, 0.5.274).

Code audit, hundred-and-sixty-seventh pass. The last passes asked what the coordinator reads;
this one asks what every reply *says about the coordinator itself* that nobody asked for.

Shown on 0.5.273 with the real `python -m app.serve` and `curl -I`, no token: every reply,
`/health`, a 404 for an unknown path, a 422, a 403 "token required", and uvicorn's own 400
for a request line it can't read, carried

    server: uvicorn

uvicorn adds that line to every reply by default (`server_header=True`), after the app has
built it, so the reply wrapper in app/reply_headers.py could never see or remove it. It tells
any stranger which web server runs the coordinator, which is the first thing an automated
scanner looks for to pick the attacks known to work against that software and its versions.
The coordinator needs no one to know it; the worker, the operator tools and the site never
read it (RFC 9110 10.2.4 makes the header optional and says to leave out detail that helps
attackers).

Now `python -m app.serve` starts uvicorn with `UVICORN_OPTIONS` (`server_header=False`), so
no reply, from a route, a guard, the framework or uvicorn itself, names the software.
`Date` stays: RFC 9110 6.6.1 says a server with a clock must send it, and it gives nothing
away. Nothing else about a reply changes.

Honest limits: started with uvicorn's own command instead, replies still say
`server: uvicorn` unless `--no-server-header` is added (that command's start-up warning
already says it lacks `python -m app.serve`'s limits). Hiding the name is a small extra, not
a defence on its own: the software can still be guessed from how it answers, so keeping the
locked package versions up to date (the weekly vulnerability check) is what matters. A proxy
in front may add its own `Server` line; that is outside what the coordinator can see.

Standard library only.
"""
from __future__ import annotations

from collections.abc import Iterable
from typing import Any

RULE = "no-banner-v1"

# Passed to uvicorn.run by app/serve.py.
UVICORN_OPTIONS: dict[str, Any] = {"server_header": False}


def banners(headers: Iterable[tuple[Any, Any]]) -> list[str]:
    """The `Server` header values in a reply's header list (names any case, str or bytes)."""
    found = []
    for name, value in headers:
        raw_name = name.encode("latin-1") if isinstance(name, str) else bytes(name)
        if raw_name.strip().lower() == b"server":
            found.append(value if isinstance(value, str) else bytes(value).decode("latin-1"))
    return found
