"""A request head both of uvicorn's parsers read the same way (`plain-head-v1`, 152nd pass).

The last six passes asked "do two readers of the same request see the same request?" of
the JSON body, the query string and headers named twice, where the body ends, the path and
what comes after the body. This pass asks it of the rest of the request's head: the HTTP
version, the Host header, control characters in header values and how Content-Length is
spelled. Shown on 0.5.258 with a real uvicorn server, raw bytes over a socket:

  * `POST /v1/jobs HTTP/0.9` and `HTTP/2.0` queued a job with both parsers; `HTTP/1.2`
    and `HTTP/3.0` with h11;
  * a request with no Host queued a job with httptools (h11: 400);
  * `X-A: a\\x01b` and `X-A: a\\x7fb` reached the app with h11 (httptools: 400);
  * `Content-Length: 042` was taken by both.

Now refused right after `length-only-v1`, with the connection closed: 505 for a version
but 1.0 or 1.1, 400 for the rest, before the browser guard, rate limiter, any route, token
check or ledger write.
"""
from __future__ import annotations

import socket
import threading
import time
from collections.abc import Iterator
from pathlib import Path

import pytest
import uvicorn

from app import plain_head
from app.config import Settings
from app.main import create_app
from fastapi.testclient import TestClient
from tests.auth_helpers import OPERATOR
from tests.test_input_limits import SUBMITTER, T0, job_count, make

BODY = b'{"task_type":"demo:sha256","payload":"hi"}'
HOST = (b"host", b"127.0.0.1:8000")
LEN = (b"content-length", str(len(BODY)).encode())


def scope(headers: list[tuple[bytes, bytes]], version: object = "1.1") -> dict:
    return {"type": "http", "http_version": version, "headers": headers}


# -- the rule ---------------------------------------------------------------------------------

@pytest.mark.parametrize("version", ["1.0", "1.1"])
def test_http_1_0_and_1_1_are_fine(version: str) -> None:
    assert plain_head.problem(scope([HOST, LEN], version)) is None


@pytest.mark.parametrize("version", ["0.9", "2.0", "2", "1.2", "3.0", "", None, "1.1 ",
                                     "1.1\x1b[31m"])
def test_any_other_version_is_505(version: object) -> None:
    found = plain_head.problem(scope([HOST, LEN], version))
    assert found is not None and found[0] == 505
    assert "HTTP/1.1" in found[1]
    assert found[1].isascii() and found[1].isprintable()


def test_no_host_is_refused() -> None:
    found = plain_head.problem(scope([LEN]))
    assert found == (400, "no Host header; send exactly one")


def test_two_hosts_are_refused() -> None:
    found = plain_head.problem(scope([HOST, (b"Host", b"evil.example")]))
    assert found is not None and found[0] == 400 and "twice" in found[1]


@pytest.mark.parametrize("char", [b"\x00", b"\x01", b"\x08", b"\x0a", b"\x0d", b"\x1b",
                                  b"\x1f", b"\x7f"])
def test_a_control_character_in_any_value_is_refused(char: bytes) -> None:
    found = plain_head.problem(scope([HOST, (b"x-a", b"a" + char + b"b")]))
    assert found is not None and found[0] == 400
    assert "'x-a'" in found[1] and "control character" in found[1]


def test_a_control_character_in_the_host_is_refused_too() -> None:
    found = plain_head.problem(scope([(b"host", b"127.0.0.1\x01")]))
    assert found is not None and found[0] == 400


@pytest.mark.parametrize("value", [b"a\tb", b"caf\xc3\xa9", b"\xff", b"", b" spaced "])
def test_tab_and_bytes_both_parsers_agree_on_are_fine(value: bytes) -> None:
    assert plain_head.problem(scope([HOST, (b"x-a", value)])) is None


@pytest.mark.parametrize("name", [b"x a", b"x:a", b"x\x01a", b"", b"x\xc3\xa9", b"(x)",
                                  b"x/a"])
def test_a_header_name_that_is_not_a_token_is_refused(name: bytes) -> None:
    found = plain_head.problem(scope([HOST, (name, b"1")]))
    assert found is not None and found[0] == 400 and "header name" in found[1]


@pytest.mark.parametrize("value", [b"0", b"42", b"1048576", b" 42", b"42\t",
                                   b"999999999999999999"])
def test_a_plain_length_is_fine(value: bytes) -> None:
    assert plain_head.problem(scope([HOST, (b"content-length", value)])) is None


@pytest.mark.parametrize("value", [b"042", b"00", b"+42", b"-1", b"42, 42", b"4 2", b"",
                                   b"0x2a", b"42.0", b"1e3", b"\xd9\xa4\xd9\xa2",
                                   b"1000000000000000000"])
def test_a_length_written_another_way_is_refused(value: bytes) -> None:
    found = plain_head.problem(scope([HOST, (b"Content-Length", value)]))
    assert found is not None and found[0] == 400
    assert "Content-Length" in found[1]


def test_a_strange_value_is_never_shown_raw() -> None:
    found = plain_head.problem(scope([HOST, (b"content-length", b"\xe2\x80\xae9" * 50)]))
    assert found is not None
    assert found[1].isascii() and found[1].isprintable() and len(found[1]) < 200


def test_the_reasons_are_short_and_plain() -> None:
    for s in (scope([HOST], "0.9"), scope([]), scope([HOST, HOST]),
              scope([HOST, (b"x-a", b"\x01")]), scope([HOST, (b"x a", b"1")]),
              scope([HOST, (b"content-length", b"042")])):
        found = plain_head.problem(s)
        assert found is not None
        assert len(found[1]) < 200 and found[1].isascii() and found[1].isprintable()


# -- through the app --------------------------------------------------------------------------

def _app_call(client: TestClient, method: str, path: str, headers: list[tuple[bytes, bytes]],
              version: str = "1.1") -> tuple[int, dict[bytes, bytes], bytes]:
    """Call the ASGI app directly, so the test client adds no Host behind our back."""
    import anyio

    sent: list[dict] = []
    chunks = [{"type": "http.request", "body": BODY, "more_body": False}]

    async def receive() -> dict:
        return chunks.pop(0) if chunks else {"type": "http.disconnect"}

    async def send(message: dict) -> None:
        sent.append(message)

    s = {"type": "http", "asgi": {"version": "3.0"}, "http_version": version,
         "method": method, "scheme": "http", "path": path, "raw_path": path.encode(),
         "query_string": b"", "root_path": "", "server": ("127.0.0.1", 8000),
         "client": ("127.0.0.1", 50000), "headers": headers}
    anyio.run(client.app, s, receive, send)
    start = next(m for m in sent if m["type"] == "http.response.start")
    body = b"".join(m.get("body", b"") for m in sent if m["type"] == "http.response.body")
    return start["status"], {k.lower(): v for k, v in start["headers"]}, body


SUB = [(b"x-submitter-token", SUBMITTER.encode()), (b"content-type", b"application/json"),
       LEN]


def test_no_host_queues_nothing(tmp_path: Path) -> None:
    client = make(tmp_path)
    status, headers, body = _app_call(client, "POST", "/v1/jobs", SUB)
    assert status == 400, body
    assert b"no Host header" in body
    assert headers.get(b"connection", b"").lower() == b"close"
    assert job_count(client) == 0


@pytest.mark.parametrize("version", ["0.9", "2.0"])
def test_an_odd_version_queues_nothing(tmp_path: Path, version: str) -> None:
    client = make(tmp_path)
    status, headers, body = _app_call(client, "POST", "/v1/jobs", [HOST] + SUB, version)
    assert status == 505, body
    assert b"http version not supported" in body
    assert headers.get(b"connection", b"").lower() == b"close"
    assert job_count(client) == 0


def test_a_control_character_queues_nothing(tmp_path: Path) -> None:
    client = make(tmp_path)
    status, _, body = _app_call(client, "POST", "/v1/jobs",
                                [HOST, (b"x-a", b"a\x01b")] + SUB)
    assert status == 400, body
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
                                    [(b"x-operator-token", b"wrong-token-wrong-token-wrong")])
        assert status == 400, body
    assert client.get("/v1/operator/health",
                      headers=[("X-Operator-Token", OPERATOR)]).status_code == 200


def test_health_is_not_exempt(tmp_path: Path) -> None:
    client = make(tmp_path)
    status, _, _ = _app_call(client, "GET", "/health", [])
    assert status == 400
    status, _, _ = _app_call(client, "GET", "/health", [HOST], "0.9")
    assert status == 505


def test_honest_requests_still_work(tmp_path: Path) -> None:
    client = make(tmp_path)
    status, _, body = _app_call(client, "POST", "/v1/jobs", [HOST] + SUB)
    assert status == 200, body
    status, _, body = _app_call(client, "POST", "/v1/jobs", [HOST] + SUB, "1.0")
    assert status == 200, body
    assert client.get("/health").status_code == 200
    assert job_count(client) == 2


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


def raw_request(version: bytes = b"HTTP/1.1", host: bytes | None = b"127.0.0.1",
                extra: bytes = b"", length: bytes | None = None) -> bytes:
    head = b"POST /v1/jobs " + version + b"\r\n"
    if host is not None:
        head += b"Host: " + host + b"\r\n"
    head += (b"Content-Type: application/json\r\nX-Submitter-Token: " + SUBMITTER.encode()
             + b"\r\n" + extra + b"Content-Length: "
             + (length if length is not None else str(len(BODY)).encode())
             + b"\r\nConnection: close\r\n\r\n")
    return head + BODY


@pytest.mark.parametrize("version", [b"HTTP/0.9", b"HTTP/2.0"])
def test_a_real_server_queues_nothing_for_an_odd_version(server, version: bytes) -> None:
    """The finding: both parsers passed these on and a job was queued on 0.5.258."""
    port, client = server
    raw = send_raw(port, raw_request(version))
    assert statuses(raw) == [505], raw[:300]
    assert b"connection: close" in raw.lower()
    assert job_count(client) == 0


def test_a_real_server_queues_nothing_without_a_host(server) -> None:
    """The finding: httptools queued a job (200) on 0.5.258; h11 already answered 400."""
    port, client = server
    raw = send_raw(port, raw_request(host=None))
    assert statuses(raw) == [400], raw[:300]
    assert job_count(client) == 0


@pytest.mark.parametrize("char", [b"\x01", b"\x7f"])
def test_a_real_server_refuses_a_control_character(server, char: bytes) -> None:
    """The finding: h11 passed these on (200, job queued) on 0.5.258; httptools refused."""
    port, client = server
    raw = send_raw(port, raw_request(extra=b"X-A: a" + char + b"b\r\n"))
    assert statuses(raw) == [400], raw[:300]
    assert job_count(client) == 0


def test_a_real_server_refuses_a_length_with_a_leading_zero(server) -> None:
    port, client = server
    raw = send_raw(port, raw_request(length=b"0" + str(len(BODY)).encode()))
    assert statuses(raw) == [400], raw[:300]
    assert job_count(client) == 0


@pytest.mark.parametrize("version", [b"HTTP/1.1", b"HTTP/1.0"])
def test_a_real_server_still_takes_an_honest_request(server, version: bytes) -> None:
    port, client = server
    raw = send_raw(port, raw_request(version, extra=b"User-Agent: caf\xc3\xa9\tx\r\n"))
    assert statuses(raw) == [200], raw[:300]
    assert job_count(client) == 1
