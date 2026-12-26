"""A request body sent as it is, never coded (`plain-coding-v1`, 163rd pass).

`plain-type-v1` made every body say it is plain JSON one way. This pass asks the same of
`Content-Encoding`, the header that says the body is compressed and must be unpacked first.
Shown on 0.5.269 (FastAPI 0.163.1), each of these queued a job, because the coordinator
never looks at the header and read the raw bytes as JSON regardless:

  * `gzip`, `br`, `deflate` on a plain body (a filter in front that unzips fails and may
    pass it unchecked);
  * `x-evil`, `gzip, identity`, an empty value, and `identity` itself.

And a body really compressed with gzip got a vague 400. Now all refused with 415,
`Connection: close` and `Accept-Encoding: identity` right after `plain-type-v1`, before the
browser guard, rate limiter, any route, token check or ledger write.
"""
from __future__ import annotations

import gzip
import re
import socket
import threading
import time
from collections.abc import Iterator
from pathlib import Path

import pytest
import uvicorn

from app import plain_coding
from app.config import Settings
from app.main import create_app
from fastapi.testclient import TestClient
from tests.auth_helpers import OPERATOR
from tests.test_input_limits import SUBMITTER, T0, job_count, make

REPO = Path(__file__).resolve().parents[2]
APP = REPO / "prototype" / "app"
BODY = b'{"task_type":"demo:sha256","payload":"cafe"}'
SUB = {"X-Submitter-Token": SUBMITTER, "Content-Type": "application/json"}

FINDINGS = ["gzip", "br", "deflate", "x-evil", "gzip, identity", "", "identity"]
OTHERS = ["GZIP", "x-gzip", "compress", "zstd", "aes128gcm", "gzip,gzip", " gzip ",
          "identity;q=1", "*", "chunked", "gzip\x00"]


def scope(headers: list[tuple[bytes, bytes]]) -> dict:
    return {"type": "http", "http_version": "1.1", "headers": headers}


def with_coding(coding: str | None, name: bytes = b"content-encoding",
                length: bytes | None = b"42") -> dict:
    headers = [(b"host", b"127.0.0.1:8000"), (b"content-type", b"application/json")]
    if length is not None:
        headers.append((b"content-length", length))
    if coding is not None:
        headers.append((name, coding.encode("latin-1")))
    return scope(headers)


# -- the rule ---------------------------------------------------------------------------------

def test_no_coding_header_is_fine() -> None:
    assert plain_coding.problem(with_coding(None)) is None
    assert plain_coding.problem(scope([])) is None
    assert plain_coding.problem({"type": "http"}) is None


@pytest.mark.parametrize("coding", FINDINGS + OTHERS)
def test_any_coding_at_all_is_refused(coding: str) -> None:
    assert plain_coding.problem(with_coding(coding)) == plain_coding.REASON


@pytest.mark.parametrize("length", [None, b"0"])
def test_refused_with_or_without_a_body(length: bytes | None) -> None:
    """No honest client sends the header, body or not, so it is never worth a guess."""
    assert plain_coding.problem(with_coding("gzip", length=length)) == plain_coding.REASON


@pytest.mark.parametrize("name", [b"Content-Encoding", b"CONTENT-ENCODING", b"content-Encoding"])
def test_header_names_in_any_case_are_read(name: bytes) -> None:
    assert plain_coding.problem(with_coding("gzip", name=name)) == plain_coding.REASON


def test_two_coding_headers_are_refused_here_too() -> None:
    headers = [(b"content-length", b"5"), (b"content-encoding", b"gzip"),
               (b"content-encoding", b"identity")]
    assert plain_coding.problem(scope(headers)) == plain_coding.REASON


@pytest.mark.parametrize("name", [b"accept-encoding", b"transfer-encoding", b"content-type",
                                  b"x-content-encoding", b"content-encodings"])
def test_other_headers_are_not_this_rules_business(name: bytes) -> None:
    assert plain_coding.problem(scope([(b"content-length", b"5"), (name, b"gzip")])) is None


def test_the_reason_is_short_plain_and_says_what_to_send() -> None:
    assert plain_coding.REASON.isascii() and plain_coding.REASON.isprintable()
    assert len(plain_coding.REASON) < 200
    assert "no Content-Encoding header" in plain_coding.REASON
    assert plain_coding.ACCEPTED == "identity"


# -- the app ----------------------------------------------------------------------------------

def assert_refused(r) -> None:
    assert r.status_code == 415, r.text
    assert r.headers["connection"] == "close"
    assert r.headers["accept-encoding"] == "identity"
    assert r.headers["cache-control"] == "no-store"  # no-store-v1 still wraps it
    assert r.json()["detail"] == f"unsupported media type: {plain_coding.REASON}"
    assert r.headers.get("x-request-id")


@pytest.mark.parametrize("coding", FINDINGS)
def test_the_findings_queue_nothing(tmp_path: Path, coding: str) -> None:
    """The finding: each of these got 200 and queued a job on 0.5.269."""
    client = make(tmp_path)
    r = client.post("/v1/jobs", content=BODY, headers=SUB | {"Content-Encoding": coding})
    assert_refused(r)
    assert job_count(client) == 0


def test_a_really_compressed_body_gets_a_clear_415(tmp_path: Path) -> None:
    """It got a vague 400 "error parsing the body" on 0.5.269; now it says what to send."""
    client = make(tmp_path)
    r = client.post("/v1/jobs", content=gzip.compress(BODY),
                    headers=SUB | {"Content-Encoding": "gzip"})
    assert_refused(r)
    assert job_count(client) == 0


def test_honest_json_still_queues(tmp_path: Path) -> None:
    client = make(tmp_path)
    r = client.post("/v1/jobs", content=BODY, headers=SUB)
    assert r.status_code == 200, r.text
    assert job_count(client) == 1


def test_the_usual_client_way_still_works(tmp_path: Path) -> None:
    """httpx's `json=` (the worker, operator tools, submit, the rehearsal) sends no coding."""
    client = make(tmp_path)
    r = client.post("/v1/jobs", json={"task_type": "demo:sha256", "payload": "x"},
                    headers={"X-Submitter-Token": SUBMITTER})
    assert r.status_code == 200, r.text
    assert "content-encoding" not in {k.lower() for k in r.request.headers}
    assert client.get("/health").status_code == 200


def test_asking_for_a_compressed_reply_is_still_fine(tmp_path: Path) -> None:
    """Accept-Encoding is about the reply, not the request body; it is left alone."""
    client = make(tmp_path)
    r = client.get("/health", headers={"Accept-Encoding": "gzip, br"})
    assert r.status_code == 200, r.text


def test_a_get_with_the_header_is_refused_too(tmp_path: Path) -> None:
    client = make(tmp_path)
    assert_refused(client.get("/health", headers={"Content-Encoding": "gzip"}))


def test_the_operator_pause_is_guarded_too(tmp_path: Path) -> None:
    client = make(tmp_path)
    r = client.post("/v1/operator/pause", content=b'{"reason":"x"}',
                    headers={"X-Operator-Token": OPERATOR, "Content-Type": "application/json",
                             "Content-Encoding": "gzip"})
    assert_refused(r)
    health = client.get("/v1/operator/health", headers={"X-Operator-Token": OPERATOR})
    assert health.status_code == 200
    assert health.json()["pause"]["paused"] is False, health.json()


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
                                 "Content-Type": "application/json", "Content-Encoding": "br"})
        assert r.status_code == 415, r.text
    assert client.get("/v1/operator/health",
                      headers={"X-Operator-Token": OPERATOR}).status_code == 200


def test_refused_before_the_browser_guard_counts_it(tmp_path: Path) -> None:
    client = make(tmp_path)
    r = client.post("/v1/jobs", content=BODY,
                    headers=SUB | {"Content-Encoding": "gzip", "Origin": "https://evil.example"})
    assert r.status_code == 415
    assert job_count(client) == 0


def test_a_mistyped_body_still_gets_plain_types_reason_first(tmp_path: Path) -> None:
    """`plain-type-v1` runs first; both answer 415, the type's reason is the useful one."""
    client = make(tmp_path)
    r = client.post("/v1/jobs", content=BODY,
                    headers={"X-Submitter-Token": SUBMITTER, "Content-Type": "text/plain",
                             "Content-Encoding": "gzip"})
    assert r.status_code == 415
    assert "Content-Type: application/json" in r.json()["detail"]


def test_the_refusal_is_logged(tmp_path: Path, caplog: pytest.LogCaptureFixture) -> None:
    client = make(tmp_path)
    with caplog.at_level("INFO"):
        client.post("/v1/jobs", content=BODY, headers=SUB | {"Content-Encoding": "gzip"})
    rules = [getattr(r, "rule", None) for r in caplog.records]
    assert plain_coding.RULE in rules
    statuses = [getattr(r, "status", None) for r in caplog.records if r.getMessage() == "request"]
    assert 415 in statuses


# -- our own clients and docs never send it ---------------------------------------------------

def test_no_client_of_ours_sets_a_request_coding() -> None:
    """Only the reply side (`Accept-Encoding`, reading a reply's `content-encoding`) appears."""
    pattern = re.compile(r"""["']Content-Encoding["']\s*[:\]]""", re.IGNORECASE)
    for path in sorted(APP.rglob("*.py")) + sorted((REPO / "prototype" / "tools").rglob("*.py")):
        if path.name == "plain_coding.py":
            continue
        text = path.read_text(encoding="utf-8")
        for line in text.splitlines():
            if pattern.search(line):
                assert "get(" in line or "headers.get" in line, f"{path.name}: {line.strip()}"


def test_no_documented_curl_line_sends_a_coding() -> None:
    files = [REPO / "README.md", REPO / "prototype" / "README.md",
             *sorted((REPO / "docs").rglob("*.md"))]
    for path in files:
        if not path.is_file() or path.name == "BUILD-LOG.md":
            continue
        joined = re.sub(r"\\\n\s*", " ", path.read_text(encoding="utf-8"))
        for line in joined.splitlines():
            if re.search(r"\bcurl\b", line):
                # A curl command can only send it with -H / --header (prose may name it).
                assert not re.search(r"(-H|--header)\s+['\"]?Content-Encoding", line,
                                     re.IGNORECASE), \
                    f"{path.relative_to(REPO)}: {line.strip()}"


# -- a real server, both of uvicorn's parsers --------------------------------------------------

@pytest.fixture(params=["h11", "httptools"])
def server(tmp_path: Path, request: pytest.FixtureRequest) -> Iterator[tuple[int, TestClient]]:
    pytest.importorskip(request.param)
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


def raw_request(coding: bytes | None, body: bytes = BODY, keep_alive: bool = False) -> bytes:
    return (b"POST /v1/jobs HTTP/1.1\r\nHost: 127.0.0.1\r\nContent-Type: application/json"
            + (b"" if coding is None else b"\r\nContent-Encoding: " + coding)
            + b"\r\nX-Submitter-Token: " + SUBMITTER.encode() + b"\r\nContent-Length: "
            + str(len(body)).encode() + (b"" if keep_alive else b"\r\nConnection: close")
            + b"\r\n\r\n" + body)


@pytest.mark.parametrize("coding", [c.encode() for c in FINDINGS])
def test_a_real_server_queues_nothing_for_the_findings(server, coding: bytes) -> None:
    """The finding: both parsers passed these on and a job was queued on 0.5.269."""
    port, client = server
    raw = send_raw(port, raw_request(coding))
    assert statuses(raw) == [415], raw[:300]
    assert b"connection: close" in raw.lower()
    assert b"accept-encoding: identity" in raw.lower()
    assert job_count(client) == 0


def test_a_real_server_never_reads_a_second_request_after_a_refusal(server) -> None:
    """The refused body is never read and the connection closes, so nothing after it runs."""
    port, client = server
    raw = send_raw(port, raw_request(b"gzip", keep_alive=True) + raw_request(None))
    assert statuses(raw) == [415], raw[:400]
    assert job_count(client) == 0


def test_a_real_server_still_takes_honest_json(server) -> None:
    port, client = server
    raw = send_raw(port, raw_request(None))
    assert statuses(raw) == [200], raw[:300]
    assert job_count(client) == 1
