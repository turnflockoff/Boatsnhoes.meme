"""Request heads whose lines end one way only (`plain-lines-v1`, code audit
hundred-and-seventieth pass).

Shown on 0.5.276 with the real `python -m app.serve`: h11 took a head with bare line feeds
(`\\n` without `\\r`) and folded header lines (a line starting with a space or tab), so
`X-Note: hi\\nX-Operator-Token: <token>`, one line to a reader that splits at CRLF, opened
operator health, and a job was queued with every line ended by `\\n`. Now `python -m app.serve`'s
connection reads each head's raw bytes as h11 takes it from its buffer and answers a bare LF,
a lone CR or a folded line with 400, the connection closed, counted in operator health.
"""
from __future__ import annotations

import json
import socket
import sqlite3
import subprocess
import sys
import time
from collections.abc import Iterator
from pathlib import Path

import h11
import pytest
from uvicorn.protocols.http.h11_impl import H11Protocol

from app import plain_lines, slow_client
from app.slow_client import GuardedH11Protocol
from tests.test_head_size import code, send
from tests.test_input_limits import SUBMITTER, make
from tests.test_slow_client import OPERATOR, _start, _stop, connect, run_server

PROTO = Path(__file__).resolve().parents[1]
PL = plain_lines

H = b"GET /health HTTP/1.1\r\nHost: 127.0.0.1\r\nConnection: close\r\n"
OP_HEALTH = b"GET /v1/operator/health HTTP/1.1\r\nHost: 127.0.0.1\r\n"
TOKEN = OPERATOR.encode()
BODY = json.dumps({"task_type": "demo:sha256", "payload": "hi"}).encode()


def job(eol: bytes = b"\r\n", body: bytes = BODY) -> bytes:
    lines = [b"POST /v1/jobs HTTP/1.1", b"Host: 127.0.0.1",
             b"X-Submitter-Token: " + SUBMITTER.encode(), b"Content-Type: application/json",
             b"Content-Length: %d" % len(body), b"Connection: close"]
    return eol.join(lines) + eol + eol + body


@pytest.fixture(autouse=True)
def _guard_off_after() -> Iterator[None]:
    yield
    slow_client.uninstall()


# -- the rule on its own ----------------------------------------------------------------------

def test_rule_name_and_limit() -> None:
    assert PL.RULE == "plain-lines-v1"
    assert PL.SCAN_LIMIT == 16384


def test_plain_heads_pass() -> None:
    assert PL.problem(H + b"\r\n") is None
    assert PL.problem(H + b"X-A: b\tc\r\nX-B:\r\n\r\n") is None  # tab inside a value is fine
    assert PL.problem(b"\r\n") is None


@pytest.mark.parametrize("raw, word", [
    (b"GET / HTTP/1.1\nHost: a\n\n", "bare LF"),
    (H + b"\n\n", "bare LF"),
    (H[:-2] + b"\n\r\n", "bare LF"),
    (b"\n", "bare LF"),
    (H + b"X-A: b\rc\r\n\r\n", "CR not followed"),
    (H + b"X-A: b\r\r\n\r\n", "CR not followed"),
    (H + b"X-A: b\r\n c\r\n\r\n", "folded"),
    (H + b"X-A: b\r\n\tc\r\n\r\n", "folded"),
    (b" GET / HTTP/1.1\r\n\r\n", "folded"),
    (b"\tX-A: b\r\n\r\n", "folded"),
])
def test_each_shape_is_refused(raw: bytes, word: str) -> None:
    why = PL.problem(raw)
    assert why is not None and word in why


def test_the_reason_never_repeats_what_was_sent() -> None:
    for raw in (H + b"X-Secret: s3cr3t\n\n", H + b"X-Secret: s3cr3t\r\n s3cr3t\r\n\r\n",
                H + b"X-Secret: s3cr3t\rs3cr3t\r\n\r\n"):
        why = PL.problem(raw)
        assert "s3cr3t" not in why and "x-secret" not in why.lower() and len(why) < 80


def test_the_command_prints_the_rule(capsys: pytest.CaptureFixture[str]) -> None:
    assert PL.main([]) == 0
    out = capsys.readouterr().out
    assert "plain-lines-v1" in out and "CRLF" in out and "16384" in out
    assert PL.main(["--help"]) == 0
    assert PL.main(["--nope"]) == 2


def test_python_m_app_plain_lines_runs_with_the_standard_library_only() -> None:
    out = subprocess.run([sys.executable, "-S", "-m", "app.plain_lines"], cwd=PROTO,
                         capture_output=True, text=True, timeout=30)
    assert out.returncode == 0 and "400" in out.stdout


def test_h11_still_has_the_buffer_the_guard_watches() -> None:
    """The guard wraps h11's receive buffer; a newer h11 that renames it must fail here, not
    leave the check off without a word."""
    conn = h11.Connection(h11.SERVER)
    buf = conn._receive_buffer
    assert callable(buf.maybe_extract_lines) and isinstance(buf._data, bytearray)
    buf += b"GET / HTTP/1.1\r\nHost: a\r\n\r\n"
    assert conn._receive_buffer is buf  # += keeps the same object across reads


# -- real servers, raw sockets ----------------------------------------------------------------

REFUSED = {
    "bare LF everywhere": b"GET /health HTTP/1.1\nHost: 127.0.0.1\nConnection: close\n\n",
    "bare LF ends the head": H + b"\n\n",
    "last line ends with a bare LF": H + b"X-A: b\n\n",
    "bare LF after the request line": b"GET /health HTTP/1.1\nHost: 127.0.0.1\r\n"
                                      b"Connection: close\r\n\r\n",
    "LF then CRLF ends the head": H[:-2] + b"\n\r\n",
    "bare LF hides the operator token": (OP_HEALTH + b"X-Note: hi\nX-Operator-Token: " + TOKEN
                                         + b"\r\nConnection: close\r\n\r\n"),
    "folded line": H + b"X-A: b\r\n c\r\n\r\n",
    "folded with a tab": H + b"X-A: b\r\n\tc\r\n\r\n",
    "fold swallows a wrong token": (OP_HEALTH + b"X-Note: hi\r\n X-Operator-Token: wrong\r\n"
                                    b"X-Operator-Token: " + TOKEN
                                    + b"\r\nConnection: close\r\n\r\n"),
    "folded Host": b"GET /health HTTP/1.1\r\nHost: 127.0.0.1\r\n evil.example\r\n"
                   b"Connection: close\r\n\r\n",
    "job with bare LFs": job(b"\n"),
    "lone CR in a value": H + b"X-A: b\rc\r\n\r\n",
}

# Refused by h11 itself before this rule: uvicorn's own 400, kept as a record.
H11_REFUSES = {
    "two spaces in the request line": b"GET  /health HTTP/1.1\r\nHost: 127.0.0.1\r\n\r\n",
    "space before a colon": H + b"X-A : b\r\n\r\n",
    "empty line before the request": b"\r\n" + H + b"\r\n",
}

HONEST = {
    "plain": H + b"\r\n",
    "tab in a value": H + b"X-A: b\tc\r\n\r\n",
    "operator health": OP_HEALTH + b"X-Operator-Token: " + TOKEN + b"\r\nConnection: close\r\n\r\n",
    "job": job(),
    # The body is not part of the head: a JSON body with raw line feeds is still taken.
    "job whose body has bare LFs": job(body=b'{"task_type": "demo:sha256",\n"payload": "hi"}\n'),
}


@pytest.fixture
def guarded(tmp_path: Path) -> Iterator[tuple[int, object]]:
    client = make(tmp_path)
    srv, thread, port = run_server(client.app, slow_client.Limits())
    try:
        yield port, client
    finally:
        srv.should_exit = True
        thread.join(timeout=15)


def jobs(client) -> int:
    with sqlite3.connect(client.app.state.ledger.path) as db:
        return db.execute("SELECT COUNT(*) FROM jobs").fetchone()[0]


def head_of(reply: bytes) -> bytes:
    return reply.partition(b"\r\n\r\n")[0].lower()


@pytest.mark.parametrize("what", list(REFUSED))
def test_guarded_h11_refuses(guarded, what: str) -> None:
    port, client = guarded
    reply = send(port, REFUSED[what])
    assert code(reply) == 400, reply[:300]
    head = head_of(reply)
    assert b"connection: close" in head and b"cache-control: no-store" in head
    body = reply.partition(b"\r\n\r\n")[2]
    assert body.startswith(b"bad request: ") and b"plain-lines-v1" in body
    assert TOKEN not in reply and SUBMITTER.encode() not in reply
    assert jobs(client) == 0
    assert slow_client.snapshot()["cut"]["lines_not_plain"] == 1


@pytest.mark.parametrize("what", list(HONEST))
def test_guarded_h11_takes_honest_requests(guarded, what: str) -> None:
    port, _ = guarded
    assert code(send(port, HONEST[what])) == 200
    assert slow_client.snapshot()["cut"]["lines_not_plain"] == 0


@pytest.mark.parametrize("what", list(H11_REFUSES))
def test_guarded_h11_leaves_h11s_own_refusals_alone(guarded, what: str) -> None:
    port, _ = guarded
    reply = send(port, H11_REFUSES[what])
    assert code(reply) == 400 and b"Invalid HTTP request received." in reply
    assert slow_client.snapshot()["cut"]["lines_not_plain"] == 0


def test_a_crlf_cut_between_reads_is_still_plain(guarded) -> None:
    """The check looks at the finished head, so a CR in one read and its LF in the next is
    the same as one CRLF."""
    port, _ = guarded
    request = H + b"X-A: b\r\n\r\n"
    for cut in (len(H) - 1, len(request) - 1, len(request) - 3):
        with connect(port) as conn:
            conn.sendall(request[:cut])
            time.sleep(0.05)
            conn.sendall(request[cut:])
            conn.settimeout(5)
            got = b""
            try:
                while chunk := conn.recv(65536):
                    got += chunk
            except socket.timeout:
                pass
        assert code(got) == 200, cut


def test_the_connection_is_closed_at_once(guarded) -> None:
    """The refusal closes the connection: nothing after the bad head is read as a request."""
    port, _ = guarded
    with connect(port) as conn:
        conn.sendall(b"GET /health HTTP/1.1\nHost: 127.0.0.1\n\n")
        conn.settimeout(2.0)
        got, closed = b"", False
        try:
            while chunk := conn.recv(65536):
                got += chunk
            closed = True
        except (socket.timeout, ConnectionResetError):
            pass
    assert code(got) == 400 and closed, "still open 2 s after the refusal"


def test_a_bad_head_sent_one_byte_at_a_time_is_refused(guarded) -> None:
    port, _ = guarded
    assert code(send(port, REFUSED["bare LF hides the operator token"], piece=1)) == 400


def test_a_bad_second_request_on_a_kept_alive_connection(guarded) -> None:
    port, _ = guarded
    one = b"GET /health HTTP/1.1\r\nHost: 127.0.0.1\r\n\r\n"
    reply = send(port, one + one + b"GET /health HTTP/1.1\nHost: 127.0.0.1\n\n")
    assert reply.count(b"HTTP/1.1 200 OK") == 2
    assert reply.count(b"HTTP/1.1 400 Bad Request") == 1 and b"plain-lines-v1" in reply


def test_a_whole_head_too_big_to_check_in_one_piece_is_431(guarded) -> None:
    port, _ = guarded
    reply = send(port, H + b"X-A: " + b"a" * 20000 + b"\r\n\r\n")
    assert code(reply) == 431
    assert slow_client.snapshot()["cut"]["head_too_large"] == 1


def test_operator_health_lists_the_count(guarded) -> None:
    port, client = guarded
    send(port, REFUSED["folded line"])
    r = client.get("/v1/operator/health", headers={"X-Operator-Token": OPERATOR})
    assert r.json()["slow_clients"]["cut"]["lines_not_plain"] == 1


def test_plain_h11_still_takes_them_kept_as_a_record(tmp_path: Path) -> None:
    """uvicorn's own h11 connection (plain `uvicorn app.main:app ...`) still splits at a bare
    LF and joins folded lines; only `python -m app.serve`'s connection checks."""
    client = make(tmp_path)
    srv, thread, port = run_server(client.app, None, http=H11Protocol)
    try:
        assert code(send(port, REFUSED["bare LF hides the operator token"])) == 200
        assert code(send(port, REFUSED["fold swallows a wrong token"])) == 200
        assert code(send(port, REFUSED["job with bare LFs"])) == 200
    finally:
        srv.should_exit = True
        thread.join(timeout=15)
    assert jobs(client) == 1


def test_python_m_app_serve(tmp_path: Path) -> None:
    proc, port, log = _start(["-m", "app.serve", "--port", "{port}"], tmp_path,
                             SUBMITTER_TOKEN=SUBMITTER)
    try:
        refused = {what: code(send(port, raw)) for what, raw in REFUSED.items()}
        honest = {what: code(send(port, raw)) for what, raw in HONEST.items()}
    finally:
        _stop(proc, 15)
    assert refused == dict.fromkeys(REFUSED, 400), log.read_text()[-2000:]
    assert honest == dict.fromkeys(HONEST, 200), log.read_text()[-2000:]
    text = log.read_text()
    assert OPERATOR not in text and SUBMITTER not in text
