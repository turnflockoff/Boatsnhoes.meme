"""Slow clients cut off (`slow-client-v1`, code audit 158th pass).

Shown on 0.5.264 with the Quick start's own command (`uvicorn app.main:app ... --http h11`)
and raw sockets from one address, no token:

  * a connection that sent **nothing** was still open after 30 s: uvicorn arms its
    keep-alive timer (5 s) only after a reply, never when a connection opens;
  * half a request head, then one byte every 5 s: still open (any byte cancels the timer);
  * a whole head saying `Content-Length: 1000`, then one body byte every 5 s: still open,
    and the coordinator sat waiting for the body. Stopping the server (Ctrl-C) then waited
    for that request too, so it never stopped by itself;
  * with the server's open-file limit at 256 (systemd's default for a service is 1024),
    about 300 idle connections from one address and the next honest `GET /health` got
    `Connection reset by peer`. The rate limiter never saw any of it: no request was ever
    finished, so nothing reached the app. Every file the coordinator opens (the ledger,
    its lock, the signing key) shares that limit.

`GuardedH11Protocol` is uvicorn's h11 connection with three limits added, used by
`python -m app.serve` (the Quick start's command since 0.5.265):

  * **one whole request in time:** from the moment a connection opens, or the moment the
    last reply finished, the client has `REQUEST_DEADLINE_SECONDS` (default 30) to send a
    complete request, head and body. Too slow gets `408` (when no reply has started) and
    the connection is closed. The time the coordinator itself spends answering doesn't
    count;
  * **connections per address:** at most `MAX_CONNECTIONS_PER_ADDRESS` (default 32) open at
    once from one address (IPv6 per `IPV6_CLIENT_PREFIX` block, like the rate limiter). An
    address in `TRUSTED_PROXIES` is left out of this count, because every client of a proxy
    arrives from it; the proxy has to keep its own limits;
  * **connections in all:** at most `MAX_CONNECTIONS` (default 512), and never so many that
    fewer than 64 open files are left for the coordinator's own files. One over gets `503`
    and is closed at once.

Nothing here reads a request: refusals happen before any byte of it is looked at, so no
address, path or header reaches the log. Operator health's `slow_clients` shows the limits
and how many connections each one cut. Started with plain `uvicorn ...` instead, none of
this is in place; the coordinator says so at start-up and in operator health.
"""
from __future__ import annotations

import ipaddress
import logging
import os
import resource
from dataclasses import dataclass, replace
from typing import Any

import h11
from uvicorn.protocols.http.h11_impl import H11Protocol

from .client_address import parse_trusted_proxies
from .rate_limit import client_key

RULE = "slow-client-v1"
# Open files kept back for the coordinator itself: the ledger and its journal, the locks,
# the signing key, log files, the listening socket, a backup being made.
FILE_RESERVE = 64

log = logging.getLogger("bnh.slow_client")

_REFUSED = (b"HTTP/1.1 503 Service Unavailable\r\nContent-Length: 0\r\nConnection: close\r\n"
            b"Cache-Control: no-store\r\nRetry-After: 5\r\n\r\n")
_TOO_SLOW = (b"HTTP/1.1 408 Request Timeout\r\nContent-Length: 0\r\nConnection: close\r\n"
             b"Cache-Control: no-store\r\n\r\n")
# h11 states in which the client has nothing more to send for this request.
_CLIENT_FINISHED = (h11.DONE, h11.MUST_CLOSE, h11.CLOSED, h11.ERROR)


@dataclass(frozen=True)
class Limits:
    request_seconds: float = 30.0
    max_connections: int = 512
    max_per_address: int = 32
    ipv6_prefix: int = 64
    exempt: tuple[str, ...] = ()  # networks (TRUSTED_PROXIES) left out of the per-address count


_state: dict[str, Any] = {"limits": None}
_counts: dict[str, int] = {"too_slow": 0, "too_many_from_one_address": 0,
                           "too_many_in_all": 0}


def install(limits: Limits) -> None:
    """Switch the guard on for connections made from now on (`python -m app.serve`)."""
    _state["limits"] = limits
    for name in _counts:
        _counts[name] = 0


def uninstall() -> None:
    _state["limits"] = None


def active() -> Limits | None:
    return _state["limits"]


def limits_from_env() -> Limits:
    """The limits from the environment and `.env` (read when `app.config` is imported)."""
    from . import config

    proxies = parse_trusted_proxies(os.getenv("TRUSTED_PROXIES"))
    return Limits(
        request_seconds=float(config._int_env("REQUEST_DEADLINE_SECONDS", 30, 2, 3600)),
        max_connections=config._int_env("MAX_CONNECTIONS", 512, 16, 1_000_000),
        max_per_address=config._int_env("MAX_CONNECTIONS_PER_ADDRESS", 32, 1, 1_000_000),
        ipv6_prefix=config._int_env("IPV6_CLIENT_PREFIX", 64, 32, 128),
        exempt=tuple(str(n) for n in proxies),
    )


def fit_open_files(limits: Limits) -> tuple[Limits, str | None]:
    """Make room for `max_connections` plus FILE_RESERVE open files: raise this process's
    soft limit up to its hard limit if needed, and lower `max_connections` when even that
    isn't enough. Returns the limits to use and a note when the cap was lowered."""
    soft, hard = resource.getrlimit(resource.RLIMIT_NOFILE)
    want = limits.max_connections + FILE_RESERVE
    if soft != resource.RLIM_INFINITY and soft < want:
        target = want if hard == resource.RLIM_INFINITY else min(want, hard)
        try:
            resource.setrlimit(resource.RLIMIT_NOFILE, (target, hard))
            soft = target
        except (ValueError, OSError):
            pass
    if soft == resource.RLIM_INFINITY or soft >= want:
        return limits, None
    room = max(0, soft - FILE_RESERVE)
    note = (f"MAX_CONNECTIONS lowered from {limits.max_connections} to {room}: this process "
            f"may open only {soft} files and {FILE_RESERVE} are kept for the coordinator's "
            f"own (raise the limit with `ulimit -n` or systemd's LimitNOFILE)")
    return replace(limits, max_connections=room), note


def _exempt(host: str, networks: tuple[str, ...]) -> bool:
    if not networks:
        return False
    try:
        addr = ipaddress.ip_address(host)
    except ValueError:
        return False
    if isinstance(addr, ipaddress.IPv6Address) and addr.ipv4_mapped is not None:
        addr = addr.ipv4_mapped
    return any(addr in ipaddress.ip_network(net, strict=False) for net in networks)


START_NOTE = ("started with uvicorn's own command, so slow clients aren't cut off: a "
              "connection that sends nothing, or one byte at a time, stays open for ever, and "
              "enough of them lock everyone out (slow-client-v1). Start the coordinator with "
              "`python -m app.serve --host 127.0.0.1 --port 8000`, as the quick start does.")


def start_note(argv: list[str]) -> str | None:
    """A start-up warning (and operator health warning) when uvicorn's own command started
    the coordinator, so the guard is off. Anything else (tests, `python -m app.serve`, a
    program that runs uvicorn itself) gets none."""
    if active() is not None or not argv:
        return None
    first = argv[0].replace("\\", "/")
    if os.path.basename(first) in ("uvicorn", "uvicorn.exe") or first.endswith(
            "uvicorn/__main__.py"):
        return START_NOTE
    return None


def snapshot() -> dict[str, Any]:
    """Operator health's `slow_clients`."""
    limits = active()
    if limits is None:
        return {"rule": RULE, "on": False,
                "warning": ("slow clients aren't cut off: the coordinator was not started "
                            "with `python -m app.serve`, so a connection that sends nothing, "
                            "or one byte at a time, stays open for ever and enough of them "
                            "lock everyone out")}
    return {"rule": RULE, "on": True,
            "request_deadline_seconds": limits.request_seconds,
            "max_connections": limits.max_connections,
            "max_connections_per_address": limits.max_per_address,
            "proxies_left_out_of_per_address_count": len(limits.exempt),
            "cut": dict(_counts)}


def _cut(kind: str, msg: str) -> None:
    _counts[kind] += 1
    log.warning(msg, extra={"rule": RULE, "reason": kind, "count": _counts[kind]})


class GuardedH11Protocol(H11Protocol):
    """uvicorn's h11 connection, with the limits above."""

    def __init__(self, *args: Any, **kwargs: Any) -> None:
        super().__init__(*args, **kwargs)
        self._deadline: Any = None
        self._address_key: str | None = None

    # -- connection opens -----------------------------------------------------------------
    def connection_made(self, transport: Any) -> None:  # type: ignore[override]
        super().connection_made(transport)
        limits = active() or Limits()
        if len(self.connections) > limits.max_connections:
            self._refuse("too_many_in_all", "connection refused: too many open connections")
            return
        if self.client is not None and not _exempt(self.client[0], limits.exempt):
            self._address_key = client_key(self.client[0], limits.ipv6_prefix)
            same = sum(1 for other in self.connections
                       if getattr(other, "_address_key", None) == self._address_key)
            if same > limits.max_per_address:
                self._refuse("too_many_from_one_address",
                             "connection refused: too many open connections from one address")
                return
        self._arm(limits)

    def _refuse(self, kind: str, msg: str) -> None:
        _cut(kind, msg)
        self.transport.write(_REFUSED)
        self.transport.close()

    # -- the request deadline -------------------------------------------------------------
    def _arm(self, limits: Limits | None = None) -> None:
        self._disarm()
        seconds = (limits or active() or Limits()).request_seconds
        self._deadline = self.loop.call_later(seconds, self._too_slow)

    def _disarm(self) -> None:
        if self._deadline is not None:
            self._deadline.cancel()
            self._deadline = None

    def _client_finished(self) -> bool:
        return self.conn.their_state in _CLIENT_FINISHED

    def data_received(self, data: bytes) -> None:
        super().data_received(data)
        if self._client_finished():
            self._disarm()

    def on_response_complete(self) -> None:
        super().on_response_complete()
        if self.transport.is_closing():
            self._disarm()
        elif not self._client_finished():
            # The next request's clock starts now (a pipelined one may already be in).
            self._arm()

    def _too_slow(self) -> None:
        self._deadline = None
        if self.transport.is_closing() or self._client_finished():
            return
        _cut("too_slow", "connection closed: a whole request didn't arrive in time")
        if (self.cycle is None or self.cycle.response_complete
                or not self.cycle.response_started):
            # No reply is on its way (none yet, or only the last request's, finished).
            self.transport.write(_TOO_SLOW)
        self.transport.close()

    def connection_lost(self, exc: Exception | None) -> None:
        self._disarm()
        super().connection_lost(exc)
