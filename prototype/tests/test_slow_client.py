"""Slow clients cut off (`slow-client-v1`, 158th pass).

Shown on 0.5.264 with the Quick start's command (`uvicorn app.main:app ... --http h11`), raw
sockets from one address and no token: a connection that sent nothing, half a head dribbled a
byte at a time, or a head with a body dribbled a byte at a time all stayed open past 30 s (the
keep-alive timer is armed only after a reply and any byte cancels it); about 300 idle
connections with the server's open-file limit at 256 and the next honest request was reset;
and Ctrl-C waited for ever on a dribbled body.

Now `python -m app.serve` runs uvicorn with `GuardedH11Protocol`: one whole request within
REQUEST_DEADLINE_SECONDS (408, closed), at most MAX_CONNECTIONS_PER_ADDRESS from one address
(TRUSTED_PROXIES left out) and MAX_CONNECTIONS in all (503, closed).
"""
from __future__ import annotations

import logging
import os
import signal
import socket
import subprocess
import sys
import threading
import time
from collections.abc import Iterator
from dataclasses import replace
from pathlib import Path

import pytest
import uvicorn
from uvicorn.protocols.http.h11_impl import H11Protocol

from app import serve, settings_names, slow_client
from app.slow_client import GuardedH11Protocol, Limits
from tests.auth_helpers import OPERATOR
from tests.test_input_limits import SUBMITTER, make

PROTO = Path(__file__).resolve().parents[1]
BODY = b'{"task_type":"demo:sha256","payload":"hi"}'
JOB = (b"POST /v1/jobs HTTP/1.1\r\nHost: 127.0.0.1\r\nContent-Type: application/json\r\n"
       b"X-Submitter-Token: " + SUBMITTER.encode() + b"\r\nContent-Length: "
       + str(len(BODY)).encode() + b"\r\n\r\n" + BODY)
HEALTH = b"GET /health HTTP/1.1\r\nHost: 127.0.0.1\r\n\r\n"


def free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


@pytest.fixture(autouse=True)
def _guard_off_after() -> Iterator[None]:
    yield
    slow_client.uninstall()


def run_server(app: object, limits: Limits | None, http: object = GuardedH11Protocol
               ) -> tuple[uvicorn.Server, threading.Thread, int]:
    if limits is not None:
        slow_client.install(limits)
    port = free_port()
    srv = uvicorn.Server(uvicorn.Config(app, host="127.0.0.1", port=port, log_level="error",
                                        http=http, timeout_graceful_shutdown=5))
    thread = threading.Thread(target=srv.run, daemon=True)
    thread.start()
    deadline = time.monotonic() + 10
    while not srv.started:
        assert time.monotonic() < deadline, "uvicorn did not start"
        time.sleep(0.02)
    return srv, thread, port


@pytest.fixture
def guarded(tmp_path: Path) -> Iterator[tuple[int, object]]:
    client = make(tmp_path)
    srv, thread, port = run_server(client.app, Limits(request_seconds=2.0, max_connections=64,
                                                      max_per_address=6))
    try:
        yield port, client
    finally:
        srv.should_exit = True
        thread.join(timeout=15)


@pytest.fixture
def plain(tmp_path: Path) -> Iterator[int]:
    """uvicorn's own h11 connection: what the Quick start ran before 0.5.265."""
    client = make(tmp_path)
    srv, thread, port = run_server(client.app, None, http="h11")
    try:
        yield port
    finally:
        srv.should_exit = True
        srv.force_exit = True
        thread.join(timeout=15)


def connect(port: int, source: str = "127.0.0.1") -> socket.socket:
    return socket.create_connection(("127.0.0.1", port), timeout=5, source_address=(source, 0))


def after(conn: socket.socket, wait: float) -> bytes | None:
    """What the server sent within `wait` s; b"" closed, None still open and silent."""
    conn.settimeout(wait)
    out = b""
    try:
        while chunk := conn.recv(65536):
            out += chunk
    except socket.timeout:
        return out or None
    except ConnectionResetError:
        return out
    return out


def status(raw: bytes | None) -> int | None:
    if not raw:
        return None
    return int(raw.split(b" ", 2)[1])


def read_reply(conn: socket.socket) -> bytes:
    """One whole reply (head plus Content-Length bytes) from a kept-alive connection."""
    conn.settimeout(5)
    raw = b""
    while b"\r\n\r\n" not in raw:
        chunk = conn.recv(65536)
        assert chunk, raw
        raw += chunk
    head, _, body = raw.partition(b"\r\n\r\n")
    length = next(int(line.split(b":", 1)[1]) for line in head.split(b"\r\n")
                  if line.lower().startswith(b"content-length:"))
    while len(body) < length:
        chunk = conn.recv(65536)
        assert chunk, raw
        body += chunk
    return head + b"\r\n\r\n" + body


def ask(port: int, request: bytes = HEALTH, source: str = "127.0.0.1") -> int | None:
    try:
        with connect(port, source) as conn:
            conn.sendall(request)
            conn.settimeout(5)
            return status(conn.recv(65536))
    except OSError:
        return None


# -- what uvicorn's own command does (the finding, kept as a record) --------------------------

def test_plain_uvicorn_keeps_a_silent_connection_open(plain: int) -> None:
    """The finding on 0.5.264: nothing closes a connection that never sends a request."""
    with connect(plain) as conn:
        assert after(conn, 7.0) is None  # past uvicorn's 5 s keep-alive: still open


# -- the request deadline -----------------------------------------------------------------------

def test_a_silent_connection_gets_408_and_is_closed(guarded: tuple[int, object]) -> None:
    port, _ = guarded
    with connect(port) as conn:
        raw = after(conn, 6.0)
    assert raw is not None and status(raw) == 408
    assert b"Connection: close" in raw and b"Cache-Control: no-store" in raw
    assert slow_client.snapshot()["cut"]["too_slow"] == 1


def test_half_a_head_dribbled_a_byte_at_a_time_is_cut(guarded: tuple[int, object]) -> None:
    port, _ = guarded
    with connect(port) as conn:
        conn.sendall(b"GET /health HTTP/1.1\r\n")
        start = time.monotonic()
        closed = None
        while time.monotonic() - start < 8:
            time.sleep(0.5)
            try:
                conn.sendall(b"X")
            except OSError:
                closed = time.monotonic() - start
                break
            if after(conn, 0.05) is not None:
                closed = time.monotonic() - start
                break
    assert closed is not None and closed < 4.5, "each byte must not restart the clock"


def test_a_dribbled_body_is_cut_and_nothing_is_queued(guarded: tuple[int, object]) -> None:
    port, client = guarded
    head = JOB[:JOB.index(b"\r\n\r\n") + 4]
    with connect(port) as conn:
        conn.sendall(head + BODY[:1])
        got = None
        for byte in BODY[1:]:
            time.sleep(0.5)
            try:
                conn.sendall(bytes([byte]))
            except OSError:
                break
            got = after(conn, 0.05)
            if got is not None:
                break
        if got is None:
            got = after(conn, 3.0)
    assert status(got) == 408
    from tests.test_input_limits import job_count
    assert job_count(client) == 0


def test_honest_requests_on_one_connection_each_get_a_fresh_clock(
        guarded: tuple[int, object]) -> None:
    """Keep-alive: a whole request every 1.5 s (deadline 2 s) is served for 6 s."""
    port, client = guarded
    with connect(port) as conn:
        for _ in range(4):
            conn.sendall(HEALTH)
            assert status(read_reply(conn)) == 200
            time.sleep(1.5)
        conn.sendall(JOB)
        assert status(read_reply(conn)) == 200
    from tests.test_input_limits import job_count
    assert job_count(client) == 1


def test_the_time_spent_answering_does_not_count(tmp_path: Path) -> None:
    """A slow reply (the app takes longer than the deadline) is still delivered."""
    async def slow_app(scope: dict, receive: object, send: object) -> None:
        if scope["type"] != "http":
            return
        import asyncio
        await asyncio.sleep(2.5)
        await send({"type": "http.response.start", "status": 200, "headers": []})
        await send({"type": "http.response.body", "body": b"ok"})

    srv, thread, port = run_server(slow_app, Limits(request_seconds=1.0))
    try:
        assert ask(port) == 200
    finally:
        srv.should_exit = True
        thread.join(timeout=15)


def test_pipelined_requests_are_all_answered(guarded: tuple[int, object]) -> None:
    port, _ = guarded
    with connect(port) as conn:
        conn.sendall(HEALTH * 3)
        raw = b""
        conn.settimeout(3)
        while raw.count(b"HTTP/1.1 200") < 3:
            chunk = conn.recv(65536)
            assert chunk, raw
            raw += chunk


def test_an_idle_kept_alive_connection_is_still_closed(guarded: tuple[int, object]) -> None:
    """After a reply, a connection that sends one byte and stops is cut too (uvicorn's own
    keep-alive timer is cancelled by any byte)."""
    port, _ = guarded
    with connect(port) as conn:
        conn.sendall(HEALTH)
        assert status(read_reply(conn)) == 200
        conn.sendall(b"G")
        assert status(after(conn, 6.0)) == 408


# -- connection caps ----------------------------------------------------------------------------

def test_one_address_can_hold_only_its_share(guarded: tuple[int, object]) -> None:
    port, _ = guarded
    held = [connect(port) for _ in range(6)]
    try:
        extra = connect(port)
        assert status(after(extra, 2.0)) == 503
        extra.close()
        # Another address is still served while the first is at its cap.
        assert ask(port, source="127.0.0.2") == 200
        assert slow_client.snapshot()["cut"]["too_many_from_one_address"] >= 1
    finally:
        for conn in held:
            conn.close()
    time.sleep(0.3)
    assert ask(port) == 200, "room again once they close"


def test_the_total_cap_holds_across_addresses(tmp_path: Path) -> None:
    client = make(tmp_path)
    srv, thread, port = run_server(client.app, Limits(request_seconds=5.0, max_connections=16,
                                                      max_per_address=16))
    held: list[socket.socket] = []
    try:
        for i in range(16):
            held.append(connect(port, source=f"127.0.0.{2 + i % 8}"))
        time.sleep(0.2)
        extra = connect(port, source="127.0.1.1")
        assert status(after(extra, 2.0)) == 503
        extra.close()
        assert slow_client.snapshot()["cut"]["too_many_in_all"] >= 1
    finally:
        for conn in held:
            conn.close()
        srv.should_exit = True
        thread.join(timeout=15)


def test_a_trusted_proxy_is_left_out_of_the_per_address_count(tmp_path: Path) -> None:
    client = make(tmp_path)
    srv, thread, port = run_server(client.app, Limits(request_seconds=5.0, max_connections=64,
                                                      max_per_address=2,
                                                      exempt=("127.0.0.1/32",)))
    held = [connect(port) for _ in range(5)]
    try:
        assert ask(port) == 200
        assert ask(port, source="127.0.0.3") == 200
        a, b = connect(port, "127.0.0.3"), connect(port, "127.0.0.3")
        c = connect(port, "127.0.0.3")
        assert status(after(c, 2.0)) == 503
        for conn in (a, b, c):
            conn.close()
    finally:
        for conn in held:
            conn.close()
        srv.should_exit = True
        thread.join(timeout=15)


def test_ipv6_addresses_share_a_block_like_the_rate_limiter() -> None:
    from app.rate_limit import client_key
    assert client_key("2001:db8:1:2::1", 64) == client_key("2001:db8:1:2:ffff::9", 64)
    assert slow_client._exempt("::ffff:127.0.0.1", ("127.0.0.1/32",))
    assert not slow_client._exempt("127.0.0.2", ("127.0.0.1/32",))
    assert not slow_client._exempt("not-an-address", ("127.0.0.1/32",))


# -- refusals don't read or log the request -------------------------------------------------------

def test_cut_connections_are_logged_without_an_address(
        guarded: tuple[int, object], caplog: pytest.LogCaptureFixture) -> None:
    port, _ = guarded
    with caplog.at_level(logging.WARNING, logger="bnh.slow_client"):
        with connect(port, "127.0.0.9") as conn:
            conn.sendall(b"GET /secret-path?token=abc HTTP/1.1\r\n")
            assert status(after(conn, 6.0)) == 408
    lines = [r for r in caplog.records if r.name == "bnh.slow_client"]
    assert lines and all(r.rule == "slow-client-v1" for r in lines)
    text = " ".join(r.getMessage() + str(r.__dict__) for r in lines)
    assert "127.0.0.9" not in text and "secret-path" not in text and "abc" not in text


# -- open files -----------------------------------------------------------------------------------

def test_the_cap_is_lowered_to_leave_room_for_the_coordinators_files(
        monkeypatch: pytest.MonkeyPatch) -> None:
    limit = {"now": (200, 200)}

    def setrlimit(_which: int, value: tuple[int, int]) -> None:
        if value[1] != limit["now"][1] or value[0] > value[1]:
            raise ValueError("not allowed to raise maximum limit")
        limit["now"] = value

    monkeypatch.setattr(slow_client.resource, "getrlimit", lambda _which: limit["now"])
    monkeypatch.setattr(slow_client.resource, "setrlimit", setrlimit)
    fitted, note = slow_client.fit_open_files(Limits(max_connections=512))
    assert fitted.max_connections == 200 - slow_client.FILE_RESERVE
    assert note is not None and "200" in note and "ulimit -n" in note
    # With room under the hard limit, the soft limit is raised and the cap kept.
    limit["now"] = (200, 1000)
    fitted, note = slow_client.fit_open_files(Limits(max_connections=512))
    assert fitted.max_connections == 512 and note is None
    assert limit["now"] == (512 + slow_client.FILE_RESERVE, 1000)
    # Raised as far as the hard limit allows, then the cap is lowered.
    limit["now"] = (200, 300)
    fitted, note = slow_client.fit_open_files(Limits(max_connections=512))
    assert limit["now"] == (300, 300) and fitted.max_connections == 300 - 64


# -- settings, start-up note, health --------------------------------------------------------------

def test_settings_are_known_names_with_ranges(monkeypatch: pytest.MonkeyPatch) -> None:
    for name in ("REQUEST_DEADLINE_SECONDS", "MAX_CONNECTIONS", "MAX_CONNECTIONS_PER_ADDRESS"):
        assert name in settings_names.COORDINATOR_SETTINGS
        assert f"\n{name}=" in (PROTO / ".env.example").read_text(encoding="utf-8")
    monkeypatch.setenv("REQUEST_DEADLINE_SECONDS", "7")
    monkeypatch.setenv("MAX_CONNECTIONS_PER_ADDRESS", "3")
    monkeypatch.setenv("TRUSTED_PROXIES", "127.0.0.1")
    limits = slow_client.limits_from_env()
    assert limits.request_seconds == 7.0 and limits.max_per_address == 3
    assert limits.exempt == ("127.0.0.1/32",)
    monkeypatch.setenv("REQUEST_DEADLINE_SECONDS", "0")
    with pytest.raises(ValueError, match="REQUEST_DEADLINE_SECONDS"):
        slow_client.limits_from_env()


def test_the_start_note_names_only_uvicorns_own_command() -> None:
    assert slow_client.start_note(["/x/.venv/bin/uvicorn", "app.main:app"]) is not None
    assert slow_client.start_note(["/x/uvicorn/__main__.py"]) is not None
    assert slow_client.start_note(["/x/app/serve.py", "--port", "1"]) is None
    assert slow_client.start_note(["pytest"]) is None
    slow_client.install(Limits())
    assert slow_client.start_note(["/x/.venv/bin/uvicorn"]) is None


def test_operator_health_shows_the_guard(tmp_path: Path) -> None:
    client = make(tmp_path)
    with client:
        off = client.get("/v1/operator/health", headers={"X-Operator-Token": OPERATOR}).json()
    assert off["slow_clients"]["on"] is False and "app.serve" in off["slow_clients"]["warning"]
    assert not any("slow clients" in w for w in off["warnings"]), "no warning under tests"
    slow_client.install(Limits(request_seconds=9.0))
    with client:
        on = client.get("/v1/operator/health", headers={"X-Operator-Token": OPERATOR}).json()
    assert on["slow_clients"] == {"rule": "slow-client-v1", "reply_rule": "slow-reader-v1",
                                  "on": True, "request_deadline_seconds": 9.0,
                                  "reply_deadline_seconds": 30.0, "max_connections": 512,
                                  "max_connections_per_address": 32,
                                  "proxies_left_out_of_per_address_count": 0,
                                  "cut": {"too_slow": 0, "too_many_from_one_address": 0,
                                          "too_many_in_all": 0, "reply_not_taken": 0,
                                          "head_too_large": 0, "lines_not_plain": 0}}


def test_health_warns_when_started_with_uvicorns_own_command(
        tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(sys, "argv", ["/x/.venv/bin/uvicorn", "app.main:app"])
    client = make(tmp_path)
    with client:
        health = client.get("/v1/operator/health",
                            headers={"X-Operator-Token": OPERATOR}).json()
    assert slow_client.START_NOTE in health["warnings"]


def test_serve_uses_uvicorns_h11_connection_with_the_old_commands_options(
        monkeypatch: pytest.MonkeyPatch) -> None:
    seen: dict = {}
    monkeypatch.setattr(uvicorn, "run", lambda app, **kw: seen.update(app=app, **kw))
    assert serve.main(["--port", "8123"]) == 0
    assert seen["app"] == "app.main:app" and seen["port"] == 8123
    assert seen["host"] == "127.0.0.1"
    assert issubclass(seen["http"], H11Protocol) and seen["http"] is GuardedH11Protocol
    assert seen["access_log"] is False and seen["proxy_headers"] is False
    assert seen["lifespan"] == "on" and seen["timeout_graceful_shutdown"] == 30
    assert slow_client.active() is not None


def test_serve_refuses_a_bad_setting(monkeypatch: pytest.MonkeyPatch,
                                     capsys: pytest.CaptureFixture[str]) -> None:
    monkeypatch.setattr(uvicorn, "run", lambda *a, **k: pytest.fail("must not start"))
    monkeypatch.setenv("MAX_CONNECTIONS", "5")
    assert serve.main([]) == 2
    assert "MAX_CONNECTIONS" in capsys.readouterr().err


# -- the real command, end to end -----------------------------------------------------------------

def _start(cmd: list[str], tmp_path: Path, **env: str) -> tuple[subprocess.Popen, int, Path]:
    port = free_port()
    data = tmp_path / "data"
    data.mkdir(mode=0o700)
    log = tmp_path / "log.txt"
    full = {k: v for k, v in os.environ.items() if not k.startswith(("MAX_", "REQUEST_DEADLINE",
                                                                         "REPLY_DEADLINE"))}
    full.update(DATABASE_PATH=str(data / "db.sqlite3"), OPERATOR_TOKEN=OPERATOR, **env)
    proc = subprocess.Popen([sys.executable, *[c.format(port=port) for c in cmd]], cwd=PROTO,
                            env=full, stdout=log.open("wb"), stderr=subprocess.STDOUT,
                            start_new_session=True)
    deadline = time.monotonic() + 30
    while ask(port) != 200:
        assert proc.poll() is None, log.read_text()
        assert time.monotonic() < deadline, log.read_text()
        time.sleep(0.2)
    return proc, port, log


def _stop(proc: subprocess.Popen, within: float) -> bool:
    os.killpg(proc.pid, signal.SIGINT)
    try:
        proc.wait(timeout=within)
        return True
    except subprocess.TimeoutExpired:
        os.killpg(proc.pid, signal.SIGKILL)
        proc.wait()
        return False


def test_python_m_app_serve_cuts_slow_clients_and_stops_on_ctrl_c(tmp_path: Path) -> None:
    proc, port, log = _start(["-m", "app.serve", "--port", "{port}"], tmp_path,
                             REQUEST_DEADLINE_SECONDS="2", MAX_CONNECTIONS_PER_ADDRESS="4")
    try:
        head = JOB[:JOB.index(b"\r\n\r\n") + 4]
        dribble = connect(port)
        dribble.sendall(head + b"{")  # then nothing: the coordinator waits for the body
        assert status(after(dribble, 5.0)) == 408
        held = [connect(port) for _ in range(4)]
        assert status(after(connect(port), 2.0)) == 503
        assert ask(port, source="127.0.0.2") == 200
        for conn in held:
            conn.close()
        # A body left hanging while Ctrl-C is pressed no longer keeps the server up.
        hang = connect(port, "127.0.0.3")
        hang.sendall(head + b"{")
    finally:
        stopped = _stop(proc, 15)
    text = log.read_text()
    assert stopped, text
    assert "Traceback" not in text, text
    assert "slow-client-v1" in text
    assert "127.0.0.1" not in text.replace("http://127.0.0.1:", "")  # no client address


def test_uvicorns_own_command_still_works_and_says_the_guard_is_off(tmp_path: Path) -> None:
    proc, port, log = _start(["-m", "uvicorn", "app.main:app", "--port", "{port}",
                              "--no-access-log", "--no-proxy-headers", "--http", "h11"],
                             tmp_path)
    try:
        assert ask(port) == 200
    finally:
        _stop(proc, 15)
    assert "python -m app.serve" in log.read_text()


def test_the_quick_start_uses_app_serve() -> None:
    readme = (PROTO / "README.md").read_text(encoding="utf-8")
    quick = readme[readme.index("## Quick start (Ubuntu)"):]
    quick = quick[:quick.index("Terminal 2")]
    assert "    python -m app.serve --host 127.0.0.1 --port 8000\n" in quick
    assert not any(line.startswith("    uvicorn ") for line in quick.splitlines())
