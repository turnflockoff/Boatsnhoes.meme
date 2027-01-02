"""A request body only with a Content-Length (`length-only-v1`, code audit, 151st pass).

The last five passes asked "do two readers of the same request see the same request?" of
the JSON body (0.5.254), the query string and headers (0.5.255), where the body ends
(0.5.256) and the path (0.5.257). This pass asks it of what can come AFTER the body.

A chunked body (`Transfer-Encoding: chunked`) may end with a "trailer": more header lines
sent after the last piece of the body. Shown on 0.5.257 with a real uvicorn server:

  * httptools parser (uvicorn's default when installed): trailer lines were added to the
    request's own headers. `POST /v1/jobs` with NO submitter token in its headers and
    `X-Submitter-Token` sent after the body got 200 and queued a job. A proxy in front
    checking (or stripping) the token among the headers never saw it;
  * h11 parser: the same request got 403; h11 drops trailer lines.

httptools reads the whole packet, trailer included, before the coordinator's code runs, so
the trailer lines arrive looking exactly like ordinary headers: nothing inside the app can
tell them apart. Only a chunked body can carry a trailer, and no client of ours sends one,
so now any `Transfer-Encoding` is refused with 411 Length Required and the connection is
closed, before the browser guard, the rate limiter, any route, token check or ledger write.
"""
from __future__ import annotations

import socket
import threading
import time
from collections.abc import Iterator
from pathlib import Path

import pytest
import uvicorn

from app import length_only
from app.config import Settings
from app.main import create_app
from fastapi.testclient import TestClient
from tests.auth_helpers import OPERATOR
from tests.test_input_limits import SUBMITTER, T0, job_count, make

BODY = b'{"task_type":"demo:sha256","payload":"hi"}'
SUB = [("X-Submitter-Token", SUBMITTER), ("Content-Type", "application/json")]


def scope(headers: list[tuple[bytes, bytes]], version: str = "1.1") -> dict:
    return {"type": "http", "http_version": version, "headers": headers}


# -- the rule ---------------------------------------------------------------------------------

@pytest.mark.parametrize("value", [b"chunked", b"Chunked", b"CHUNKED", b" chunked\t"])
def test_a_chunked_body_is_named(value: bytes) -> None:
    why = length_only.problem(scope([(b"transfer-encoding", value)]))
    assert why is not None
    assert "Content-Length" in why and "chunked" in why


def test_the_header_name_in_any_case() -> None:
    assert length_only.problem(scope([(b"Transfer-Encoding", b"chunked")])) is not None


def test_any_transfer_coding_is_named() -> None:
    """one-frame-v1 already refuses these with 400 first; this rule covers them too."""
    for value in (b"gzip, chunked", b"identity", b""):
        assert length_only.problem(scope([(b"transfer-encoding", value)])) is not None


@pytest.mark.parametrize("headers", [[], [(b"content-length", b"43")],
                                     [(b"content-type", b"application/json")],
                                     [(b"te", b"trailers")]])
def test_a_content_length_or_no_body_is_fine(headers: list[tuple[bytes, bytes]]) -> None:
    assert length_only.problem(scope(headers)) is None
    assert length_only.problem(scope(headers, version="1.0")) is None


def test_the_reason_is_short_and_plain() -> None:
    why = length_only.problem(scope([(b"transfer-encoding", b"chunked")]))
    assert why is not None and len(why) < 200
    assert why.isascii() and why.isprintable()


# -- through the app --------------------------------------------------------------------------

def test_chunked_beside_a_length_is_still_the_both_lengths_refusal(tmp_path: Path) -> None:
    client = make(tmp_path)
    r = client.post("/v1/jobs", content=BODY,
                    headers=[("X-Submitter-Token", SUBMITTER),
                             ("Content-Type", "application/json"),
                             ("Transfer-Encoding", "chunked")])
    # The test client adds its own Content-Length too, so build the request by hand below
    # for the plain case; here both are set and one-frame-v1 answers first with 400.
    assert r.status_code == 400, r.text
    assert job_count(client) == 0


def _app_call(client: TestClient, method: str, path: str,
              headers: list[tuple[bytes, bytes]]) -> tuple[int, dict[bytes, bytes], bytes]:
    """Call the ASGI app directly, so no Content-Length is added behind our back."""
    import anyio

    sent: list[dict] = []
    chunks = [{"type": "http.request", "body": BODY, "more_body": False}]

    async def receive() -> dict:
        return chunks.pop(0) if chunks else {"type": "http.disconnect"}

    async def send(message: dict) -> None:
        sent.append(message)

    raw_path = path.encode()
    s = {"type": "http", "asgi": {"version": "3.0"}, "http_version": "1.1",
         "method": method, "scheme": "http", "path": path, "raw_path": raw_path,
         "query_string": b"", "root_path": "", "server": ("127.0.0.1", 8000),
         "client": ("127.0.0.1", 50000),
         "headers": [(b"host", b"127.0.0.1:8000")] + headers}
    anyio.run(client.app, s, receive, send)
    start = next(m for m in sent if m["type"] == "http.response.start")
    body = b"".join(m.get("body", b"") for m in sent if m["type"] == "http.response.body")
    return start["status"], {k.lower(): v for k, v in start["headers"]}, body


CHUNKED_SUB = [(b"x-submitter-token", SUBMITTER.encode()),
               (b"content-type", b"application/json"),
               (b"transfer-encoding", b"chunked")]


def test_plain_chunked_queues_nothing(tmp_path: Path) -> None:
    client = make(tmp_path)
    status, headers, body = _app_call(client, "POST", "/v1/jobs", CHUNKED_SUB)
    assert status == 411, body
    assert b"Content-Length" in body
    assert headers.get(b"connection", b"").lower() == b"close"
    assert job_count(client) == 0


def test_refused_before_the_rate_limiter_and_the_token_check(tmp_path: Path) -> None:
    """No bucket is used and no token is looked at, so it never counts as a failed login."""
    settings = Settings(database_path=tmp_path / "db.sqlite3", operator_token=OPERATOR,
                        auth_failure_limit=1, rate_limit_per_minute=2, audit_rate=0.0,
                        audit_rate_new=0.0, audit_rate_suspect=0.0)
    client = TestClient(create_app(settings, clock=lambda: T0),
                        base_url="http://127.0.0.1:8000")
    for _ in range(5):
        status, _, body = _app_call(client, "POST", "/v1/operator/pause",
                                    [(b"x-operator-token", b"wrong-token-wrong-token-wrong"),
                                     (b"transfer-encoding", b"chunked")])
        assert status == 411, body
    assert client.get("/v1/operator/health",
                      headers=[("X-Operator-Token", OPERATOR)]).status_code == 200


def test_health_is_not_exempt(tmp_path: Path) -> None:
    client = make(tmp_path)
    status, _, _ = _app_call(client, "GET", "/health", [(b"transfer-encoding", b"chunked")])
    assert status == 411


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
        except (socket.timeout, ConnectionResetError):
            pass
    return out


def statuses(raw: bytes) -> list[int]:
    return [int(part[:3]) for part in raw.split(b"HTTP/1.1 ")[1:]]


def chunked(body: bytes, trailer: bytes = b"") -> bytes:
    return f"{len(body):x}".encode() + b"\r\n" + body + b"\r\n0\r\n" + trailer + b"\r\n"


HEAD = b"POST /v1/jobs HTTP/1.1\r\nHost: 127.0.0.1\r\nContent-Type: application/json\r\n"
TOKEN = b"X-Submitter-Token: " + SUBMITTER.encode() + b"\r\n"
SECOND = (HEAD + TOKEN + b"Content-Length: " + str(len(BODY)).encode() + b"\r\n"
          b"Connection: close\r\n\r\n" + BODY)


def test_a_real_server_never_reads_a_token_sent_after_the_body(server) -> None:
    """The finding: with httptools this queued a job (200) on 0.5.257, although the
    request's headers carried no token at all."""
    port, client = server
    raw = send_raw(port, HEAD + b"Transfer-Encoding: chunked\r\nConnection: close\r\n\r\n"
                   + chunked(BODY, TOKEN))
    assert statuses(raw) == [411], raw[:300]
    assert job_count(client) == 0


def test_a_real_server_never_reads_a_second_token_after_the_body(server) -> None:
    port, client = server
    raw = send_raw(port, HEAD + b"X-Submitter-Token: wrong-wrong-wrong-wrong-wrong-wrong\r\n"
                   b"Transfer-Encoding: chunked\r\nConnection: close\r\n\r\n"
                   + chunked(BODY, TOKEN))
    assert statuses(raw) == [411], raw[:300]
    assert job_count(client) == 0


def test_a_real_server_hangs_up_after_a_chunked_body(server) -> None:
    """Nothing after the refused request on the same connection is read as a request."""
    port, client = server
    raw = send_raw(port, HEAD + TOKEN + b"Transfer-Encoding: chunked\r\n\r\n"
                   + chunked(BODY) + SECOND)
    assert statuses(raw) == [411], raw[:300]
    assert b"connection: close" in raw.lower()
    assert job_count(client) == 0


def test_a_real_server_still_takes_a_content_length(server) -> None:
    port, client = server
    raw = send_raw(port, SECOND)
    assert statuses(raw) == [200], raw[:300]
    assert job_count(client) == 1
