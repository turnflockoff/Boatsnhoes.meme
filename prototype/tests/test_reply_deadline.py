"""The worker's, the operator tools' and the model download's reply deadlines cover connecting
and the headers too (`reply-deadline-v1`, code audit hundred-and-twenty-fifth pass; see
app/http_deadline.py).

Shown on 0.5.220 with a real local server: headers sent one byte every 0.2 s held
`worker_guard.request_json(..., deadline=1.0)` for 8 s, until the test server gave up; only
the body was ever checked against the clock. `OperatorClient` shares that reader, and the
model download checked its clock only between 1 MiB blocks, so a slow drip of headers or body
outlasted its deadline too.

These tests use real sockets on 127.0.0.1 (plain and TLS with a certificate made here).
"""
from __future__ import annotations

import argparse
import hashlib
import socket
import ssl
import threading
import time
from pathlib import Path

import httpx
import pytest

import demo_worker
from app import http_deadline as hd
from app import model_registry as mr
from app import worker_guard as wg
from app.operator_client import OperatorClient
from tests.test_fetch_deadline import Scripted, _read_request, answer, drip, silent, tls  # noqa: F401

SHORT = 1.0       # the deadline these tests give
SLACK = 1.5       # scheduling slack on a busy CI machine
PER_READ = 10.0   # httpx's own per-read timeout, far longer than SHORT on purpose

DRIP_HEADERS = b"HTTP/1.1 200 OK\r\nX-Slow: "
DRIP_BODY = b"HTTP/1.1 200 OK\r\nContent-Type: application/json\r\nContent-Length: 100000\r\n\r\n{"
OK_JSON = b'{"ok":true}'
GOOD = (b"HTTP/1.1 200 OK\r\nContent-Type: application/json\r\nContent-Length: "
        + str(len(OK_JSON)).encode() + b"\r\n\r\n" + OK_JSON)

PROXY_VARS = ("HTTPS_PROXY", "https_proxy", "HTTP_PROXY", "http_proxy", "ALL_PROXY",
              "all_proxy", "NO_PROXY", "no_proxy")


@pytest.fixture(autouse=True)
def _no_proxy(monkeypatch: pytest.MonkeyPatch) -> None:
    # 127.0.0.1 must be reached directly, whatever proxy the machine running the tests has.
    for name in PROXY_VARS:
        monkeypatch.delenv(name, raising=False)


def worker_call(url: str, deadline: float = SHORT) -> tuple[float, object]:
    start = time.monotonic()
    with httpx.Client(base_url=url, timeout=PER_READ) as client:
        try:
            result: object = wg.request_json(client, "GET", "/v1/jobs/next", deadline=deadline)
        except wg.CoordinatorError as exc:
            result = exc
    return time.monotonic() - start, result


# ------------------------------------------------------------------ the worker

def test_worker_headers_dripping_are_cut_at_the_deadline() -> None:
    """The bug: 8 s here on 0.5.220 (until the test server gave up); ~40 hours for real."""
    with Scripted(drip(DRIP_HEADERS, b" ", 0.2)) as s:
        took, result = worker_call(s.url())
    # Like any reply that never came: the worker backs off and asks again.
    assert isinstance(result, wg.CoordinatorUnreachable), result
    assert str(result) == "no reply from the coordinator within 1 s"
    assert took < SHORT + SLACK, took


def test_worker_body_dripping_is_still_too_slow_and_stops() -> None:
    """Unchanged meaning: a coordinator that answers but sends its body too slowly is
    misbehaving, not restarting (a CoordinatorError, which stops the worker)."""
    with Scripted(drip(DRIP_BODY, b" ", 0.2)) as s:
        took, result = worker_call(s.url())
    assert type(result) is wg.CoordinatorError and str(result) == "reply too slow (over 1 s)"
    assert took < SHORT + SLACK, took


def test_worker_waiting_for_any_answer_is_cut_at_the_deadline() -> None:
    def never_answers(conn: socket.socket, stop: threading.Event) -> None:
        _read_request(conn)
        stop.wait(10)
    with Scripted(never_answers) as s:
        took, result = worker_call(s.url())
    assert isinstance(result, wg.CoordinatorUnreachable), result
    assert took < SHORT + SLACK, took


def test_worker_connect_that_never_completes_is_cut() -> None:
    """A listener whose queue is full drops new connections, so connecting just waits."""
    srv = socket.socket()
    srv.bind(("127.0.0.1", 0))
    srv.listen(0)
    port = srv.getsockname()[1]
    fillers = []
    try:
        for _ in range(3):
            s = socket.socket()
            s.settimeout(0.3)
            fillers.append(s)
            try:
                s.connect(("127.0.0.1", port))
            except TimeoutError:
                break
        else:
            pytest.skip("this machine accepts connections past a full queue")
        took, result = worker_call(f"http://127.0.0.1:{port}")
    finally:
        for s in fillers:
            s.close()
        srv.close()
    assert isinstance(result, wg.CoordinatorUnreachable), result
    assert took < SHORT + SLACK, took


def test_worker_tls_handshake_that_never_comes_is_cut(tls, monkeypatch) -> None:  # noqa: F811
    with Scripted(silent) as s:  # accepts the connection, never answers the TLS hello
        start = time.monotonic()
        with httpx.Client(base_url=s.url("https"), timeout=PER_READ, verify=False) as client:
            with pytest.raises(wg.CoordinatorUnreachable):
                wg.request_json(client, "GET", "/", deadline=SHORT)
    assert time.monotonic() - start < SHORT + SLACK


def test_worker_tls_headers_dripping_are_cut(tls) -> None:  # noqa: F811
    ctx = ssl.create_default_context(cafile=str(tls["ca"]))
    with Scripted(drip(DRIP_HEADERS, b" ", 0.2), tls=tls["ctx"]) as s:
        start = time.monotonic()
        with httpx.Client(base_url=s.url("https"), timeout=PER_READ, verify=ctx) as client:
            with pytest.raises(wg.CoordinatorUnreachable):
                wg.request_json(client, "GET", "/", deadline=SHORT)
    assert time.monotonic() - start < SHORT + SLACK


def test_worker_kept_alive_connection_is_covered_too() -> None:
    """The second request reuses the first one's connection; its headers then drip."""
    seen = {"second_on_same_connection": False}

    def script(conn: socket.socket, stop: threading.Event) -> None:
        _read_request(conn)
        conn.sendall(GOOD)
        _read_request(conn)
        seen["second_on_same_connection"] = True
        conn.sendall(DRIP_HEADERS)
        while not stop.wait(0.2):
            conn.sendall(b" ")

    with Scripted(script) as s:
        with httpx.Client(base_url=s.url(), timeout=PER_READ) as client:
            first = wg.request_json(client, "GET", "/a", deadline=SHORT)
            start = time.monotonic()
            with pytest.raises(wg.CoordinatorUnreachable):
                wg.request_json(client, "GET", "/b", deadline=SHORT)
            took = time.monotonic() - start
    assert first.status_code == 200 and first.data == {"ok": True}
    assert seen["second_on_same_connection"]
    assert took < SHORT + SLACK, took


def test_worker_honest_reply_in_time_passes() -> None:
    def slowish(conn: socket.socket, stop: threading.Event) -> None:
        _read_request(conn)
        time.sleep(0.3)
        conn.sendall(GOOD)
    with Scripted(slowish) as s:
        _took, result = worker_call(s.url())
    assert isinstance(result, wg.Reply) and result.data == {"ok": True}, result


def test_each_request_gets_its_own_whole_deadline() -> None:
    """Three replies of 0.4 s each on one connection: 1.2 s in all, each within 1 s."""
    def script(conn: socket.socket, stop: threading.Event) -> None:
        for _ in range(3):
            _read_request(conn)
            time.sleep(0.4)
            conn.sendall(GOOD)
    with Scripted(script) as s:
        with httpx.Client(base_url=s.url(), timeout=PER_READ) as client:
            got = [wg.request_json(client, "GET", f"/{i}", deadline=SHORT).status_code
                   for i in range(3)]
    assert got == [200, 200, 200]


def test_worker_main_client_is_guarded_and_stops_plainly_if_it_cannot_be(monkeypatch) -> None:
    def refuse(_client: httpx.Client) -> httpx.Client:
        raise hd.DeadlineUnavailable("this httpcore release doesn't keep its network layer "
                                     "where reply-deadline-v1 expects")
    monkeypatch.setattr(hd, "guard", refuse)
    args = argparse.Namespace(url="http://127.0.0.1:9")
    with pytest.raises(SystemExit) as stopped:
        demo_worker._run(args, Path("unused"), None, "", [])
    assert str(stopped.value).startswith("Stopped: ") and "reply-deadline-v1" in str(stopped.value)


# ------------------------------------------------------------------ the operator tools

def test_operator_client_headers_dripping_are_cut() -> None:
    with Scripted(drip(DRIP_HEADERS, b" ", 0.2)) as s:
        start = time.monotonic()
        with OperatorClient(s.url(), deadline=SHORT, timeout=PER_READ) as client:
            assert hd.is_guarded(client)
            with pytest.raises(httpx.HTTPError):
                client.get("/v1/jobs/x")
    assert time.monotonic() - start < SHORT + SLACK


def test_operator_client_honest_reply_passes() -> None:
    with Scripted(answer(GOOD)) as s:
        with OperatorClient(s.url(), deadline=SHORT, timeout=PER_READ) as client:
            assert client.get("/v1/jobs/x").json() == {"ok": True}


# ------------------------------------------------------------------ the model download

def _entry(url: str, body: bytes | None = None) -> mr.ModelEntry:
    sha = hashlib.sha256(body).hexdigest() if body is not None else None
    return mr.ModelEntry("test/tiny-model", "tiny.gguf", url, "Apache-2.0", sha,
                         len(body) if body is not None else None, 1, {"approx_size_mb": 1})


@pytest.mark.parametrize("prefix", [DRIP_HEADERS, b"HTTP/1.1 200 OK\r\nContent-Length: 100\r\n\r\n"],
                         ids=["headers", "body"])
def test_model_download_dripping_is_cut_at_its_deadline(tls, monkeypatch, tmp_path,  # noqa: F811
                                                        prefix: bytes) -> None:
    monkeypatch.setenv("SSL_CERT_FILE", str(tls["ca"]))
    monkeypatch.setattr(mr, "READ_TIMEOUT_SECONDS", PER_READ)
    with Scripted(drip(prefix, b"a", 0.2), tls=tls["ctx"]) as s:
        start = time.monotonic()
        with pytest.raises(mr.DownloadError) as refused:
            mr.download(_entry(s.url("https") + "tiny.gguf"), tmp_path / "m",
                        deadline_seconds=SHORT)
        took = time.monotonic() - start
    assert "took longer than 1 seconds" in str(refused.value), refused.value
    assert took < SHORT + SLACK, took
    assert sorted(p.name for p in (tmp_path / "m").iterdir()) == []


def test_model_download_in_time_lands(tls, monkeypatch, tmp_path) -> None:  # noqa: F811
    body = b"GGUF" + b"\0" * 60
    monkeypatch.setenv("SSL_CERT_FILE", str(tls["ca"]))
    raw = b"HTTP/1.1 200 OK\r\nContent-Length: " + str(len(body)).encode() + b"\r\n\r\n" + body
    with Scripted(answer(raw), tls=tls["ctx"]) as s:
        got = mr.download(_entry(s.url("https") + "tiny.gguf", body), tmp_path / "m",
                          deadline_seconds=5)
    assert got.checked_against == "pin" and (tmp_path / "m" / "tiny.gguf").read_bytes() == body
    assert hd._deadline() is None  # the download's deadline ended with it


def test_model_download_client_is_guarded(tls, monkeypatch) -> None:  # noqa: F811
    client = mr._client(5.0, True)
    try:
        assert hd.is_guarded(client)
    finally:
        client.close()


# ------------------------------------------------------------------ the deadline itself

def test_outside_within_nothing_changes() -> None:
    """A guarded client with no deadline set waits as httpx always did (per read only)."""
    def script(conn: socket.socket, stop: threading.Event) -> None:
        _read_request(conn)
        for byte in GOOD:
            conn.sendall(bytes([byte]))
            time.sleep(0.01)
    with Scripted(script) as s:
        with hd.guard(httpx.Client(timeout=PER_READ)) as client:
            assert client.get(s.url()).json() == {"ok": True}


def test_within_nests_keeps_the_earlier_deadline_and_restores() -> None:
    assert hd._deadline() is None
    with hd.within(100):
        outer = hd._deadline()
        with hd.within(1000):
            assert hd._deadline() == outer
        with hd.within(1):
            assert hd._deadline() < outer
        assert hd._deadline() == outer
    assert hd._deadline() is None


def test_within_is_per_thread() -> None:
    seen = []
    with hd.within(1):
        t = threading.Thread(target=lambda: seen.append(hd._deadline()))
        t.start()
        t.join()
    assert seen == [None]


@pytest.mark.parametrize("bad", [0, -1, float("nan")])
def test_within_refuses_a_deadline_that_is_not_positive(bad: float) -> None:
    with pytest.raises(ValueError):
        with hd.within(bad):
            pass


def test_time_left_cuts_the_timeout_and_raises_once_past() -> None:
    assert hd.time_left(7.0, TimeoutError) == 7.0  # no deadline: unchanged
    assert hd.time_left(None, TimeoutError) is None
    with hd.within(2):
        assert 0 < hd.time_left(None, TimeoutError) <= 2
        assert hd.time_left(0.5, TimeoutError) == 0.5
        assert hd.time_left(50, TimeoutError) <= 2
    with hd.within(0.01):
        time.sleep(0.05)
        with pytest.raises(TimeoutError) as late:
            hd.time_left(5, TimeoutError)
    assert "reply-deadline-v1" in str(late.value) and "0.01 seconds" in str(late.value)


def test_guard_covers_proxy_transports_and_is_idempotent(monkeypatch) -> None:
    monkeypatch.setenv("HTTPS_PROXY", "http://127.0.0.1:9")
    client = httpx.Client()
    try:
        real = [t for t in [client._transport, *client._mounts.values()]
                if isinstance(t, httpx.HTTPTransport)]
        assert len(real) >= 2  # the default one and the proxy one
        assert not hd.is_guarded(client)
        hd.guard(client)
        hd.guard(client)
        assert hd.is_guarded(client)
        for t in real:  # wrapped once, not twice
            assert not isinstance(t._pool._network_backend._inner, hd.DeadlineBackend)
    finally:
        client.close()


def test_guard_leaves_in_process_transports_alone() -> None:
    client = httpx.Client(transport=httpx.MockTransport(lambda r: httpx.Response(200)))
    assert hd.guard(client) is client and hd.is_guarded(client)


def test_guard_refuses_rather_than_run_unguarded(monkeypatch) -> None:
    client = httpx.Client()
    try:
        monkeypatch.setattr(client._transport._pool, "_network_backend", None)
        with pytest.raises(hd.DeadlineUnavailable, match="reply-deadline-v1"):
            hd.guard(client)
    finally:
        client.close()
