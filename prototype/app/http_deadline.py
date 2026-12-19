"""A real whole-reply deadline for httpx requests (`reply-deadline-v1`, code audit
hundred-and-twenty-fifth pass).

httpx's `timeout` limits each single network read, not the reply. The worker
(`worker_guard.request_json`) and the operator tools (`OperatorClient`) promised a reply
"within RESPONSE_DEADLINE_SECONDS in total", but they checked the clock only after each
piece of the *body* arrived. Waiting for the *headers* had no deadline at all. Shown on
0.5.220 with a real local server: headers sent one byte every 0.2 s held `request_json(...,
deadline=1.0)` for 8 s, until the test server gave up. With the worker's real settings (10 s
per read, 60 s deadline) a coordinator, or anything in the middle of the connection, sending
one header byte every 9 s could hold a worker for about 40 hours (h11 accepts 16 KiB of
unfinished headers), and the worker would neither take jobs nor say why. The model download
(`model_registry download`, 60 s per read, 3600 s deadline) had the same gap, plus a second:
it only looked at the clock after each whole 1 MiB block, so a body dripping one byte every
59 s also slipped past its deadline.

The same mistake was fixed for urllib in `site_check` (`fetch-deadline-v1`, 0.5.218) and for
the PyPI lookups (`pypi-fetch-v1`, 0.5.220). Those use urllib, where a timer can shut the one
socket. httpx keeps a pool of connections, so the deadline is enforced lower down instead:

  guard(client)     wraps the network layer of every transport the client has (its default
                    one and any proxy one from the environment), so each connect, TLS
                    handshake, read and write waits at most the time left before the
                    deadline. Pooled (kept-alive) connections are covered too, because the
                    wrapper is on the stream itself, not on one request's socket.
  within(seconds)   sets that deadline for the requests made inside it (this thread only).
                    Past the deadline the network step waiting raises httpx's own
                    ReadTimeout / ConnectTimeout / WriteTimeout, which callers already
                    handle; `expired()` tells them it was the deadline, so they can say so.

Outside `within`, nothing changes. Transports with no network (tests' in-process ones) are
left alone. If an httpx/httpcore release no longer looks the way this module expects,
`guard` refuses (DeadlineUnavailable) instead of quietly running without the deadline.
Not covered: the DNS lookup before connecting, which follows the system's own limits (as in
site_check).
"""
from __future__ import annotations

import threading
import time
from collections.abc import Iterable, Iterator
from contextlib import contextmanager
from typing import Any

import httpcore
import httpx

HTTP_DEADLINE_VERSION = "reply-deadline-v1"

# Never hand a socket a zero or negative timeout: Python takes 0 to mean "don't wait at all"
# (a non-blocking socket), which raises a confusing error instead of a timeout.
_MIN_WAIT = 0.001
_EXPIRED_MARGIN = 0.05

_state = threading.local()


class DeadlineUnavailable(RuntimeError):
    """The installed httpx/httpcore can't be wrapped; refusing beats running unguarded."""


def _deadline() -> float | None:
    return getattr(_state, "deadline", None)


def _seconds() -> float:
    return getattr(_state, "seconds", None) or 0.0


@contextmanager
def within(seconds: float) -> Iterator[None]:
    """Requests in this block (this thread) must finish within `seconds` from now. Nested
    blocks keep the earlier of the two deadlines."""
    if not seconds > 0:
        raise ValueError("the deadline must be more than 0 seconds")
    before = (_deadline(), getattr(_state, "seconds", None))
    mine = time.monotonic() + float(seconds)
    if before[0] is None or mine < before[0]:
        _state.deadline, _state.seconds = mine, float(seconds)
    try:
        yield
    finally:
        _state.deadline, _state.seconds = before


def expired() -> bool:
    """True when a deadline is set and has (all but) passed: a timeout error raised now was
    this deadline's doing, not httpx's own per-read timeout. The socket wakes at the deadline
    give or take scheduling, hence the small margin."""
    deadline = _deadline()
    return deadline is not None and deadline - time.monotonic() <= _EXPIRED_MARGIN


def time_left(timeout: float | None, error: type[Exception]) -> float | None:
    """`timeout` cut down to the time left before the deadline (None means no limit from
    httpx). Raises `error` once the deadline has passed. No deadline set: `timeout`."""
    deadline = _deadline()
    if deadline is None:
        return timeout
    left = deadline - time.monotonic()
    if left <= 0:
        raise error(f"reply took longer than {_seconds():g} seconds in total "
                    f"({HTTP_DEADLINE_VERSION})")
    left = max(left, _MIN_WAIT)
    return left if timeout is None else min(timeout, left)


class DeadlineStream(httpcore.NetworkStream):
    """A network stream whose every step waits at most the time left (see `time_left`)."""

    def __init__(self, inner: httpcore.NetworkStream) -> None:
        self._inner = inner

    def read(self, max_bytes: int, timeout: float | None = None) -> bytes:
        return self._inner.read(max_bytes, time_left(timeout, httpcore.ReadTimeout))

    def write(self, buffer: bytes, timeout: float | None = None) -> None:
        # httpcore sends the whole buffer in one call; requests here are small (a job, a
        # result), so the socket buffer takes them at once and this can't be drip-read long.
        self._inner.write(buffer, time_left(timeout, httpcore.WriteTimeout))

    def close(self) -> None:
        self._inner.close()

    def start_tls(self, ssl_context: Any, server_hostname: str | None = None,
                  timeout: float | None = None) -> httpcore.NetworkStream:
        return DeadlineStream(self._inner.start_tls(
            ssl_context, server_hostname, time_left(timeout, httpcore.ConnectTimeout)))

    def get_extra_info(self, info: str) -> Any:
        return self._inner.get_extra_info(info)


class DeadlineBackend(httpcore.NetworkBackend):
    """Opens connections within the time left and hands back DeadlineStreams."""

    def __init__(self, inner: httpcore.NetworkBackend) -> None:
        self._inner = inner

    def connect_tcp(self, host: str, port: int, timeout: float | None = None,
                    local_address: str | None = None,
                    socket_options: Iterable[Any] | None = None) -> httpcore.NetworkStream:
        return DeadlineStream(self._inner.connect_tcp(
            host, port, time_left(timeout, httpcore.ConnectTimeout),
            local_address=local_address, socket_options=socket_options))

    def connect_unix_socket(self, path: str, timeout: float | None = None,
                            socket_options: Iterable[Any] | None = None
                            ) -> httpcore.NetworkStream:
        return DeadlineStream(self._inner.connect_unix_socket(
            path, time_left(timeout, httpcore.ConnectTimeout), socket_options=socket_options))

    def sleep(self, seconds: float) -> None:
        self._inner.sleep(seconds)


def _transports(client: httpx.Client) -> list[Any]:
    try:
        found = [client._transport, *client._mounts.values()]
    except AttributeError:
        raise DeadlineUnavailable(
            f"this httpx release doesn't keep its transports where {HTTP_DEADLINE_VERSION} "
            "expects; refusing to run without a whole-reply deadline") from None
    return [t for t in found if t is not None]


def guard(client: httpx.Client) -> httpx.Client:
    """Wrap the network layer of every real (socket) transport `client` has; returns it.
    Safe to call twice. Raises DeadlineUnavailable rather than leave a transport unwrapped."""
    for transport in _transports(client):
        if not isinstance(transport, httpx.HTTPTransport):
            continue  # in-process transports (tests) open no sockets
        pool = getattr(transport, "_pool", None)
        backend = getattr(pool, "_network_backend", None)
        if not isinstance(backend, httpcore.NetworkBackend):
            raise DeadlineUnavailable(
                f"this httpcore release doesn't keep its network layer where "
                f"{HTTP_DEADLINE_VERSION} expects; refusing to run without a whole-reply "
                "deadline")
        if not isinstance(backend, DeadlineBackend):
            pool._network_backend = DeadlineBackend(backend)
    return client


def is_guarded(client: httpx.Client) -> bool:
    """True when every real transport of `client` has the deadline layer (for tests)."""
    return all(isinstance(t._pool._network_backend, DeadlineBackend)
               for t in _transports(client) if isinstance(t, httpx.HTTPTransport))
