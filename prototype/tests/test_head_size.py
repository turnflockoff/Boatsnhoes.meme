"""A request head no bigger than any client of ours sends (`head-size-v1`, code audit
hundred-and-sixty-ninth pass).

Shown on 0.5.275 with the real `python -m app.serve`: the same `GET /health` with 2,000
header lines got 200 sent in one piece and 400 sent in 4 KB pieces, a single 100,000-byte
header line got 200 in one piece, and the refusal, when it came, was uvicorn's plain 400
though h11 marks the case 431. Now more than 100 header lines or a head over 8,192 bytes gets
431 from the app under every reader, with the connection closed and before any other guard,
count or token check, and `python -m app.serve` answers 431 (not 400) for a head h11 refuses
as still unfinished past 16 KB.
"""
from __future__ import annotations

import logging
import socket
import subprocess
import sys
import time
from collections.abc import Iterator
from pathlib import Path

import pytest
from uvicorn.protocols.http.h11_impl import H11Protocol
from uvicorn.protocols.http.httptools_impl import HttpToolsProtocol

import demo_worker
from app import head_size, slow_client
from app.slow_client import GuardedH11Protocol
from tests.test_input_limits import SUBMITTER, make
from tests.test_slow_client import OPERATOR, _start, _stop, connect, run_server

PROTO = Path(__file__).resolve().parents[1]
HS = head_size
WORKER = "w" * 80


def scope(headers: list[tuple[bytes, bytes]] | None = None, path: bytes = b"/health",
          query: bytes = b"", method: str = "GET") -> dict:
    return {"type": "http", "method": method, "raw_path": path, "path": path.decode(),
            "query_string": query, "http_version": "1.1",
            "headers": [(b"host", b"127.0.0.1")] + (headers or [])}


@pytest.fixture(autouse=True)
def _guard_off_after() -> Iterator[None]:
    yield
    slow_client.uninstall()


# -- the rule on its own ----------------------------------------------------------------------

def test_rule_name_and_limits() -> None:
    assert HS.RULE == "head-size-v1"
    assert (HS.MAX_HEADER_FIELDS, HS.MAX_HEAD_BYTES, HS.H11_INCOMPLETE_LIMIT) == (100, 8192,
                                                                                 16384)


def test_head_bytes_counts_what_was_sent() -> None:
    wire = b"GET /health?a=1 HTTP/1.1\r\nhost: 127.0.0.1\r\nx-a: bc\r\n\r\n"
    assert HS.head_bytes(scope([(b"x-a", b"bc")], query=b"a=1")) == len(wire)


def test_head_bytes_without_raw_path_or_version() -> None:
    s = scope()
    del s["raw_path"], s["http_version"]
    assert HS.head_bytes(s) == len(b"GET /health HTTP/1.1\r\nhost: 127.0.0.1\r\n\r\n")


def test_a_hundred_lines_pass_and_one_more_is_431() -> None:
    lines = [(b"x-%d" % i, b"1") for i in range(99)]
    assert HS.problem(scope(lines)) is None  # 99 + Host = 100
    status, why = HS.problem(scope(lines + [(b"x-last", b"1")]))
    assert status == 431 and "101 header lines" in why


def test_the_byte_limit_is_exact() -> None:
    base = HS.head_bytes(scope([(b"x-a", b"")]))
    fits = scope([(b"x-a", b"v" * (HS.MAX_HEAD_BYTES - base))])
    assert HS.head_bytes(fits) == HS.MAX_HEAD_BYTES and HS.problem(fits) is None
    over = scope([(b"x-a", b"v" * (HS.MAX_HEAD_BYTES - base + 1))])
    status, why = HS.problem(over)
    assert status == 431 and f"{HS.MAX_HEAD_BYTES + 1} bytes" in why


def test_the_target_counts_toward_the_head() -> None:
    assert HS.problem(scope(query=b"a=" + b"b" * 9000))[0] == 431


def test_the_reason_never_repeats_what_was_sent() -> None:
    _, why = HS.problem(scope([(b"x-secret", b"s3cr3t" * 2000)]))
    assert "s3cr3t" not in why and "x-secret" not in why and len(why) < 120


def test_the_worker_asks_well_inside_the_limits(monkeypatch: pytest.MonkeyPatch) -> None:
    """The real worker's next-job request, with an 80-character id, 16 pinned models and its
    key, as httpx writes it."""
    import httpx
    monkeypatch.setattr(demo_worker, "local_pins", lambda: [f"{i:064x}" for i in range(16)])
    with httpx.Client(base_url="http://127.0.0.1:8000") as client:
        request = client.build_request("POST", "/v1/jobs/next",
                                       params=demo_worker.next_job_params(WORKER),
                                       headers={"Authorization": "Bearer " + "k" * 64})
    s = {"method": request.method, "raw_path": request.url.raw_path.split(b"?")[0],
         "query_string": request.url.query, "http_version": "1.1",
         "headers": list(request.headers.raw)}
    assert HS.problem(s) is None
    assert len(s["headers"]) <= 10
    assert HS.head_bytes(s) < HS.MAX_HEAD_BYTES / 4


def test_the_command_prints_the_limits(capsys: pytest.CaptureFixture[str]) -> None:
    assert HS.main([]) == 0
    out = capsys.readouterr().out
    assert "head-size-v1" in out and "100" in out and "8192" in out and "16384" in out
    assert HS.main(["--help"]) == 0
    assert HS.main(["--nope"]) == 2


def test_python_m_app_head_size_runs() -> None:
    out = subprocess.run([sys.executable, "-m", "app.head_size"], cwd=PROTO,
                         capture_output=True, text=True, timeout=30)
    assert out.returncode == 0 and "431" in out.stdout


# -- through the app --------------------------------------------------------------------------

@pytest.fixture
def client(tmp_path: Path):
    return make(tmp_path)


def many(n: int) -> dict[str, str]:
    return {f"X-{i}": "1" for i in range(n)}


def test_too_many_lines_get_431_with_the_connection_closed(client) -> None:
    r = client.get("/health", headers=many(150))
    assert r.status_code == 431
    assert r.headers["connection"] == "close"
    assert r.headers["cache-control"] == "no-store"  # still wrapped like every reply
    assert "header lines" in r.json()["detail"]


def test_one_huge_line_gets_431(client) -> None:
    r = client.get("/health", headers={"X-A": "a" * 10000})
    assert r.status_code == 431 and "request head is" in r.json()["detail"]


def test_431_comes_before_any_count_or_token_check(client) -> None:
    for _ in range(30):
        r = client.get("/v1/operator/health",
                       headers={"X-Operator-Token": "wrong", **many(120)})
        assert r.status_code == 431
    snap = client.app.state.limiter.snapshot()
    assert snap["tracked_clients"] == 0
    assert snap["since_start"]["auth_failures"] == 0


def test_431_comes_before_the_other_head_guards(client) -> None:
    """A big head that is also odd (two lengths, a coded body) is answered 431: the size is
    checked before any guard reads the header list."""
    r = client.post("/v1/jobs", content=b"{}",
                    headers={"Transfer-Encoding": "chunked", "Content-Encoding": "gzip",
                             **many(120)})
    assert r.status_code == 431


def test_honest_requests_are_unchanged(client) -> None:
    assert client.get("/health").status_code == 200
    assert client.get("/health", headers=many(90)).status_code == 200
    assert client.get("/health", headers={"X-A": "a" * 7000}).status_code == 200
    r = client.post("/v1/jobs", json={"task_type": "demo:sha256", "payload": "hi"},
                    headers={"X-Submitter-Token": SUBMITTER})
    assert r.status_code == 200
    r = client.get("/v1/operator/health", headers={"X-Operator-Token": OPERATOR})
    assert r.status_code == 200


def test_refusals_are_logged_once_and_short(client, caplog: pytest.LogCaptureFixture) -> None:
    caplog.set_level(logging.INFO, logger="bnh")
    client.get("/health", headers={"X-A": "s3cr3t" * 3000})
    access = [r for r in caplog.records if r.name == "bnh.access"]
    assert len(access) == 1 and access[0].status == 431
    warned = [r for r in caplog.records if getattr(r, "rule", None) == HS.RULE]
    assert len(warned) == 1
    assert not any("s3cr3t" in r.getMessage() or "s3cr3t" in str(r.__dict__)
                   for r in caplog.records)


# -- real servers, raw sockets ----------------------------------------------------------------

BASE = b"GET /health HTTP/1.1\r\nHost: 127.0.0.1\r\nConnection: close\r\n"


def lines(n: int) -> bytes:
    return b"".join(b"X-%d: 1\r\n" % i for i in range(n))


def send(port: int, request: bytes, piece: int | None = None) -> bytes:
    """Send `request` in one write, or in `piece`-byte writes with a pause between, and
    return everything the server sent back."""
    with connect(port) as conn:
        try:
            if piece is None:
                conn.sendall(request)
            else:
                for i in range(0, len(request), piece):
                    conn.sendall(request[i:i + piece])
                    time.sleep(0.01)
        except (BrokenPipeError, ConnectionResetError):
            pass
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


CASES = {
    "plain": (BASE + b"\r\n", 200),
    "90 lines": (BASE + lines(90) + b"\r\n", 200),
    "7,000-byte line": (BASE + b"X-A: " + b"a" * 7000 + b"\r\n\r\n", 200),
    "150 lines": (BASE + lines(150) + b"\r\n", 431),
    "2,000 lines (21 KB)": (BASE + lines(2000) + b"\r\n", 431),
    "10,000-byte line": (BASE + b"X-A: " + b"a" * 10000 + b"\r\n\r\n", 431),
    "100,000-byte line": (BASE + b"X-A: " + b"a" * 100000 + b"\r\n\r\n", 431),
}


@pytest.fixture(params=[GuardedH11Protocol, H11Protocol, HttpToolsProtocol],
                ids=["guarded-h11", "h11", "httptools"])
def server(request: pytest.FixtureRequest, tmp_path: Path) -> Iterator[tuple[int, object]]:
    srv, thread, port = run_server(make(tmp_path).app, None, http=request.param)
    try:
        yield port, request.param
    finally:
        srv.should_exit = True
        thread.join(timeout=15)


def allowed(proto: object, request: bytes, expected: int) -> set[int]:
    """The answers a reader can give. Plain uvicorn h11 (not what `python -m app.serve` runs)
    refuses a head still unfinished past 16 KB with its own 400 before the app sees it, so for
    a head that big its answer depends on how the network hands the bytes over: 431 when the
    whole head arrives in one read, 400 when it arrives in pieces (`h11-delivery-v1`). CI saw
    the 100,000-byte line split once on 0.5.279. Every other reader, and every smaller head,
    has exactly one right answer."""
    if proto is H11Protocol and expected == 431 and len(request) > HS.H11_INCOMPLETE_LIMIT:
        return {400, 431}
    return {expected}


def check(reply: bytes, ok: set[int]) -> None:
    assert code(reply) in ok, reply[:300]
    if code(reply) == 431:
        assert b"connection: close" in reply.lower()
    elif code(reply) == 400:
        assert b"Invalid HTTP request received." in reply


@pytest.mark.parametrize("what", list(CASES))
def test_one_piece(server, what: str) -> None:
    port, proto = server
    request, expected = CASES[what]
    check(send(port, request), allowed(proto, request, expected))


def test_only_plain_h11_and_only_past_16kb_may_vary() -> None:
    big = CASES["100,000-byte line"][0]
    small = CASES["10,000-byte line"][0]
    assert allowed(H11Protocol, big, 431) == {400, 431}
    assert allowed(H11Protocol, CASES["2,000 lines (21 KB)"][0], 431) == {400, 431}
    assert allowed(H11Protocol, small, 431) == {431}
    assert allowed(H11Protocol, CASES["plain"][0], 200) == {200}
    for proto in (GuardedH11Protocol, HttpToolsProtocol):
        assert allowed(proto, big, 431) == {431}


@pytest.mark.parametrize("piece", [None, 50000])
def test_plain_h11_100kb_line_passes_however_it_arrives(tmp_path: Path, piece) -> None:
    """The 0.5.279 CI failure, made to happen on purpose: the same 100,000-byte line in two
    50 KB writes reaches plain h11 in pieces and gets its 400. The check accepts both."""
    request, expected = CASES["100,000-byte line"]
    srv, thread, port = run_server(make(tmp_path).app, None, http=H11Protocol)
    try:
        reply = send(port, request, piece=piece)
    finally:
        srv.should_exit = True
        thread.join(timeout=15)
    check(reply, allowed(H11Protocol, request, expected))
    if piece:
        assert code(reply) == 400


@pytest.mark.parametrize("what", list(CASES))
def test_guarded_h11_in_4kb_pieces_answers_the_same(tmp_path: Path, what: str) -> None:
    """How the network cuts a head into pieces no longer changes the answer."""
    srv, thread, port = run_server(make(tmp_path).app, None)
    try:
        request, expected = CASES[what]
        assert code(send(port, request, piece=4000)) == expected
    finally:
        srv.should_exit = True
        thread.join(timeout=15)


def test_plain_h11_in_pieces_was_a_400_kept_as_a_record(tmp_path: Path) -> None:
    """uvicorn's own h11 connection answers a head unfinished past 16 KB with a plain 400 and
    no Date; `python -m app.serve`'s connection answers 431."""
    request = CASES["2,000 lines (21 KB)"][0]
    srv, thread, port = run_server(make(tmp_path).app, None, http=H11Protocol)
    try:
        reply = send(port, request, piece=4000)
    finally:
        srv.should_exit = True
        thread.join(timeout=15)
    assert code(reply) == 400 and b"Invalid HTTP request received." in reply


def test_guarded_h11_431_for_an_unfinished_head_is_counted(tmp_path: Path) -> None:
    srv, thread, port = run_server(make(tmp_path).app, slow_client.Limits())
    try:
        reply = send(port, BASE + b"X-A: " + b"a" * 20000, piece=4000)  # never finished
    finally:
        srv.should_exit = True
        thread.join(timeout=15)
    assert code(reply) == 431
    head, _, body = reply.partition(b"\r\n\r\n")
    assert b"connection: close" in head.lower() and b"cache-control: no-store" in head.lower()
    length = next(h for h in head.split(b"\r\n") if h.lower().startswith(b"content-length"))
    assert b"16384" in body and len(body) == int(length.split(b":")[1])
    assert slow_client.snapshot()["cut"]["head_too_large"] >= 1


def test_guarded_h11_other_bad_requests_keep_uvicorns_400(tmp_path: Path) -> None:
    srv, thread, port = run_server(make(tmp_path).app, None)
    try:
        reply = send(port, b"GET /health HTTP/1.1\r\nHost: a\r\nbad header\r\n\r\n")
    finally:
        srv.should_exit = True
        thread.join(timeout=15)
    assert code(reply) == 400 and b"Invalid HTTP request received." in reply


def test_a_connection_keeps_working_after_a_small_honest_request(tmp_path: Path) -> None:
    """The wrapped h11 reader still reads kept-alive requests one after another."""
    srv, thread, port = run_server(make(tmp_path).app, None)
    try:
        with connect(port) as conn:
            one = b"GET /health HTTP/1.1\r\nHost: 127.0.0.1\r\n\r\n"
            conn.sendall(one + one + BASE + b"\r\n")
            conn.settimeout(5)
            got = b""
            try:
                while chunk := conn.recv(65536):
                    got += chunk
            except socket.timeout:
                pass
    finally:
        srv.should_exit = True
        thread.join(timeout=15)
    assert got.count(b"HTTP/1.1 200 OK") == 3


def test_python_m_app_serve(tmp_path: Path) -> None:
    proc, port, log = _start(["-m", "app.serve", "--port", "{port}"], tmp_path,
                             SUBMITTER_TOKEN=SUBMITTER)
    try:
        one = {what: code(send(port, request)) for what, (request, _) in CASES.items()}
        split = {what: code(send(port, request, piece=4000))
                 for what, (request, _) in CASES.items()}
    finally:
        _stop(proc, 15)
    want = {what: expected for what, (_, expected) in CASES.items()}
    assert one == want, log.read_text()[-2000:]
    assert split == want, log.read_text()[-2000:]
    text = log.read_text()
    assert "a" * 100 not in text
    assert max(len(entry) for entry in text.splitlines()) < 600
