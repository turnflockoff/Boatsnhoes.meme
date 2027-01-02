"""No `100 Continue` for a request that has no credential at all (`expect-auth-v1`, code audit
165th pass, 0.5.272).

Shown on 0.5.271 with raw sockets against the real coordinator (`GuardedH11Protocol` and
uvicorn's httptools reader): a POST with `Expect: 100-continue` and no token to any of the
seven routes that need a header credential got `100 Continue`, so the client sent the whole
body, which was read, size-checked and validated before the 401/403 "token required".
"""
from __future__ import annotations

import re
import shutil
import subprocess
from collections.abc import Iterator
from pathlib import Path

import pytest
from fastapi.routing import APIRoute
from uvicorn.protocols.http.h11_impl import H11Protocol
from uvicorn.protocols.http.httptools_impl import HttpToolsProtocol

from app import expect_auth, slow_client
from app.slow_client import GuardedH11Protocol, Limits
from fastapi.testclient import TestClient

from app.config import Settings
from app.main import create_app
from tests.test_input_limits import OPERATOR, SUBMITTER, T0, join, make
from tests.test_slow_client import after, connect, run_server

BODY = b'{"task_type":"demo:sha256","payload":"' + b"x" * 4000 + b'"}'
HEALTH = b"GET /health HTTP/1.1\r\nHost: 127.0.0.1\r\n\r\n"

# (path, what the route itself answers with no credential)
GUARDED = [
    ("/v1/jobs", 403, "X-Submitter-Token or X-Operator-Token required to queue jobs"),
    ("/v1/operator/pause", 403, "operator token required"),
    ("/v1/enrollments", 403, "operator token required"),
    ("/v1/challenges", 403, "operator token required"),
    ("/v1/workers/wk-a/revoke", 403, "operator token required"),
    ("/v1/jobs/next", 401, "worker key required"),
    ("/v1/jobs/job-1/submit", 401, "worker key required"),
]


def make_with(tmp_path: Path, **changed) -> TestClient:
    """Like test_input_limits.make, with any setting changed (the failed-login limit too)."""
    fields = dict(database_path=tmp_path / "db.sqlite3", lease_seconds=30, max_attempts=2,
                  audit_rate=0.0, audit_rate_new=0.0, audit_rate_suspect=0.0,
                  operator_token=OPERATOR, submitter_token=SUBMITTER,
                  rate_limit_per_minute=0, auth_failure_limit=0) | changed
    return TestClient(create_app(Settings(**fields), clock=lambda: T0),
                      raise_server_exceptions=False, base_url="http://127.0.0.1:8000")


@pytest.fixture(autouse=True)
def _guard_off_after() -> Iterator[None]:
    yield
    slow_client.uninstall()


def scope(path: str, headers: list[tuple[bytes, bytes]], method: str = "POST") -> dict:
    return {"type": "http", "method": method, "path": path, "headers": headers}


EXPECT = (b"expect", b"100-continue")


# -- the rule on its own ----------------------------------------------------------------------

@pytest.mark.parametrize("path,kind", [
    ("/v1/jobs", "job_creator"), ("/v1/operator/pause", "operator"),
    ("/v1/enrollments", "operator"), ("/v1/challenges", "operator"),
    ("/v1/workers/wk-a/revoke", "operator"), ("/v1/jobs/next", "worker"),
    ("/v1/jobs/job-1/submit", "worker")])
def test_each_guarded_route_needs_its_credential(path: str, kind: str) -> None:
    assert expect_auth.needed(scope(path, [])) == kind
    assert expect_auth.problem(scope(path, [EXPECT])) == kind


@pytest.mark.parametrize("path", ["/v1/workers/register", "/health", "/v1/ledger",
                                  "/v1/jobs/", "/v1/jobs/a/b/submit", "/v1/jobsx",
                                  "/v1/workers/a/revoke/x", "/v1/enrollments/x"])
def test_other_paths_are_left_alone(path: str) -> None:
    assert expect_auth.problem(scope(path, [EXPECT])) is None


@pytest.mark.parametrize("method", ["GET", "PUT", "PATCH", "DELETE", "HEAD", "post"])
def test_only_post_is_checked(method: str) -> None:
    assert expect_auth.problem(scope("/v1/jobs", [EXPECT], method)) is None


def test_without_expect_nothing_is_checked() -> None:
    assert expect_auth.problem(scope("/v1/jobs", [])) is None
    assert expect_auth.problem(scope("/v1/jobs", [(b"content-length", b"5")])) is None


@pytest.mark.parametrize("value", [b"100-continue", b"100-CONTINUE", b"other", b""])
def test_any_expect_value_counts(value: bytes) -> None:
    assert expect_auth.problem(scope("/v1/jobs", [(b"Expect", value)])) == "job_creator"


@pytest.mark.parametrize("headers", [
    [(b"x-operator-token", b"anything")], [(b"X-Submitter-Token", b"wrong")],
    [(b"x-submitter-token", b""), (b"x-operator-token", b"x")]])
def test_a_job_creator_token_right_or_wrong_lets_the_body_come(headers) -> None:
    assert expect_auth.problem(scope("/v1/jobs", [EXPECT, *headers])) is None


@pytest.mark.parametrize("headers", [
    [], [(b"x-operator-token", b"")], [(b"x-submitter-token", b"")],
    [(b"authorization", b"Bearer abc")]])
def test_no_usable_job_creator_token(headers) -> None:
    assert expect_auth.problem(scope("/v1/jobs", [EXPECT, *headers])) == "job_creator"


@pytest.mark.parametrize("headers", [
    [], [(b"x-operator-token", b"")], [(b"x-submitter-token", b"tok")],
    [(b"authorization", b"Bearer abc")]])
def test_operator_routes_need_the_operator_token(headers) -> None:
    assert expect_auth.problem(scope("/v1/challenges", [EXPECT, *headers])) == "operator"


@pytest.mark.parametrize("value", [b"Bearer k", b"bearer k", b"BEARER  k ", b"Bearer x y"])
def test_a_bearer_key_right_or_wrong_lets_the_body_come(value: bytes) -> None:
    assert expect_auth.problem(scope("/v1/jobs/next", [EXPECT, (b"authorization", value)])) \
        is None


@pytest.mark.parametrize("value", [b"", b"Bearer", b"Bearer ", b"Bearer    ", b"Basic xyz",
                                   b"Token k", b"k"])
def test_no_usable_worker_key(value: bytes) -> None:
    assert expect_auth.problem(scope("/v1/jobs/next", [EXPECT, (b"authorization", value)])) \
        == "worker"


def test_the_first_header_value_is_the_one_read() -> None:
    """As Starlette's `Headers.get` (and so the route) reads it."""
    headers = [EXPECT, (b"authorization", b"Basic x"), (b"authorization", b"Bearer k")]
    assert expect_auth.problem(scope("/v1/jobs/next", headers)) == "worker"


def test_non_http_scopes_and_missing_fields_do_not_crash() -> None:
    assert expect_auth.problem({"type": "lifespan"}) is None
    assert expect_auth.problem({"type": "http", "headers": [EXPECT]}) is None
    assert expect_auth.needed({"type": "http", "method": "POST"}) is None


def test_every_post_route_is_listed_one_way_or_the_other(tmp_path: Path) -> None:
    """A new POST route has to be put in ROUTES (header credential) or BODY_CREDENTIAL."""
    client = make(tmp_path)
    for route in client.app.routes:
        if not isinstance(route, APIRoute) or "POST" not in route.methods:
            continue
        sample = re.sub(r"\{[^}]+\}", "x", route.path)
        listed = expect_auth.needed(scope(sample, [])) is not None
        assert listed != (route.path in expect_auth.BODY_CREDENTIAL), route.path


def test_the_reference_command_prints_and_has_help(capsys) -> None:
    assert expect_auth.main([]) == 0
    out = capsys.readouterr().out
    assert "POST /v1/jobs/{id}/submit" in out and "authorization" in out
    assert "/v1/workers/register" in out
    assert expect_auth.main(["--help"]) == 0
    assert "usage: python -m app.expect_auth" in capsys.readouterr().out
    assert expect_auth.main(["--bogus"]) == 2


# -- through the app --------------------------------------------------------------------------

def body_reads(client) -> list[int]:
    """Wrap the app so we can tell whether anything asked for the body."""
    reads: list[int] = []
    inner = client.app.middleware_stack or client.app.build_middleware_stack()
    client.app.middleware_stack = inner

    async def watched(scope, receive, send):
        async def counting():
            reads.append(1)
            return await receive()
        await inner(scope, counting, send)

    client.app.middleware_stack = watched
    return reads


@pytest.mark.parametrize("path,status,detail", GUARDED)
def test_refused_with_the_routes_own_words_before_the_body(tmp_path: Path, path: str,
                                                          status: int, detail: str) -> None:
    client = make(tmp_path)
    reads = body_reads(client)
    r = client.post(path, content=BODY, headers={"Content-Type": "application/json",
                                                 "Expect": "100-continue"})
    assert (r.status_code, r.json()["detail"]) == (status, detail)
    assert r.headers.get("connection") == "close"     # expect-close-v1 closes it
    assert r.headers.get("cache-control") == "no-store"
    assert r.headers.get("x-request-id")
    if status == 401:
        assert r.headers.get("www-authenticate") == "Bearer"
    assert reads == []                                 # nothing asked for the body


@pytest.mark.parametrize("path,status,detail", GUARDED)
def test_without_expect_the_same_words_after_the_body(tmp_path: Path, path: str, status: int,
                                                      detail: str) -> None:
    """The reply matches what the route says when it runs: early and late can't differ."""
    client = make(tmp_path)
    valid = {"/v1/jobs": BODY, "/v1/operator/pause": b'{"reason":"x"}',
             "/v1/enrollments": b'{"owner":"owner-a"}',
             "/v1/challenges": b'{"payload":"hi","expected_result":"x"}',
             "/v1/jobs/job-1/submit": (b'{"worker_id":"wk-a","result":"x","result_hash":"'
                                       + b"0" * 64 + b'","started_at":1,"completed_at":2}')}
    r = client.post(path, content=valid.get(path, b"{}"),
                    headers={"Content-Type": "application/json"})
    assert (r.status_code, r.json()["detail"]) == (status, detail)
    assert "connection" not in r.headers


def test_the_disabled_message_is_the_routes_too(tmp_path: Path) -> None:
    client = make_with(tmp_path, operator_token="", submitter_token="")
    r = client.post("/v1/jobs", content=BODY, headers={"Content-Type": "application/json",
                                                       "Expect": "100-continue"})
    assert r.status_code == 403
    assert r.json()["detail"].startswith("job creation is disabled")
    r = client.post("/v1/challenges", content=b"{}", headers={
        "Content-Type": "application/json", "Expect": "100-continue"})
    assert r.json()["detail"].startswith("operator endpoints are disabled")


def test_a_missing_credential_is_still_not_a_failed_login(tmp_path: Path) -> None:
    client = make_with(tmp_path, auth_failure_limit=2)
    for _ in range(5):
        r = client.post("/v1/jobs", content=BODY, headers={
            "Content-Type": "application/json", "Expect": "100-continue"})
        assert r.status_code == 403
    r = client.post("/v1/jobs", content=BODY, headers={
        "Content-Type": "application/json", "X-Submitter-Token": SUBMITTER})
    assert r.status_code in (200, 201), r.text   # not locked out


def test_an_empty_token_gives_its_guess_slot_back(tmp_path: Path) -> None:
    client = make_with(tmp_path, auth_failure_limit=5)   # guess slots only exist with a limit
    for _ in range(20):   # a leaked slot each time would soon refuse the real token below
        r = client.post("/v1/challenges", content=b"{}", headers={
            "Content-Type": "application/json", "Expect": "100-continue",
            "X-Operator-Token": ""})
        assert r.status_code == 403
    r = client.post("/v1/jobs", content=BODY, headers={
        "Content-Type": "application/json", "X-Operator-Token": OPERATOR})
    assert r.status_code in (200, 201), r.text


def test_a_wrong_token_with_expect_is_still_read_and_counted(tmp_path: Path) -> None:
    client = make_with(tmp_path, auth_failure_limit=2)
    reads = body_reads(client)
    for _ in range(2):
        r = client.post("/v1/jobs", content=BODY, headers={
            "Content-Type": "application/json", "Expect": "100-continue",
            "X-Submitter-Token": "wrong-token"})
        assert r.status_code == 403
    assert reads                                    # body asked for, as before
    r = client.post("/v1/jobs", content=BODY, headers={
        "Content-Type": "application/json", "X-Submitter-Token": SUBMITTER})
    assert r.status_code == 429                     # two wrong tokens locked it out


def test_honest_clients_with_expect_are_unchanged(tmp_path: Path) -> None:
    client = make(tmp_path)
    r = client.post("/v1/jobs", content=BODY, headers={
        "Content-Type": "application/json", "Expect": "100-continue",
        "X-Submitter-Token": SUBMITTER})
    assert r.status_code in (200, 201), r.text
    assert "connection" not in r.headers
    key = join(client)
    r = client.post("/v1/jobs/next", params={"worker_id": "wk-a"}, content=b"",
                    headers={"Expect": "100-continue", **key})
    assert r.status_code == 200, r.text


def test_registration_with_expect_still_reads_its_body(tmp_path: Path) -> None:
    client = make(tmp_path)
    reads = body_reads(client)
    r = client.post("/v1/workers/register", content=b'{"worker_id":"wk-z","capabilities":[]}',
                    headers={"Content-Type": "application/json", "Expect": "100-continue"})
    assert r.status_code == 401 and "enrollment code" in r.json()["detail"]
    assert reads


def test_our_own_clients_never_send_expect() -> None:
    root = Path(__file__).resolve().parents[1]
    for path in [root / "demo_worker.py", *sorted((root / "app").glob("*.py"))]:
        text = path.read_text(encoding="utf-8")
        if path.name in ("expect_auth.py", "expect_close.py", "slow_client.py",
                         "plain_head.py", "serve.py"):
            continue
        assert '"Expect"' not in text and "'Expect'" not in text, path.name


# -- on real servers, with both of uvicorn's readers -------------------------------------------

READERS = {"guarded-h11": (GuardedH11Protocol,
                           Limits(request_seconds=3.0, max_connections=64, max_per_address=8)),
           "h11": (H11Protocol, None), "httptools": (HttpToolsProtocol, None)}


@pytest.fixture(params=sorted(READERS))
def server(request, tmp_path: Path) -> Iterator[int]:
    proto, limits = READERS[request.param]
    client = make(tmp_path)
    srv, thread, port = run_server(client.app, limits, http=proto)
    try:
        yield port
    finally:
        srv.should_exit = True
        thread.join(timeout=15)


def head(path: bytes, extra: bytes = b"") -> bytes:
    return (b"POST " + path + b" HTTP/1.1\r\nHost: 127.0.0.1\r\n"
            b"Content-Type: application/json\r\n" + extra + b"Expect: 100-continue\r\n"
            b"Content-Length: %d\r\n\r\n" % len(BODY))


@pytest.mark.parametrize("path,status,detail", GUARDED)
def test_no_100_continue_and_closed_on_a_real_server(server: int, path: str, status: int,
                                                     detail: str) -> None:
    with connect(server) as conn:
        conn.sendall(head(path.encode()))
        first = after(conn, 0.8) or b""
        assert not first.startswith(b"HTTP/1.1 100"), first[:80]
        reply_head = first.split(b"\r\n\r\n")[0].lower()
        assert reply_head.split(b" ")[1] == str(status).encode(), first[:200]
        assert b"connection: close" in reply_head
        assert detail.encode() in first
        try:   # leave the body out, as RFC 9110 10.1.1 allows: nothing more is answered
            conn.sendall(HEALTH)
            rest = after(conn, 0.8)
        except OSError:
            rest = b""
        assert not rest or b"HTTP/1.1" not in rest


def test_a_wrong_token_still_gets_100_continue_on_a_real_server(server: int) -> None:
    with connect(server) as conn:
        conn.sendall(head(b"/v1/jobs", b"X-Submitter-Token: wrong\r\n"))
        assert (after(conn, 0.8) or b"").startswith(b"HTTP/1.1 100 Continue")


@pytest.mark.skipif(shutil.which("curl") is None, reason="curl not installed")
def test_real_curl_without_a_token_gets_its_refusal_quickly(server: int) -> None:
    out = subprocess.run(
        ["curl", "-sS", "--max-time", "10", "-o", "/dev/null", "-w", "%{http_code} %{size_upload}",
         "-H", "Content-Type: application/json", "-H", "Expect: 100-continue",
         "--data-binary", "@-", f"http://127.0.0.1:{server}/v1/jobs"],
        input=BODY, capture_output=True, timeout=20)
    code, uploaded = out.stdout.decode().split()
    assert code == "403", (out.stdout, out.stderr)
    assert float(uploaded) == 0          # curl never sent the body
