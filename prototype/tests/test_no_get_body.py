"""A body only where a body means something; no redirects (`no-get-body-v1`, 157th pass).

Shown on 0.5.263 with a real uvicorn server (both parsers), raw bytes on one connection:

  * no smuggling: a body the coordinator never read (after a 400, 403, 404, 405 or 422, or
    sent with a GET) was thrown away by both parsers, even when it was a whole valid
    `POST /v1/jobs`; kept here as standing tests;
  * `GET /health` and `GET /v1/ledger` with a body were answered 200, the body ignored. A
    reader in front that takes a GET to end at its head would disagree with the coordinator
    on where the next request starts (RFC 9110 9.3.1);
  * `POST /v1/jobs/` got a 307 to `http://<Host>/v1/jobs`; `curl -L` followed it and sent
    the `X-Submitter-Token` a second time.

Now a body on any method but POST, PUT and PATCH is 400 with the connection closed, and a
trailing slash is a plain 404.
"""
from __future__ import annotations

import shutil
import socket
import subprocess
import threading
import time
from collections.abc import Iterator
from pathlib import Path

import pytest
import uvicorn

from app import no_get_body
from app.config import Settings
from app.main import create_app
from fastapi.testclient import TestClient
from tests.auth_helpers import OPERATOR
from tests.test_input_limits import SUBMITTER, T0, job_count, make

BODY = b'{"task_type":"demo:sha256","payload":"hi"}'
# A whole second request, with a valid token, hidden in the first one's body.
SMUGGLED = (b"POST /v1/jobs HTTP/1.1\r\nHost: 127.0.0.1\r\nContent-Type: application/json\r\n"
            b"X-Submitter-Token: " + SUBMITTER.encode() + b"\r\nContent-Length: "
            + str(len(BODY)).encode() + b"\r\n\r\n" + BODY)


def scope(method: str, headers: list[tuple[bytes, bytes]]) -> dict:
    return {"type": "http", "method": method, "headers": headers}


# -- the rule ---------------------------------------------------------------------------------

@pytest.mark.parametrize("method", ["GET", "HEAD", "DELETE", "OPTIONS", "TRACE", "CONNECT"])
def test_a_body_on_a_bodiless_method_is_refused(method: str) -> None:
    why = no_get_body.problem(scope(method, [(b"content-length", b"5")]))
    assert why is not None and method in why


@pytest.mark.parametrize("method", ["GET", "DELETE"])
def test_any_transfer_encoding_on_a_bodiless_method_is_refused(method: str) -> None:
    assert no_get_body.problem(scope(method, [(b"transfer-encoding", b"chunked")])) is not None
    assert no_get_body.problem(scope(method, [(b"Transfer-Encoding", b"identity")])) is not None


@pytest.mark.parametrize("headers", [[], [(b"content-length", b"0")],
                                     [(b"Content-Length", b"0")], [(b"x-a", b"5")]])
def test_no_body_or_an_empty_one_is_fine(headers: list[tuple[bytes, bytes]]) -> None:
    assert no_get_body.problem(scope("GET", headers)) is None


@pytest.mark.parametrize("method", ["POST", "PUT", "PATCH"])
def test_methods_that_carry_a_body_are_left_alone(method: str) -> None:
    assert no_get_body.problem(scope(method, [(b"content-length", b"500")])) is None


def test_an_odd_method_name_is_never_shown_raw() -> None:
    why = no_get_body.problem(scope("G\x1bET<script>", [(b"content-length", b"5")]))
    assert why is not None
    assert "\x1b" not in why and "<script>" not in why and "this method" in why


def test_a_missing_method_does_not_crash() -> None:
    assert no_get_body.problem({"type": "http", "headers": [(b"content-length", b"5")]})


# -- through the app --------------------------------------------------------------------------

def test_a_get_with_a_body_is_refused_and_closed(tmp_path: Path) -> None:
    client = make(tmp_path)
    r = client.request("GET", "/health", content=b"x" * 5)
    assert r.status_code == 400, r.text
    assert "ambiguous request" in r.json()["detail"]
    assert r.headers.get("connection", "").lower() == "close"
    assert r.headers.get("cache-control") == "no-store"  # no-store-v1 still wraps it


def test_the_operator_ledger_with_a_body_is_refused(tmp_path: Path) -> None:
    client = make(tmp_path)
    r = client.request("GET", "/v1/ledger", content=SMUGGLED,
                       headers={"X-Operator-Token": OPERATOR})
    assert r.status_code == 400, r.text
    assert job_count(client) == 0


def test_an_honest_get_still_works(tmp_path: Path) -> None:
    client = make(tmp_path)
    assert client.get("/health").status_code == 200
    assert client.request("GET", "/health", headers={"Content-Length": "0"}).status_code == 200
    assert client.get("/v1/ledger", headers={"X-Operator-Token": OPERATOR}).status_code == 200


def test_an_honest_post_still_works(tmp_path: Path) -> None:
    client = make(tmp_path)
    r = client.post("/v1/jobs", content=BODY, headers={"X-Submitter-Token": SUBMITTER,
                                                         "Content-Type": "application/json"})
    assert r.status_code == 200, r.text
    assert job_count(client) == 1


def test_refused_before_the_rate_limiter_and_the_token_check(tmp_path: Path) -> None:
    """No bucket is used and no token is looked at, so it never counts as a failed login."""
    settings = Settings(database_path=tmp_path / "db.sqlite3", operator_token=OPERATOR,
                        auth_failure_limit=1, rate_limit_per_minute=2, audit_rate=0.0,
                        audit_rate_new=0.0, audit_rate_suspect=0.0)
    client = TestClient(create_app(settings, clock=lambda: T0),
                        base_url="http://127.0.0.1:8000")
    for _ in range(5):
        r = client.request("GET", "/v1/operator/health", content=b"{}",
                           headers={"X-Operator-Token": "wrong-token-wrong-token-wrong"})
        assert r.status_code == 400, r.text
    assert client.get("/v1/operator/health",
                      headers={"X-Operator-Token": OPERATOR}).status_code == 200


def test_the_app_never_redirects_a_trailing_slash(tmp_path: Path) -> None:
    client = make(tmp_path)
    assert client.app.router.redirect_slashes is False


def _concrete(path: str) -> str:
    import re
    return re.sub(r"\{[^}]+\}", "wk-a", path)


def test_every_route_with_a_trailing_slash_is_404_with_no_location(tmp_path: Path) -> None:
    """Every path the coordinator serves, plus one `/`: 404, never 307, nothing queued."""
    client = make(tmp_path)
    seen = 0
    for route in client.app.routes:
        path = getattr(route, "path", "")
        if not path.startswith(("/v1/", "/health")):
            continue
        for method in sorted(getattr(route, "methods", None) or ()):
            r = client.request(method, _concrete(path) + "/", follow_redirects=False,
                               content=BODY if method == "POST" else None,
                               headers={"X-Submitter-Token": SUBMITTER,
                                        "X-Operator-Token": OPERATOR,
                                        "Content-Type": "application/json"})
            assert r.status_code == 404, (method, path, r.status_code)
            assert "location" not in r.headers, (method, path)
            seen += 1
    assert seen >= 18  # every /v1/ route and /health on 0.5.264
    assert job_count(client) == 0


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


def send_raw(port: int, data: bytes, quiet: float = 1.5) -> bytes:
    """Everything the server sends back before it closes or goes quiet."""
    out = b""
    with socket.create_connection(("127.0.0.1", port), timeout=quiet) as conn:
        conn.sendall(data)
        try:
            while chunk := conn.recv(65536):
                out += chunk
        except (socket.timeout, ConnectionResetError):
            pass
    return out


def statuses(raw: bytes) -> list[int]:
    return [int(part[:3]) for part in raw.split(b"HTTP/1.1 ")[1:]]


def wrapped(method: bytes, target: bytes, extra: bytes = b"", body: bytes = SMUGGLED) -> bytes:
    return (method + b" " + target + b" HTTP/1.1\r\nHost: 127.0.0.1\r\n"
            b"Content-Type: application/json\r\n" + extra
            + b"Content-Length: " + str(len(body)).encode() + b"\r\n\r\n" + body)


@pytest.mark.parametrize("target", [b"/health", b"/v1/ledger", b"/v1/coordinator/key"])
def test_a_real_server_refuses_a_get_with_a_body(server, target: bytes) -> None:
    """The finding: 200 with the body ignored on 0.5.263, with both parsers."""
    port, client = server
    raw = send_raw(port, wrapped(b"GET", target))
    assert statuses(raw) == [400], raw[:300]
    assert b"connection: close" in raw.lower()
    assert job_count(client) == 0


def test_a_real_server_closes_before_reading_what_follows(server) -> None:
    """A GET with a body, then a second honest request on the same connection: the second
    is never read, because the connection is closed after the 400."""
    port, client = server
    honest = wrapped(b"POST", b"/v1/jobs", b"X-Submitter-Token: " + SUBMITTER.encode()
                     + b"\r\n", BODY)
    raw = send_raw(port, wrapped(b"GET", b"/health", body=b"{}") + honest)
    assert statuses(raw) == [400], raw[:300]
    assert job_count(client) == 0


def test_a_real_server_answers_a_trailing_slash_with_404(server) -> None:
    """The finding: 307 to http://<Host>/v1/jobs on 0.5.263."""
    port, client = server
    raw = send_raw(port, wrapped(b"POST", b"/v1/jobs/", b"X-Submitter-Token: "
                                 + SUBMITTER.encode() + b"\r\nConnection: close\r\n", BODY))
    assert statuses(raw) == [404], raw[:300]
    assert b"\r\nlocation:" not in raw.lower()
    assert job_count(client) == 0


@pytest.mark.skipif(shutil.which("curl") is None, reason="curl not installed")
def test_curl_follow_redirects_sends_the_token_once(server) -> None:
    """The finding: `curl -L` followed the 307 and sent the token a second time."""
    port, client = server
    r = subprocess.run(["curl", "-sS", "-L", "-v", "-o", "/dev/null", "-X", "POST",
                        "-H", "Content-Type: application/json",
                        "-H", f"X-Submitter-Token: {SUBMITTER}", "--data", BODY.decode(),
                        f"http://127.0.0.1:{port}/v1/jobs/"],
                       capture_output=True, text=True, timeout=30)
    sent = [line for line in r.stderr.splitlines() if line.startswith("> X-Submitter-Token")]
    assert len(sent) == 1, r.stderr[-800:]
    assert "< HTTP/1.1 404" in r.stderr
    assert job_count(client) == 0


# -- standing tests: a body the coordinator never read is never read as a request -------------

@pytest.mark.parametrize("method, target, extra, status", [
    (b"POST", b"/nope", b"", 404),
    (b"POST", b"/health", b"", 405),
    (b"POST", b"/v1/jobs?a=%20", b"", 400),
    (b"POST", b"/v1/jobs", b"Origin: http://evil.example\r\n", 403),
    (b"POST", b"/v1/jobs", b"", 422),  # no token, and the body isn't JSON
])
def test_a_body_left_unread_is_not_read_as_a_second_request(server, method: bytes,
                                                            target: bytes, extra: bytes,
                                                            status: int) -> None:
    """Shown already safe on 0.5.263 with both parsers; kept so a future parser or
    middleware that changes this is caught."""
    port, client = server
    raw = send_raw(port, wrapped(method, target, extra))
    assert statuses(raw) == [status], raw[:300]
    assert job_count(client) == 0


def test_after_a_404_with_a_body_the_next_request_is_read_where_it_starts(server) -> None:
    """The connection stays in step: the unread body is skipped, the next request runs."""
    port, client = server
    honest = wrapped(b"POST", b"/v1/jobs", b"X-Submitter-Token: " + SUBMITTER.encode()
                     + b"\r\nConnection: close\r\n", BODY)
    raw = send_raw(port, wrapped(b"POST", b"/nope") + honest)
    assert statuses(raw) == [404, 200], raw[:600]
    assert job_count(client) == 1
