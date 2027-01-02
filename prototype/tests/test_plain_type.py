"""A request body said to be JSON in one plain way (`plain-type-v1`, 153rd pass).

The last seven passes asked "do two readers of the same request see the same request?" of
the body, the query string, headers named twice, where the body ends, the path, what comes
after the body and the rest of the head. This pass asks it of `Content-Type`, the header
that tells a reader how to decode the body. Shown on 0.5.259 (FastAPI 0.163.1), each of
these queued a job although the coordinator read the bytes as UTF-8 JSON regardless:

  * `application/json; charset=latin-1` and `; charset=utf-16` (a reader in front that
    follows the charset decodes other text);
  * `application/vnd.evil+json` (a filter inspecting only `application/json` skips it);
  * `application/json; foo=bar`, `application/json;`, `Application/JSON`.

Now refused with 415 and `Connection: close` right after `plain-path-v1`, before the
browser guard, rate limiter, any route, token check or ledger write.
"""
from __future__ import annotations

import re
import socket
import threading
import time
from collections.abc import Iterator
from pathlib import Path

import pytest
import uvicorn

from app import plain_type
from app.config import Settings
from app.main import create_app
from fastapi.testclient import TestClient
from tests.auth_helpers import OPERATOR
from tests.test_input_limits import SUBMITTER, T0, job_count, make

REPO = Path(__file__).resolve().parents[2]
BODY = b'{"task_type":"demo:sha256","payload":"caf\xc3\xa9"}'
SUB = {"X-Submitter-Token": SUBMITTER}

FINDINGS = ["application/json; charset=latin-1", "application/json; charset=utf-16",
            "application/vnd.evil+json", "application/json; foo=bar", "application/json;",
            "Application/JSON"]
FINE = ["application/json", "application/json; charset=utf-8", "application/json;charset=utf-8",
        "application/json; charset=UTF-8", "application/json;charset=UTF-8", " application/json "]
REFUSED = FINDINGS + [
    "", "text/plain", "text/json", "application/jsonx", "application/x-www-form-urlencoded",
    "multipart/form-data; boundary=x", "application/json, text/plain",
    "application/json garbage", "application/json; charset=utf-8; foo=bar",
    "application/json;  charset=utf-8", "application/json ; charset=utf-8",
    "application/json; charset=\"utf-8\"", "application/json; charset=utf8",
    "application/json; charset=utf-8 x", "application/json charset=utf-8", "application/jsoncharset=utf-8", "application/json\x00", "application/json\t;charset=utf-8",
    "APPLICATION/JSON", "application/problem+json", "application/merge-patch+json",
    "*/*", "application/*", "application/json\xc2\xa0"]


def scope(headers: list[tuple[bytes, bytes]]) -> dict:
    return {"type": "http", "http_version": "1.1", "headers": headers}


def with_body(ctype: str | bytes | None, length: bytes = b"42") -> dict:
    headers = [(b"host", b"127.0.0.1:8000"), (b"content-length", length)]
    if ctype is not None:
        headers.append((b"content-type", ctype.encode("latin-1") if isinstance(ctype, str)
                        else ctype))
    return scope(headers)


# -- the rule ---------------------------------------------------------------------------------

@pytest.mark.parametrize("ctype", FINE)
def test_plain_json_is_fine(ctype: str) -> None:
    assert plain_type.problem(with_body(ctype)) is None


@pytest.mark.parametrize("ctype", REFUSED)
def test_any_other_type_or_spelling_is_refused(ctype: str) -> None:
    assert plain_type.problem(with_body(ctype)) == plain_type.REASON


def test_a_body_with_no_type_is_refused() -> None:
    assert plain_type.problem(with_body(None)) == plain_type.REASON


@pytest.mark.parametrize("ctype", [None, "text/plain", "application/vnd.evil+json"])
@pytest.mark.parametrize("length", [None, b"0", b" 0 "])
def test_no_body_is_never_asked_for_a_type(ctype: str | None, length: bytes | None) -> None:
    headers = [(b"host", b"127.0.0.1")]
    if length is not None:
        headers.append((b"content-length", length))
    if ctype is not None:
        headers.append((b"content-type", ctype.encode()))
    assert plain_type.problem(scope(headers)) is None


def test_header_names_in_any_case_are_read() -> None:
    headers = [(b"Content-Length", b"5"), (b"CONTENT-TYPE", b"text/plain")]
    assert plain_type.problem(scope(headers)) == plain_type.REASON
    headers = [(b"Content-Length", b"5"), (b"Content-Type", b"application/json")]
    assert plain_type.problem(scope(headers)) is None


def test_two_types_are_left_to_one_value() -> None:
    """`one-value-v1` answers these with "'content-type' appears twice" (tested there)."""
    headers = [(b"content-length", b"5"), (b"content-type", b"application/json"),
               (b"content-type", b"text/plain")]
    assert plain_type.problem(scope(headers)) is None


def test_the_reason_is_short_plain_and_says_what_to_send() -> None:
    assert plain_type.REASON.isascii() and plain_type.REASON.isprintable()
    assert len(plain_type.REASON) < 200
    assert "Content-Type: application/json" in plain_type.REASON


# -- the app ----------------------------------------------------------------------------------

@pytest.mark.parametrize("ctype", FINDINGS)
def test_the_findings_queue_nothing(tmp_path: Path, ctype: str) -> None:
    """The finding: each of these got 200 and queued a job on 0.5.259."""
    client = make(tmp_path)
    r = client.post("/v1/jobs", content=BODY, headers=SUB | {"Content-Type": ctype})
    assert r.status_code == 415, r.text
    assert r.headers["connection"] == "close"
    assert r.json()["detail"] == f"unsupported media type: {plain_type.REASON}"
    assert r.headers.get("x-request-id")
    assert job_count(client) == 0


@pytest.mark.parametrize("ctype", ["text/plain", "application/x-www-form-urlencoded", None])
def test_types_fastapi_already_refused_now_get_415(tmp_path: Path, ctype: str | None) -> None:
    client = make(tmp_path)
    headers = SUB | ({"Content-Type": ctype} if ctype else {})
    r = client.post("/v1/jobs", content=BODY, headers=headers)
    assert r.status_code == 415, r.text
    assert job_count(client) == 0


@pytest.mark.parametrize("ctype", FINE)
def test_honest_json_still_queues(tmp_path: Path, ctype: str) -> None:
    client = make(tmp_path)
    r = client.post("/v1/jobs", content=BODY, headers=SUB | {"Content-Type": ctype})
    assert r.status_code == 200, r.text
    assert job_count(client) == 1


def test_the_usual_client_way_still_works(tmp_path: Path) -> None:
    """httpx's `json=` (the worker, operator tools, submit, the rehearsal) sends application/json."""
    client = make(tmp_path)
    r = client.post("/v1/jobs", json={"task_type": "demo:sha256", "payload": "x"}, headers=SUB)
    assert r.status_code == 200, r.text
    assert client.get("/health").status_code == 200
    assert client.get("/v1/jobs/" + r.json()["job_id"]).status_code == 200


def test_a_bodyless_post_needs_no_type(tmp_path: Path) -> None:
    client = make(tmp_path)
    r = client.post("/v1/operator/pause", headers={"X-Operator-Token": OPERATOR})
    assert r.status_code != 415, r.text


def test_two_types_still_get_one_values_400(tmp_path: Path) -> None:
    client = make(tmp_path)
    r = client.post("/v1/jobs", content=BODY,
                    headers=list(SUB.items()) + [("Content-Type", "application/json"),
                                                 ("Content-Type", "application/vnd.evil+json")])
    assert r.status_code == 400
    assert "'content-type' appears twice" in r.text
    assert job_count(client) == 0


def test_the_operator_pause_is_guarded_too(tmp_path: Path) -> None:
    client = make(tmp_path)
    r = client.post("/v1/operator/pause", content=b'{"reason":"x"}',
                    headers={"X-Operator-Token": OPERATOR,
                             "Content-Type": "application/json; charset=utf-16"})
    assert r.status_code == 415
    health = client.get("/v1/operator/health", headers={"X-Operator-Token": OPERATOR})
    assert health.status_code == 200
    assert health.json()["pause"]["paused"] is False, health.json()
    assert client.get("/health").json()["accepting_work"] is True


def test_refused_before_the_rate_limiter_and_the_token_check(tmp_path: Path) -> None:
    """No bucket is used and no token is looked at, so it never counts as a failed login."""
    settings = Settings(database_path=tmp_path / "db.sqlite3", operator_token=OPERATOR,
                        submitter_token=SUBMITTER, auth_failure_limit=1,
                        rate_limit_per_minute=2, audit_rate=0.0, audit_rate_new=0.0,
                        audit_rate_suspect=0.0)
    client = TestClient(create_app(settings, clock=lambda: T0),
                        base_url="http://127.0.0.1:8000")
    for _ in range(5):
        r = client.post("/v1/operator/pause", content=b'{"reason":"x"}',
                        headers={"X-Operator-Token": "wrong-token-wrong-token-wrong",
                                 "Content-Type": "text/plain"})
        assert r.status_code == 415, r.text
    assert client.get("/v1/operator/health",
                      headers={"X-Operator-Token": OPERATOR}).status_code == 200


def test_refused_before_the_browser_guard_counts_it(tmp_path: Path) -> None:
    """A mistyped body from another site gets 415 and isn't counted as a browser refusal."""
    client = make(tmp_path)
    r = client.post("/v1/jobs", content=BODY,
                    headers=SUB | {"Content-Type": "text/plain", "Origin": "https://evil.example"})
    assert r.status_code == 415
    assert job_count(client) == 0


def test_the_refusal_is_logged(tmp_path: Path, caplog: pytest.LogCaptureFixture) -> None:
    client = make(tmp_path)
    with caplog.at_level("INFO"):
        client.post("/v1/jobs", content=BODY, headers=SUB | {"Content-Type": "text/plain"})
    rules = [getattr(r, "rule", None) for r in caplog.records]
    assert plain_type.RULE in rules
    statuses = [getattr(r, "status", None) for r in caplog.records if r.getMessage() == "request"]
    assert 415 in statuses


# -- the docs ---------------------------------------------------------------------------------

def _curl_commands(text: str) -> list[str]:
    joined = re.sub(r"\\\n\s*", " ", text)
    return [line for line in joined.splitlines() if re.search(r"\bcurl\b", line)]


def test_every_documented_curl_with_a_body_says_json() -> None:
    """A curl line in the docs that sends a body (-d/--data) says the type, or it now gets 415."""
    files = [REPO / "README.md", REPO / "prototype" / "README.md", *sorted((REPO / "docs").rglob("*.md"))]
    with_body = 0
    for path in files:
        if not path.is_file() or path.name == "BUILD-LOG.md":
            continue
        for cmd in _curl_commands(path.read_text(encoding="utf-8")):
            if re.search(r"\s(-d|--data(-raw|-binary)?|--json)\s", cmd):
                with_body += 1
                assert ("Content-Type: application/json" in cmd or "--json " in cmd), \
                    f"{path.relative_to(REPO)}: {cmd.strip()}"
    assert with_body >= 1  # the incident page's pause line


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


def raw_request(ctype: bytes, keep_alive: bool = False) -> bytes:
    return (b"POST /v1/jobs HTTP/1.1\r\nHost: 127.0.0.1\r\nContent-Type: " + ctype
            + b"\r\nX-Submitter-Token: " + SUBMITTER.encode() + b"\r\nContent-Length: "
            + str(len(BODY)).encode() + (b"" if keep_alive else b"\r\nConnection: close")
            + b"\r\n\r\n" + BODY)


@pytest.mark.parametrize("ctype", [c.encode() for c in FINDINGS])
def test_a_real_server_queues_nothing_for_the_findings(server, ctype: bytes) -> None:
    """The finding: both parsers passed these on and a job was queued on 0.5.259."""
    port, client = server
    raw = send_raw(port, raw_request(ctype))
    assert statuses(raw) == [415], raw[:300]
    assert b"connection: close" in raw.lower()
    assert job_count(client) == 0


def test_a_real_server_never_reads_a_second_request_after_a_refusal(server) -> None:
    """The refused body is never read and the connection closes, so nothing after it runs."""
    port, client = server
    raw = send_raw(port, raw_request(b"text/plain", keep_alive=True)
                   + raw_request(b"application/json"))
    assert statuses(raw) == [415], raw[:400]
    assert job_count(client) == 0


@pytest.mark.parametrize("ctype", [b"application/json", b"application/json; charset=utf-8"])
def test_a_real_server_still_takes_honest_json(server, ctype: bytes) -> None:
    port, client = server
    raw = send_raw(port, raw_request(ctype))
    assert statuses(raw) == [200], raw[:300]
    assert job_count(client) == 1
