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

Added in 0.5.266 (`slow-reader-v1`, code audit 159th pass), the other direction. Shown on
0.5.265 with `GuardedH11Protocol` (request deadline 2 s) and a raw socket that pipelined
20,000 `GET /health` requests in one write and never read a reply: 20 s later the connection
was still open, 64 KiB of replies sat in the server's buffer and one coordinator task was
stuck waiting to write the next reply (uvicorn awaits "the client has room" with no time
limit); stopping the server then had to wait out the whole grace period and cancel it. A
single reply bigger than the socket buffers, never read, held its connection the same way:
uvicorn's keep-alive close (and our own 408 close) waits for the buffer to empty first.
The request deadline never saw any of it, because the client had finished sending.

  * **replies taken in time:** once a connection's unsent replies pass the 64 KiB mark
    (writing pauses), or a reply finishes with bytes still unsent, a clock of
    `REPLY_DEADLINE_SECONDS` (default 30) starts. When it runs out the client must have
    taken at least 64 KiB of what was waiting (`READ_STEP`), or all of it if less was
    waiting; then a new clock starts from what is left. Too little and the connection is
    dropped (abort, not close: close waits for the buffer), which also frees the task
    waiting to write. That asks for about 2 KB/s at the default. "Taken" is what the
    client's machine acknowledged (Linux `tcp_info.bytes_acked`): the kernel's own send
    buffer holds up to megabytes in front of ours, so counting only our buffer missed an
    honest reader's first megabytes (shown: a reader of one 8 MiB reply was cut after
    1.6 MB with our buffer unchanged). Where the kernel doesn't say, our buffer is counted;
  * **the request clock waits for the last reply:** a client still taking its last reply
    when the request clock runs out isn't sent a 408 behind it: the clock starts again, as
    long as it took a step (as above) of what was waiting, ours and the kernel's.

Nothing here reads a request: refusals happen before any byte of it is looked at, so no
address, path or header reaches the log. Operator health's `slow_clients` shows the limits
and how many connections each one cut. Started with plain `uvicorn ...` instead, none of
this is in place; the coordinator says so at start-up and in operator health.
"""
from __future__ import annotations

import fcntl
import ipaddress
import logging
import os
import resource
import socket
import struct
import termios
from dataclasses import dataclass, replace
from typing import Any

import h11
from uvicorn.protocols.http.h11_impl import H11Protocol

from . import head_size, plain_lines
from .client_address import parse_trusted_proxies
from .rate_limit import client_key

RULE = "slow-client-v1"
READER_RULE = "slow-reader-v1"
# Open files kept back for the coordinator itself: the ledger and its journal, the locks,
# the signing key, log files, the listening socket, a backup being made.
FILE_RESERVE = 64
# slow-reader-v1: what a client must take of its waiting replies in each REPLY_DEADLINE
# window (or all of them, if less was waiting). Equal to uvicorn's own high-water mark.
READ_STEP = 65536

log = logging.getLogger("bnh.slow_client")

_REFUSED = (b"HTTP/1.1 503 Service Unavailable\r\nContent-Length: 0\r\nConnection: close\r\n"
            b"Cache-Control: no-store\r\nRetry-After: 5\r\n\r\n")
_TOO_SLOW = (b"HTTP/1.1 408 Request Timeout\r\nContent-Length: 0\r\nConnection: close\r\n"
             b"Cache-Control: no-store\r\n\r\n")
# head-size-v1: a head h11 refused as still unfinished past its limit (h11's own hint).
_HEAD_BODY = (f"request header fields too large: the request head is over "
              f"{head_size.H11_INCOMPLETE_LIMIT} bytes; at most {head_size.MAX_HEAD_BYTES} "
              f"are accepted\n").encode("ascii")
_HEAD_TOO_LARGE = (b"HTTP/1.1 431 Request Header Fields Too Large\r\n"
                   b"Content-Type: text/plain; charset=utf-8\r\n"
                   b"Content-Length: " + str(len(_HEAD_BODY)).encode("ascii") + b"\r\n"
                   b"Connection: close\r\nCache-Control: no-store\r\n\r\n" + _HEAD_BODY)


def _lines_refusal(why: str) -> bytes:
    """plain-lines-v1: the 400 for a head whose lines end more than one way."""
    body = f"bad request: {why} ({plain_lines.RULE})\n".encode("ascii")
    return (b"HTTP/1.1 400 Bad Request\r\nContent-Type: text/plain; charset=utf-8\r\n"
            b"Content-Length: " + str(len(body)).encode("ascii") + b"\r\n"
            b"Connection: close\r\nCache-Control: no-store\r\n\r\n" + body)


# h11 states in which the client has nothing more to send for this request.
_CLIENT_FINISHED = (h11.DONE, h11.MUST_CLOSE, h11.CLOSED, h11.ERROR)


@dataclass(frozen=True)
class Limits:
    request_seconds: float = 30.0
    max_connections: int = 512
    max_per_address: int = 32
    reply_seconds: float = 30.0
    ipv6_prefix: int = 64
    exempt: tuple[str, ...] = ()  # networks (TRUSTED_PROXIES) left out of the per-address count


_state: dict[str, Any] = {"limits": None}
_counts: dict[str, int] = {"too_slow": 0, "too_many_from_one_address": 0,
                           "too_many_in_all": 0, "reply_not_taken": 0,
                           "head_too_large": 0, "lines_not_plain": 0}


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
        reply_seconds=float(config._int_env("REPLY_DEADLINE_SECONDS", 30, 2, 3600)),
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


_BYTES_ACKED = 120  # offset of tcpi_bytes_acked (u64) in Linux's struct tcp_info, 4.1 and later


def _sock(transport: Any) -> Any:
    try:
        return transport.get_extra_info("socket")
    except (AttributeError, RuntimeError):
        return None


def acked(transport: Any) -> int | None:
    """Bytes the client's machine has acknowledged on this connection, or None where the
    kernel doesn't say (not Linux, not TCP, socket gone)."""
    sock = _sock(transport)
    try:
        raw = sock.getsockopt(socket.IPPROTO_TCP, socket.TCP_INFO, 256)
    except (AttributeError, OSError, ValueError):
        return None
    if len(raw) < _BYTES_ACKED + 8:
        return None
    return int(struct.unpack_from("=Q", raw, _BYTES_ACKED)[0])


def kernel_waiting(transport: Any) -> int:
    """Bytes in the kernel's send queue not yet acknowledged (0 where it doesn't say)."""
    sock = _sock(transport)
    try:
        raw = fcntl.ioctl(sock.fileno(), termios.TIOCOUTQ, b"\0\0\0\0")
    except (AttributeError, OSError, ValueError):
        return 0
    return max(0, int(struct.unpack("=i", raw)[0]))


def took_step(waiting_then: int, acked_then: int | None, acked_now: int | None,
              left_now: int) -> bool:
    """Did the client take at least READ_STEP of what was waiting (or all of it, if less)?
    Measured by acknowledged bytes where the kernel says, else by what left our buffer."""
    if waiting_then <= 0:
        return left_now <= 0  # nothing was waiting then: a step of 0 proves nothing
    needed = min(READ_STEP, waiting_then)
    if acked_then is not None and acked_now is not None:
        return acked_now - acked_then >= needed
    return waiting_then - left_now >= needed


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
    return {"rule": RULE, "reply_rule": READER_RULE, "on": True,
            "request_deadline_seconds": limits.request_seconds,
            "reply_deadline_seconds": limits.reply_seconds,
            "max_connections": limits.max_connections,
            "max_connections_per_address": limits.max_per_address,
            "proxies_left_out_of_per_address_count": len(limits.exempt),
            "cut": dict(_counts)}


def _cut(kind: str, msg: str, rule: str = RULE) -> None:
    _counts[kind] += 1
    log.warning(msg, extra={"rule": rule, "reason": kind, "count": _counts[kind]})


class GuardedH11Protocol(H11Protocol):
    """uvicorn's h11 connection, with the limits above."""

    def __init__(self, *args: Any, **kwargs: Any) -> None:
        super().__init__(*args, **kwargs)
        self._deadline: Any = None
        self._reply_deadline: Any = None
        self._reply_waiting = 0  # unsent bytes when the reply clock started
        self._reply_acked: int | None = None  # acknowledged bytes then
        self._request_acked: int | None = None  # acknowledged bytes when the request clock started
        self._request_waiting = 0  # our + the kernel's unsent bytes then
        self._address_key: str | None = None
        # `head-size-v1`: remember why h11 refused a request, so a head still unfinished past
        # its limit gets the 431 h11 marks it with, not uvicorn's plain 400.
        self._refusal_hint = 400
        read = self.conn.next_event

        def next_event() -> Any:
            try:
                return read()
            except h11.RemoteProtocolError as exc:
                self._refusal_hint = exc.error_status_hint
                raise
        self.conn.next_event = next_event  # type: ignore[method-assign]
        # `plain-lines-v1`: look at each head's raw bytes as h11 takes it from its buffer
        # (h11 splits lines at a bare LF and joins folded ones, so the app can't tell).
        self._lines_why: str | None = None
        self._watch_heads(self.conn._receive_buffer)

    def _watch_heads(self, buf: Any) -> None:
        extract = buf.maybe_extract_lines

        def maybe_extract_lines() -> Any:
            before = len(buf)
            raw = bytes(buf._data[:plain_lines.SCAN_LIMIT])
            lines = extract()
            if lines is None:
                return None
            used = before - len(buf)
            if used > len(raw):
                raise h11.LocalProtocolError("head too large to check",
                                             error_status_hint=431)
            why = plain_lines.problem(raw[:used])
            if why is not None:
                self._lines_why = why
                raise h11.LocalProtocolError(why, error_status_hint=400)
            return lines
        buf.maybe_extract_lines = maybe_extract_lines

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

    def _should_upgrade(self) -> bool:
        # `no-upgrade-v1`: never hand the connection to another protocol class (uvicorn's
        # WebSocket class logged the client's address and the whole query, skipped every
        # check and dropped out of the per-address count), and log nothing here: the
        # request goes on as HTTP, and the coordinator refuses it with a 400.
        return False

    def send_400_response(self, msg: str) -> None:  # type: ignore[override]
        if self._lines_why is not None:
            _cut("lines_not_plain", "request refused: its lines end more than one way",
                 plain_lines.RULE)
            self._disarm()
            self.transport.write(_lines_refusal(self._lines_why))
            self.transport.close()
            return
        if self._refusal_hint != 431:
            super().send_400_response(msg)
            return
        _cut("head_too_large", "request refused: head still unfinished past h11's limit",
             head_size.RULE)
        self._disarm()
        self.transport.write(_HEAD_TOO_LARGE)
        self.transport.close()

    def _refuse(self, kind: str, msg: str) -> None:
        _cut(kind, msg)
        self.transport.write(_REFUSED)
        self.transport.close()

    # -- the request deadline -------------------------------------------------------------
    def _arm(self, limits: Limits | None = None) -> None:
        self._disarm()
        seconds = (limits or active() or Limits()).request_seconds
        self._request_acked = acked(self.transport)
        self._request_waiting = self._unsent() + kernel_waiting(self.transport)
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
        if self._unsent():
            self._arm_reply()
        if self.transport.is_closing():
            self._disarm()
        elif not self._client_finished():
            # The next request's clock starts now (a pipelined one may already be in).
            self._arm()

    def _too_slow(self) -> None:
        self._deadline = None
        if self.transport.is_closing() or self._client_finished():
            return
        if self._unsent() or kernel_waiting(self.transport):
            # Still taking the last reply: no 408 behind it while it keeps taking steps
            # (slow-reader-v1). A client that took nothing is cut as before.
            left = self._unsent() + kernel_waiting(self.transport)
            if took_step(self._request_waiting, self._request_acked, acked(self.transport),
                         left):
                self._arm()
                return
        _cut("too_slow", "connection closed: a whole request didn't arrive in time")
        if (self.cycle is None or self.cycle.response_complete
                or not self.cycle.response_started):
            # No reply is on its way (none yet, or only the last request's, finished).
            self.transport.write(_TOO_SLOW)
        self.transport.close()

    # -- the reply deadline (slow-reader-v1) ---------------------------------------------
    def _unsent(self) -> int:
        try:
            return int(self.transport.get_write_buffer_size())
        except (AttributeError, RuntimeError):
            return 0

    def _arm_reply(self) -> None:
        """Start the reply clock unless it is already running (a backlog never gets a fresh
        clock just because more was written to it)."""
        if self._reply_deadline is None:
            self._reply_waiting = self._unsent()
            self._reply_acked = acked(self.transport)
            seconds = (active() or Limits()).reply_seconds
            self._reply_deadline = self.loop.call_later(seconds, self._reply_too_slow)

    def _disarm_reply(self) -> None:
        if self._reply_deadline is not None:
            self._reply_deadline.cancel()
            self._reply_deadline = None

    def _reply_finished(self) -> bool:
        return self.cycle is None or self.cycle.response_complete

    def pause_writing(self) -> None:
        # The transport's buffer passed its high mark (64 KiB): the client isn't keeping up.
        super().pause_writing()
        self._arm_reply()

    def resume_writing(self) -> None:
        # Back under the low mark (16 KiB): the client took the backlog in time.
        super().resume_writing()
        self._disarm_reply()
        if self._unsent() and self._reply_finished():
            self._arm_reply()  # the last bytes of a finished reply get a clock of their own

    def _reply_too_slow(self) -> None:
        self._reply_deadline = None
        left = self._unsent()
        if left == 0:
            return
        if took_step(self._reply_waiting, self._reply_acked, acked(self.transport), left):
            self._arm_reply()  # took its step in time: a new clock for what is left
            return
        _cut("reply_not_taken", "connection dropped: the client didn't take its reply in time",
             READER_RULE)
        # abort, not close: close() waits for the buffer to empty, which is the problem.
        self.transport.abort()

    def connection_lost(self, exc: Exception | None) -> None:
        self._disarm()
        self._disarm_reply()
        super().connection_lost(exc)
