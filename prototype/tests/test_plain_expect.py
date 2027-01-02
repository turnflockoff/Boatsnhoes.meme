"""One expectation the coordinator knows, sent one plain way (`plain-expect-v1`, 172nd pass).

Shown on 0.5.278 with raw sockets against the real coordinator, `POST /v1/jobs` with a valid
submitter token and the body held back:

  * `Expect: foo`, an empty `Expect` and `100-continue;x=1` queued a job with both of
    uvicorn's readers (the header was ignored; Apache answers 417);
  * `100-continue, foo` and `foo, 100-continue` got `100 Continue` from h11 and nothing from
    httptools, then queued a job with both;
  * two `Expect` headers (`foo`, then `100-continue`) got `100 Continue` from both.

Now anything but no `Expect`, or exactly one saying `100-continue` (any case, spaces around
it ignored), gets 417 with `Connection: close` right after `whole-body-v1`, before the
browser guard, rate limiter, any route, token check or ledger write. No `100 Continue` goes
out and the body is never read.
"""
from __future__ import annotations

import json
import re
import socket
import subprocess
import sys
import time
from collections.abc import Iterator
from pathlib import Path

import pytest

from app import plain_expect, slow_client
from app.config import Settings
from app.main import create_app
from fastapi.testclient import TestClient
from tests.auth_helpers import OPERATOR
from tests.test_input_limits import SUBMITTER, T0, job_count, make
from tests.test_slow_client import _start, _stop, run_server

REPO = Path(__file__).resolve().parents[2]
PROTO = REPO / "prototype"
APP = PROTO / "app"
PE = plain_expect
BODY = json.dumps({"task_type": "demo:sha256", "payload": "cafe"}).encode()
SUB = {"X-Submitter-Token": SUBMITTER, "Content-Type": "application/json"}

# Expect header values (one list per request) -> the reason. Each got a job queued on 0.5.278.
FINDINGS: dict[str, tuple[list[bytes], str]] = {
    "foo": ([b"foo"], PE.UNKNOWN),
    "empty": ([b""], PE.UNKNOWN),
    "100-continue;x=1": ([b"100-continue;x=1"], PE.UNKNOWN),
    "100-continue, foo": ([b"100-continue, foo"], PE.UNKNOWN),
    "foo, 100-continue": ([b"foo, 100-continue"], PE.UNKNOWN),
    "foo then 100-continue": ([b"foo", b"100-continue"], PE.REPEATED),
}
OTHER_REFUSED: dict[str, tuple[list[bytes], str]] = {
    "100-continue twice in one value": ([b"100-continue, 100-continue"], PE.UNKNOWN),
    "100-continue as two headers": ([b"100-continue", b"100-continue"], PE.REPEATED),
    "102-processing": ([b"102-processing"], PE.UNKNOWN),
    "100-continu": ([b"100-continu"], PE.UNKNOWN),
    "100-continue=1": ([b"100-continue=1"], PE.UNKNOWN),
    "quoted": ([b'"100-continue"'], PE.UNKNOWN),
    "latin-1 letter": ([b"100-continu\xe9"], PE.UNKNOWN),
    "100 continue": ([b"100 continue"], PE.UNKNOWN),
}
HONEST: dict[str, list[bytes]] = {
    "none": [],
    "100-continue": [b"100-continue"],
    "100-Continue": [b"100-Continue"],
    "100-CONTINUE": [b"100-CONTINUE"],
    "spaces around": [b" 100-continue "],
    "tab around": [b"\t100-continue\t"],
}


def scope(values: list[bytes], name: bytes = b"expect") -> dict:
    headers = [(b"host", b"127.0.0.1"), (b"content-length", b"4")]
    return {"type": "http", "headers": headers + [(name, v) for v in values]}


# -- the rule on its own ------------------------------------------------------------------------

def test_rule_name() -> None:
    assert PE.RULE == "plain-expect-v1"
    assert PE.KNOWN == b"100-continue"


@pytest.mark.parametrize("what", list(HONEST))
def test_honest_shapes_pass(what: str) -> None:
    assert PE.problem(scope(HONEST[what])) is None


@pytest.mark.parametrize("what", list(FINDINGS) + list(OTHER_REFUSED))
def test_refused_shapes_have_the_right_reason(what: str) -> None:
    values, reason = (FINDINGS | OTHER_REFUSED)[what]
    assert PE.problem(scope(values)) == reason


@pytest.mark.parametrize("name", [b"Expect", b"EXPECT", b"eXpEcT"])
def test_header_names_in_any_case_are_read(name: bytes) -> None:
    assert PE.problem(scope([b"foo"], name)) == PE.UNKNOWN
    assert PE.problem(scope([b"100-continue", b"100-continue"], name)) == PE.REPEATED


def test_a_scope_with_no_headers_is_fine() -> None:
    assert PE.problem({"type": "http"}) is None
    assert PE.problem({"type": "http", "headers": []}) is None


@pytest.mark.parametrize("name", [b"expect-ct", b"x-expect", b"expectation", b"want-expect"])
def test_other_headers_are_not_this_rules_business(name: bytes) -> None:
    assert PE.problem(scope([b"foo"], name)) is None


def test_the_reasons_are_short_plain_and_say_what_to_send() -> None:
    for reason in (PE.UNKNOWN, PE.REPEATED):
        assert len(reason) < 200 and reason.isascii() and "RFC 9110" in reason
    assert "100-continue" in PE.UNKNOWN
    assert "one Expect" in PE.REPEATED


# -- through the app ----------------------------------------------------------------------------

def post_with(client: TestClient, values: list[bytes], path: str = "/v1/jobs",
              headers: dict | None = None):
    """httpx joins repeated headers given as a dict, so pass a list of pairs."""
    pairs = ([(k.encode(), v.encode()) for k, v in (headers or SUB).items()]
             + [(b"Expect", v) for v in values])
    return client.post(path, content=BODY, headers=pairs)


def assert_refused(r, reason: str) -> None:
    assert r.status_code == 417, r.text
    assert r.json()["detail"] == f"expectation failed: {reason}"
    assert r.headers["connection"] == "close"
    assert r.headers["cache-control"] == "no-store"
    assert SUBMITTER not in r.text and OPERATOR not in r.text


@pytest.mark.parametrize("what", list(FINDINGS) + list(OTHER_REFUSED))
def test_refused_shapes_queue_nothing(tmp_path: Path, what: str) -> None:
    client = make(tmp_path)
    values, reason = (FINDINGS | OTHER_REFUSED)[what]
    assert_refused(post_with(client, values), reason)
    assert job_count(client) == 0


@pytest.mark.parametrize("what", list(HONEST))
def test_honest_shapes_still_queue(tmp_path: Path, what: str) -> None:
    client = make(tmp_path)
    r = post_with(client, HONEST[what])
    assert r.status_code == 200, r.text
    assert job_count(client) == 1


def test_a_get_with_an_unknown_expectation_is_refused_too(tmp_path: Path) -> None:
    client = make(tmp_path)
    r = client.get("/v1/ledger", headers={"Expect": "foo"})
    assert_refused(r, PE.UNKNOWN)


def test_a_get_with_plain_100_continue_is_still_answered(tmp_path: Path) -> None:
    """Left alone on purpose: a client must not send it without a body, but nothing waits."""
    client = make(tmp_path)
    assert client.get("/v1/ledger", headers={"Expect": "100-continue"}).status_code == 200


def test_the_operator_pause_is_guarded_too(tmp_path: Path) -> None:
    client = make(tmp_path)
    r = client.post("/v1/operator/pause", content=b'{"reason":"x"}',
                    headers={"X-Operator-Token": OPERATOR, "Content-Type": "application/json",
                             "Expect": "foo"})
    assert_refused(r, PE.UNKNOWN)
    health = client.get("/v1/operator/health", headers={"X-Operator-Token": OPERATOR})
    assert health.json()["pause"]["paused"] is False, health.json()


def test_the_worker_routes_are_guarded_too(tmp_path: Path) -> None:
    client = make(tmp_path)
    r = client.post("/v1/jobs/next?worker_id=wk-a", content=b"",
                    headers={"Authorization": "Bearer nope", "Expect": "100-continue, foo"})
    assert_refused(r, PE.UNKNOWN)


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
                                 "Content-Type": "application/json", "Expect": "foo"})
        assert r.status_code == 417, r.text
    assert client.get("/v1/operator/health",
                      headers={"X-Operator-Token": OPERATOR}).status_code == 200


def test_refused_before_the_browser_guard_counts_it(tmp_path: Path) -> None:
    client = make(tmp_path)
    r = client.post("/v1/jobs", content=BODY,
                    headers=SUB | {"Expect": "foo", "Origin": "https://evil.example"})
    assert_refused(r, PE.UNKNOWN)
    health = client.get("/v1/operator/health", headers={"X-Operator-Token": OPERATOR})
    assert health.json()["browser_guard"]["refused_total"] == 0, health.json()


def test_a_checksummed_body_still_gets_whole_bodys_answer_first(tmp_path: Path) -> None:
    """`whole-body-v1` runs first; its 400 tells the sender what to change first."""
    client = make(tmp_path)
    r = client.post("/v1/jobs", content=BODY,
                    headers=SUB | {"Content-Range": "bytes 0-1/2", "Expect": "foo"})
    assert r.status_code == 400
    assert "Content-Range" in r.json()["detail"]


def test_the_refusal_is_logged(tmp_path: Path, caplog: pytest.LogCaptureFixture) -> None:
    client = make(tmp_path)
    with caplog.at_level("INFO"):
        client.post("/v1/jobs", content=BODY, headers=SUB | {"Expect": "foo"})
    rules = [getattr(r, "rule", None) for r in caplog.records]
    assert PE.RULE in rules
    statuses = [getattr(r, "status", None) for r in caplog.records if r.getMessage() == "request"]
    assert 417 in statuses
    assert "foo" not in caplog.text.replace("bnh.", "")


# -- our own clients and docs send only the plain one ------------------------------------------

def test_no_client_of_ours_sets_one() -> None:
    pattern = re.compile(r"""["']Expect["']\s*:""")
    for path in sorted(APP.rglob("*.py")) + sorted((PROTO / "tools").rglob("*.py")):
        for line in path.read_text(encoding="utf-8").splitlines():
            if pattern.search(line):
                assert "get(" in line or "100-continue" in line, f"{path.name}: {line.strip()}"


def test_no_documented_curl_line_sends_another() -> None:
    files = [REPO / "README.md", PROTO / "README.md", *sorted((REPO / "docs").rglob("*.md"))]
    for path in files:
        if not path.is_file() or path.name == "BUILD-LOG.md":
            continue
        joined = re.sub(r"\\\n\s*", " ", path.read_text(encoding="utf-8"))
        for line in joined.splitlines():
            if not re.search(r"\bcurl\b", line):
                continue
            for value in re.findall(r"(?:-H|--header)\s+['\"]?Expect\s*:([^'\"]*)", line,
                                    re.IGNORECASE):
                assert value.strip().lower() in ("", "100-continue"), \
                    f"{path.relative_to(REPO)}: {line.strip()}"


# -- a real server: python -m app.serve's connection and httptools ------------------------------

def raw_head(values: list[bytes], keep_alive: bool = False) -> bytes:
    return (b"POST /v1/jobs HTTP/1.1\r\nHost: 127.0.0.1\r\nX-Submitter-Token: "
            + SUBMITTER.encode() + b"\r\nContent-Type: application/json\r\nContent-Length: "
            + str(len(BODY)).encode() + b"\r\n"
            + b"".join(b"Expect: " + v + b"\r\n" for v in values)
            + (b"" if keep_alive else b"Connection: close\r\n") + b"\r\n")


def first_reply(port: int, head: bytes, wait: float = 1.0) -> tuple[bytes, socket.socket]:
    """Send the head only and return what the server says before the body is sent."""
    conn = socket.create_connection(("127.0.0.1", port), timeout=5)
    conn.sendall(head)
    conn.settimeout(wait)
    got = b""
    try:
        while b"\r\n\r\n" not in got:
            chunk = conn.recv(65536)
            if not chunk:
                break
            got += chunk
    except socket.timeout:
        pass
    conn.settimeout(5)
    return got, conn


def read_rest(conn: socket.socket) -> bytes:
    got = b""
    try:
        while chunk := conn.recv(65536):
            got += chunk
    except (socket.timeout, ConnectionResetError):
        pass
    return got


@pytest.fixture(params=["guarded-h11", "httptools"])
def server(tmp_path: Path, request: pytest.FixtureRequest) -> Iterator[tuple[int, TestClient]]:
    if request.param == "httptools":
        pytest.importorskip("httptools")
        http: object = "httptools"
    else:
        http = slow_client.GuardedH11Protocol
    client = make(tmp_path)
    srv, thread, port = run_server(client.app, slow_client.Limits(), http)
    try:
        yield port, client
    finally:
        srv.should_exit = True
        thread.join(timeout=15)
        slow_client.uninstall()


@pytest.mark.parametrize("what", list(FINDINGS))
def test_a_real_server_refuses_before_asking_for_the_body(server, what: str) -> None:
    port, client = server
    values, reason = FINDINGS[what]
    got, conn = first_reply(port, raw_head(values))
    with conn:
        assert got.startswith(b"HTTP/1.1 417 "), got[:200]
        assert b"100 Continue" not in got
        head = got.partition(b"\r\n\r\n")[0].lower()
        assert b"connection: close" in head
        rest = read_rest(conn)
    assert reason.encode() in got + rest
    assert job_count(client) == 0


def test_a_real_server_never_reads_a_second_request_after_a_refusal(server) -> None:
    """The client may leave the body out and send its next request; the connection closes."""
    port, client = server
    got, conn = first_reply(port, raw_head([b"foo"], keep_alive=True))
    with conn:
        assert got.startswith(b"HTTP/1.1 417 "), got[:200]
        try:
            conn.sendall(b"GET /health HTTP/1.1\r\nHost: 127.0.0.1\r\n\r\n")
        except (BrokenPipeError, ConnectionResetError):
            pass
        rest = read_rest(conn)
    assert b"HTTP/1.1 200" not in rest
    assert job_count(client) == 0


def test_a_real_server_still_says_100_continue_to_the_plain_one(server) -> None:
    port, client = server
    got, conn = first_reply(port, raw_head([b"100-continue"]))
    with conn:
        assert got.startswith(b"HTTP/1.1 100 Continue"), got[:200]
        conn.sendall(BODY)
        rest = read_rest(conn)
    assert b"HTTP/1.1 200 OK" in got + rest
    assert job_count(client) == 1


# -- the reference command and the real command ------------------------------------------------

def test_the_reference_command_states_the_rule(capsys: pytest.CaptureFixture) -> None:
    assert PE.main([]) == 0
    out = capsys.readouterr().out
    assert PE.RULE in out and "100-continue" in out and "417" in out
    assert PE.main(["--help"]) == 0
    assert capsys.readouterr().out.startswith("usage: python -m app.plain_expect")
    assert PE.main(["--bogus"]) == 2


def test_python_m_app_plain_expect_runs_with_the_standard_library_only() -> None:
    out = subprocess.run([sys.executable, "-S", "-m", "app.plain_expect"], cwd=PROTO,
                         capture_output=True, text=True, timeout=30)
    assert out.returncode == 0, out.stderr
    assert PE.RULE in out.stdout


def test_python_m_app_serve(tmp_path: Path) -> None:
    proc, port, log = _start(["-m", "app.serve", "--port", "{port}"], tmp_path,
                             SUBMITTER_TOKEN=SUBMITTER)
    try:
        refused = {}
        for what, (values, _) in FINDINGS.items():
            got, conn = first_reply(port, raw_head(values))
            with conn:
                refused[what] = got[:12]
        got, conn = first_reply(port, raw_head([b"100-continue"]))
        with conn:
            conn.sendall(BODY)
            honest = got + read_rest(conn)
        deadline = time.monotonic() + 5
        while b"expectation refused" not in log.read_bytes() and time.monotonic() < deadline:
            time.sleep(0.1)
    finally:
        _stop(proc, 15)
    assert refused == dict.fromkeys(FINDINGS, b"HTTP/1.1 417"), log.read_text()[-2000:]
    assert honest.startswith(b"HTTP/1.1 100 Continue") and b"HTTP/1.1 200 OK" in honest
    text = log.read_text()
    assert PE.RULE in text
    assert SUBMITTER not in text and OPERATOR not in text
