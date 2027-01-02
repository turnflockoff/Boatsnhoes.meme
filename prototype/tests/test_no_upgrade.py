"""No protocol switching (`no-upgrade-v1`, code audit 160th pass, 0.5.267).

Shown on 0.5.266 with the real `python -m app.serve` (request deadline 3 s, 4 connections
per address) and raw sockets from one address:

  * a WebSocket upgrade request went to uvicorn's WebSocket class before any coordinator
    code ran: no request check, browser guard or rate limiter saw it, and its 403 had no
    `Cache-Control: no-store`;
  * that class logged each attempt with the client's address and port and the whole query:
    200 attempts with an 8 KB query wrote 1.6 MB of log;
  * upgraded connections dropped out of the per-address count (20 held from one address
    with the cap at 4, and a 21st ordinary request still got 200);
  * `Upgrade: h2c` was passed on after uvicorn logged `Unsupported upgrade request.`.

Now the guarded connection never switches, `python -m app.serve` runs with `ws="none"`, and
the coordinator refuses any request asking to switch with 400 and `Connection: close`.
"""
from __future__ import annotations

import os
import signal
import socket
import subprocess
import sys
import time
from collections.abc import Iterator
from pathlib import Path

import pytest
import uvicorn

from app import no_upgrade, serve, slow_client
from app.config import Settings
from app.main import create_app
from app.slow_client import GuardedH11Protocol, Limits
from fastapi.testclient import TestClient
from tests.auth_helpers import OPERATOR
from tests.test_input_limits import SUBMITTER, T0, job_count, make
from tests.test_slow_client import after, connect, free_port, run_server, status

PROTO = Path(__file__).resolve().parents[1]
BODY = b'{"task_type":"demo:sha256","payload":"hi"}'
WS_HEADERS = {"Upgrade": "websocket", "Connection": "Upgrade",
              "Sec-WebSocket-Key": "dGhlIHNhbXBsZSBub25jZQ==", "Sec-WebSocket-Version": "13"}


def ws_request(path: bytes = b"/health", extra: bytes = b"") -> bytes:
    return (b"GET " + path + b" HTTP/1.1\r\nHost: 127.0.0.1\r\nUpgrade: websocket\r\n"
            b"Connection: Upgrade\r\nSec-WebSocket-Key: dGhlIHNhbXBsZSBub25jZQ==\r\n"
            b"Sec-WebSocket-Version: 13\r\n" + extra + b"\r\n")


H2C = (b"GET /health HTTP/1.1\r\nHost: 127.0.0.1\r\nConnection: Upgrade, HTTP2-Settings\r\n"
       b"Upgrade: h2c\r\nHTTP2-Settings: AAMAAABkAARAAAAAAAIAAAAA\r\n\r\n")


def scope(headers: list[tuple[bytes, bytes]]) -> dict:
    return {"type": "http", "method": "GET", "headers": headers}


@pytest.fixture(autouse=True)
def _guard_off_after() -> Iterator[None]:
    yield
    slow_client.uninstall()


# -- the rule ---------------------------------------------------------------------------------

@pytest.mark.parametrize("value", [b"websocket", b"WebSocket", b"h2c", b"TLS/1.2", b""])
def test_any_upgrade_header_is_refused(value: bytes) -> None:
    assert no_upgrade.problem(scope([(b"upgrade", value)])) is not None
    assert no_upgrade.problem(scope([(b"Upgrade", value)])) is not None


@pytest.mark.parametrize("value", [b"Upgrade", b"upgrade", b"UPGRADE", b"keep-alive, Upgrade",
                                   b"Upgrade,HTTP2-Settings", b" upgrade ", b"close,\tupgrade"])
def test_upgrade_named_in_connection_is_refused(value: bytes) -> None:
    assert no_upgrade.problem(scope([(b"connection", value)])) is not None


def test_a_second_connection_header_is_looked_at_too() -> None:
    """uvicorn reads only the last Connection header; this rule reads every one."""
    headers = [(b"connection", b"Upgrade"), (b"connection", b"keep-alive")]
    assert no_upgrade.problem(scope(headers)) is not None


@pytest.mark.parametrize("headers", [[], [(b"connection", b"keep-alive")],
                                     [(b"connection", b"close")],
                                     [(b"connection", b"upgrade-insecure-requests")],
                                     [(b"upgrade-insecure-requests", b"1")],
                                     [(b"x-upgrade", b"websocket")]])
def test_honest_headers_are_left_alone(headers: list[tuple[bytes, bytes]]) -> None:
    assert no_upgrade.problem(scope(headers)) is None


def test_a_scope_without_headers_does_not_crash() -> None:
    assert no_upgrade.problem({"type": "http"}) is None


def test_the_reason_never_echoes_the_request() -> None:
    why = no_upgrade.problem(scope([(b"upgrade", b"<script>\x1b")]))
    assert why is not None and "<script>" not in why and "\x1b" not in why


# -- through the app --------------------------------------------------------------------------

def test_a_websocket_request_is_refused_and_closed(tmp_path: Path) -> None:
    client = make(tmp_path)
    r = client.get("/health", headers=WS_HEADERS)
    assert r.status_code == 400, r.text
    assert "ambiguous request" in r.json()["detail"]
    assert "switches protocols" in r.json()["detail"]
    assert r.headers.get("connection", "").lower() == "close"
    assert r.headers.get("cache-control") == "no-store"  # no-store-v1 still wraps it


def test_an_upgrade_header_alone_is_refused(tmp_path: Path) -> None:
    client = make(tmp_path)
    assert client.get("/health", headers={"Upgrade": "h2c"}).status_code == 400


def test_a_job_asking_to_switch_is_never_queued(tmp_path: Path) -> None:
    client = make(tmp_path)
    r = client.post("/v1/jobs", content=BODY,
                    headers={"X-Submitter-Token": SUBMITTER, "Content-Type": "application/json",
                             "Connection": "Upgrade", "Upgrade": "h2c"})
    assert r.status_code == 400, r.text
    assert job_count(client) == 0


def test_honest_requests_still_work(tmp_path: Path) -> None:
    client = make(tmp_path)
    assert client.get("/health").status_code == 200
    assert client.get("/health", headers={"Connection": "keep-alive"}).status_code == 200
    assert client.get("/v1/ledger", headers={"X-Operator-Token": OPERATOR}).status_code == 200
    r = client.post("/v1/jobs", content=BODY, headers={"X-Submitter-Token": SUBMITTER,
                                                         "Content-Type": "application/json"})
    assert r.status_code == 200, r.text
    assert job_count(client) == 1


def test_refused_before_the_rate_limiter_and_the_token_check(tmp_path: Path) -> None:
    settings = Settings(database_path=tmp_path / "db.sqlite3", operator_token=OPERATOR,
                        auth_failure_limit=1, rate_limit_per_minute=2, audit_rate=0.0,
                        audit_rate_new=0.0, audit_rate_suspect=0.0)
    client = TestClient(create_app(settings, clock=lambda: T0),
                        base_url="http://127.0.0.1:8000")
    for _ in range(5):
        r = client.get("/v1/operator/health",
                       headers={"X-Operator-Token": "wrong-token-wrong-token-wrong",
                                "Upgrade": "websocket", "Connection": "Upgrade"})
        assert r.status_code == 400, r.text
    assert client.get("/v1/operator/health",
                      headers={"X-Operator-Token": OPERATOR}).status_code == 200


# -- uvicorn's own h11 connection (the finding, kept as a record) -----------------------------

def test_plain_uvicorn_hands_a_websocket_request_to_another_class(tmp_path: Path) -> None:
    client = make(tmp_path)
    srv, thread, port = run_server(client.app, None, http="h11")
    try:
        with connect(port) as conn:
            conn.sendall(ws_request())
            raw = after(conn, 3.0) or b""
    finally:
        srv.should_exit = True
        thread.join(timeout=15)
    # uvicorn's WebSocket class answered, not the coordinator: none of its checks ran.
    assert status(raw) == 403
    assert b"cache-control" not in raw.lower()


# -- the guarded connection (python -m app.serve's) --------------------------------------------

@pytest.fixture
def guarded(tmp_path: Path) -> Iterator[int]:
    client = make(tmp_path)
    srv, thread, port = run_server(client.app, Limits(request_seconds=3.0, max_connections=64,
                                                      max_per_address=4))
    try:
        yield port
    finally:
        srv.should_exit = True
        thread.join(timeout=15)


def test_the_guarded_connection_never_switches(guarded: int) -> None:
    """Even with the websockets library installed (uvicorn's `ws="auto"` in this server),
    the request stays HTTP and the coordinator answers it."""
    with connect(guarded) as conn:
        conn.sendall(ws_request())
        raw = after(conn, 3.0) or b""
    assert status(raw) == 400, raw
    assert b"switches protocols" in raw
    assert b"cache-control: no-store" in raw.lower()
    assert raw.endswith(b"}"), "closed right after the reply"


def test_h2c_is_refused_on_the_guarded_connection(guarded: int) -> None:
    with connect(guarded) as conn:
        conn.sendall(H2C)
        raw = after(conn, 3.0) or b""
    assert status(raw) == 400, raw


def test_upgrade_requests_stay_in_the_per_address_count(guarded: int) -> None:
    """On 0.5.266 these left the count: 20 held with the cap at 4, a 21st still served."""
    held = []
    try:
        for _ in range(4):
            conn = connect(guarded)
            conn.sendall(ws_request(extra=b"Content-Length: 5\r\n"))
            held.append(conn)
        for conn in held:
            assert status(after(conn, 3.0)) == 400  # answered and closed, not held
        time.sleep(0.3)
        # Four silent connections fill the cap; an upgrade request on a fifth is refused at
        # the door like any other connection.
        silent = [connect(guarded) for _ in range(4)]
        held.extend(silent)
        extra = connect(guarded)
        extra.sendall(ws_request())
        assert status(after(extra, 3.0)) == 503
        extra.close()
    finally:
        for conn in held:
            conn.close()


def test_serve_runs_with_websockets_off(monkeypatch: pytest.MonkeyPatch) -> None:
    seen: dict = {}
    monkeypatch.setattr(uvicorn, "run", lambda app, **kw: seen.update(app=app, **kw))
    assert serve.main(["--port", "8124"]) == 0
    assert seen["ws"] == "none"
    assert seen["http"] is GuardedH11Protocol


def test_should_upgrade_is_false_and_silent(caplog: pytest.LogCaptureFixture) -> None:
    proto = GuardedH11Protocol.__new__(GuardedH11Protocol)
    proto.headers = [(b"connection", b"upgrade"), (b"upgrade", b"websocket")]
    with caplog.at_level("DEBUG"):
        assert proto._should_upgrade() is False
    assert caplog.records == []


# -- the real command, end to end -------------------------------------------------------------

def test_python_m_app_serve_keeps_upgrades_out_of_the_log(tmp_path: Path) -> None:
    port = free_port()
    data = tmp_path / "data"
    data.mkdir(mode=0o700)
    log = tmp_path / "log.txt"
    env = {k: v for k, v in os.environ.items()
           if not k.startswith(("MAX_", "REQUEST_DEADLINE", "REPLY_DEADLINE"))}
    env.update(DATABASE_PATH=str(data / "db.sqlite3"), OPERATOR_TOKEN=OPERATOR,
               MAX_CONNECTIONS_PER_ADDRESS="4", REQUEST_DEADLINE_SECONDS="3")
    proc = subprocess.Popen([sys.executable, "-m", "app.serve", "--port", str(port)],
                            cwd=PROTO, env=env, stdout=log.open("wb"),
                            stderr=subprocess.STDOUT, start_new_session=True)
    try:
        deadline = time.monotonic() + 30
        while True:
            try:
                with connect(port) as conn:
                    conn.sendall(b"GET /health HTTP/1.1\r\nHost: 127.0.0.1\r\n\r\n")
                    if status(after(conn, 1.0)) == 200:
                        break
            except OSError:
                pass
            assert proc.poll() is None, log.read_text()
            assert time.monotonic() < deadline, log.read_text()
            time.sleep(0.2)
        before = log.stat().st_size
        # Under request-line-v1's 2,048-byte query limit, so no-upgrade-v1 is what answers.
        query = b"/health?" + b"A" * 2000
        conns = []
        for _ in range(20):  # from one address, cap 4, none read until the end
            conn = connect(port)
            conn.sendall(ws_request(query))
            conns.append(conn)
        with connect(port) as conn:
            conn.sendall(H2C)
            assert status(after(conn, 3.0)) == 400
        time.sleep(1.0)
        codes = [status(after(conn, 3.0)) for conn in conns]
        for conn in conns:
            conn.close()
        grown = log.stat().st_size - before
    finally:
        os.killpg(proc.pid, signal.SIGINT)
        try:
            proc.wait(timeout=15)
        except subprocess.TimeoutExpired:
            os.killpg(proc.pid, signal.SIGKILL)
            proc.wait()
    text = log.read_text()
    # Each got the coordinator's 400 (or 503 at the per-address door), none a WebSocket 403.
    assert set(codes) <= {400, 503} and 403 not in codes, codes
    assert "WebSocket" not in text and "Unsupported upgrade" not in text, text[-2000:]
    assert "127.0.0.1:" not in text.replace("http://127.0.0.1:", ""), "no client address"
    assert "AAAAAAAA" not in text, "no query in the log"
    assert grown < 21 * 1000, grown  # was 8 KB a request on 0.5.266
    assert "no-upgrade-v1" in text
    assert "Traceback" not in text
