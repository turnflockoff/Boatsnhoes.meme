"""Every page you can GET you can also HEAD (`head-v1`, code audit 166th pass, 0.5.273).

Shown on 0.5.272 with raw sockets and real curl against the real coordinator (guarded h11 as
`python -m app.serve` runs it, plain h11, httptools): all ten GET routes, `/health` included,
answered `HEAD` with 405 and `Allow: GET`, so `curl -I` and uptime monitors that check with
HEAD saw a healthy coordinator as broken. RFC 9110 9.1: a general-purpose server MUST support
GET and HEAD.
"""
from __future__ import annotations

import shutil
import subprocess
from collections.abc import Iterator
from pathlib import Path

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from uvicorn.protocols.http.h11_impl import H11Protocol
from uvicorn.protocols.http.httptools_impl import HttpToolsProtocol

from app import head_too, slow_client
from app import main as coordinator
from app import no_framework_pages as nfp
from app.slow_client import GuardedH11Protocol, Limits
from tests.test_expect_auth import make_with
from tests.test_input_limits import OPERATOR, SUBMITTER, join, make
from tests.test_slow_client import after, connect, run_server

OP = {"X-Operator-Token": OPERATOR}
GET_PATHS = [p for m, p, _ in nfp.ROUTES if m == "GET"]
POST_PATHS = [p for m, p, _ in nfp.ROUTES if m == "POST"]


def concrete(path: str) -> str:
    return path.replace("{job_id}", "job-1").replace("{worker_id}", "wk-a")


def allow(response) -> set[str]:
    return {m.strip() for m in response.headers.get("allow", "").split(",") if m.strip()}


@pytest.fixture(autouse=True)
def _guard_off_after() -> Iterator[None]:
    yield
    slow_client.uninstall()


@pytest.fixture
def busy(tmp_path: Path) -> TestClient:
    """A coordinator with a rig and a job, so the job and trust pages have something to show."""
    client = make(tmp_path)
    join(client, "wk-a")
    r = client.post("/v1/jobs", headers={"X-Submitter-Token": SUBMITTER},
                    json={"task_type": "demo:sha256", "payload": "hello"})
    assert r.status_code == 200, r.text
    client.job_id = r.json()["job_id"]   # type: ignore[attr-defined]
    return client


def busy_path(client: TestClient, path: str) -> str:
    return path.replace("{job_id}", client.job_id).replace("{worker_id}", "wk-a")  # type: ignore[attr-defined]


# -- the rule on its own ----------------------------------------------------------------------

def test_head_is_added_to_get_routes_only() -> None:
    app = FastAPI(**nfp.OPTIONS)
    app.get("/a")(lambda: {})
    app.post("/b")(lambda: {})
    app.api_route("/c", methods=["GET", "POST"])(lambda: {})
    assert head_too.add_head(app) == ["/a", "/c"]
    methods = {r.path: set(r.methods) for r in app.routes}
    assert methods == {"/a": {"GET", "HEAD"}, "/b": {"POST"}, "/c": {"GET", "POST", "HEAD"}}


def test_adding_head_twice_changes_nothing() -> None:
    app = FastAPI(**nfp.OPTIONS)
    app.get("/a")(lambda: {})
    assert head_too.add_head(app) == ["/a"]
    assert head_too.add_head(app) == []


def test_routes_without_a_method_list_are_left_alone() -> None:
    app = FastAPI(**nfp.OPTIONS)
    app.mount("/static", FastAPI(**nfp.OPTIONS))
    assert head_too.add_head(app) == []


def test_the_allowed_list_has_head_for_each_get_route_and_nothing_else() -> None:
    heads = {p for m, p in nfp.ALLOWED if m == "HEAD"}
    assert heads == set(GET_PATHS)
    assert len(GET_PATHS) == 10
    assert len(nfp.ALLOWED) == len(nfp.ROUTES) + len(GET_PATHS)


# -- the coordinator app ----------------------------------------------------------------------

def test_the_coordinator_serves_head_exactly_where_it_serves_get(tmp_path: Path) -> None:
    served = nfp.served(make(tmp_path).app)
    assert {p for m, p in served if m == "HEAD"} == {p for m, p in served if m == "GET"}
    assert served == set(nfp.ALLOWED)


def test_create_app_refuses_head_on_a_post_route(
        tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    def everywhere(app):
        for route in app.routes:
            if getattr(route, "methods", None):
                route.methods.add("HEAD")
        return []
    monkeypatch.setattr(head_too, "add_head", everywhere)
    with pytest.raises(RuntimeError, match="HEAD /v1/jobs/next"):
        make(tmp_path)


def test_create_app_adds_head_before_the_route_check() -> None:
    source = Path(coordinator.__file__).read_text(encoding="utf-8")
    body = source[source.index("def create_app("):source.index("\ndef __getattr__")]
    assert body.index("head_too.add_head(app)") < body.index("no_framework_pages.check(app)")


@pytest.mark.parametrize("path", GET_PATHS)
@pytest.mark.parametrize("token", [False, True])
def test_head_gets_the_get_reply_without_its_body(busy: TestClient, path: str,
                                                  token: bool) -> None:
    url = busy_path(busy, path)
    headers = OP if token else None
    got = busy.get(url, headers=headers)
    head = busy.head(url, headers=headers)
    assert head.status_code == got.status_code, (url, head.status_code, got.status_code)
    assert head.status_code != 405
    assert head.content == b""
    assert head.headers["content-type"] == got.headers["content-type"]
    assert head.headers["content-length"] == got.headers["content-length"]
    for name in ("cache-control", "content-security-policy", "referrer-policy",
                 "x-content-type-options"):
        assert head.headers.get(name) == got.headers.get(name), name


def test_every_get_route_really_answers_with_the_token(busy: TestClient) -> None:
    # Not a 404 or 403 that would match a broken GET: the pages exist and are shown.
    for path in GET_PATHS:
        assert busy.head(busy_path(busy, path), headers=OP).status_code == 200, path


@pytest.mark.parametrize("path", POST_PATHS)
def test_post_routes_never_answer_head(busy: TestClient, path: str) -> None:
    auth = join(busy, "wk-b")
    url = busy_path(busy, path)
    before = busy.app.state.ledger.status_counts()
    head = busy.head(url, headers=OP | auth)
    # Whatever GET gets: 405 naming only POST, or for /v1/jobs/next the read-only job page
    # (`GET /v1/jobs/{job_id}` with the id "next": 404). Never the POST route itself.
    assert head.status_code == busy.get(url, headers=OP | auth).status_code
    assert head.status_code in (404, 405), head.status_code
    if head.status_code == 405:
        assert allow(head) == {"POST"}
    assert busy.app.state.ledger.status_counts() == before


def test_head_never_claims_a_job(busy: TestClient) -> None:
    auth = join(busy, "wk-b")
    before = busy.app.state.ledger.status_counts()
    for _ in range(3):
        assert busy.head("/v1/jobs/next?worker_id=wk-b", headers=auth).status_code == 404
    assert busy.app.state.ledger.status_counts() == before
    # The same rig can still claim it with POST afterwards.
    assert busy.post("/v1/jobs/next?worker_id=wk-b", headers=auth).status_code == 200


def test_a_get_routes_405_now_names_head_too(tmp_path: Path) -> None:
    r = make(tmp_path).post("/health", json={})
    assert r.status_code == 405
    assert allow(r) == {"GET", "HEAD"}


def test_head_still_needs_the_operator_token(tmp_path: Path) -> None:
    client = make(tmp_path)
    for path in ("/v1/operator/health", "/v1/operator/review", "/v1/operator/vouches",
                 "/v1/audits", "/v1/rewards/report"):
        assert client.head(path).status_code == 403, path
        assert client.head(path, headers={"X-Operator-Token": "wrong"}).status_code == 403


def test_a_wrong_token_on_head_counts_as_a_failed_login(tmp_path: Path) -> None:
    client = make_with(tmp_path, auth_failure_limit=2)
    for _ in range(2):
        assert client.head("/v1/operator/health",
                           headers={"X-Operator-Token": "wrong"}).status_code == 403
    assert client.get("/v1/operator/health", headers=OP).status_code == 429


def test_head_is_rate_limited_like_get(tmp_path: Path) -> None:
    client = make(tmp_path, per_minute=3)
    codes = [client.head("/v1/ledger").status_code for _ in range(6)]
    assert 429 in codes
    assert client.get("/v1/ledger").status_code == 429


def test_head_from_another_site_is_refused_like_get(tmp_path: Path) -> None:
    client = make(tmp_path)
    headers = {"Sec-Fetch-Site": "cross-site"}
    assert client.head("/v1/ledger", headers=headers).status_code == \
        client.get("/v1/ledger", headers=headers).status_code == 403


def test_head_with_a_body_is_refused_like_get(tmp_path: Path) -> None:
    client = make(tmp_path)
    r = client.request("HEAD", "/health", content=b"{}",
                       headers={"Content-Type": "application/json"})
    assert r.status_code == 400
    assert r.headers.get("connection") == "close"


def test_honest_get_is_unchanged(busy: TestClient) -> None:
    assert busy.get("/health").json()["status"] == "ok"
    assert busy.get("/v1/ledger", headers=OP).status_code == 200


# -- on real servers, with all three of uvicorn's readers --------------------------------------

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


def replies(raw: bytes) -> list[tuple[int, dict[str, str], bytes]]:
    """Split a HEAD's reply and then a GET's from one kept-alive connection. The HEAD's
    reply has no body whatever its Content-Length says; the GET's body is that long."""
    out = []
    rest = raw
    for has_body in (False, True):
        head, _, rest = rest.partition(b"\r\n\r\n")
        lines = head.decode("latin-1").split("\r\n")
        headers = {k.strip().lower(): v.strip()
                   for k, _, v in (ln.partition(":") for ln in lines[1:])}
        size = int(headers.get("content-length", 0)) if has_body else 0
        out.append((int(lines[0].split()[1]), headers, rest[:size]))
        rest = rest[size:]
    assert rest == b"", rest[:200]          # nothing more: no body sent after the HEAD
    return out


def test_head_then_get_on_one_connection(server: int) -> None:
    with connect(server) as conn:
        conn.sendall(b"HEAD /health HTTP/1.1\r\nHost: 127.0.0.1\r\n\r\n"
                     b"GET /health HTTP/1.1\r\nHost: 127.0.0.1\r\n\r\n")
        raw = after(conn, 1.5) or b""
    got = replies(raw)
    assert [status for status, _, _ in got] == [200, 200], raw[:400]
    (_, head_headers, _), (_, get_headers, body) = got
    # The HEAD's head says how long the GET's body is, and no body followed it: the GET's
    # reply starts right after, and its body is exactly that long.
    assert head_headers["content-length"] == get_headers["content-length"]
    assert len(body) == int(get_headers["content-length"])
    assert body.startswith(b"{") and body.endswith(b"}")


def test_head_on_a_post_route_is_405_on_a_real_server(server: int) -> None:
    with connect(server) as conn:
        conn.sendall(b"HEAD /v1/jobs HTTP/1.1\r\nHost: 127.0.0.1\r\n\r\n")
        raw = after(conn, 1.0) or b""
    assert raw.startswith(b"HTTP/1.1 405"), raw[:200]
    assert b"\r\nallow: post\r\n" in raw.lower()


@pytest.mark.skipif(shutil.which("curl") is None, reason="curl not installed")
def test_real_curl_dash_i(server: int) -> None:
    out = subprocess.run(["curl", "-sS", "-I", "--max-time", "10",
                          f"http://127.0.0.1:{server}/health"],
                         capture_output=True, text=True, timeout=20)
    assert out.returncode == 0, out.stderr
    assert out.stdout.startswith("HTTP/1.1 200"), out.stdout
    out = subprocess.run(["curl", "-sS", "-I", "--max-time", "10",
                          f"http://127.0.0.1:{server}/v1/operator/health"],
                         capture_output=True, text=True, timeout=20)
    assert out.stdout.startswith("HTTP/1.1 403"), out.stdout


# -- the docs ---------------------------------------------------------------------------------

def test_the_readme_says_curl_dash_i_works() -> None:
    text = (Path(__file__).resolve().parents[1] / "README.md").read_text(encoding="utf-8")
    assert "`head-v1`" in text
    assert "curl -I" in text
