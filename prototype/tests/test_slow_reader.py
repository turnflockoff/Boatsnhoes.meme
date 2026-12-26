"""Slow readers cut off (`slow-reader-v1`, code audit 159th pass, 0.5.266).

Shown on 0.5.265 with `GuardedH11Protocol` (request deadline 2 s) and a raw socket: a client
that pipelined 20,000 `GET /health` requests in one write and never read a reply was still
connected 20 s later, with 64 KiB of replies in the server's buffer and one coordinator task
stuck waiting to write (uvicorn awaits "the client has room" with no time limit); stopping the
server waited out the grace period and cancelled it. One reply bigger than the socket buffers,
never read, held its connection too: uvicorn's keep-alive close waits for the buffer to empty.

Now, once more than 64 KiB wait unsent (or a finished reply still has bytes waiting), the client
has REPLY_DEADLINE_SECONDS to take them, or the connection is aborted.
"""
from __future__ import annotations

import json
import socket
import time
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
import uvicorn

from app import serve, settings_names, slow_client
from app.slow_client import GuardedH11Protocol, Limits
from tests.auth_helpers import OPERATOR
from tests.test_input_limits import make
from tests.test_slow_client import (HEALTH, PROTO, _start, _stop, ask, connect, read_reply,
                                    run_server)

BIG = 8 * 1024 * 1024  # far past the socket buffers on both sides
LIMITS = Limits(request_seconds=2.0, reply_seconds=2.0, max_connections=64, max_per_address=6)


@pytest.fixture(autouse=True)
def _guard_off_after() -> Iterator[None]:
    yield
    slow_client.uninstall()


def big_app(chunks: int = 1, size: int = BIG, seen: dict | None = None) -> Any:
    """A stand-in ASGI app: one reply of `size` bytes, sent in `chunks` pieces."""
    piece = b"x" * (size // chunks)

    async def app(scope: dict, receive: Any, send: Any) -> None:
        if scope["type"] == "lifespan":
            while True:
                msg = await receive()
                if msg["type"] == "lifespan.startup":
                    await send({"type": "lifespan.startup.complete"})
                elif msg["type"] == "lifespan.shutdown":
                    await send({"type": "lifespan.shutdown.complete"})
                    return
        await send({"type": "http.response.start", "status": 200,
                    "headers": [(b"content-length", str(len(piece) * chunks).encode())]})
        for i in range(chunks):
            await send({"type": "http.response.body", "body": piece,
                        "more_body": i < chunks - 1})
        if seen is not None:
            seen["finished"] = seen.get("finished", 0) + 1
    return app


def tiny_reader(port: int) -> socket.socket:
    conn = socket.socket()
    conn.setsockopt(socket.SOL_SOCKET, socket.SO_RCVBUF, 1024)
    conn.connect(("127.0.0.1", port))
    return conn


def open_count(srv: uvicorn.Server) -> int:
    return len(srv.server_state.connections)


def stuck_tasks(srv: uvicorn.Server) -> int:
    return sum(len(c.tasks) for c in list(srv.server_state.connections))


def backed_up(srv: uvicorn.Server) -> bool:
    """A connection whose writing is paused with a coordinator task waiting on it (not just a
    server still working through a pipelined flood)."""
    return any(c.flow is not None and c.flow.write_paused and c.tasks
               for c in list(srv.server_state.connections))


def wait_until(check: Any, within: float) -> float | None:
    start = time.monotonic()
    while time.monotonic() - start < within:
        if check():
            return time.monotonic() - start
        time.sleep(0.05)
    return None


@pytest.fixture
def coordinator(tmp_path: Path) -> Iterator[tuple[uvicorn.Server, int]]:
    client = make(tmp_path)
    srv, thread, port = run_server(client.app, LIMITS)
    try:
        yield srv, port
    finally:
        srv.should_exit = True
        thread.join(timeout=15)


def serve_app(app: Any, limits: Limits = LIMITS) -> tuple[uvicorn.Server, Any, int]:
    return run_server(app, limits)


def stop(srv: uvicorn.Server, thread: Any) -> None:
    srv.should_exit = True
    thread.join(timeout=15)


# -- the findings ---------------------------------------------------------------------------------

def test_pipelined_replies_never_read_drop_the_connection_and_free_the_task(
        coordinator: tuple[uvicorn.Server, int]) -> None:
    srv, port = coordinator
    conn = tiny_reader(port)
    conn.sendall(HEALTH * 20_000)
    assert wait_until(lambda: backed_up(srv), 15), "the flood should back up"
    took = wait_until(lambda: open_count(srv) == 0, 8)
    conn.close()
    assert took is not None, "a client that never reads must not hold a connection for ever"
    assert stuck_tasks(srv) == 0
    assert slow_client.snapshot()["cut"]["reply_not_taken"] == 1
    assert slow_client.snapshot()["cut"]["too_slow"] == 0
    assert ask(port) == 200  # honest traffic carries on


def test_one_big_reply_never_read_is_dropped() -> None:
    srv, thread, port = serve_app(big_app())
    try:
        conn = tiny_reader(port)
        conn.sendall(HEALTH)
        assert wait_until(lambda: open_count(srv) == 1, 5)
        took = wait_until(lambda: open_count(srv) == 0, 8)
        conn.close()
        assert took is not None, "uvicorn's keep-alive close waits for the buffer: never closes"
        assert slow_client.snapshot()["cut"]["reply_not_taken"] == 1
    finally:
        stop(srv, thread)


def test_a_reader_taking_a_few_bytes_at_a_time_is_dropped() -> None:
    """Making *some* progress doesn't keep the clock away: the backlog must come down."""
    srv, thread, port = serve_app(big_app())
    try:
        conn = tiny_reader(port)
        conn.sendall(HEALTH)
        conn.settimeout(0.5)
        start, dropped = time.monotonic(), None
        while time.monotonic() - start < 10:
            try:
                if not conn.recv(200):
                    dropped = time.monotonic() - start
                    break
            except (ConnectionResetError, socket.timeout):
                pass
            if open_count(srv) == 0:
                dropped = time.monotonic() - start
                break
            time.sleep(0.2)
        conn.close()
        assert dropped is not None and dropped < 7
    finally:
        stop(srv, thread)


def test_a_streamed_reply_to_a_client_that_stops_reading_frees_the_task() -> None:
    seen: dict = {}
    srv, thread, port = serve_app(big_app(chunks=256, seen=seen))
    try:
        conn = tiny_reader(port)
        conn.sendall(HEALTH)
        conn.settimeout(2)
        conn.recv(4096)  # reads a little, then stops
        assert wait_until(lambda: stuck_tasks(srv) == 1, 5)
        took = wait_until(lambda: open_count(srv) == 0 and stuck_tasks(srv) == 0, 8)
        conn.close()
        assert took is not None, "the app's task waited for room with no time limit"
        assert seen.get("finished") == 1  # its sends returned once the client was gone
    finally:
        stop(srv, thread)


def test_an_unread_reply_no_longer_holds_up_stopping(tmp_path: Path) -> None:
    client = make(tmp_path)
    srv, thread, port = run_server(client.app, LIMITS)
    conn = tiny_reader(port)
    conn.sendall(HEALTH * 20_000)
    assert wait_until(lambda: backed_up(srv), 15), "the flood should back up"
    time.sleep(3)  # past the reply deadline
    start = time.monotonic()
    srv.should_exit = True
    thread.join(timeout=15)
    conn.close()
    assert not thread.is_alive()
    assert time.monotonic() - start < 2, "no task left for the grace period to cancel"


# -- honest use is unchanged ---------------------------------------------------------------------

@pytest.mark.parametrize("chunks", [1, 64])
def test_an_honest_reader_of_a_big_reply_gets_all_of_it(chunks: int) -> None:
    """8 MiB read at a steady pace over longer than the 2 s reply deadline arrives whole."""
    srv, thread, port = serve_app(big_app(chunks=chunks))
    try:
        conn = connect(port)
        conn.sendall(HEALTH)
        conn.settimeout(5)
        got, start = 0, time.monotonic()
        raw = b""
        while b"\r\n\r\n" not in raw:
            raw += conn.recv(4096)
        got = len(raw.partition(b"\r\n\r\n")[2])
        while got < BIG:
            chunk = conn.recv(32 * 1024)
            assert chunk, f"cut after {got} bytes"
            got += len(chunk)
            time.sleep(0.012)  # about 2.5 MB/s: 8 MiB takes over 3 s, past the 2 s deadline
        took = time.monotonic() - start
        assert got == BIG and took > 2.0, took
        # Kept alive and usable afterwards.
        conn.sendall(HEALTH)
        conn.settimeout(5)
        assert conn.recv(64).startswith(b"HTTP/1.1 200")
        conn.close()
        assert slow_client.snapshot()["cut"]["reply_not_taken"] == 0
        assert slow_client.snapshot()["cut"]["too_slow"] == 0  # no 408 behind the reply
    finally:
        stop(srv, thread)


def test_a_steady_reader_behind_a_full_kernel_buffer_is_kept() -> None:
    """The case that cut the first version: with a small receive window the kernel's own send
    buffer holds megabytes in front of ours, so our buffer doesn't move for seconds while the
    client reads steadily (here about 250 KB/s). Counting what the client acknowledged keeps
    it; counting only our buffer dropped it after one deadline."""
    srv, thread, port = serve_app(big_app())
    try:
        conn = tiny_reader(port)
        conn.sendall(HEALTH)
        conn.settimeout(5)
        got, start = 0, time.monotonic()
        while time.monotonic() - start < 5:  # past two 2 s deadlines
            chunk = conn.recv(4096)
            assert chunk, f"dropped after {got} bytes"
            got += len(chunk)
            time.sleep(0.008)
        assert open_count(srv) == 1
        assert slow_client.snapshot()["cut"]["reply_not_taken"] == 0
        conn.close()
    finally:
        stop(srv, thread)


def test_acked_counts_what_the_other_side_took() -> None:
    with socket.create_server(("127.0.0.1", 0)) as server:
        client = socket.create_connection(server.getsockname())
        peer, _ = server.accept()
        with client, peer:
            class T:
                def get_extra_info(self, name: str) -> object:
                    return peer if name == "socket" else None
            before = slow_client.acked(T())
            if before is None:
                pytest.skip("this kernel doesn't report acknowledged bytes")
            peer.sendall(b"y" * 100_000)
            got = 0
            while got < 100_000:
                got += len(client.recv(65536))
            assert wait_until(lambda: slow_client.acked(T()) - before >= 100_000, 2)
            assert slow_client.kernel_waiting(T()) == 0


def test_a_rig_polling_on_one_connection_is_never_cut(
        coordinator: tuple[uvicorn.Server, int]) -> None:
    _, port = coordinator
    with connect(port) as conn:
        for _ in range(30):
            conn.sendall(HEALTH)
            assert read_reply(conn).startswith(b"HTTP/1.1 200")
            time.sleep(0.1)
    assert slow_client.snapshot()["cut"] == {"too_slow": 0, "too_many_from_one_address": 0,
                                             "too_many_in_all": 0, "reply_not_taken": 0,
                                             "head_too_large": 0, "lines_not_plain": 0}


def test_the_clock_does_nothing_once_the_buffer_is_empty() -> None:
    class Transport:
        aborted = False

        def get_write_buffer_size(self) -> int:
            return 0

        def abort(self) -> None:
            self.aborted = True

    proto = GuardedH11Protocol.__new__(GuardedH11Protocol)
    proto.transport = Transport()  # type: ignore[assignment]
    proto._reply_deadline = object()
    proto._reply_too_slow()
    assert proto.transport.aborted is False and proto._reply_deadline is None
    assert slow_client._counts["reply_not_taken"] == 0


class _Loop:
    def __init__(self) -> None:
        self.armed: list[float] = []

    def call_later(self, seconds: float, fn: Any) -> Any:
        self.armed.append(seconds)
        return type("Handle", (), {"cancel": lambda self: None})()


class _Waiting:
    def __init__(self, unsent: int) -> None:
        self.unsent, self.aborted = unsent, False

    def get_write_buffer_size(self) -> int:
        return self.unsent

    def abort(self) -> None:
        self.aborted = True


def _proto(unsent: int) -> GuardedH11Protocol:
    slow_client.install(LIMITS)
    proto = GuardedH11Protocol.__new__(GuardedH11Protocol)
    proto.transport = _Waiting(unsent)  # type: ignore[assignment]
    proto.loop = _Loop()  # type: ignore[assignment]
    proto._reply_deadline = None
    proto._arm_reply()
    return proto


@pytest.mark.parametrize(("waiting", "left", "dropped"), [
    (BIG, BIG - slow_client.READ_STEP, False),       # took exactly one step: new clock
    (BIG, BIG - slow_client.READ_STEP + 1, True),    # one byte short of a step
    (BIG, BIG, True),                                # took nothing
    (1000, 1, True),                                 # less than a step waiting: must take all
    (1000, 0, False),                                # took all
])
def test_each_window_needs_a_step_or_everything(waiting: int, left: int, dropped: bool) -> None:
    proto = _proto(waiting)
    proto.transport.unsent = left  # type: ignore[attr-defined]
    proto._reply_too_slow()
    assert proto.transport.aborted is dropped  # type: ignore[attr-defined]
    if not dropped and left:
        # A fresh clock, measured from what is left now.
        assert proto.loop.armed == [2.0, 2.0] and proto._reply_waiting == left  # type: ignore
    assert slow_client._counts["reply_not_taken"] == int(dropped)


def test_a_step_of_nothing_never_counts() -> None:
    assert slow_client.took_step(0, 5, 5, 10) is False
    assert slow_client.took_step(0, None, None, 10) is False
    assert slow_client.took_step(0, 5, 5, 0) is True


def test_writing_more_never_restarts_a_running_clock() -> None:
    proto = _proto(100_000)
    proto.transport.unsent = 300_000  # type: ignore[attr-defined]
    proto._arm_reply()
    assert proto.loop.armed == [2.0] and proto._reply_waiting == 100_000  # type: ignore


# -- settings and the launcher --------------------------------------------------------------------

def test_reply_deadline_is_a_known_setting_with_a_range(monkeypatch: pytest.MonkeyPatch) -> None:
    assert "REPLY_DEADLINE_SECONDS" in settings_names.COORDINATOR_SETTINGS
    assert "\nREPLY_DEADLINE_SECONDS=30\n" in (PROTO / ".env.example").read_text(encoding="utf-8")
    assert Limits().reply_seconds == 30.0
    monkeypatch.setenv("REPLY_DEADLINE_SECONDS", "9")
    assert slow_client.limits_from_env().reply_seconds == 9.0
    monkeypatch.setenv("REPLY_DEADLINE_SECONDS", "1")
    with pytest.raises(ValueError, match="REPLY_DEADLINE_SECONDS"):
        slow_client.limits_from_env()


def test_serve_waits_the_longer_deadline_when_stopping(monkeypatch: pytest.MonkeyPatch) -> None:
    seen: dict = {}
    monkeypatch.setattr(uvicorn, "run", lambda app, **kw: seen.update(kw))
    monkeypatch.setenv("REPLY_DEADLINE_SECONDS", "45")
    assert serve.main(["--port", "8124"]) == 0
    assert seen["timeout_graceful_shutdown"] == 45
    assert slow_client.active().reply_seconds == 45.0


def _operator_cut(port: int) -> dict:
    with socket.create_connection(("127.0.0.1", port), timeout=5,
                                  source_address=("127.0.0.2", 0)) as conn:
        conn.sendall(b"GET /v1/operator/health HTTP/1.1\r\nHost: 127.0.0.1\r\n"
                     b"X-Operator-Token: " + OPERATOR.encode() + b"\r\n"
                     b"Connection: close\r\n\r\n")
        raw = b""
        while chunk := conn.recv(65536):
            raw += chunk
    return json.loads(raw.partition(b"\r\n\r\n")[2])["slow_clients"]["cut"]


def test_python_m_app_serve_drops_a_client_that_never_reads(tmp_path: Path) -> None:
    proc, port, log = _start(["-m", "app.serve", "--port", "{port}"], tmp_path,
                             REPLY_DEADLINE_SECONDS="2")
    try:
        conn = tiny_reader(port)
        conn.settimeout(10)
        conn.sendall(HEALTH * 20_000)  # and never reads a byte
        took = wait_until(lambda: _operator_cut(port)["reply_not_taken"] == 1, 30)
        conn.close()
        assert took is not None, "the connection was never dropped"
        assert _operator_cut(port)["too_slow"] == 0
        assert ask(port, source="127.0.0.3") == 200
    finally:
        stopped = _stop(proc, 15)
    text = log.read_text()
    assert stopped, text
    assert "Traceback" not in text, text
    assert text.count('"rule": "slow-reader-v1"') == 1, text[-2000:]
    assert "127.0.0.1" not in text.replace("http://127.0.0.1:", "")
