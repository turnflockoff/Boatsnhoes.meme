"""`plain-path-v1`: a request path two readers can't route differently (0.5.257).

Shown on 0.5.256 with a real uvicorn server and the real coordinator:

  * both parsers: `GET /v1%2Foperator%2Fhealth` reached the operator route (uvicorn decodes
    `%2F` to `/`), so a proxy in front that matches the raw path (Envoy's default, or any
    "deny /v1/operator/" rule) saw a different path than the coordinator served; the same
    for `/v1/%6Fperator/...` (`%6F` is `o`);
  * httptools parser: `POST http://evil.example/v1/jobs` with `Host: 127.0.0.1` queued a job
    (the `http://evil.example` part is dropped before the app sees it, though RFC 9112 3.2.2
    says that host, not the Host header, is the one meant), and `/v1/jobs#frag` was taken as
    `/v1/jobs`; h11 answered 404 to both.
"""
from __future__ import annotations

import socket
import threading
import time
from collections.abc import Iterator
from pathlib import Path

import pytest
import uvicorn

from app import plain_path
from app.config import Settings
from app.main import create_app
from fastapi.testclient import TestClient
from tests.auth_helpers import OPERATOR
from tests.test_input_limits import SUBMITTER, T0, job_count, make

BODY = b'{"task_type":"demo:sha256","payload":"hi"}'
SUB = [("X-Submitter-Token", SUBMITTER), ("Content-Type", "application/json")]
OP = [("X-Operator-Token", OPERATOR)]


def scope(raw: bytes | None, path: str | None = None) -> dict:
    out: dict = {"type": "http", "path": path if path is not None else (raw or b"").decode(
        "latin-1")}
    if raw is not None:
        out["raw_path"] = raw
    return out


# -- the rule ---------------------------------------------------------------------------------

@pytest.mark.parametrize("raw", [
    b"/health", b"/v1/jobs", b"/v1/jobs/next", b"/v1/jobs/abc_DEF-123/submit",
    b"/v1/workers/wk-a.b:c_1/trust", b"/v1/operator/health", b"/docs", b"/openapi.json",
    b"/v1/jobs/", b"/", b"/v1/a~b",
])
def test_plain_paths_pass(raw: bytes) -> None:
    assert plain_path.problem(scope(raw)) is None


@pytest.mark.parametrize("raw", [
    b"/v1%2Foperator%2Fhealth", b"/v1/%6Fperator/health", b"/v1/jobs%2fnext", b"/heal%74h",
    b"/v1/operator/health%00", b"/v1/%2e%2e/operator/health",
])
def test_a_percent_escape_is_refused(raw: bytes) -> None:
    why = plain_path.problem(scope(raw))
    assert why is not None and "%" in why


@pytest.mark.parametrize("raw", [
    b"http://evil.example/v1/jobs", b"HTTP://evil.example/health", b"*", b"127.0.0.1:80",
    b"evil.example/v1/jobs", b"",
])
def test_anything_but_a_path_is_refused(raw: bytes) -> None:
    why = plain_path.problem(scope(raw))
    assert why is not None and "'/'" in why


def test_a_fragment_is_refused() -> None:
    why = plain_path.problem(scope(b"/v1/jobs#frag"))
    assert why is not None and "#" in why


@pytest.mark.parametrize("raw", [
    b"/v1/operator/health;x=1", b"/v1\\operator\\health", b"/v1/op erator", b"/v1/\x00",
    b"/v1/h\xc3\xa9", b"/v1/a@b", b"/v1/a+b", b"/v1/a,b", b"/v1/a\tb",
])
def test_a_character_no_path_here_uses_is_refused(raw: bytes) -> None:
    why = plain_path.problem(scope(raw))
    assert why is not None and "character" in why


@pytest.mark.parametrize("raw", [
    b"//v1/operator/health", b"/v1//operator", b"/v1/./operator/health", b"/v1/x/../health",
    b"/v1/..", b"/.", b"/..", b"/v1/jobs/.",
])
def test_empty_and_dot_segments_are_refused(raw: bytes) -> None:
    why = plain_path.problem(scope(raw))
    assert why is not None and "segment" in why


def test_dots_inside_a_name_are_fine() -> None:
    assert plain_path.problem(scope(b"/v1/workers/wk.a..b/trust")) is None
    assert plain_path.problem(scope(b"/v1/.well")) is None


def test_without_raw_path_the_decoded_path_is_checked() -> None:
    """Some servers leave `raw_path` out; the decoded path is then all there is."""
    assert plain_path.problem(scope(None, "/v1/jobs")) is None
    assert plain_path.problem(scope(None, "/v1/op erator")) is not None
    assert plain_path.problem(scope(None, "/v1/h\u00e9")) is not None


def test_a_strange_target_is_shown_safely_and_cut() -> None:
    why = plain_path.problem(scope(b"/\x1b[31m" + b"\xff" * 500))
    assert why is not None
    assert "\x1b" not in why and "\xff" not in why
    assert len(why) < 200
    why = plain_path.problem(scope(b"http://" + b"e" * 500 + b"/x"))
    assert why is not None and len(why) < 200


# -- the parser note --------------------------------------------------------------------------

@pytest.mark.parametrize("argv", [
    ["/venv/bin/uvicorn", "app.main:app", "--port", "8000"],
    ["/usr/lib/python3/site-packages/uvicorn/__main__.py", "app.main:app"],
    ["uvicorn", "app.main:app", "--http", "httptools"],
    ["uvicorn", "app.main:app", "--http=auto"],
])
def test_uvicorn_without_h11_gets_a_note_when_httptools_is_there(argv: list[str]) -> None:
    note = plain_path.parser_note(argv, httptools_present=True)
    assert note is not None and "--http h11" in note


@pytest.mark.parametrize("argv", [
    ["/venv/bin/uvicorn", "app.main:app", "--http", "h11"],
    ["uvicorn", "app.main:app", "--http=h11", "--port", "8000"],
    ["/usr/bin/pytest", "-q"],
    [],
])
def test_no_note_with_h11_or_outside_the_uvicorn_command(argv: list[str]) -> None:
    assert plain_path.parser_note(argv, httptools_present=True) is None


def test_no_note_without_httptools() -> None:
    assert plain_path.parser_note(["uvicorn", "app.main:app"], httptools_present=False) is None


# -- through the app --------------------------------------------------------------------------

def test_an_escaped_slash_never_reaches_the_operator_route(tmp_path: Path) -> None:
    client = make(tmp_path)
    r = client.get("/v1%2Foperator%2Fhealth", headers=OP)
    assert r.status_code == 400, r.text
    assert r.json()["detail"].startswith("ambiguous request: ")
    assert client.get("/v1/operator/health", headers=OP).status_code == 200


def test_an_escaped_letter_queues_nothing(tmp_path: Path) -> None:
    client = make(tmp_path)
    r = client.post("/v1/%6Aobs", content=BODY, headers=SUB)
    assert r.status_code == 400, r.text
    assert job_count(client) == 0


def test_health_is_not_exempt(tmp_path: Path) -> None:
    client = make(tmp_path)
    assert client.get("/heal%74h").status_code == 400
    assert client.get("/health").status_code == 200


def test_refused_before_the_rate_limiter_and_the_token_check(tmp_path: Path) -> None:
    """No bucket is used and no token is looked at, so it never counts as a failed login."""
    settings = Settings(database_path=tmp_path / "db.sqlite3", operator_token=OPERATOR,
                        auth_failure_limit=1, rate_limit_per_minute=2, audit_rate=0.0,
                        audit_rate_new=0.0, audit_rate_suspect=0.0)
    client = TestClient(create_app(settings, clock=lambda: T0),
                        base_url="http://127.0.0.1:8000")
    for _ in range(5):
        r = client.post("/v1/operator/%70ause", content=b"{}",
                        headers=[("X-Operator-Token", "wrong-token-wrong-token-wrong")])
        assert r.status_code == 400, r.text
    assert client.get("/v1/operator/health", headers=OP).status_code == 200


def test_honest_requests_still_work(tmp_path: Path) -> None:
    client = make(tmp_path)
    assert client.post("/v1/jobs", content=BODY, headers=SUB).status_code == 200
    assert client.get("/health").status_code == 200
    assert client.get("/v1/operator/health", headers=OP).status_code == 200
    assert job_count(client) == 1


# -- a real server, both of uvicorn's parsers --------------------------------------------------

@pytest.fixture(params=["h11", "httptools"])
def server(tmp_path: Path, request: pytest.FixtureRequest) -> Iterator[tuple[int, str]]:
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
        yield port, request.param
    finally:
        srv.should_exit = True
        thread.join(timeout=10)


def send(port: int, method: bytes, target: bytes, headers: bytes = b"",
         body: bytes = b"") -> int:
    data = (method + b" " + target + b" HTTP/1.1\r\nHost: 127.0.0.1\r\n"
            b"Connection: close\r\n" + headers)
    if body:
        data += b"Content-Length: " + str(len(body)).encode() + b"\r\n"
    data += b"\r\n" + body
    out = b""
    with socket.create_connection(("127.0.0.1", port), timeout=3) as conn:
        conn.sendall(data)
        try:
            while chunk := conn.recv(65536):
                out += chunk
        except socket.timeout:
            pass
    return int(out[9:12])


SUB_RAW = (b"X-Submitter-Token: " + SUBMITTER.encode() + b"\r\n"
           b"Content-Type: application/json\r\n")
OP_RAW = b"X-Operator-Token: " + OPERATOR.encode() + b"\r\n"


def test_a_real_server_refuses_escaped_paths(server) -> None:
    port, _ = server
    assert send(port, b"GET", b"/v1%2Foperator%2Fhealth", OP_RAW) == 400
    assert send(port, b"GET", b"/v1/%6Fperator/health", OP_RAW) == 400
    assert send(port, b"POST", b"/v1/%6Aobs", SUB_RAW, BODY) == 400
    assert send(port, b"GET", b"/v1/operator/health", OP_RAW) == 200


def test_a_real_h11_server_refuses_an_absolute_target_and_a_fragment(server) -> None:
    """With h11 (the parser the quick start now names) the app sees the whole target."""
    port, parser = server
    if parser != "h11":
        pytest.skip("httptools drops the host and the fragment before the app sees them; "
                    "that is why the quick start starts uvicorn with --http h11")
    assert send(port, b"POST", b"http://evil.example/v1/jobs", SUB_RAW, BODY) == 400
    assert send(port, b"POST", b"/v1/jobs#frag", SUB_RAW, BODY) == 400
    assert send(port, b"GET", b"//v1/operator/health", OP_RAW) == 400
    assert send(port, b"POST", b"/v1/jobs", SUB_RAW, BODY) == 200


def test_the_quick_start_names_the_h11_parser() -> None:
    """Since 0.5.265 the quick start runs `python -m app.serve`, which uses uvicorn's h11
    connection (`slow-client-v1`); any uvicorn command the README still shows names h11."""
    from uvicorn.protocols.http.h11_impl import H11Protocol

    from app.slow_client import GuardedH11Protocol
    readme = (Path(__file__).resolve().parents[1] / "README.md").read_text(encoding="utf-8")
    assert "    python -m app.serve --host 127.0.0.1 --port 8000" in readme
    assert issubclass(GuardedH11Protocol, H11Protocol)
    starts = [line for line in readme.splitlines()
              if "uvicorn app.main:app --host 127.0.0.1 --port 8000" in line]
    assert starts, "the old command is still named for comparison"
    assert all("--http h11" in line for line in starts), starts
