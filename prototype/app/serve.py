"""Start the coordinator with slow clients cut off (`slow-client-v1`).

    python -m app.serve --host 127.0.0.1 --port 8000

The same as the Quick start's old command,

    uvicorn app.main:app --host 127.0.0.1 --port 8000 --no-access-log --no-proxy-headers --http h11

(h11 request reader, no access log, uvicorn's own proxy headers off), plus the limits in
`app/slow_client.py`: a whole request within `REQUEST_DEADLINE_SECONDS`, at most
`MAX_CONNECTIONS_PER_ADDRESS` open from one address and `MAX_CONNECTIONS` in all. uvicorn's
own command can't take a connection class, so it can't add them; that command still works,
with a start-up warning that they are off.

Since 0.5.266 (`slow-reader-v1`) a client also has `REPLY_DEADLINE_SECONDS` to take its
replies once they back up past 64 KiB, or the connection is dropped.

Since 0.5.267 (`no-upgrade-v1`) no connection switches protocols: uvicorn runs with
`ws="none"` and the guarded connection never upgrades, so a WebSocket or h2c request stays
an HTTP request, under the limits above, and the coordinator refuses it with a 400.

Since 0.5.274 (`no-banner-v1`) no reply names the software: uvicorn runs with
`server_header=False`, so the `server: uvicorn` line it adds to every reply is gone.

Stopping (Ctrl-C) waits at most the longer of `REQUEST_DEADLINE_SECONDS` and
`REPLY_DEADLINE_SECONDS` for requests still running.
"""
from __future__ import annotations

import argparse
import logging
import sys

log = logging.getLogger("bnh.serve")


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="python -m app.serve",
        description=("Start the coordinator (uvicorn, h11 reader, no access log, no proxy "
                     "headers) with slow clients cut off (slow-client-v1). Limits come from "
                     "REQUEST_DEADLINE_SECONDS, REPLY_DEADLINE_SECONDS, "
                     "MAX_CONNECTIONS_PER_ADDRESS and MAX_CONNECTIONS in .env."))
    parser.add_argument("--host", default="127.0.0.1",
                        help="address to listen on (default 127.0.0.1: this machine only)")
    parser.add_argument("--port", type=int, default=8000, help="port (default 8000)")
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    if not 1 <= args.port <= 65535:
        print("--port must be between 1 and 65535", file=sys.stderr)
        return 2
    import uvicorn

    from . import no_banner, slow_client

    try:
        limits = slow_client.limits_from_env()
    except ValueError as exc:
        print(f"coordinator not started: {exc} ({slow_client.RULE})", file=sys.stderr)
        return 2
    limits, note = slow_client.fit_open_files(limits)
    if limits.max_connections < 16:
        print(f"coordinator not started: {note} ({slow_client.RULE})", file=sys.stderr)
        return 2
    if note is not None:
        print(f"WARNING: {note} ({slow_client.RULE})", file=sys.stderr)
    slow_client.install(limits)
    uvicorn.run("app.main:app", host=args.host, port=args.port,
                http=slow_client.GuardedH11Protocol, ws="none", access_log=False,
                proxy_headers=False, lifespan="on", timeout_graceful_shutdown=int(max(limits.request_seconds,
                                                      limits.reply_seconds)),
                **no_banner.UVICORN_OPTIONS)
    return 0


if __name__ == "__main__":
    sys.exit(main())
