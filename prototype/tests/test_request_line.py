"""A request line the coordinator knows, short enough to log (`request-line-v1`, code audit
hundred-and-sixty-eighth pass).

Shown on 0.5.274 with the real `python -m app.serve`: a 14,000-character method got 405 and
a 14,212-byte access-log line, a 14,000-letter path got 404 and a 14,209-byte line, and
`get /health` (methods are case-sensitive) or `FOO /health` got 405 as if the method were
known. Now an unknown method gets 501, a path over 256 bytes or a query over 2,048 bytes gets
414, both with the connection closed and before any count or token check, and the access log
never holds more than 60 characters of an unknown method or an overlong path.
"""
from __future__ import annotations

import json
import logging
import socket
import subprocess
import sys
from collections.abc import Iterator
from pathlib import Path

import pytest
from uvicorn.protocols.http.h11_impl import H11Protocol
from uvicorn.protocols.http.httptools_impl import HttpToolsProtocol

import demo_worker
from app import observability, request_line, slow_client
from app.slow_client import GuardedH11Protocol
from tests.test_input_limits import SUBMITTER, make
from tests.test_slow_client import _start, _stop, connect, run_server

PROTO = Path(__file__).resolve().parents[1]
RL = request_line

PIN = "a" * 64
WORKER = "w" * 80  # the longest worker id registration accepts


def scope(method: str = "GET", path: bytes = b"/health", query: bytes = b"") -> dict:
    return {"type": "http", "method": method, "raw_path": path,
            "path": path.decode("latin-1"), "query_string": query}


@pytest.fixture(autouse=True)
def _guard_off_after() -> Iterator[None]:
    yield
    slow_client.uninstall()


# -- the rule on its own ----------------------------------------------------------------------

def test_rule_name_and_limits() -> None:
    assert RL.RULE == "request-line-v1"
    assert RL.KNOWN_METHODS == {"GET", "HEAD", "POST", "PUT", "DELETE", "CONNECT", "OPTIONS",
                                "TRACE", "PATCH"}
    assert (RL.MAX_PATH_BYTES, RL.MAX_QUERY_BYTES, RL.LOGGED_CHARS) == (256, 2048, 60)


@pytest.mark.parametrize("method", sorted(RL.KNOWN_METHODS))
def test_known_methods_pass(method: str) -> None:
    assert RL.problem(scope(method)) is None


@pytest.mark.parametrize("method", ["get", "Get", "post", "head", "FOO", "PROPFIND",
                                    "GET2", "X" * 5000, "", "M-SEARCH"])
def test_any_other_method_is_501(method: str) -> None:
    status, why = RL.problem(scope(method))
    assert status == 501
    assert "case-sensitive" in why
    assert len(why) < 200  # never the whole method


def test_the_longest_paths_and_queries_we_serve_pass() -> None:
    assert RL.problem(scope("POST", f"/v1/workers/{WORKER}/revoke".encode())) is None
    assert RL.problem(scope("GET", b"/" + b"a" * 255)) is None
    pins = ",".join([PIN] * 16).replace(",", "%2C")
    query = f"worker_id={WORKER}&pins={pins}".encode()
    assert len(query) < RL.MAX_QUERY_BYTES
    assert RL.problem(scope("POST", b"/v1/jobs/next", query)) is None
    assert RL.problem(scope("GET", b"/v1/ledger", b"a=" + b"b" * 2046)) is None


def test_a_long_path_or_query_is_414() -> None:
    status, why = RL.problem(scope("GET", b"/" + b"a" * 256))
    assert status == 414 and "257 bytes" in why
    status, why = RL.problem(scope("GET", b"/health", b"a=" + b"b" * 2047))
    assert status == 414 and "2049 bytes" in why and "query" in why


def test_the_method_is_checked_before_the_length() -> None:
    assert RL.problem(scope("FOO", b"/" + b"a" * 500))[0] == 501


def test_without_raw_path_the_decoded_path_is_measured() -> None:
    s = scope("GET", b"/" + b"a" * 300)
    del s["raw_path"]
    assert RL.problem(s)[0] == 414


def test_logged_method_and_path() -> None:
    assert RL.logged_method("POST") == "POST"
    assert RL.logged_method("get") == "get"
    long = RL.logged_method("X" * 5000)
    assert long.startswith("X" * 20 + "...") and "5000 chars" in long and len(long) < 40
    assert RL.logged_path("/v1/jobs/next") == "/v1/jobs/next"
    # A short strange path is logged whole: the log formatter makes it safe (log-screen).
    assert RL.logged_path("/v1/jobs/\x9b2J") == "/v1/jobs/\x9b2J"
    cut = RL.logged_path("/" + "a" * 14000)
    assert cut.startswith("/" + "a" * 59 + "...") and "14001 chars" in cut and len(cut) < 90
    assert RL.logged_path("/\x00" * 200).count("?") == 30  # control characters never shown


def test_the_worker_asks_well_inside_the_limits(monkeypatch: pytest.MonkeyPatch) -> None:
    """The real worker's next-job request, with an 80-character id and 16 pinned models,
    as httpx writes it."""
    import httpx
    monkeypatch.setattr(demo_worker, "local_pins", lambda: [f"{i:064x}" for i in range(16)])
    request = httpx.Request("POST", "http://127.0.0.1:8000/v1/jobs/next",
                            params=demo_worker.next_job_params(WORKER))
    assert len(request.url.raw_path.split(b"?")[0]) < RL.MAX_PATH_BYTES
    assert len(request.url.query) < RL.MAX_QUERY_BYTES * 0.7


def test_the_command_prints_the_limits(capsys: pytest.CaptureFixture[str]) -> None:
    assert RL.main([]) == 0
    out = capsys.readouterr().out
    assert "request-line-v1" in out and "256" in out and "2048" in out
    assert RL.main(["--help"]) == 0
    assert RL.main(["--nope"]) == 2


# -- through the app (test client: httpx writes methods in capitals) --------------------------

@pytest.fixture
def client(tmp_path: Path):
    return make(tmp_path)


def test_an_unknown_method_gets_501_with_the_connection_closed(client) -> None:
    r = client.request("FOO", "/health")
    assert r.status_code == 501
    assert r.headers["connection"] == "close"
    assert "allow" not in r.headers
    assert "not one this server knows" in r.json()["detail"]
    assert r.headers["cache-control"] == "no-store"  # still wrapped like every reply


@pytest.mark.parametrize("method", ["PUT", "DELETE", "OPTIONS", "TRACE", "PATCH"])
def test_known_but_unserved_methods_still_get_405_with_allow(client, method: str) -> None:
    r = client.request(method, "/health")
    assert r.status_code == 405
    assert {m.strip() for m in r.headers["allow"].split(",")} == {"GET", "HEAD"}


def test_long_targets_get_414_before_any_token_check(client) -> None:
    r = client.get("/" + "a" * 300)
    assert r.status_code == 414 and r.headers["connection"] == "close"
    r = client.get("/v1/operator/health", params={"x": "y" * 3000},
                   headers={"X-Operator-Token": "wrong"})
    assert r.status_code == 414
    # Neither counted nor taken as a failed login: refused before the limiter saw them.
    snap = client.app.state.limiter.snapshot()
    assert snap["tracked_clients"] == 0
    assert snap["since_start"]["auth_failures"] == 0


def test_honest_requests_are_unchanged(client) -> None:
    assert client.get("/health").status_code == 200
    assert client.head("/health").status_code == 200
    pins = ",".join([PIN] * 16)
    r = client.post("/v1/jobs/next", params={"worker_id": WORKER, "pins": pins})
    assert r.status_code == 401  # no key; but read, not refused as too long
    r = client.post("/v1/jobs", json={"task_type": "demo:sha256", "payload": "hi"},
                    headers={"X-Submitter-Token": SUBMITTER})
    assert r.status_code == 200


def test_refusals_are_logged_short(client, caplog: pytest.LogCaptureFixture) -> None:
    caplog.set_level(logging.INFO, logger="bnh")
    client.request("X" * 5000, "/health")
    client.get("/" + "a" * 7000)  # under head-size-v1's 8,192-byte head
    client.get("/" + "b" * 200 + "%2F")  # short enough: refused by plain-path-v1 instead
    fmt = observability.JsonFormatter()
    lines = [fmt.format(r) for r in caplog.records if r.name == "bnh.access"]
    assert len(lines) == 3
    # At most a 256-byte path plus the usual fields; before, 14,000+ bytes.
    assert all(len(line) < 600 for line in lines), [len(line) for line in lines]
    seen = [json.loads(line) for line in lines]
    assert [s["status"] for s in seen] == [501, 414, 400]
    assert "5000 chars" in seen[0]["method"] and "7001 chars" in seen[1]["path"]


# -- real servers, raw sockets ----------------------------------------------------------------

def raw(port: int, request: bytes) -> bytes:
    with connect(port) as conn:
        conn.sendall(request)
        conn.settimeout(5)
        got = b""
        try:
            while chunk := conn.recv(65536):
                got += chunk
        except (socket.timeout, ConnectionResetError):
            pass
    return got


def code(reply: bytes) -> int:
    return int(reply.split(b" ", 2)[1])


def line(method: bytes, target: bytes, close: bool = False) -> bytes:
    """A request line; `close` for the ones the server would otherwise keep open."""
    end = b"Connection: close\r\n" if close else b""
    return method + b" " + target + b" HTTP/1.1\r\nHost: 127.0.0.1\r\n" + end + b"\r\n"


H11_CASES = {
    "lower-case get": (line(b"get", b"/health"), 501),
    "mixed-case Get": (line(b"Get", b"/health"), 501),
    "made-up method": (line(b"FOO", b"/health"), 501),
    # 7,000, not 0.5.274's 14,000: a head over 8,192 bytes now gets 431 first (head-size-v1).
    "7,000-character method": (line(b"X" * 7000, b"/health"), 501),
    "7,000-letter path": (line(b"GET", b"/" + b"a" * 7000), 414),
    "3,000-byte query": (line(b"GET", b"/health?a=" + b"b" * 3000), 414),
    "PUT (known, not served)": (line(b"PUT", b"/health", close=True), 405),
    "GET /health": (line(b"GET", b"/health", close=True), 200),
}


@pytest.fixture(params=[GuardedH11Protocol, H11Protocol], ids=["guarded-h11", "h11"])
def h11_server(request: pytest.FixtureRequest, tmp_path: Path) -> Iterator[int]:
    srv, thread, port = run_server(make(tmp_path).app, None, http=request.param)
    try:
        yield port
    finally:
        srv.should_exit = True
        thread.join(timeout=15)


@pytest.mark.parametrize("what", sorted(H11_CASES))
def test_h11_readers(h11_server: int, what: str) -> None:
    request, expected = H11_CASES[what]
    reply = raw(h11_server, request)
    assert code(reply) == expected, reply[:300]
    if expected in (414, 501):
        assert b"connection: close" in reply.lower()


def test_httptools_refuses_unknown_methods_itself_and_we_refuse_long_targets(
        tmp_path: Path) -> None:
    """httptools only knows a fixed list of methods and answers 400 to the rest before the
    app runs (kept as a record); a long target reaches the app and gets 414."""
    srv, thread, port = run_server(make(tmp_path).app, None, http=HttpToolsProtocol)
    try:
        assert code(raw(port, line(b"get", b"/health"))) == 400
        assert code(raw(port, line(b"FOO", b"/health"))) == 400
        assert code(raw(port, line(b"PROPFIND", b"/health"))) == 501  # known to httptools
        assert code(raw(port, line(b"GET", b"/" + b"a" * 7000))) == 414
        assert code(raw(port, line(b"GET", b"/health?a=" + b"b" * 3000))) == 414
        assert code(raw(port, line(b"GET", b"/health", close=True))) == 200
    finally:
        srv.should_exit = True
        thread.join(timeout=15)


def test_python_m_app_serve_writes_no_long_log_lines(tmp_path: Path) -> None:
    proc, port, log = _start(["-m", "app.serve", "--port", "{port}"], tmp_path,
                             SUBMITTER_TOKEN=SUBMITTER)
    try:
        seen = {what: code(raw(port, request)) for what, (request, _) in H11_CASES.items()}
    finally:
        _stop(proc, 15)
    assert seen == {what: expected for what, (_, expected) in H11_CASES.items()}, \
        log.read_text()[-2000:]
    text = log.read_text()
    assert "XXXXXXXXXXXXXXXXXXXXXXXXX" not in text and "a" * 100 not in text
    longest = max(len(entry) for entry in text.splitlines())
    assert longest < 600, longest


def test_python_m_app_request_line_runs() -> None:
    out = subprocess.run([sys.executable, "-m", "app.request_line"], cwd=PROTO,
                         capture_output=True, text=True, timeout=30)
    assert out.returncode == 0 and "501" in out.stdout
