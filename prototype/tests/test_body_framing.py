"""A body whose length is given two ways (`one-frame-v1`, code audit, 149th pass).

The last two passes asked "do two readers of the same request see the same request?" of the
JSON body (0.5.254) and of the query string and headers (0.5.255). This pass asks it of the
request's *edges*: where one request's body ends and the next request begins.

HTTP/1.1 has two ways to say how long a body is: `Content-Length: 43`, or
`Transfer-Encoding: chunked` (the body comes in pieces, each with its own length, ending
with a zero-length piece). A request that carries BOTH is the classic "request smuggling"
setup: a proxy in front that trusts `Content-Length` and a server behind it that trusts
`Transfer-Encoding` cut the same bytes into different requests, so bytes the proxy thought
were body become a second request the proxy never checked.

Shown on 0.5.255 with a real uvicorn server:

  * h11 parser: `POST /v1/jobs` with `Content-Length: 4` and `Transfer-Encoding: chunked`
    got 200 (read as chunked), and the connection stayed open: a request pipelined after it
    was answered too. A proxy trusting `Content-Length: 4` would have seen a different body
    and treated the rest as part of the same request;
  * httptools parser (uvicorn's default when installed): `Transfer-Encoding: gzip, chunked`
    got 200 and the coordinator read the bytes as plain JSON, while anything honouring the
    `gzip` would have unzipped them first.

Now any request with both headers, a `Transfer-Encoding` other than plain `chunked`, the
header twice, or `Transfer-Encoding` on HTTP/1.0 is refused with 400 and the connection is
closed, before the rate limiter, any route, token check or ledger write, so nothing after
it on that connection is read as a request.
"""
from __future__ import annotations

import socket
import threading
import time
from collections.abc import Iterator
from pathlib import Path

import pytest
import uvicorn

from app import body_framing
from app.config import Settings
from app.main import create_app
from fastapi.testclient import TestClient
from tests.auth_helpers import OPERATOR
from tests.test_input_limits import SUBMITTER, T0, job_count, make

BODY = b'{"task_type":"demo:sha256","payload":"hi"}'
CHUNKED = f"{len(BODY):x}".encode() + b"\r\n" + BODY + b"\r\n0\r\n\r\n"
SUB = [("X-Submitter-Token", SUBMITTER), ("Content-Type", "application/json")]


def scope(headers: list[tuple[bytes, bytes]], version: str = "1.1") -> dict:
    return {"type": "http", "http_version": version, "headers": headers}


# -- the rule ---------------------------------------------------------------------------------

def test_both_lengths_are_named() -> None:
    why = body_framing.problem(scope([(b"content-length", b"4"),
                                      (b"transfer-encoding", b"chunked")]))
    assert why is not None
    assert "Content-Length" in why and "Transfer-Encoding" in why


def test_both_lengths_in_any_case_and_order() -> None:
    assert body_framing.problem(scope([(b"Transfer-Encoding", b"Chunked"),
                                       (b"Content-Length", b"43")])) is not None


@pytest.mark.parametrize("value", [b"gzip, chunked", b"chunked, chunked", b"identity",
                                   b"xchunked", b"gzip", b"", b"chunked;q=1", b"chunk ed",
                                   b"deflate,chunked"])
def test_only_plain_chunked_is_accepted(value: bytes) -> None:
    why = body_framing.problem(scope([(b"transfer-encoding", value)]))
    assert why is not None
    assert "chunked" in why


@pytest.mark.parametrize("value", [b"chunked", b"Chunked", b"CHUNKED", b" chunked\t"])
def test_plain_chunked_alone_is_fine(value: bytes) -> None:
    assert body_framing.problem(scope([(b"transfer-encoding", value)])) is None


def test_transfer_encoding_twice_is_named() -> None:
    why = body_framing.problem(scope([(b"transfer-encoding", b"chunked"),
                                      (b"transfer-encoding", b"chunked")]))
    assert why is not None and "twice" in why


def test_transfer_encoding_on_http_1_0_is_refused() -> None:
    why = body_framing.problem(scope([(b"transfer-encoding", b"chunked")], version="1.0"))
    assert why is not None and "HTTP/1.0" in why


@pytest.mark.parametrize("headers", [[], [(b"content-length", b"43")],
                                     [(b"content-type", b"application/json")]])
def test_one_length_or_none_is_fine(headers: list[tuple[bytes, bytes]]) -> None:
    assert body_framing.problem(scope(headers)) is None
    assert body_framing.problem(scope(headers, version="1.0")) is None


def test_a_strange_value_is_shown_safely_and_cut() -> None:
    why = body_framing.problem(scope([(b"transfer-encoding",
                                       b"\x1b[31mred\xff" + b"g" * 500)]))
    assert why is not None
    assert "\x1b" not in why and "\xff" not in why
    assert len(why) < 200


# -- through the app --------------------------------------------------------------------------

def test_both_lengths_queue_nothing_and_close_the_connection(tmp_path: Path) -> None:
    client = make(tmp_path)
    r = client.post("/v1/jobs", content=BODY,
                    headers=SUB + [("Transfer-Encoding", "chunked")])
    assert r.status_code == 400, r.text
    assert "Content-Length" in r.json()["detail"]
    assert r.headers.get("connection", "").lower() == "close"
    assert job_count(client) == 0


def test_refused_before_the_rate_limiter_and_the_token_check(tmp_path: Path) -> None:
    """No bucket is used and no token is looked at, so it never counts as a failed login."""
    settings = Settings(database_path=tmp_path / "db.sqlite3", operator_token=OPERATOR,
                        auth_failure_limit=1, rate_limit_per_minute=2, audit_rate=0.0,
                        audit_rate_new=0.0, audit_rate_suspect=0.0)
    client = TestClient(create_app(settings, clock=lambda: T0),
                        base_url="http://127.0.0.1:8000")
    for _ in range(5):
        r = client.post("/v1/operator/pause", content=b"{}",
                        headers=[("X-Operator-Token", "wrong-token-wrong-token-wrong"),
                                 ("Transfer-Encoding", "chunked")])
        assert r.status_code == 400, r.text
    assert client.get("/v1/operator/health",
                      headers=[("X-Operator-Token", OPERATOR)]).status_code == 200


def test_health_is_not_exempt(tmp_path: Path) -> None:
    client = make(tmp_path)
    r = client.get("/health", headers=[("Content-Length", "0"),
                                       ("Transfer-Encoding", "chunked")])
    assert r.status_code == 400


def test_honest_requests_still_work(tmp_path: Path) -> None:
    client = make(tmp_path)
    assert client.post("/v1/jobs", content=BODY, headers=SUB).status_code == 200
    assert client.get("/health").status_code == 200
    assert job_count(client) == 1


# -- a real server, both of uvicorn's parsers --------------------------------------------------

@pytest.fixture(params=["h11", "httptools"])
def server(tmp_path: Path, request: pytest.FixtureRequest) -> Iterator[tuple[int, TestClient]]:
    client = make(tmp_path)
    sock = socket.socket()
    sock.bind(("127.0.0.1", 0))
    port = sock.getsockname()[1]
    sock.close()
    srv = uvicorn.Server(uvicorn.Config(client.app, host="127.0.0.1", port=port,
                                        log_level="error", http=request.param))
    thread = threading.Thread(target=srv.run, daemon=True)
    thread.start()
    deadline = time.monotonic() + 10
    while not srv.started:
        assert time.monotonic() < deadline, "uvicorn did not start"
        time.sleep(0.02)
    try:
        yield port, client
    finally:
        srv.should_exit = True
        thread.join(timeout=10)


def send_raw(port: int, data: bytes) -> bytes:
    """Everything the server sends back before it closes or goes quiet for 2 s."""
    out = b""
    with socket.create_connection(("127.0.0.1", port), timeout=2) as conn:
        conn.sendall(data)
        try:
            while chunk := conn.recv(65536):
                out += chunk
        except socket.timeout:
            pass
    return out


def statuses(raw: bytes) -> list[int]:
    found = []
    for part in raw.split(b"HTTP/1.1 ")[1:]:
        found.append(int(part[:3]))
    return found


def post(headers: bytes, body: bytes, version: bytes = b"HTTP/1.1") -> bytes:
    return (b"POST /v1/jobs " + version + b"\r\nHost: 127.0.0.1\r\n"
            b"X-Submitter-Token: " + SUBMITTER.encode() + b"\r\n"
            b"Content-Type: application/json\r\n" + headers + b"\r\n" + body)


SECOND = post(b"Content-Length: " + str(len(BODY)).encode() + b"\r\nConnection: close\r\n",
              BODY)


def test_a_real_server_reads_nothing_after_two_lengths(server) -> None:
    """The smuggling shape: CL says 4 bytes, TE says chunked, a second job request follows.
    Before the fix the h11 parser answered 200 twice and queued two jobs."""
    port, client = server
    raw = send_raw(port, post(b"Content-Length: 4\r\nTransfer-Encoding: chunked\r\n",
                              CHUNKED) + SECOND)
    assert statuses(raw) == [400], raw[:300]
    assert job_count(client) == 0


def test_a_real_server_refuses_a_coding_it_does_not_apply(server) -> None:
    port, client = server
    raw = send_raw(port, post(b"Transfer-Encoding: gzip, chunked\r\nConnection: close\r\n",
                              CHUNKED))
    assert statuses(raw) == [400], raw[:300]
    assert job_count(client) == 0


def test_a_real_server_refuses_plain_chunked_and_still_takes_content_length(server) -> None:
    """Plain chunked was taken here until 0.5.258; `length-only-v1` (tests/test_length_only.py)
    now answers it 411 and hangs up, because a chunked body can carry header lines after it
    that httptools adds to the request's headers. A Content-Length request still works."""
    port, client = server
    raw = send_raw(port, post(b"Transfer-Encoding: chunked\r\n", CHUNKED) + SECOND)
    assert statuses(raw) == [411], raw[:300]
    assert job_count(client) == 0
    assert statuses(send_raw(port, SECOND)) == [200]
    assert job_count(client) == 1
