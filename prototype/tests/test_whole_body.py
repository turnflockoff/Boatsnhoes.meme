"""A request body sent whole, with no checksum we would ignore (`whole-body-v1`, 164th pass).

`plain-coding-v1`'s honest limits named the other request headers that describe a body and
that the coordinator ignored. Shown on 0.5.270 (FastAPI 0.163.1), each of these got 200 and
queued a job:

  * `Content-Range: bytes 0-43/100` and `bytes 10-53/*` (the body says it is only part of
    something bigger; RFC 9110 14.5 says answer 400);
  * `Content-MD5`, `Digest`, `Content-Digest`, `Repr-Digest` carrying the checksum of a
    different body, and a `Content-Digest` that is not a checksum at all (never checked).

Now all refused with 400 and `Connection: close` right after `plain-coding-v1`, before the
browser guard, rate limiter, any route, token check or ledger write. `Want-*-Digest` (about
the reply) is left alone.
"""
from __future__ import annotations

import base64
import hashlib
import re
import socket
import threading
import time
from collections.abc import Iterator
from pathlib import Path

import pytest
import uvicorn

from app import whole_body
from app.config import Settings
from app.main import create_app
from fastapi.testclient import TestClient
from tests.auth_helpers import OPERATOR
from tests.test_input_limits import SUBMITTER, T0, job_count, make

REPO = Path(__file__).resolve().parents[2]
APP = REPO / "prototype" / "app"
BODY = b'{"task_type":"demo:sha256","payload":"cafe"}'
OTHER = b'{"task_type":"demo:sha256","payload":"beef"}'
SUB = {"X-Submitter-Token": SUBMITTER, "Content-Type": "application/json"}

MD5_OTHER = base64.b64encode(hashlib.md5(OTHER).digest()).decode()
SHA_OTHER = base64.b64encode(hashlib.sha256(OTHER).digest()).decode()
SHA_RIGHT = base64.b64encode(hashlib.sha256(BODY).digest()).decode()

# (header, value, reason) -- each got 200 and queued a job on 0.5.270.
FINDINGS = [
    ("Content-Range", "bytes 0-43/100", whole_body.PARTIAL),
    ("Content-Range", "bytes 10-53/*", whole_body.PARTIAL),
    ("Content-MD5", MD5_OTHER, whole_body.CHECKSUM),
    ("Digest", "SHA-256=" + SHA_OTHER, whole_body.CHECKSUM),
    ("Content-Digest", f"sha-256=:{SHA_OTHER}:", whole_body.CHECKSUM),
    ("Repr-Digest", f"sha-256=:{SHA_OTHER}:", whole_body.CHECKSUM),
    ("Content-Digest", "x", whole_body.CHECKSUM),
]
IDS = [f"{name}: {value[:16]}" for name, value, _ in FINDINGS]
OTHERS = [
    ("Content-Range", "bytes 0-43/44"),           # claims to be all of it: still refused
    ("Content-Range", "bytes */44"),
    ("Content-Range", ""),
    ("Content-Range", "items 0-1/2"),
    ("Content-Digest", f"sha-256=:{SHA_RIGHT}:"),  # even a RIGHT checksum: never checked
    ("Repr-Digest", f"sha-256=:{SHA_RIGHT}:"),
    ("Digest", "md5=" + MD5_OTHER),
    ("Content-MD5", ""),
]


def scope(headers: list[tuple[bytes, bytes]]) -> dict:
    return {"type": "http", "http_version": "1.1", "headers": headers}


def with_header(name: str | bytes | None, value: str = "x",
                length: bytes | None = b"44") -> dict:
    headers = [(b"host", b"127.0.0.1:8000"), (b"content-type", b"application/json")]
    if length is not None:
        headers.append((b"content-length", length))
    if name is not None:
        raw = name if isinstance(name, bytes) else name.encode("latin-1")
        headers.append((raw, value.encode("latin-1")))
    return scope(headers)


# -- the rule ---------------------------------------------------------------------------------

def test_no_such_header_is_fine() -> None:
    assert whole_body.problem(with_header(None)) is None
    assert whole_body.problem(scope([])) is None
    assert whole_body.problem({"type": "http"}) is None


@pytest.mark.parametrize(("name", "value", "reason"), FINDINGS, ids=IDS)
def test_the_findings_are_refused_with_the_right_reason(name: str, value: str,
                                                        reason: str) -> None:
    assert whole_body.problem(with_header(name, value)) == reason


@pytest.mark.parametrize(("name", "value"), OTHERS)
def test_any_value_at_all_is_refused(name: str, value: str) -> None:
    assert whole_body.problem(with_header(name, value)) is not None


@pytest.mark.parametrize("length", [None, b"0"])
@pytest.mark.parametrize("name", ["Content-Range", "Content-Digest"])
def test_refused_with_or_without_a_body(name: str, length: bytes | None) -> None:
    """No honest client sends these, body or not, so they are never worth a guess."""
    assert whole_body.problem(with_header(name, length=length)) is not None


@pytest.mark.parametrize("name", [b"CONTENT-RANGE", b"content-Range", b"Content-md5",
                                  b"DIGEST", b"Content-DIGEST", b"repr-digest"])
def test_header_names_in_any_case_are_read(name: bytes) -> None:
    assert whole_body.problem(with_header(name)) is not None


def test_every_refused_name_is_lower_case_and_has_a_reason() -> None:
    assert set(whole_body.REFUSED) == {b"content-range", b"content-md5", b"digest",
                                       b"content-digest", b"repr-digest"}
    for name, reason in whole_body.REFUSED.items():
        assert name == name.lower()
        assert reason in (whole_body.PARTIAL, whole_body.CHECKSUM)


@pytest.mark.parametrize("name", [b"want-content-digest", b"want-repr-digest", b"want-digest",
                                  b"range", b"if-range", b"accept-ranges", b"x-content-range",
                                  b"content-ranges", b"content-length", b"content-type",
                                  b"content-encoding", b"x-digest"])
def test_other_headers_are_not_this_rules_business(name: bytes) -> None:
    """`Want-*` and `Range` are about the reply; the rest belong to other rules or nobody."""
    assert whole_body.problem(scope([(b"content-length", b"5"), (name, b"x")])) is None


def test_the_reasons_are_short_plain_and_say_what_to_send() -> None:
    for reason in (whole_body.PARTIAL, whole_body.CHECKSUM):
        assert reason.isascii() and reason.isprintable()
        assert len(reason) < 200
        assert reason.startswith("send the ")
    assert "no Content-Range header" in whole_body.PARTIAL
    for name in ("Content-MD5", "Digest", "Content-Digest", "Repr-Digest"):
        assert name in whole_body.CHECKSUM


# -- the app ----------------------------------------------------------------------------------

def assert_refused(r, reason: str) -> None:
    assert r.status_code == 400, r.text
    assert r.headers["connection"] == "close"
    assert r.headers["cache-control"] == "no-store"  # no-store-v1 still wraps it
    assert r.json()["detail"] == f"ambiguous request: {reason}"
    assert r.headers.get("x-request-id")


@pytest.mark.parametrize(("name", "value", "reason"), FINDINGS, ids=IDS)
def test_the_findings_queue_nothing(tmp_path: Path, name: str, value: str, reason: str) -> None:
    """The finding: each of these got 200 and queued a job on 0.5.270."""
    client = make(tmp_path)
    r = client.post("/v1/jobs", content=BODY, headers=SUB | {name: value})
    assert_refused(r, reason)
    assert job_count(client) == 0


def test_honest_json_still_queues(tmp_path: Path) -> None:
    client = make(tmp_path)
    r = client.post("/v1/jobs", content=BODY, headers=SUB)
    assert r.status_code == 200, r.text
    assert job_count(client) == 1


def test_the_usual_client_way_still_works(tmp_path: Path) -> None:
    """httpx's `json=` (the worker, operator tools, submit, the rehearsal) sends none."""
    client = make(tmp_path)
    r = client.post("/v1/jobs", json={"task_type": "demo:sha256", "payload": "x"},
                    headers={"X-Submitter-Token": SUBMITTER})
    assert r.status_code == 200, r.text
    sent = {k.lower() for k in r.request.headers}
    assert not sent & {n.decode() for n in whole_body.REFUSED}


@pytest.mark.parametrize("ask", [{"Want-Content-Digest": "sha-256=1"},
                                 {"Want-Repr-Digest": "sha-256=1"},
                                 {"Range": "bytes=0-10"}])
def test_asking_about_the_reply_is_still_fine(tmp_path: Path, ask: dict) -> None:
    """These ask for a checksum on, or part of, the REPLY; the coordinator may ignore them."""
    client = make(tmp_path)
    r = client.post("/v1/jobs", content=BODY, headers=SUB | ask)
    assert r.status_code == 200, r.text
    assert job_count(client) == 1


def test_a_get_with_the_header_is_refused_too(tmp_path: Path) -> None:
    client = make(tmp_path)
    assert_refused(client.get("/health", headers={"Content-Range": "bytes 0-1/2"}),
                   whole_body.PARTIAL)


def test_the_operator_pause_is_guarded_too(tmp_path: Path) -> None:
    client = make(tmp_path)
    r = client.post("/v1/operator/pause", content=b'{"reason":"x"}',
                    headers={"X-Operator-Token": OPERATOR, "Content-Type": "application/json",
                             "Content-Range": "bytes 0-13/99"})
    assert_refused(r, whole_body.PARTIAL)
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
                                 "Content-Type": "application/json", "Content-MD5": MD5_OTHER})
        assert r.status_code == 400, r.text
    assert client.get("/v1/operator/health",
                      headers={"X-Operator-Token": OPERATOR}).status_code == 200


def test_refused_before_the_browser_guard_counts_it(tmp_path: Path) -> None:
    client = make(tmp_path)
    r = client.post("/v1/jobs", content=BODY,
                    headers=SUB | {"Digest": "SHA-256=" + SHA_OTHER,
                                   "Origin": "https://evil.example"})
    assert r.status_code == 400
    assert "Content-Digest" in r.json()["detail"]
    assert job_count(client) == 0


def test_a_coded_body_still_gets_plain_codings_answer_first(tmp_path: Path) -> None:
    """`plain-coding-v1` runs first; its 415 tells the sender what to change first."""
    client = make(tmp_path)
    r = client.post("/v1/jobs", content=BODY,
                    headers=SUB | {"Content-Encoding": "gzip", "Content-Range": "bytes 0-1/2"})
    assert r.status_code == 415
    assert "Content-Encoding" in r.json()["detail"]


def test_the_refusal_is_logged(tmp_path: Path, caplog: pytest.LogCaptureFixture) -> None:
    client = make(tmp_path)
    with caplog.at_level("INFO"):
        client.post("/v1/jobs", content=BODY, headers=SUB | {"Content-Range": "bytes 0-1/2"})
    rules = [getattr(r, "rule", None) for r in caplog.records]
    assert whole_body.RULE in rules
    statuses = [getattr(r, "status", None) for r in caplog.records if r.getMessage() == "request"]
    assert 400 in statuses


# -- our own clients and docs never send them ---------------------------------------------------

NAMES = r"(Content-Range|Content-MD5|Digest|Content-Digest|Repr-Digest)"


def test_no_client_of_ours_sets_one() -> None:
    pattern = re.compile(r"""["']""" + NAMES + r"""["']\s*[:\]]""", re.IGNORECASE)
    for path in sorted(APP.rglob("*.py")) + sorted((REPO / "prototype" / "tools").rglob("*.py")):
        if path.name == "whole_body.py":
            continue
        for line in path.read_text(encoding="utf-8").splitlines():
            if pattern.search(line):
                assert "get(" in line, f"{path.name}: {line.strip()}"


def test_no_documented_curl_line_sends_one() -> None:
    files = [REPO / "README.md", REPO / "prototype" / "README.md",
             *sorted((REPO / "docs").rglob("*.md"))]
    for path in files:
        if not path.is_file() or path.name == "BUILD-LOG.md":
            continue
        joined = re.sub(r"\\\n\s*", " ", path.read_text(encoding="utf-8"))
        for line in joined.splitlines():
            if re.search(r"\bcurl\b", line):
                # A curl command can only send one with -H / --header (prose may name it).
                assert not re.search(r"(-H|--header)\s+['\"]?" + NAMES + r"\s*:", line,
                                     re.IGNORECASE), f"{path.relative_to(REPO)}: {line.strip()}"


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


def raw_request(header: bytes | None, body: bytes = BODY, keep_alive: bool = False) -> bytes:
    return (b"POST /v1/jobs HTTP/1.1\r\nHost: 127.0.0.1\r\nContent-Type: application/json"
            + (b"" if header is None else b"\r\n" + header)
            + b"\r\nX-Submitter-Token: " + SUBMITTER.encode() + b"\r\nContent-Length: "
            + str(len(body)).encode() + (b"" if keep_alive else b"\r\nConnection: close")
            + b"\r\n\r\n" + body)


@pytest.mark.parametrize(("name", "value", "reason"), FINDINGS, ids=IDS)
def test_a_real_server_queues_nothing_for_the_findings(server, name: str, value: str,
                                                       reason: str) -> None:
    """The finding: both parsers passed these on and a job was queued on 0.5.270."""
    port, client = server
    raw = send_raw(port, raw_request(f"{name}: {value}".encode()))
    assert statuses(raw) == [400], raw[:300]
    assert b"connection: close" in raw.lower()
    assert job_count(client) == 0


def test_a_real_server_never_reads_a_second_request_after_a_refusal(server) -> None:
    """The refused body is never read and the connection closes, so nothing after it runs."""
    port, client = server
    raw = send_raw(port, raw_request(b"Content-Range: bytes 0-43/100", keep_alive=True)
                   + raw_request(None))
    assert statuses(raw) == [400], raw[:400]
    assert job_count(client) == 0


def test_a_real_server_still_takes_honest_json(server) -> None:
    port, client = server
    raw = send_raw(port, raw_request(None))
    assert statuses(raw) == [200], raw[:300]
    assert job_count(client) == 1


# -- the reference command ----------------------------------------------------------------------

def test_the_reference_command_lists_every_refused_header(capsys: pytest.CaptureFixture) -> None:
    assert whole_body.main([]) == 0
    out = capsys.readouterr().out
    for name in whole_body.REFUSED:
        assert name.decode() in out
    assert "want-" not in out
    assert whole_body.main(["--help"]) == 0
    assert capsys.readouterr().out.startswith("usage: python -m app.whole_body")
    assert whole_body.main(["--bogus"]) == 2
